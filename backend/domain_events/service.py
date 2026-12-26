"""Durable domain-event outbox service (D-88).

Design boundaries
-----------------
* PostgreSQL/SQLite rows are the only durable truth.  There is no in-process
  queue and no fallback that executes a handler when the database fails.
* :func:`enqueue_domain_event` only adds/flushes inside the caller's transaction.
  It never commits or rolls back.
* :func:`claim_next_event` is a single conditional ``UPDATE ... RETURNING`` that
  acquires the row's write lock, increments ``attempts`` and installs a fenced
  lease.  It commits that claim before returning, so a handler can never run
  under an uncommitted lease.
* :func:`process_pending_events` calls a handler that returns normally, raises
  :class:`TransientError` (declared safe retry, no committed side effect), raises
  :class:`AmbiguousSideEffect`, or raises any other exception.  The last two are
  recorded as ``unknown`` and dead-lettered; they are never retried blindly.
  An expired ``processing`` lease is also recovered as ``unknown`` unless a
  processed delivery proves the side effect already completed.
* Successful completion writes delivery + outbox + consumer offset in one DB
  transaction.  A handler sharing the same SQLAlchemy session can make its own
  database side effect part of that same commit.  External side effects must be
  idempotent at the boundary because no database can atomically commit a remote
  system.
"""

from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Optional, cast

from sqlalchemy import Table, and_, case, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id
from backend.core.time_utils import utc_now
from backend.domain_events.models import (
    DomainEventConsumerOffset,
    DomainEventDeadLetter,
    DomainEventDelivery,
    DomainEventOutbox,
)
from backend.services.audit_service import record_audit

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_LEASE_SECONDS = 60.0
DEFAULT_BATCH_SIZE = 100
DEFAULT_BASE_BACKOFF_SECONDS = 5.0
DEFAULT_MAX_BACKOFF_SECONDS = 3600.0
AUDIT_MODULE = "DOMAIN_EVENTS"

_UNSET = object()


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class DomainEventError(Exception):
    """Base class for domain-event contract violations."""


class InvalidDomainEventError(DomainEventError, ValueError):
    """The caller supplied an invalid event, handler or control value."""


class DomainEventNotFoundError(DomainEventError, LookupError):
    """The referenced outbox event or dead letter does not exist."""


class DomainEventConflictError(DomainEventError):
    """A uniqueness or state transition conflict."""


class LeaseLostError(DomainEventConflictError):
    """The worker no longer owns the event's lease (stale token/owner)."""


class DeliveryConflictError(DomainEventConflictError):
    """A delivery ledger state forbids the requested transition."""


class EventAlreadyProcessedError(DomainEventConflictError):
    """The event or its delivery is already processed and must not be repeated."""


class DeadLetterNotFoundError(DomainEventNotFoundError):
    """No dead-letter row exists for the supplied id."""


class DeadLetterAlreadyResolvedError(DomainEventConflictError):
    """The dead letter was already redriven or discarded."""


class UnknownResolutionRequiredError(DomainEventConflictError):
    """An ambiguous outcome needs an explicit operator resolution before redrive."""


class TransientError(DomainEventError):
    """Declare that this attempt failed safely: no committed side effect occurred.

    Raise only when it is true.  The event becomes ``failed`` with exponential
    backoff until ``max_attempts`` is exhausted, then dead-lettered.
    """


class AmbiguousSideEffect(DomainEventError):
    """Declare that a side effect may have happened but its outcome is unknown.

    The event/delivery are marked ``unknown`` and dead-lettered ``open``.  It is
    never invoked again automatically; an operator must explicitly resolve it.
    """


@dataclass
class ProcessResult:
    """Counters for one :func:`process_pending_events` batch."""

    claimed: int = 0
    processed: int = 0
    retried: int = 0
    dead_lettered: int = 0
    unknown: int = 0
    skipped: int = 0
    processed_event_ids: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Small validation / normalisation helpers
# ---------------------------------------------------------------------------


def _normalize_now(now: Optional[datetime]) -> datetime:
    """Use naive UTC consistently (the storage convention for DateTime columns)."""
    if now is None:
        return utc_now()
    if not isinstance(now, datetime):
        raise InvalidDomainEventError("now must be a datetime")
    if now.tzinfo is not None:
        return now.astimezone(UTC).replace(tzinfo=None)
    return now


def _require_text(name: str, value: Any, max_length: int) -> str:
    if not isinstance(value, str):
        raise InvalidDomainEventError(f"{name} must be a non-empty string")
    cleaned = value.strip()
    if not cleaned:
        raise InvalidDomainEventError(f"{name} must be a non-empty string")
    if len(cleaned) > max_length:
        raise InvalidDomainEventError(f"{name} exceeds {max_length} characters")
    return cleaned


def _optional_text(name: str, value: Any, max_length: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidDomainEventError(f"{name} must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise InvalidDomainEventError(f"{name} exceeds {max_length} characters")
    return cleaned


def _require_positive_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidDomainEventError(f"{name} must be a positive number")
    number = float(value)
    if number <= 0 or number != number or number == float("inf"):
        raise InvalidDomainEventError(f"{name} must be a finite positive number")
    return number


def _require_positive_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidDomainEventError(f"{name} must be a positive integer")
    return value


def _encode_payload(payload: Any) -> str:
    """Return compact, deterministic JSON text suitable for both dialects."""
    if payload is None:
        return "{}"
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError) as exc:
            raise InvalidDomainEventError("payload string must be valid JSON") from exc
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise InvalidDomainEventError("payload must be JSON-serialisable") from exc


def _canonical_event_id(value: Any) -> str:
    if value is None:
        return str(uuid.uuid4())
    if isinstance(value, uuid.UUID):
        return str(value)
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError) as exc:
        raise InvalidDomainEventError("event_id must be a UUID") from exc


def _error_text(error: Any) -> str:
    if isinstance(error, BaseException):
        message = str(error).strip()
        text = f"{type(error).__name__}: {message}" if message else type(error).__name__
    else:
        text = str(error).strip() or "domain event handler failed"
    return text[:4000]


def _delivery_key(consumer_name: str, event_id: str) -> str:
    return f"{consumer_name}:{event_id}"


def _normalize_event_types(event_types: Optional[Collection[str]]) -> Optional[tuple[str, ...]]:
    """Validate an optional consumer-side event-type allow-list (``None`` = all)."""
    if event_types is None:
        return None
    if isinstance(event_types, (str, bytes)) or not isinstance(event_types, Collection):
        raise InvalidDomainEventError("event_types must be a collection of event type strings")
    normalized: list[str] = []
    for item in event_types:
        value = _require_text("event_types item", item, 128)
        if value not in normalized:
            normalized.append(value)
    return tuple(normalized)


# ---------------------------------------------------------------------------
# Row helpers
# ---------------------------------------------------------------------------


def _load_event(db: Session, event_ref: Any) -> Optional[DomainEventOutbox]:
    """Resolve an ORM object, numeric outbox id, or event UUID to a fresh row."""
    if isinstance(event_ref, DomainEventOutbox):
        if event_ref.id is None:
            raise InvalidDomainEventError("event has not been flushed yet")
        outbox_id = event_ref.id
    elif isinstance(event_ref, int) and not isinstance(event_ref, bool):
        outbox_id = event_ref
    elif isinstance(event_ref, uuid.UUID):
        outbox_id = None
        event_uuid = str(event_ref)
    elif isinstance(event_ref, str):
        try:
            event_uuid = str(uuid.UUID(event_ref))
            outbox_id = None
        except ValueError:
            if not event_ref.isdigit():
                raise InvalidDomainEventError("event reference must be an outbox id or event UUID") from None
            outbox_id = int(event_ref)
    else:
        raise InvalidDomainEventError("event reference must be an outbox row, id or event UUID")

    if outbox_id is not None:
        stmt = select(DomainEventOutbox).where(DomainEventOutbox.id == outbox_id)
    else:
        stmt = select(DomainEventOutbox).where(DomainEventOutbox.event_id == event_uuid)
    return db.execute(stmt.execution_options(populate_existing=True)).scalars().one_or_none()


def _reload_event(db: Session, outbox_id: int) -> DomainEventOutbox:
    stmt = select(DomainEventOutbox).where(DomainEventOutbox.id == outbox_id).execution_options(populate_existing=True)
    return db.execute(stmt).scalars().one()


def _get_delivery(db: Session, consumer_name: str, event_id: str) -> Optional[DomainEventDelivery]:
    stmt = (
        select(DomainEventDelivery)
        .where(
            DomainEventDelivery.consumer_name == consumer_name,
            DomainEventDelivery.event_id == event_id,
        )
        .execution_options(populate_existing=True)
    )
    return db.execute(stmt).scalars().one_or_none()


def _resolve_lease(
    event_ref: Any, row: DomainEventOutbox, worker_id: Optional[str], lease_token: Optional[str]
) -> tuple[str, Optional[str]]:
    """Return (expected token, expected worker) for a fenced transition."""
    if lease_token is None and isinstance(event_ref, DomainEventOutbox):
        lease_token = event_ref.lease_token
    if lease_token is None:
        lease_token = row.lease_token
    if not lease_token:
        raise LeaseLostError("event has no active lease token")
    if worker_id is not None:
        expected_worker: Optional[str] = _require_text("worker_id", worker_id, 128)
    elif isinstance(event_ref, DomainEventOutbox):
        expected_worker = event_ref.lease_owner
    else:
        expected_worker = row.lease_owner
    return str(lease_token), expected_worker


def _leased_update(
    db: Session,
    row: DomainEventOutbox,
    expected_token: str,
    expected_worker: Optional[str],
    values: dict[str, Any],
) -> Optional[DomainEventOutbox]:
    """Conditional UPDATE fenced by status, token, owner and attempt number."""
    conditions = [
        DomainEventOutbox.id == row.id,
        DomainEventOutbox.status == "processing",
        DomainEventOutbox.lease_token == expected_token,
        DomainEventOutbox.attempts == row.attempts,
    ]
    if expected_worker is not None:
        conditions.append(DomainEventOutbox.lease_owner == expected_worker)
    stmt = (
        update(DomainEventOutbox)
        .where(*conditions)
        .values(**values)
        .returning(DomainEventOutbox)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    return db.execute(stmt).scalars().one_or_none()


def _record_delivery_processed(
    db: Session,
    event: DomainEventOutbox,
    consumer_name: str,
    attempts: int,
    now: datetime,
) -> DomainEventDelivery:
    delivery = _get_delivery(db, consumer_name, event.event_id)
    if delivery is None:
        delivery = DomainEventDelivery(
            consumer_name=consumer_name,
            outbox_id=event.id,
            event_id=event.event_id,
            status="processed",
            attempts=attempts,
            last_error=None,
            correlation_id=event.correlation_id,
            idempotency_key=_delivery_key(consumer_name, event.event_id),
            created_at=now,
            processed_at=now,
        )
        db.add(delivery)
        db.flush()
        return delivery
    if delivery.status == "unknown":
        raise DeliveryConflictError("delivery outcome is unknown; explicit redrive acknowledgement is required")
    if delivery.outbox_id != event.id:
        raise DeliveryConflictError("delivery ledger does not match the outbox row")
    if delivery.status == "processed":
        # Idempotent confirmation: keep the original processed_at and progress
        # watermark, only ever increasing the recorded attempt count.
        if attempts > delivery.attempts:
            delivery.attempts = attempts
            db.flush()
        return delivery
    delivery.status = "processed"
    delivery.attempts = max(delivery.attempts, attempts)
    delivery.last_error = None
    delivery.processed_at = now
    db.flush()
    return delivery


def _record_delivery_failure(
    db: Session,
    event: DomainEventOutbox,
    consumer_name: str,
    *,
    status: str,
    attempts: int,
    error: Optional[str],
    now: datetime,
) -> DomainEventDelivery:
    """Upsert a ``failed`` (safe retry) or ``unknown`` (ambiguous) delivery."""
    if status not in ("failed", "unknown"):
        raise InvalidDomainEventError("delivery failure status must be failed or unknown")
    delivery = _get_delivery(db, consumer_name, event.event_id)
    if delivery is None:
        delivery = DomainEventDelivery(
            consumer_name=consumer_name,
            outbox_id=event.id,
            event_id=event.event_id,
            status=status,
            attempts=attempts,
            last_error=error,
            correlation_id=event.correlation_id,
            idempotency_key=_delivery_key(consumer_name, event.event_id),
            created_at=now,
            processed_at=None,
        )
        db.add(delivery)
        db.flush()
        return delivery
    if delivery.status == "processed":
        raise EventAlreadyProcessedError("delivery is already processed; failure must not overwrite it")
    if delivery.outbox_id != event.id:
        raise DeliveryConflictError("delivery ledger does not match the outbox row")
    if delivery.status == "unknown" and status == "failed":
        raise DeliveryConflictError("unknown delivery cannot be downgraded to a retryable failure")
    delivery.status = status
    delivery.attempts = attempts
    delivery.last_error = error
    delivery.processed_at = None
    db.flush()
    return delivery


def _ensure_open_dead_letter(
    db: Session,
    event: DomainEventOutbox,
    consumer_name: str,
    error_text: str,
    now: datetime,
) -> DomainEventDeadLetter:
    stmt = (
        select(DomainEventDeadLetter)
        .where(
            DomainEventDeadLetter.outbox_id == event.id,
            DomainEventDeadLetter.consumer_name == consumer_name,
            DomainEventDeadLetter.resolution_status == "open",
        )
        .order_by(DomainEventDeadLetter.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    letter = db.execute(stmt).scalars().first()
    if letter is None:
        letter = DomainEventDeadLetter(
            outbox_id=event.id,
            event_id=event.event_id,
            consumer_name=consumer_name,
            event_type=event.event_type,
            event_version=event.event_version,
            payload_json=event.payload_json,
            error=error_text,
            attempts=event.attempts,
            resolution_status="open",
            correlation_id=event.correlation_id,
            created_at=now,
            updated_at=now,
        )
        db.add(letter)
    else:
        letter.event_type = event.event_type
        letter.event_version = event.event_version
        letter.payload_json = event.payload_json
        letter.error = error_text
        letter.attempts = event.attempts
        letter.correlation_id = event.correlation_id
        letter.updated_at = now
    db.flush()
    return letter


def _advance_consumer_offset(
    db: Session, event: DomainEventOutbox, consumer_name: str, now: datetime
) -> None:
    """Atomically advance progress, never regressing on late/duplicate success.

    Progress is ordered by the auto-incrementing outbox primary key; event UUIDs
    are random and their lexical order is meaningless.  The conditional upsert
    updates only when the stored watermark is strictly lower, so a slow worker
    finishing an older event after a newer one cannot move the offset backwards.
    """
    if event.id is None:
        raise InvalidDomainEventError("cannot advance offset for an unflushed event")
    table = cast(Table, DomainEventConsumerOffset.__table__)
    values = {
        "consumer_name": consumer_name,
        "event_type": event.event_type,
        "last_event_id": event.event_id,
        "last_outbox_id": event.id,
        "updated_at": now,
    }
    dialect = db.get_bind().dialect.name
    if dialect in ("sqlite", "postgresql"):
        insert_fn = sqlite_insert if dialect == "sqlite" else pg_insert
        stmt = insert_fn(table).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["consumer_name", "event_type"],
            set_={
                "last_event_id": event.event_id,
                "last_outbox_id": event.id,
                "updated_at": now,
            },
            where=(table.c.last_outbox_id < event.id),
        )
        db.execute(stmt)
        return
    # Generic conservative fallback for other SQLAlchemy dialects.
    existing = db.execute(
        select(DomainEventConsumerOffset)
        .where(
            DomainEventConsumerOffset.consumer_name == consumer_name,
            DomainEventConsumerOffset.event_type == event.event_type,
        )
        .execution_options(populate_existing=True)
    ).scalars().one_or_none()
    if existing is None:
        db.add(DomainEventConsumerOffset(**values))
    elif existing.last_outbox_id is None or existing.last_outbox_id < event.id:
        existing.last_event_id = event.event_id
        existing.last_outbox_id = event.id
        existing.updated_at = now
    db.flush()


# ---------------------------------------------------------------------------
# Producer
# ---------------------------------------------------------------------------


def enqueue_domain_event(
    db: Session,
    event_type: str,
    payload: Any = None,
    *,
    aggregate_type: str,
    aggregate_id: Any,
    idempotency_key: str,
    event_version: int = 1,
    correlation_id: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    next_attempt_at: Optional[datetime] = None,
    event_id: Optional[Any] = None,
    created_at: Optional[datetime] = None,
) -> DomainEventOutbox:
    """Stage a durable domain event in the caller-owned transaction.

    Only ``db.add`` + ``db.flush`` are performed: there is deliberately no
    commit and no rollback here.  If the caller rolls back its business change,
    the event disappears with it.  A repeated ``idempotency_key`` returns the
    already-stored event object without inserting a second row.
    """
    event_type_v = _require_text("event_type", event_type, 128)
    aggregate_type_v = _require_text("aggregate_type", aggregate_type, 64)
    if isinstance(aggregate_id, bool) or not isinstance(aggregate_id, (str, int, uuid.UUID)):
        raise InvalidDomainEventError("aggregate_id must be a string, integer or UUID")
    aggregate_id_v = _require_text("aggregate_id", str(aggregate_id), 128)
    idempotency_v = _require_text("idempotency_key", idempotency_key, 255)
    version_v = _require_positive_int("event_version", event_version)
    attempts_cap = _require_positive_int("max_attempts", max_attempts)
    event_id_v = _canonical_event_id(event_id)
    now = _normalize_now(created_at)
    due = _normalize_now(next_attempt_at) if next_attempt_at is not None else now

    if correlation_id is None:
        correlation_v = get_correlation_id() or str(uuid.uuid4())
    else:
        correlation_v = _require_text("correlation_id", correlation_id, 128)
    if len(correlation_v) > 128:
        correlation_v = correlation_v[:128]

    with db.no_autoflush:
        existing = (
            db.query(DomainEventOutbox)
            .filter(DomainEventOutbox.idempotency_key == idempotency_v)
            .one_or_none()
        )
    if existing is not None:
        return existing

    values = {
        "event_id": event_id_v,
        "event_type": event_type_v,
        "event_version": version_v,
        "aggregate_type": aggregate_type_v,
        "aggregate_id": aggregate_id_v,
        "payload_json": _encode_payload(payload),
        "correlation_id": correlation_v,
        "idempotency_key": idempotency_v,
        "status": "pending",
        "attempts": 0,
        "max_attempts": attempts_cap,
        "next_attempt_at": due,
        "lease_owner": None,
        "lease_token": None,
        "lease_expires_at": None,
        "last_error": None,
        "claim_reason": None,
        "created_at": now,
        "updated_at": now,
        "processed_at": None,
    }
    table = cast(Table, DomainEventOutbox.__table__)
    dialect = db.get_bind().dialect.name
    if dialect not in ("sqlite", "postgresql"):
        event = DomainEventOutbox(**values)
        db.add(event)
        db.flush()
        return event

    # Idempotent insert with ON CONFLICT DO NOTHING + RETURNING.  Unlike a
    # SAVEPOINT, this is atomic without committing the caller's transaction on
    # SQLite's legacy pysqlite transaction mode, and it never raises away the
    # caller's pending business writes when a duplicate races in.
    insert_fn = sqlite_insert if dialect == "sqlite" else pg_insert
    stmt = insert_fn(table).values(**values).on_conflict_do_nothing().returning(table.c.id)
    inserted_id = db.execute(stmt).scalar_one_or_none()
    if inserted_id is not None:
        stored = db.get(DomainEventOutbox, inserted_id)
        if stored is None:  # pragma: no cover - defensive; row was just inserted in this transaction
            raise DomainEventError("inserted domain event could not be reloaded")
        return stored

    # A competing producer/transaction committed a conflicting unique key.
    # The winner is now visible; return it for the same idempotency key, or
    # reject a UUID collision under a different idempotency key.
    with db.no_autoflush:
        winner = (
            db.query(DomainEventOutbox)
            .filter(
                or_(
                    DomainEventOutbox.idempotency_key == idempotency_v,
                    DomainEventOutbox.event_id == event_id_v,
                )
            )
            .order_by(DomainEventOutbox.id.asc())
            .first()
        )
    if winner is not None and winner.idempotency_key == idempotency_v:
        return winner
    if winner is not None:
        raise DomainEventConflictError(f"event_id {event_id_v} already exists under a different idempotency key")
    raise DomainEventConflictError("domain event insert conflicted with an existing unique key")


# ---------------------------------------------------------------------------
# Atomic claim
# ---------------------------------------------------------------------------


def _claimable(now: datetime, event_types: Optional[tuple[str, ...]] = None):
    due = and_(
        DomainEventOutbox.next_attempt_at.is_not(None),
        DomainEventOutbox.next_attempt_at <= now,
        DomainEventOutbox.attempts < DomainEventOutbox.max_attempts,
    )
    eligibility = or_(
        and_(DomainEventOutbox.status.in_(("pending", "failed")), due),
        and_(
            DomainEventOutbox.status == "processing",
            DomainEventOutbox.lease_expires_at.is_not(None),
            DomainEventOutbox.lease_expires_at <= now,
        ),
    )
    if event_types is not None:
        eligibility = and_(eligibility, DomainEventOutbox.event_type.in_(event_types))
    return eligibility


def claim_next_event(
    db: Session,
    worker_id: str,
    *,
    now: Optional[datetime] = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    event_types: Optional[Collection[str]] = None,
) -> Optional[DomainEventOutbox]:
    """Atomically lease the next due event, or return ``None``.

    A single conditional ``UPDATE ... RETURNING`` picks the candidate in a
    scalar subquery and re-checks all eligibility predicates on the updated row.
    The winner increments ``attempts`` and receives a fresh lease token/owner/
    expiry.  Concurrent callers therefore observe either their own leased row
    or no row; the same row can never be leased to two callers.  PostgreSQL uses
    ``FOR UPDATE SKIP LOCKED`` in the candidate subquery; SQLite serialises the
    write and then re-evaluates the predicates against the committed winner.

    The claim transaction is committed before returning.  ``claim_reason`` is
    ``new``, ``retry`` or ``lease_recovery``; process_pending_events never calls
    a handler directly for ``lease_recovery``.

    ``event_types`` optionally restricts claiming to an allow-list of event types
    (``None``/omitted means every type); an empty allow-list claims nothing.
    Events of other types are left untouched for their own consumers.
    """
    worker = _require_text("worker_id", worker_id, 128)
    now_v = _normalize_now(now)
    lease_seconds_v = _require_positive_number("lease_seconds", lease_seconds)
    type_filter = _normalize_event_types(event_types)
    if type_filter == ():
        return None
    token = uuid.uuid4().hex
    eligible = _claimable(now_v, type_filter)
    candidate = (
        select(DomainEventOutbox.id)
        .where(eligible)
        .order_by(DomainEventOutbox.next_attempt_at.asc(), DomainEventOutbox.id.asc())
        .limit(1)
    )
    if db.get_bind().dialect.name == "postgresql":
        candidate = candidate.with_for_update(skip_locked=True)
    reason_expr = case(
        (DomainEventOutbox.status == "processing", "lease_recovery"),
        (DomainEventOutbox.status == "failed", "retry"),
        else_="new",
    )
    stmt = (
        update(DomainEventOutbox)
        .where(DomainEventOutbox.id == candidate.scalar_subquery(), eligible)
        .values(
            status="processing",
            attempts=DomainEventOutbox.attempts + 1,
            lease_owner=worker,
            lease_token=token,
            lease_expires_at=now_v + timedelta(seconds=lease_seconds_v),
            claim_reason=reason_expr,
            updated_at=now_v,
        )
        .returning(DomainEventOutbox)
        .execution_options(synchronize_session=False, populate_existing=True)
    )
    try:
        event = db.execute(stmt).scalars().one_or_none()
        db.commit()
    except Exception:
        db.rollback()
        raise
    if event is None:
        return None
    return _reload_event(db, event.id)


# ---------------------------------------------------------------------------
# Completion / failure transitions
# ---------------------------------------------------------------------------


def mark_event_processed(
    db: Session,
    event: Any,
    *,
    consumer_name: str,
    worker_id: Optional[str] = None,
    lease_token: Optional[str] = None,
    now: Optional[datetime] = None,
    correlation_id: Optional[str] = None,
) -> DomainEventOutbox:
    """Finalise a handler success exactly once and commit it atomically.

    The outbox transition is fenced by the caller's lease token/owner.  Once the
    conditional update succeeds, the unique ``(consumer_name, event_id)``
    delivery row is marked ``processed`` and the consumer offset is advanced
    monotonically in the same transaction, then everything is committed.

    Repeating this call for an already processed delivery is idempotent and
    never invokes any handler.  A different consumer cannot claim an event that
    was already processed without its own processed delivery.  Database errors
    propagate after rollback, leaving the durable row ``processing`` so lease
    recovery can classify the outcome as ``unknown`` instead of re-running it.
    """
    consumer = _require_text("consumer_name", consumer_name, 128)
    now_v = _normalize_now(now)
    try:
        row = _load_event(db, event)
        if row is None:
            raise DomainEventNotFoundError("domain event not found")
        if row.status == "processed":
            delivery = _get_delivery(db, consumer, row.event_id)
            if delivery is None or delivery.status != "processed":
                raise DeliveryConflictError(
                    "event is already processed without a processed delivery for this consumer"
                )
            _advance_consumer_offset(db, row, consumer, now_v)
            db.commit()
            return _reload_event(db, row.id)

        expected_token, expected_worker = _resolve_lease(event, row, worker_id, lease_token)
        if row.status != "processing":
            raise LeaseLostError(f"event is {row.status}, not processing under this worker's lease")
        if row.lease_token != expected_token or (
            expected_worker is not None and row.lease_owner != expected_worker
        ):
            raise LeaseLostError("lease token or owner does not match the current claim")

        delivery = _get_delivery(db, consumer, row.event_id)
        if delivery is not None and delivery.status == "unknown":
            raise DeliveryConflictError(
                "delivery outcome is unknown; explicit resolution is required before it can be marked processed"
            )

        updated = _leased_update(
            db,
            row,
            expected_token,
            expected_worker,
            {
                "status": "processed",
                "processed_at": now_v,
                "updated_at": now_v,
                "next_attempt_at": None,
                "last_error": None,
                "lease_owner": None,
                "lease_token": None,
                "lease_expires_at": None,
            },
        )
        if updated is None:
            raise LeaseLostError("lease was lost before the event could be marked processed")
        _record_delivery_processed(db, updated, consumer, updated.attempts, now_v)
        _advance_consumer_offset(db, updated, consumer, now_v)
        db.commit()
        return _reload_event(db, updated.id)
    except Exception:
        db.rollback()
        raise


def fail_event(
    db: Session,
    event: Any,
    error: Any,
    *,
    consumer_name: str,
    worker_id: Optional[str] = None,
    lease_token: Optional[str] = None,
    transient: bool = True,
    now: Optional[datetime] = None,
    base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
    max_backoff_seconds: float = DEFAULT_MAX_BACKOFF_SECONDS,
) -> DomainEventOutbox:
    """Record a failed attempt under the caller's current lease.

    ``transient=True`` schedules exponential backoff and dead-letters once
    ``attempts >= max_attempts``.  ``transient=False`` (also forced for
    :class:`AmbiguousSideEffect`, an already-``unknown`` delivery, or an unknown
    exception from ``process_pending_events``) marks the outbox and delivery
    ``unknown`` and opens a dead letter.  Unknown outcomes are never scheduled
    for retry.  The state change and dead-letter row commit together.
    """
    consumer = _require_text("consumer_name", consumer_name, 128)
    now_v = _normalize_now(now)
    base_v = _require_positive_number("base_backoff_seconds", base_backoff_seconds)
    max_v = _require_positive_number("max_backoff_seconds", max_backoff_seconds)
    if isinstance(error, AmbiguousSideEffect):
        transient = False
    elif isinstance(error, TransientError):
        transient = True
    error_text = _error_text(error)
    try:
        row = _load_event(db, event)
        if row is None:
            raise DomainEventNotFoundError("domain event not found")
        if row.status == "processed":
            delivery = _get_delivery(db, consumer, row.event_id)
            if delivery is not None and delivery.status == "processed":
                return row
            raise EventAlreadyProcessedError("event is already processed; failure must not regress it")
        expected_token, expected_worker = _resolve_lease(event, row, worker_id, lease_token)
        if row.status != "processing":
            raise LeaseLostError(f"event is {row.status}, not processing under this worker's lease")
        if row.lease_token != expected_token or (
            expected_worker is not None and row.lease_owner != expected_worker
        ):
            raise LeaseLostError("lease token or owner does not match the current claim")

        delivery = _get_delivery(db, consumer, row.event_id)
        if delivery is not None:
            if delivery.status == "processed":
                raise EventAlreadyProcessedError("delivery is already processed; failure must not regress it")
            if delivery.status == "unknown":
                # Never turn an ambiguous outcome back into an automatic retry.
                transient = False

        attempts = row.attempts
        if transient and attempts < row.max_attempts:
            delay = min(max_v, base_v * (2 ** max(0, attempts - 1)))
            next_at = now_v + timedelta(seconds=delay)
            updated = _leased_update(
                db,
                row,
                expected_token,
                expected_worker,
                {
                    "status": "failed",
                    "attempts": attempts,
                    "next_attempt_at": next_at,
                    "lease_owner": None,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_error": error_text,
                    "updated_at": now_v,
                },
            )
            if updated is None:
                raise LeaseLostError("lease was lost before the retry could be scheduled")
            _record_delivery_failure(
                db, updated, consumer, status="failed", attempts=attempts, error=error_text, now=now_v
            )
        elif transient:
            updated = _leased_update(
                db,
                row,
                expected_token,
                expected_worker,
                {
                    "status": "dead_letter",
                    "attempts": attempts,
                    "next_attempt_at": None,
                    "lease_owner": None,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_error": error_text,
                    "updated_at": now_v,
                },
            )
            if updated is None:
                raise LeaseLostError("lease was lost before the dead letter could be recorded")
            _record_delivery_failure(
                db, updated, consumer, status="failed", attempts=attempts, error=error_text, now=now_v
            )
            _ensure_open_dead_letter(db, updated, consumer, error_text, now_v)
        else:
            updated = _leased_update(
                db,
                row,
                expected_token,
                expected_worker,
                {
                    "status": "unknown",
                    "attempts": attempts,
                    "next_attempt_at": None,
                    "lease_owner": None,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_error": error_text,
                    "updated_at": now_v,
                },
            )
            if updated is None:
                raise LeaseLostError("lease was lost before the ambiguous outcome could be recorded")
            _record_delivery_failure(
                db, updated, consumer, status="unknown", attempts=attempts, error=error_text, now=now_v
            )
            _ensure_open_dead_letter(db, updated, consumer, error_text, now_v)
        db.commit()
        return _reload_event(db, updated.id)
    except Exception:
        db.rollback()
        raise


# ---------------------------------------------------------------------------
# Batch worker (durable polling; no process-local queue)
# ---------------------------------------------------------------------------


def _select_handler(handler: Any, event: DomainEventOutbox) -> Optional[Callable[[DomainEventOutbox], Any]]:
    if callable(handler):
        return handler
    if isinstance(handler, Mapping):
        candidate = handler.get(event.event_type)
        return candidate if callable(candidate) else None
    return None


def process_pending_events(
    db: Session,
    handler: Any,
    consumer_name: str,
    worker_id: str,
    *,
    now: Optional[datetime] = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
    base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
    max_backoff_seconds: float = DEFAULT_MAX_BACKOFF_SECONDS,
    event_types: Optional[Collection[str]] = None,
) -> ProcessResult:
    """Claim and process up to ``batch_size`` due events against the database.

    ``handler`` is either ``callable(event)`` or a registry mapping
    ``{event_type: callable(event)}``.  Handlers run synchronously.  Returning
    normally means success.  Raise :class:`TransientError` only when no
    committed side effect occurred; it is retried with exponential backoff.
    :class:`AmbiguousSideEffect` and every other ordinary exception are treated
    conservatively as ``unknown`` + open dead letter.  A missing registry entry
    is likewise dead-lettered as unknown without calling anything.

    An expired processing lease is recovered without invoking the handler:
    a processed delivery reconciles the outbox to ``processed``; anything else
    is recorded as ``unknown`` + open dead letter.  Database errors, stale
    leases and delivery conflicts propagate rather than being swallowed.

    ``event_types`` optionally narrows the batch to an allow-list (for example
    ``{"workflow.completed"}`` for a dedicated consumer).  Other types remain
    pending for their own consumers; omitted/``None`` means all types.
    """
    consumer = _require_text("consumer_name", consumer_name, 128)
    worker = _require_text("worker_id", worker_id, 128)
    if not callable(handler) and not isinstance(handler, Mapping):
        raise InvalidDomainEventError("handler must be callable or an event_type -> callable mapping")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 0:
        raise InvalidDomainEventError("batch_size must be a non-negative integer")
    now_v = _normalize_now(now)
    lease_seconds_v = _require_positive_number("lease_seconds", lease_seconds)
    base_v = _require_positive_number("base_backoff_seconds", base_backoff_seconds)
    max_v = _require_positive_number("max_backoff_seconds", max_backoff_seconds)
    type_filter = _normalize_event_types(event_types)
    if type_filter == ():
        return ProcessResult()

    result = ProcessResult()
    for _ in range(batch_size):
        event = claim_next_event(db, worker, now=now_v, lease_seconds=lease_seconds_v, event_types=type_filter)
        if event is None:
            break
        result.claimed += 1
        # Capture the claim facts before any handler code can touch the session.
        outbox_pk = event.id
        event_uuid = event.event_id
        token = event.lease_token
        reason = event.claim_reason
        if not token:
            raise LeaseLostError("claim did not install a lease token")

        if reason == "lease_recovery":
            delivery = _get_delivery(db, consumer, event_uuid)
            if delivery is not None and delivery.status == "processed":
                # Side effect already proven complete; only reconcile the
                # outbox state and offset, without calling the handler again.
                mark_event_processed(
                    db,
                    outbox_pk,
                    consumer_name=consumer,
                    worker_id=worker,
                    lease_token=token,
                    now=now_v,
                )
                result.skipped += 1
            else:
                # Crash/lease expiry makes the side-effect outcome ambiguous.
                fail_event(
                    db,
                    outbox_pk,
                    "lease expired while processing; side-effect outcome is unknown and was not retried",
                    consumer_name=consumer,
                    worker_id=worker,
                    lease_token=token,
                    transient=False,
                    now=now_v,
                    base_backoff_seconds=base_v,
                    max_backoff_seconds=max_v,
                )
                result.unknown += 1
            continue

        delivery = _get_delivery(db, consumer, event_uuid)
        if delivery is not None and delivery.status == "processed":
            # Redelivered event whose side effect is already durably recorded.
            mark_event_processed(
                db,
                outbox_pk,
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                now=now_v,
            )
            result.skipped += 1
            continue
        if delivery is not None and delivery.status == "unknown":
            # An unknown delivery must never reach the handler through another
            # automatic path, even if the outbox row was manually re-queued.
            fail_event(
                db,
                outbox_pk,
                "delivery outcome is unknown; automatic handler invocation refused",
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                transient=False,
                now=now_v,
                base_backoff_seconds=base_v,
                max_backoff_seconds=max_v,
            )
            result.unknown += 1
            continue

        selected = _select_handler(handler, event)
        if selected is None:
            fail_event(
                db,
                outbox_pk,
                f"no handler configured for event_type {event.event_type!r}",
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                transient=False,
                now=now_v,
                base_backoff_seconds=base_v,
                max_backoff_seconds=max_v,
            )
            result.unknown += 1
            continue

        try:
            outcome = selected(event)
            if inspect.isawaitable(outcome):
                close = getattr(outcome, "close", None)
                if callable(close):
                    close()
                raise AmbiguousSideEffect("async handlers are not supported by the synchronous outbox worker")
        except TransientError as exc:
            # Discard any uncommitted session work from the handler before
            # persisting the safe retry.  The claim itself was already committed.
            db.rollback()
            failed = fail_event(
                db,
                outbox_pk,
                exc,
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                transient=True,
                now=now_v,
                base_backoff_seconds=base_v,
                max_backoff_seconds=max_v,
            )
            if failed.status == "dead_letter":
                result.dead_lettered += 1
            else:
                result.retried += 1
        except AmbiguousSideEffect as exc:
            db.rollback()
            fail_event(
                db,
                outbox_pk,
                exc,
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                transient=False,
                now=now_v,
                base_backoff_seconds=base_v,
                max_backoff_seconds=max_v,
            )
            result.unknown += 1
        except Exception as exc:
            # Ordinary failures are conservative: the handler may have performed
            # a side effect before raising, so never schedule an automatic retry.
            db.rollback()
            fail_event(
                db,
                outbox_pk,
                exc,
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                transient=False,
                now=now_v,
                base_backoff_seconds=base_v,
                max_backoff_seconds=max_v,
            )
            result.unknown += 1
        else:
            mark_event_processed(
                db,
                outbox_pk,
                consumer_name=consumer,
                worker_id=worker,
                lease_token=token,
                now=now_v,
            )
            result.processed += 1
            result.processed_event_ids.append(event_uuid)
    return result


# ---------------------------------------------------------------------------
# Dead-letter redrive (operator action with durable audit)
# ---------------------------------------------------------------------------


def redrive_dead_letter(
    db: Session,
    dead_letter_id: int,
    actor: str,
    *,
    reason: Optional[str] = None,
    acknowledge_unknown: bool = False,
    resolution_note: Optional[str] = None,
    now: Optional[datetime] = None,
    correlation_id: Optional[str] = None,
    client_ip: str = "127.0.0.1",
) -> DomainEventDeadLetter:
    """Re-queue an open dead letter with an append-only audit entry.

    * A processed outbox/delivery is never reset or repeated: the call raises
      :class:`EventAlreadyProcessedError` and changes nothing.
    * An ``unknown`` outbox/delivery requires ``acknowledge_unknown=True`` and a
      non-empty explanation (``resolution_note`` or ``reason``).  The operator,
      timestamp and note are persisted on the dead letter as the explicit
      resolution marker before the event is allowed back to ``pending``.
    * Retryable exhausted dead letters are reset to ``pending`` with fresh
      attempts/lease state.  The open dead letter becomes ``redriven``.
    * State reset and the tamper-evident audit row commit in one transaction.
    """
    if isinstance(dead_letter_id, bool) or not isinstance(dead_letter_id, int):
        raise InvalidDomainEventError("dead_letter_id must be an integer")
    actor_v = _require_text("actor", actor, 128)
    reason_v = _optional_text("reason", reason, 1000)
    note_input_v = _optional_text("resolution_note", resolution_note, 1000)
    now_v = _normalize_now(now)
    try:
        letter = db.execute(
            select(DomainEventDeadLetter)
            .where(DomainEventDeadLetter.id == dead_letter_id)
            .execution_options(populate_existing=True)
        ).scalars().one_or_none()
        if letter is None:
            raise DeadLetterNotFoundError(f"dead letter {dead_letter_id} not found")
        if letter.resolution_status != "open":
            raise DeadLetterAlreadyResolvedError(
                f"dead letter {dead_letter_id} is already {letter.resolution_status}"
            )
        event = _load_event(db, letter.outbox_id)
        if event is None:
            raise DomainEventNotFoundError(f"outbox event {letter.outbox_id} for dead letter is missing")
        if event.event_id != letter.event_id:
            raise DomainEventConflictError("dead letter event_id does not match its outbox row")
        if event.status == "processed":
            raise EventAlreadyProcessedError("event is already processed and must not be redriven")
        if event.status == "processing":
            raise DomainEventConflictError("event is currently processing under an active lease")

        deliveries = (
            db.execute(
                select(DomainEventDelivery)
                .where(DomainEventDelivery.outbox_id == event.id)
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )
        if any(item.status == "processed" for item in deliveries):
            raise EventAlreadyProcessedError("a processed delivery already exists; completed work is never repeated")
        ambiguous = event.status == "unknown" or any(item.status == "unknown" for item in deliveries)
        effective_note = note_input_v or reason_v
        if ambiguous:
            if not acknowledge_unknown:
                raise UnknownResolutionRequiredError(
                    "unknown outcome requires acknowledge_unknown=true before redrive"
                )
            if not effective_note:
                raise UnknownResolutionRequiredError(
                    "unknown outcome requires a non-empty resolution_note or reason before redrive"
                )

        event.status = "pending"
        event.attempts = 0
        event.next_attempt_at = now_v
        event.lease_owner = None
        event.lease_token = None
        event.lease_expires_at = None
        event.last_error = None
        event.claim_reason = None
        event.processed_at = None
        event.updated_at = now_v
        for item in deliveries:
            item.status = "failed"
            item.attempts = 0
            item.last_error = None
            item.processed_at = None
        letter.resolution_status = "redriven"
        letter.resolved_by = actor_v
        letter.resolved_at = now_v
        letter.resolution_note = effective_note
        letter.updated_at = now_v
        db.flush()

        audit_correlation = correlation_id or get_correlation_id() or letter.correlation_id
        audit_detail = json.dumps(
            {
                "dead_letter_id": letter.id,
                "event_id": event.event_id,
                "event_type": event.event_type,
                "consumer_name": letter.consumer_name,
                "attempts_before_redrive": letter.attempts,
                "ambiguous_outcome": ambiguous,
                "acknowledge_unknown": bool(acknowledge_unknown and ambiguous),
                "reason": reason_v,
                "resolution_note": effective_note,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        record_audit(
            db,
            username=actor_v,
            module=AUDIT_MODULE,
            action="REDRIVE_DEAD_LETTER",
            target=event.event_id,
            detail=audit_detail,
            client_ip=client_ip or "127.0.0.1",
            correlation_id=audit_correlation,
            commit=True,
        )
        # record_audit commits event + deliveries + dead letter + audit together.
        return db.execute(
            select(DomainEventDeadLetter)
            .where(DomainEventDeadLetter.id == dead_letter_id)
            .execution_options(populate_existing=True)
        ).scalars().one()
    except Exception:
        db.rollback()
        raise


__all__ = [
    "AUDIT_MODULE",
    "DEFAULT_BASE_BACKOFF_SECONDS",
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_LEASE_SECONDS",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_MAX_BACKOFF_SECONDS",
    "AmbiguousSideEffect",
    "DeadLetterAlreadyResolvedError",
    "DeadLetterNotFoundError",
    "DeliveryConflictError",
    "DomainEventConflictError",
    "DomainEventError",
    "DomainEventNotFoundError",
    "EventAlreadyProcessedError",
    "InvalidDomainEventError",
    "LeaseLostError",
    "ProcessResult",
    "TransientError",
    "UnknownResolutionRequiredError",
    "claim_next_event",
    "enqueue_domain_event",
    "fail_event",
    "mark_event_processed",
    "process_pending_events",
    "redrive_dead_letter",
]
