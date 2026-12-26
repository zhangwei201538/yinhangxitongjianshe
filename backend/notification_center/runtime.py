"""Durable delivery/digest runtime for the D-88 notification center.

The runtime is transport-agnostic. A single local inbox is durable in
``notification_deliveries``; every other channel needs an injected transport and
honestly fails with ``unconfigured`` when no transport is available.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional, Sequence

from sqlalchemy import and_, or_
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id
from backend.core.database import SessionLocal
from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_iso_z, utc_now
from backend.notification_center.models import (
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDigest,
)
from backend.notification_center.service import (
    DEFAULT_MAX_ATTEMPTS,
    delivery_principal,
    digest_dedupe_key,
    digest_window_for,
    dnd_end_utc,
    get_preference,
    in_dnd,
    new_correlation_id,
)

logger = logging.getLogger("aether.notifications")

DEFAULT_RETRY_BASE_SECONDS = 5.0
DEFAULT_RETRY_MAX_SECONDS = 300.0
DEFAULT_CLAIM_TIMEOUT_SECONDS = 300.0
DEFAULT_BATCH_SIZE = 200


@dataclass(frozen=True)
class TransportResult:
    """Result contract for injected delivery/digest transports."""

    ok: bool
    detail: str = ""
    retryable: bool = True


@dataclass(frozen=True)
class DeliveryEnvelope:
    id: int
    attempt_no: int
    alert_event_id: Optional[int]
    source_outbox_id: Optional[int]
    event_type: str
    severity: str
    recipient: str
    principal_username: str
    channel: str
    title: str
    message: str
    delivery_mode: str
    dedupe_key: str
    correlation_id: str


@dataclass(frozen=True)
class DigestEnvelope:
    id: int
    attempt_no: int
    username: str
    window_start: datetime
    window_end: datetime
    scheduled_for: datetime
    dedupe_key: str
    correlation_id: str
    items: tuple[DeliveryEnvelope, ...]


DeliveryTransport = Callable[[DeliveryEnvelope], Any]
DigestTransport = Callable[[DigestEnvelope], Any]


def _utc_naive(value: Optional[datetime]) -> datetime:
    if value is None:
        return utc_now()
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _safe_text(value: object, limit: int = 2000) -> str:
    return redact_sensitive_text("" if value is None else str(value))[:limit]


def _retry_delay(attempt_no: int, base_seconds: float, max_seconds: float) -> float:
    exponent = max(0, min(int(attempt_no) - 1, 30))
    return min(float(base_seconds) * (2**exponent), float(max_seconds))


def _coerce_transport_result(raw: Any) -> TransportResult:
    ok = False
    detail = ""
    retryable = True
    if isinstance(raw, TransportResult):
        ok = bool(raw.ok)
        detail = str(raw.detail or "")
        retryable = bool(raw.retryable)
    elif isinstance(raw, bool):
        ok = raw
    elif isinstance(raw, (tuple, list)):
        if len(raw) >= 2:
            ok = bool(raw[0])
            detail = "" if raw[1] is None else str(raw[1])
            if len(raw) >= 3:
                retryable = bool(raw[2])
        else:
            return TransportResult(False, "invalid_transport_result", False)
    elif isinstance(raw, dict) and "ok" in raw:
        ok = bool(raw.get("ok"))
        detail = str(raw.get("detail") or raw.get("error") or "")
        retryable = bool(raw.get("retryable", True))
    else:
        return TransportResult(False, "invalid_transport_result", False)
    if not ok:
        lowered = detail.lower()
        if "unconfigured" in lowered or "invalid_transport_result" in lowered:
            retryable = False
        elif lowered.startswith("http 4") or lowered.startswith("permanent"):
            retryable = False
        if not detail:
            detail = "delivery_failed"
    return TransportResult(ok, detail, retryable)


def _error_is_terminal(detail: str) -> bool:
    lowered = str(detail or "").lower()
    return (
        "unconfigured" in lowered
        or lowered.startswith("http 4")
        or lowered.startswith("permanent")
        or lowered in {"empty_digest", "invalid_transport_result"}
    )


def _invoke_transport(transport: Optional[Callable[[Any], Any]], envelope: Any) -> TransportResult:
    if transport is None:
        return TransportResult(False, "unconfigured", False)
    try:
        raw = transport(envelope)
    except Exception as exc:  # noqa: BLE001 - transport errors become durable retry state
        return TransportResult(False, f"transport_error:{type(exc).__name__}", True)
    return _coerce_transport_result(raw)


def _delivery_envelope(row: NotificationDelivery, attempt_no: int) -> DeliveryEnvelope:
    return DeliveryEnvelope(
        id=int(row.id),
        attempt_no=int(attempt_no),
        alert_event_id=row.alert_event_id,
        source_outbox_id=row.source_outbox_id,
        event_type=row.event_type,
        severity=row.severity,
        recipient=row.recipient,
        principal_username=delivery_principal(row),
        channel=row.channel,
        title=row.title,
        message=row.message,
        delivery_mode=row.delivery_mode,
        dedupe_key=row.dedupe_key,
        correlation_id=row.correlation_id or "",
    )


def _digest_envelope(
    digest: NotificationDigest, items: Sequence[NotificationDelivery], attempt_no: int
) -> DigestEnvelope:
    return DigestEnvelope(
        id=int(digest.id),
        attempt_no=int(attempt_no),
        username=digest.username,
        window_start=digest.window_start,
        window_end=digest.window_end,
        scheduled_for=digest.scheduled_for,
        dedupe_key=digest.dedupe_key,
        correlation_id=digest.correlation_id or "",
        items=tuple(_delivery_envelope(item, attempt_no) for item in items),
    )


def _insert_attempt(
    db: Session,
    *,
    delivery_id: int,
    attempt_no: int,
    channel: str,
    status: str,
    error: str,
    correlation_id: str,
    attempted_at: datetime,
) -> None:
    dialect = db.get_bind().dialect.name
    values = {
        "delivery_id": delivery_id,
        "attempt_no": attempt_no,
        "channel": channel,
        "status": status,
        "error": error,
        "correlation_id": correlation_id[:128],
        "attempted_at": attempted_at,
    }
    statement = (
        postgresql_insert(NotificationDeliveryAttempt)
        if dialect == "postgresql"
        else sqlite_insert(NotificationDeliveryAttempt)
    )
    statement = statement.values(**values).on_conflict_do_nothing(
        index_elements=["delivery_id", "attempt_no"]
    )
    db.execute(statement)


# ---------------------------------------------------------------------------
# Immediate deliveries
# ---------------------------------------------------------------------------


def process_due_deliveries(
    db: Session,
    now: Optional[datetime] = None,
    *,
    transport: Optional[DeliveryTransport] = None,
    retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
    retry_max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
    claim_timeout_seconds: float = DEFAULT_CLAIM_TIMEOUT_SECONDS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> list[dict[str, Any]]:
    """Atomically claim due immediate deliveries, send once, and persist bounded retries."""
    current = _utc_naive(now)
    stale_before = current - timedelta(seconds=float(claim_timeout_seconds))
    unclaimed_or_stale = or_(
        NotificationDelivery.claim_token.is_(None),
        and_(
            NotificationDelivery.claim_token.is_not(None),
            NotificationDelivery.updated_at <= stale_before,
        ),
    )
    candidate_ids = [
        row[0]
        for row in (
            db.query(NotificationDelivery.id)
            .filter(
                NotificationDelivery.status == "pending",
                NotificationDelivery.next_attempt_at <= current,
                unclaimed_or_stale,
            )
            .order_by(NotificationDelivery.next_attempt_at.asc(), NotificationDelivery.id.asc())
            .limit(max(1, int(batch_size)))
            .all()
        )
    ]
    records: list[dict[str, Any]] = []
    for delivery_id in candidate_ids:
        row = db.get(NotificationDelivery, delivery_id)
        if row is None or row.status != "pending":
            continue
        if row.claim_token is not None:
            if row.updated_at is None or row.updated_at > stale_before:
                continue
            expired_token = row.claim_token
            expired_attempt = int(row.attempts or 0)
            _insert_attempt(
                db,
                delivery_id=int(row.id),
                attempt_no=expired_attempt,
                channel=row.channel,
                status="failed",
                error="claim_lease_expired",
                correlation_id=row.correlation_id or new_correlation_id(),
                attempted_at=current,
            )
            expired_status = "failed" if expired_attempt >= int(row.max_attempts or 0) else "pending"
            expired_update = (
                db.query(NotificationDelivery)
                .filter(
                    NotificationDelivery.id == delivery_id,
                    NotificationDelivery.status == "pending",
                    NotificationDelivery.claim_token == expired_token,
                )
                .update(
                    {
                        NotificationDelivery.status: expired_status,
                        NotificationDelivery.claim_token: None,
                        NotificationDelivery.next_attempt_at: current,
                        NotificationDelivery.last_error: "claim_lease_expired",
                        NotificationDelivery.updated_at: current,
                    },
                    synchronize_session="fetch",
                )
            )
            if expired_update != 1:
                db.rollback()
                continue
            db.commit()
            row = db.get(NotificationDelivery, delivery_id)
            if row is None or row.status != "pending":
                continue

        preferences = get_preference(db, row.recipient)
        if in_dnd(preferences, current):
            deferred_values: dict[Any, Any]
            if preferences.digest_enabled:
                deferred_values = {
                    NotificationDelivery.status: "digesting",
                    NotificationDelivery.delivery_mode: "digest",
                    NotificationDelivery.next_attempt_at: current,
                    NotificationDelivery.claim_token: None,
                    NotificationDelivery.updated_at: current,
                }
            else:
                deferred_values = {
                    NotificationDelivery.status: "pending",
                    NotificationDelivery.delivery_mode: "immediate",
                    NotificationDelivery.next_attempt_at: dnd_end_utc(preferences, current),
                    NotificationDelivery.claim_token: None,
                    NotificationDelivery.updated_at: current,
                }
            deferred = (
                db.query(NotificationDelivery)
                .filter(
                    NotificationDelivery.id == delivery_id,
                    NotificationDelivery.status == "pending",
                    unclaimed_or_stale,
                )
                .update(deferred_values, synchronize_session="fetch")
            )
            db.commit()
            if deferred:
                continue
            continue

        token = secrets.token_urlsafe(32)
        claimed = (
            db.query(NotificationDelivery)
            .filter(
                NotificationDelivery.id == delivery_id,
                NotificationDelivery.status == "pending",
                NotificationDelivery.next_attempt_at <= current,
                unclaimed_or_stale,
            )
            .update(
                {
                    NotificationDelivery.claim_token: token,
                    NotificationDelivery.attempts: NotificationDelivery.attempts + 1,
                    NotificationDelivery.updated_at: current,
                    NotificationDelivery.next_attempt_at: current
                    + timedelta(seconds=float(claim_timeout_seconds)),
                },
                synchronize_session="fetch",
            )
        )
        if claimed != 1:
            db.rollback()
            continue
        db.commit()
        row = db.get(NotificationDelivery, delivery_id)
        if row is None:
            continue
        attempt_no = int(row.attempts or 0)
        envelope = _delivery_envelope(row, attempt_no)
        if row.channel == "inbox":
            result = TransportResult(True, "inbox_persisted")
        else:
            result = _invoke_transport(transport, envelope)
        detail = _safe_text(result.detail, 2000)
        if result.ok:
            final_status = "delivered"
            next_attempt = current
            delivered_at: Optional[datetime] = current
            last_error = ""
        else:
            delivered_at = None
            last_error = detail or "delivery_failed"
            if result.retryable and attempt_no < int(row.max_attempts or 0):
                final_status = "pending"
                next_attempt = current + timedelta(
                    seconds=_retry_delay(attempt_no, retry_base_seconds, retry_max_seconds)
                )
            else:
                final_status = "failed"
                next_attempt = current
        finalized = (
            db.query(NotificationDelivery)
            .filter(
                NotificationDelivery.id == delivery_id,
                NotificationDelivery.status == "pending",
                NotificationDelivery.claim_token == token,
            )
            .update(
                {
                    NotificationDelivery.status: final_status,
                    NotificationDelivery.next_attempt_at: next_attempt,
                    NotificationDelivery.claim_token: None,
                    NotificationDelivery.last_error: last_error,
                    NotificationDelivery.updated_at: current,
                    NotificationDelivery.delivered_at: delivered_at,
                },
                synchronize_session="fetch",
            )
        )
        if finalized != 1:
            db.rollback()
            logger.error("通知投递领取状态已变化 delivery_id=%s", delivery_id)
            continue
        _insert_attempt(
            db,
            delivery_id=delivery_id,
            attempt_no=attempt_no,
            channel=row.channel,
            status="delivered" if result.ok else "failed",
            error="" if result.ok else last_error,
            correlation_id=row.correlation_id or new_correlation_id(),
            attempted_at=current,
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            logger.error("通知投递尝试记录冲突 delivery_id=%s attempt_no=%s", delivery_id, attempt_no)
            continue
        records.append(
            {
                "delivery_id": delivery_id,
                "recipient": row.recipient,
                "channel": row.channel,
                "ok": bool(result.ok),
                "info": detail,
                "attempts": attempt_no,
                "status": final_status,
                "next_attempt_at": utc_iso_z(next_attempt),
            }
        )
    return records


# ---------------------------------------------------------------------------
# Digest generation and delivery
# ---------------------------------------------------------------------------


def _build_due_digests(
    db: Session,
    *,
    now: datetime,
    correlation_id: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> tuple[list[NotificationDigest], int]:
    recipients = (
        db.query(NotificationDelivery.recipient)
        .filter(
            NotificationDelivery.status == "digesting",
            NotificationDelivery.digest_id.is_(None),
            NotificationDelivery.delivery_mode == "digest",
        )
        .distinct()
        .all()
    )
    dialect = db.get_bind().dialect.name
    touched: list[NotificationDigest] = []
    created_count = 0
    for (username,) in recipients:
        preferences = get_preference(db, username)
        if not preferences.digest_enabled:
            continue
        window_start, window_end = digest_window_for(preferences, now)
        if window_end > now:
            continue
        frequency = preferences.digest_frequency or "daily"
        dedupe = digest_dedupe_key(username, frequency, window_end)
        digest = db.query(NotificationDigest).filter(NotificationDigest.dedupe_key == dedupe).first()
        eligible_ids = [
            row[0]
            for row in (
                db.query(NotificationDelivery.id)
                .filter(
                    NotificationDelivery.recipient == username,
                    NotificationDelivery.status == "digesting",
                    NotificationDelivery.digest_id.is_(None),
                    NotificationDelivery.delivery_mode == "digest",
                    NotificationDelivery.created_at < window_end,
                )
                .order_by(NotificationDelivery.id.asc())
                .all()
            )
        ]
        if digest is None:
            if not eligible_ids:
                continue
            values = {
                "username": username,
                "window_start": window_start,
                "window_end": window_end,
                "scheduled_for": window_end,
                "status": "ready",
                "item_count": 0,
                "attempts": 0,
                "max_attempts": int(max_attempts),
                "last_error": "",
                "correlation_id": correlation_id,
                "dedupe_key": dedupe,
                "created_at": now,
                "updated_at": now,
                "sent_at": None,
            }
            statement = (
                postgresql_insert(NotificationDigest)
                if dialect == "postgresql"
                else sqlite_insert(NotificationDigest)
            )
            statement = statement.values(**values).on_conflict_do_nothing(index_elements=["dedupe_key"])
            inserted = db.execute(statement)
            db.flush()
            digest = db.query(NotificationDigest).filter(NotificationDigest.dedupe_key == dedupe).first()
            if digest is not None and int(getattr(inserted, "rowcount", 0) or 0) > 0:
                created_count += 1
            if digest is None:
                continue
        if digest.status == "sent":
            continue
        if digest.status == "failed" and int(digest.attempts or 0) >= int(digest.max_attempts or 0):
            continue
        if digest.status not in {"ready", "failed"}:
            continue
        linked_now = 0
        if eligible_ids:
            linked_now = (
                db.query(NotificationDelivery)
                .filter(
                    NotificationDelivery.id.in_(eligible_ids),
                    NotificationDelivery.recipient == username,
                    NotificationDelivery.status == "digesting",
                    NotificationDelivery.digest_id.is_(None),
                )
                .update(
                    {
                        NotificationDelivery.digest_id: digest.id,
                        NotificationDelivery.updated_at: now,
                    },
                    synchronize_session="fetch",
                )
            )
            db.flush()
            db.refresh(digest)
        actual_count = (
            db.query(NotificationDelivery.id)
            .filter(NotificationDelivery.digest_id == digest.id)
            .count()
        )
        changed = False
        if int(digest.item_count or 0) != int(actual_count):
            digest.item_count = int(actual_count)
            changed = True
        if linked_now or changed or int(digest.attempts or 0) == 0:
            digest.updated_at = now
            changed = True
        db.commit()
        if actual_count > 0 or linked_now:
            touched.append(digest)
    return touched, created_count


def build_due_digests(
    db: Session,
    now: Optional[datetime] = None,
    *,
    correlation_id: Optional[str] = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> list[NotificationDigest]:
    """Idempotently build the latest completed digest window for each recipient."""
    current = _utc_naive(now)
    cid = new_correlation_id(correlation_id or get_correlation_id())
    try:
        digests, _created = _build_due_digests(
            db, now=current, correlation_id=cid, max_attempts=max_attempts
        )
        return digests
    except Exception:
        db.rollback()
        raise


def process_due_digests(
    db: Session,
    now: Optional[datetime] = None,
    *,
    transport: Optional[DeliveryTransport] = None,
    digest_transport: Optional[DigestTransport] = None,
    retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
    retry_max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
    claim_timeout_seconds: float = DEFAULT_CLAIM_TIMEOUT_SECONDS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> list[dict[str, Any]]:
    """Claim ready/retryable digests and send each once through the injected transport."""
    current = _utc_naive(now)
    stale_before = current - timedelta(seconds=float(claim_timeout_seconds))
    candidates = (
        db.query(NotificationDigest)
        .filter(
            or_(
                NotificationDigest.status == "ready",
                NotificationDigest.status == "failed",
                and_(
                    NotificationDigest.status == "pending",
                    NotificationDigest.updated_at <= stale_before,
                ),
            )
        )
        .order_by(NotificationDigest.id.asc())
        .limit(max(1, int(batch_size)) * 2)
        .all()
    )
    records: list[dict[str, Any]] = []
    for candidate in candidates:
        digest_id = int(candidate.id)
        if candidate.status == "pending":
            if int(candidate.attempts or 0) >= int(candidate.max_attempts or 0):
                updated = (
                    db.query(NotificationDigest)
                    .filter(
                        NotificationDigest.id == digest_id,
                        NotificationDigest.status == "pending",
                        NotificationDigest.attempts == candidate.attempts,
                    )
                    .update(
                        {
                            NotificationDigest.status: "failed",
                            NotificationDigest.last_error: "claim_lease_expired",
                            NotificationDigest.updated_at: current,
                        },
                        synchronize_session="fetch",
                    )
                )
                if updated == 1:
                    db.query(NotificationDelivery).filter(
                        NotificationDelivery.digest_id == digest_id,
                        NotificationDelivery.status == "digesting",
                    ).update(
                        {
                            NotificationDelivery.status: "failed",
                            NotificationDelivery.last_error: "claim_lease_expired",
                            NotificationDelivery.updated_at: current,
                        },
                        synchronize_session="fetch",
                    )
                db.commit()
                continue
        elif candidate.status == "failed":
            attempts = int(candidate.attempts or 0)
            if attempts >= int(candidate.max_attempts or 0) or _error_is_terminal(candidate.last_error):
                continue
            delay = _retry_delay(max(1, attempts), retry_base_seconds, retry_max_seconds)
            if candidate.updated_at is not None and candidate.updated_at + timedelta(seconds=delay) > current:
                continue
        expected_status = candidate.status
        expected_attempts = int(candidate.attempts or 0)
        new_attempt = expected_attempts + 1
        claimed = (
            db.query(NotificationDigest)
            .filter(
                NotificationDigest.id == digest_id,
                NotificationDigest.status == expected_status,
                NotificationDigest.attempts == expected_attempts,
            )
            .update(
                {
                    NotificationDigest.status: "pending",
                    NotificationDigest.attempts: new_attempt,
                    NotificationDigest.updated_at: current,
                    NotificationDigest.last_error: "",
                },
                synchronize_session="fetch",
            )
        )
        if claimed != 1:
            db.rollback()
            continue
        db.commit()
        digest = db.get(NotificationDigest, digest_id)
        if digest is None:
            continue
        items = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.digest_id == digest_id)
            .order_by(NotificationDelivery.id.asc())
            .all()
        )
        envelope = _digest_envelope(digest, items, new_attempt)
        chosen_transport: Optional[Callable[[Any], Any]] = digest_transport
        if chosen_transport is None and transport is not None:
            chosen_transport = getattr(transport, "send_digest", None)
        if not items:
            result = TransportResult(False, "empty_digest", False)
        elif chosen_transport is not None:
            result = _invoke_transport(chosen_transport, envelope)
        elif all(item.channel == "inbox" for item in items):
            result = TransportResult(True, "inbox_digest_persisted")
        else:
            result = TransportResult(False, "unconfigured", False)
        detail = _safe_text(result.detail, 2000)
        terminal = (
            bool(result.ok)
            or not (result.retryable and new_attempt < int(digest.max_attempts or 0))
            or _error_is_terminal(detail)
        )
        final_status = "sent" if result.ok else "failed"
        final_error = "" if result.ok else (detail or "delivery_failed")
        finalized = (
            db.query(NotificationDigest)
            .filter(
                NotificationDigest.id == digest_id,
                NotificationDigest.status == "pending",
                NotificationDigest.attempts == new_attempt,
            )
            .update(
                {
                    NotificationDigest.status: final_status,
                    NotificationDigest.last_error: final_error,
                    NotificationDigest.updated_at: current,
                    NotificationDigest.sent_at: current if result.ok else None,
                },
                synchronize_session="fetch",
            )
        )
        if finalized != 1:
            db.rollback()
            logger.error("通知摘要领取状态已变化 digest_id=%s", digest_id)
            continue
        for item in items:
            if item.status != "digesting":
                continue
            delivery_attempt = int(item.attempts or 0) + 1
            item.attempts = delivery_attempt
            item.last_error = final_error
            item.updated_at = current
            _insert_attempt(
                db,
                delivery_id=int(item.id),
                attempt_no=delivery_attempt,
                channel=item.channel,
                status="delivered" if result.ok else "failed",
                error="" if result.ok else final_error,
                correlation_id=item.correlation_id or digest.correlation_id or new_correlation_id(),
                attempted_at=current,
            )
            if result.ok:
                item.status = "delivered"
                item.delivered_at = current
                item.next_attempt_at = current
                item.claim_token = None
            elif terminal:
                item.status = "failed"
                item.next_attempt_at = current
                item.claim_token = None
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            logger.error("通知摘要投递状态提交冲突 digest_id=%s", digest_id)
            continue
        records.append(
            {
                "digest_id": digest_id,
                "username": digest.username,
                "ok": bool(result.ok),
                "info": detail,
                "attempts": new_attempt,
                "status": final_status,
            }
        )
    return records


def run_notification_cycle(
    db: Optional[Session] = None,
    now: Optional[datetime] = None,
    *,
    correlation_id: Optional[str] = None,
    transport: Optional[DeliveryTransport] = None,
    digest_transport: Optional[DigestTransport] = None,
    retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
    retry_max_seconds: float = DEFAULT_RETRY_MAX_SECONDS,
    claim_timeout_seconds: float = DEFAULT_CLAIM_TIMEOUT_SECONDS,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """One scheduler maintenance cycle: build digests, send immediate work, send digests."""
    owns_session = db is None
    session = db if db is not None else SessionLocal()
    current = _utc_naive(now)
    cid = new_correlation_id(correlation_id if correlation_id is not None else get_correlation_id())
    try:
        _digests, created_digests = _build_due_digests(
            session, now=current, correlation_id=cid, max_attempts=DEFAULT_MAX_ATTEMPTS
        )
        deliveries = process_due_deliveries(
            session,
            now=current,
            transport=transport,
            retry_base_seconds=retry_base_seconds,
            retry_max_seconds=retry_max_seconds,
            claim_timeout_seconds=claim_timeout_seconds,
            batch_size=batch_size,
        )
        digests = process_due_digests(
            session,
            now=current,
            transport=transport,
            digest_transport=digest_transport,
            retry_base_seconds=retry_base_seconds,
            retry_max_seconds=retry_max_seconds,
            claim_timeout_seconds=claim_timeout_seconds,
            batch_size=batch_size,
        )
        return {
            "checked_at": utc_iso_z(current),
            "correlation_id": cid,
            "digests_generated": created_digests,
            "digests_attempted": len(digests),
            "digests_sent": sum(1 for item in digests if item["ok"]),
            "digest_failures": sum(1 for item in digests if not item["ok"]),
            "deliveries_attempted": len(deliveries),
            "deliveries_delivered": sum(
                1 for item in deliveries if item["status"] == "delivered"
            ),
            "deliveries_failed": sum(1 for item in deliveries if item["status"] == "failed"),
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_CLAIM_TIMEOUT_SECONDS",
    "DEFAULT_RETRY_BASE_SECONDS",
    "DEFAULT_RETRY_MAX_SECONDS",
    "DeliveryEnvelope",
    "DeliveryTransport",
    "DigestEnvelope",
    "DigestTransport",
    "TransportResult",
    "build_due_digests",
    "process_due_deliveries",
    "process_due_digests",
    "run_notification_cycle",
]
