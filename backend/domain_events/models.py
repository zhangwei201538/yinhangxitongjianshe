"""ORM models for the generic durable domain-event outbox (D-88 / v38).

All columns use portable SQLAlchemy types (``DateTime`` without timezone stores
naive UTC, ``Text`` carries JSON) so the same metadata compiles on SQLite and
PostgreSQL.  The tables are created by migration v38 / ``Base.metadata``; this
module deliberately contains no DDL side effects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now

OUTBOX_STATUSES = ("pending", "processing", "processed", "failed", "dead_letter", "unknown")
DELIVERY_STATUSES = ("processed", "failed", "unknown")
DEAD_LETTER_RESOLUTIONS = ("open", "redriven", "discarded")
CLAIM_REASONS = ("new", "retry", "lease_recovery")


class DomainEventOutbox(Base):
    """One durable domain event and its delivery lease state.

    ``attempts`` is incremented by the atomic claim, so a claimed row always has
    at least one attempt.  ``lease_token`` fences stale workers: only the owner of
    the token written by the latest claim may finalise or fail the event.
    ``claim_reason`` records whether the latest claim was a first delivery, a
    scheduled retry, or recovery of an expired processing lease.  The latter
    must never silently re-run a possibly completed side effect.
    """

    __tablename__ = "domain_events_outbox"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_domain_events_outbox_event_id"),
        UniqueConstraint("idempotency_key", name="uq_domain_events_outbox_idempotency_key"),
        CheckConstraint(
            "status IN ('pending','processing','processed','failed','dead_letter','unknown')",
            name="ck_domain_events_outbox_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_domain_events_outbox_attempts"),
        CheckConstraint("max_attempts >= 1", name="ck_domain_events_outbox_max_attempts"),
        CheckConstraint("event_version >= 1", name="ck_domain_events_outbox_event_version"),
        Index("ix_domain_events_outbox_claim", "status", "next_attempt_at", "id"),
        Index("ix_domain_events_outbox_lease", "status", "lease_expires_at"),
        Index("ix_domain_events_outbox_type_status", "event_type", "status"),
        Index("ix_domain_events_outbox_correlation", "correlation_id"),
        Index("ix_domain_events_outbox_aggregate", "aggregate_type", "aggregate_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    lease_owner: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    lease_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    claim_reason: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class DomainEventConsumerOffset(Base):
    """Monotonic per-consumer, per-event-type progress watermark.

    ``last_event_id`` is the UUID of the furthest successfully processed event in
    outbox insertion order; ``last_outbox_id`` is kept alongside it so progress
    can be compared atomically without trusting random UUID ordering.
    """

    __tablename__ = "domain_event_consumer_offsets"
    __table_args__ = (
        UniqueConstraint("consumer_name", "event_type", name="uq_domain_event_consumer_offsets_consumer_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    consumer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    last_event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    last_outbox_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class DomainEventDelivery(Base):
    """Idempotency ledger: at most one delivery row per (consumer, event).

    ``processed`` is the only state that proves a successful side effect was
    recorded.  ``failed`` is safe to invoke again after a declared transient
    error.  ``unknown`` is never invoked automatically again.
    """

    __tablename__ = "domain_event_deliveries"
    __table_args__ = (
        UniqueConstraint("consumer_name", "event_id", name="uq_domain_event_deliveries_consumer_event"),
        UniqueConstraint("idempotency_key", name="uq_domain_event_deliveries_idempotency_key"),
        CheckConstraint(
            "status IN ('processed','failed','unknown')",
            name="ck_domain_event_deliveries_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_domain_event_deliveries_attempts"),
        Index("ix_domain_event_deliveries_outbox", "outbox_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    consumer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    outbox_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("domain_events_outbox.id", ondelete="RESTRICT"), nullable=False
    )
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="failed")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class DomainEventDeadLetter(Base):
    """Durable dead-letter record with explicit resolution bookkeeping.

    ``resolved_by``/``resolved_at``/``resolution_note`` retain proof that an
    operator explicitly acknowledged an ``unknown`` outcome before redrive.
    """

    __tablename__ = "domain_event_dead_letters"
    __table_args__ = (
        CheckConstraint(
            "resolution_status IN ('open','redriven','discarded')",
            name="ck_domain_event_dead_letters_resolution_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_domain_event_dead_letters_attempts"),
        Index("ix_domain_event_dead_letters_outbox_consumer", "outbox_id", "consumer_name"),
        Index("ix_domain_event_dead_letters_resolution", "resolution_status", "id"),
        Index("ix_domain_event_dead_letters_event", "event_id"),
        Index("ix_domain_event_dead_letters_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    outbox_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("domain_events_outbox.id", ondelete="RESTRICT"), nullable=False
    )
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    consumer_name: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    event_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resolution_status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    resolved_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


__all__ = [
    "CLAIM_REASONS",
    "DEAD_LETTER_RESOLUTIONS",
    "DELIVERY_STATUSES",
    "DomainEventConsumerOffset",
    "DomainEventDeadLetter",
    "DomainEventDelivery",
    "DomainEventOutbox",
    "OUTBOX_STATUSES",
]
