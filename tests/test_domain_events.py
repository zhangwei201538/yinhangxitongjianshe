"""D-88 generic domain-event outbox: durability, leasing, idempotency and redrive.

Every test uses the conftest-provided throw-away SQLite database.  Importing the
models at module load registers the four v38 tables on ``Base.metadata``.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateIndex, CreateTable

import backend.domain_events.models  # noqa: F401 - register metadata before conftest init_db
from backend.core.database import Base, SessionLocal
from backend.domain_events.models import (
    DomainEventConsumerOffset,
    DomainEventDeadLetter,
    DomainEventDelivery,
    DomainEventOutbox,
)
from backend.domain_events.service import (
    AmbiguousSideEffect,
    DeadLetterAlreadyResolvedError,
    DomainEventConflictError,
    EventAlreadyProcessedError,
    InvalidDomainEventError,
    LeaseLostError,
    TransientError,
    UnknownResolutionRequiredError,
    claim_next_event,
    enqueue_domain_event,
    fail_event,
    mark_event_processed,
    process_pending_events,
    redrive_dead_letter,
)
from backend.models.models import AuditLog

NOW = datetime(2026, 12, 26, 0, 0, 0)
EVENT_TYPE = "sample.created"
CONSUMER = "sample-consumer"
_DEFAULT_PAYLOAD = object()
_DEFAULT_KEY = object()


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _enqueue(db, *, key=_DEFAULT_KEY, payload=_DEFAULT_PAYLOAD, event_type=EVENT_TYPE, **overrides):
    return enqueue_domain_event(
        db,
        event_type,
        {"kind": "sample"} if payload is _DEFAULT_PAYLOAD else payload,
        aggregate_type=overrides.pop("aggregate_type", "sample"),
        aggregate_id=overrides.pop("aggregate_id", "S-1"),
        idempotency_key=f"idem-{uuid.uuid4().hex}" if key is _DEFAULT_KEY else key,
        created_at=overrides.pop("created_at", NOW),
        **overrides,
    )


def _outbox(db, outbox_id):
    db.expire_all()
    return db.query(DomainEventOutbox).filter(DomainEventOutbox.id == outbox_id).one()


def _deliveries(db, event_uuid):
    db.expire_all()
    return db.query(DomainEventDelivery).filter(DomainEventDelivery.event_id == event_uuid).all()


def _letters(db, event_uuid):
    db.expire_all()
    return (
        db.query(DomainEventDeadLetter)
        .filter(DomainEventDeadLetter.event_id == event_uuid)
        .order_by(DomainEventDeadLetter.id.asc())
        .all()
    )


def _offset(db, consumer=CONSUMER, event_type=EVENT_TYPE):
    db.expire_all()
    return (
        db.query(DomainEventConsumerOffset)
        .filter(
            DomainEventConsumerOffset.consumer_name == consumer,
            DomainEventConsumerOffset.event_type == event_type,
        )
        .one_or_none()
    )


def _redrive_audits(db, event_uuid):
    return (
        db.query(AuditLog)
        .filter(AuditLog.action == "REDRIVE_DEAD_LETTER", AuditLog.target == event_uuid)
        .all()
    )


# ---------------------------------------------------------------------------
# Producer: transaction ownership / idempotency
# ---------------------------------------------------------------------------


def test_enqueue_only_flushes_and_rolls_back_with_caller_transaction():
    writer = SessionLocal()
    reader = SessionLocal()
    try:
        event = _enqueue(writer, key="tx-key-rollback")
        assert event.id is not None
        assert event.status == "pending"
        assert event.attempts == 0
        # The writer flushed but did not commit: another connection cannot see it.
        assert reader.query(DomainEventOutbox).count() == 0
        assert (
            writer.query(DomainEventOutbox)
            .filter(DomainEventOutbox.idempotency_key == "tx-key-rollback")
            .count()
            == 1
        )

        writer.rollback()
        reader.expire_all()
        assert reader.query(DomainEventOutbox).count() == 0

        # After rollback the key is free again and a caller commit persists it.
        retried = _enqueue(writer, key="tx-key-rollback", payload={"attempt": 2})
        assert retried.status == "pending"
        writer.commit()
        reader.expire_all()
        assert reader.query(DomainEventOutbox).count() == 1
        persisted = reader.query(DomainEventOutbox).one()
        assert persisted.event_id == retried.event_id
        assert json.loads(persisted.payload_json) == {"attempt": 2}
    finally:
        writer.close()
        reader.close()


def test_enqueue_duplicate_idempotency_key_returns_existing_and_conflicting_event_id_is_rejected(db):
    first = _enqueue(
        db,
        key="same-key",
        payload={"version": 1},
        event_type="order.created",
        aggregate_type="order",
        aggregate_id=42,
    )
    first_id = first.id
    first_uuid = first.event_id
    assert str(uuid.UUID(first_uuid)) == first_uuid
    assert json.loads(first.payload_json) == {"version": 1}

    duplicate = _enqueue(
        db,
        key="same-key",
        payload={"version": 999},
        event_type="order.created",
        aggregate_type="order",
        aggregate_id=42,
    )
    assert duplicate.id == first_id
    assert duplicate.event_id == first_uuid
    # The original payload wins; a duplicate is not a second logical event.
    assert json.loads(duplicate.payload_json) == {"version": 1}
    assert db.query(DomainEventOutbox).count() == 1

    with pytest.raises(DomainEventConflictError):
        _enqueue(db, key="different-key", event_id=first_uuid)
    # The savepoint rolled back only the conflicting insert; the caller's
    # transaction is still usable for subsequent business work.
    second = _enqueue(db, key="third-key", event_type="order.paid", aggregate_type="order", aggregate_id=str(42))
    db.commit()
    db.expire_all()
    rows = db.query(DomainEventOutbox).order_by(DomainEventOutbox.id.asc()).all()
    assert [row.idempotency_key for row in rows] == ["same-key", "third-key"]
    assert second.id != first_id
    assert rows[0].event_id == first_uuid
    # A committed duplicate still returns the original row.
    assert _enqueue(db, key="same-key", payload={"version": 4}).id == first_id


def test_enqueue_payload_is_canonical_json_and_invalid_inputs_are_rejected(db):
    assert json.loads(_enqueue(db, key="text-json", payload='{"b":2,"a":[1,true]}').payload_json) == {
        "a": [1, True],
        "b": 2,
    }
    assert json.loads(_enqueue(db, payload=None, key="none-payload").payload_json) == {}
    with pytest.raises(InvalidDomainEventError):
        _enqueue(db, key="")
    with pytest.raises(InvalidDomainEventError):
        _enqueue(db, key="bad-version", event_version=0)
    with pytest.raises(InvalidDomainEventError):
        _enqueue(db, key="bad-event-id", event_id="not-a-uuid")
    with pytest.raises(InvalidDomainEventError):
        _enqueue(db, key="bad-payload", payload='{"not":"closed"')
    with pytest.raises(InvalidDomainEventError):
        _enqueue(db, key="unserialisable", payload={"when": NOW})


# ---------------------------------------------------------------------------
# Claim: conditional UPDATE, leases, fencing
# ---------------------------------------------------------------------------


def test_claim_sets_lease_and_only_expired_processing_is_reclaimed(db):
    event = _enqueue(db, key="claim-key")
    db.commit()

    assert claim_next_event(db, "worker-1", now=NOW - timedelta(seconds=1)) is None
    first = claim_next_event(db, "worker-1", now=NOW, lease_seconds=60)
    assert first is not None
    assert first.id == event.id
    assert first.status == "processing"
    assert first.attempts == 1
    assert first.lease_owner == "worker-1"
    assert first.lease_token
    assert first.claim_reason == "new"
    assert first.lease_expires_at == NOW + timedelta(seconds=60)
    assert first.next_attempt_at == NOW
    first_token = first.lease_token

    # An active lease is invisible to every other claim.
    assert claim_next_event(db, "worker-2", now=NOW + timedelta(seconds=59), lease_seconds=60) is None
    # At expiry the conditional UPDATE reclaims the same row with a new token.
    second = claim_next_event(db, "worker-2", now=NOW + timedelta(seconds=60), lease_seconds=30)
    assert second is not None
    assert second.id == event.id
    assert second.status == "processing"
    assert second.attempts == 2
    assert second.lease_owner == "worker-2"
    assert second.lease_token != first_token
    assert second.claim_reason == "lease_recovery"
    assert second.lease_expires_at == NOW + timedelta(seconds=90)
    db.expire_all()
    assert db.query(DomainEventOutbox).one().lease_token == second.lease_token


def test_stale_worker_with_old_token_cannot_mark_processed_or_fail_after_reclaim(db):
    event = _enqueue(db, key="stale-key")
    db.commit()
    old_claim = claim_next_event(db, "worker-old", now=NOW, lease_seconds=60)
    assert old_claim is not None
    old_token = old_claim.lease_token

    new_claim = claim_next_event(db, "worker-new", now=NOW + timedelta(seconds=60), lease_seconds=60)
    assert new_claim is not None
    assert new_claim.claim_reason == "lease_recovery"

    with pytest.raises(LeaseLostError):
        mark_event_processed(
            db,
            old_claim,
            consumer_name=CONSUMER,
            worker_id="worker-old",
            lease_token=old_token,
            now=NOW + timedelta(seconds=61),
        )
    with pytest.raises(LeaseLostError):
        fail_event(
            db,
            old_claim,
            TransientError("late failure"),
            consumer_name=CONSUMER,
            worker_id="worker-old",
            lease_token=old_token,
            now=NOW + timedelta(seconds=61),
        )
    row = _outbox(db, event.id)
    assert row.status == "processing"
    assert row.lease_owner == "worker-new"
    assert row.lease_token == new_claim.lease_token
    assert row.attempts == 2
    assert _deliveries(db, event.event_id) == []
    assert _letters(db, event.event_id) == []


# ---------------------------------------------------------------------------
# Success, replay and offsets
# ---------------------------------------------------------------------------


def test_success_is_consumed_once_delivery_is_unique_and_replay_skips_handler(db):
    # Fixed UUIDs deliberately descending in lexical order to prove offsets use
    # outbox sequence, not random event_id ordering.
    high = "ffffffff-ffff-4fff-8fff-ffffffffffff"
    low = "00000000-0000-4000-8000-000000000000"
    first = _enqueue(db, key="first-key", event_id=high)
    second = _enqueue(db, key="second-key", event_id=low)
    db.commit()
    calls = []

    def handler(event):
        calls.append(event.event_id)

    result = process_pending_events(db, handler, CONSUMER, "worker-a", now=NOW, batch_size=10)
    assert result.claimed == 2
    assert result.processed == 2
    assert result.retried == 0
    assert result.dead_lettered == 0
    assert result.unknown == 0
    assert result.skipped == 0
    assert result.processed_event_ids == [high, low]
    assert calls == [high, low]

    first_row = _outbox(db, first.id)
    second_row = _outbox(db, second.id)
    assert first_row.status == second_row.status == "processed"
    assert first_row.attempts == second_row.attempts == 1
    assert first_row.processed_at == NOW
    assert first_row.last_error is None
    assert first_row.lease_owner is first_row.lease_token is first_row.lease_expires_at is None
    deliveries = _deliveries(db, high)
    assert len(deliveries) == 1
    delivery = deliveries[0]
    assert delivery.consumer_name == CONSUMER
    assert delivery.outbox_id == first.id
    assert delivery.status == "processed"
    assert delivery.attempts == 1
    assert delivery.processed_at == NOW
    assert delivery.correlation_id == first_row.correlation_id
    assert delivery.idempotency_key == f"{CONSUMER}:{high}"
    assert _deliveries(db, low)[0].status == "processed"
    assert _letters(db, high) == [] and _letters(db, low) == []

    offset = _offset(db)
    assert offset.last_event_id == low
    assert offset.last_outbox_id == second.id
    assert offset.updated_at == NOW
    # The delivered event UUID sorts below the earlier event; a lexicographic
    # watermark would be wrong. The sequence-backed one moved forward.
    assert offset.last_event_id < high

    # Nothing is due: no claim and no handler invocation.
    again = process_pending_events(db, handler, CONSUMER, "worker-b", now=NOW + timedelta(seconds=1), batch_size=10)
    assert again.claimed == 0 and again.processed == 0
    assert calls == [high, low]

    # Direct repeated confirmation is also idempotent and does not touch the
    # handler or attempts/processed_at.
    confirmed = mark_event_processed(db, first_row, consumer_name=CONSUMER, now=NOW + timedelta(seconds=2))
    assert confirmed.status == "processed"
    assert confirmed.processed_at == NOW
    assert confirmed.attempts == 1
    assert calls == [high, low]
    assert db.query(DomainEventDelivery).filter(DomainEventDelivery.event_id == high).count() == 1
    assert _offset(db).last_event_id == low

    # Simulate redelivery of the old event while its processed delivery exists.
    db.query(DomainEventOutbox).filter(DomainEventOutbox.id == first.id).update(
        {
            DomainEventOutbox.status: "pending",
            DomainEventOutbox.processed_at: None,
            DomainEventOutbox.attempts: 0,
            DomainEventOutbox.lease_owner: None,
            DomainEventOutbox.lease_token: None,
            DomainEventOutbox.lease_expires_at: None,
            DomainEventOutbox.next_attempt_at: NOW + timedelta(seconds=3),
            DomainEventOutbox.claim_reason: None,
        },
        synchronize_session=False,
    )
    db.commit()
    replay = process_pending_events(db, handler, CONSUMER, "worker-c", now=NOW + timedelta(seconds=3), batch_size=10)
    assert replay.claimed == 1
    assert replay.skipped == 1
    assert replay.processed == 0
    assert calls == [high, low]
    replay_row = _outbox(db, first.id)
    assert replay_row.status == "processed"
    assert replay_row.attempts == 1
    assert replay_row.processed_at == NOW + timedelta(seconds=3)
    assert len(_deliveries(db, high)) == 1
    # Completing the older event late must not move the watermark backwards.
    assert _offset(db).last_event_id == low
    assert _offset(db).last_outbox_id == second.id


def test_out_of_order_completion_never_regresses_consumer_offset(db):
    first = _enqueue(db, key="ooo-1")
    second = _enqueue(db, key="ooo-2")
    db.commit()
    claim_one = claim_next_event(db, "slow-worker", now=NOW, lease_seconds=300)
    claim_two = claim_next_event(db, "fast-worker", now=NOW, lease_seconds=300)
    assert claim_one is not None and claim_two is not None
    assert (claim_one.id, claim_two.id) == (first.id, second.id)
    token_one, token_two = claim_one.lease_token, claim_two.lease_token

    # The newer event finishes first.
    mark_event_processed(
        db,
        claim_two,
        consumer_name=CONSUMER,
        worker_id="fast-worker",
        lease_token=token_two,
        now=NOW + timedelta(seconds=1),
    )
    offset = _offset(db)
    assert offset.last_event_id == second.event_id
    assert offset.last_outbox_id == second.id

    # The older event finishes later; offset stays at the newer watermark.
    mark_event_processed(
        db,
        claim_one,
        consumer_name=CONSUMER,
        worker_id="slow-worker",
        lease_token=token_one,
        now=NOW + timedelta(seconds=5),
    )
    offset = _offset(db)
    assert offset.last_event_id == second.event_id
    assert offset.last_outbox_id == second.id
    assert offset.updated_at == NOW + timedelta(seconds=1)
    assert _outbox(db, first.id).status == _outbox(db, second.id).status == "processed"
    assert len(_deliveries(db, first.event_id)) == len(_deliveries(db, second.event_id)) == 1


def test_registry_dispatch_is_per_event_type_and_missing_handler_is_dead_lettered(db):
    done = _enqueue(db, key="reg-done", event_type="alpha.done")
    missing = _enqueue(db, key="reg-missing", event_type="beta.missing")
    db.commit()
    calls = []

    def alpha_handler(event):
        calls.append(("alpha", event.event_id))

    registry = {"alpha.done": alpha_handler}
    result = process_pending_events(db, registry, "registry-consumer", "worker-r", now=NOW, batch_size=10)
    assert result.claimed == 2
    assert result.processed == 1
    assert result.unknown == 1
    assert calls == [("alpha", done.event_id)]
    assert _outbox(db, done.id).status == "processed"
    missing_row = _outbox(db, missing.id)
    assert missing_row.status == "unknown"
    assert "no handler configured" in missing_row.last_error
    missing_delivery = _deliveries(db, missing.event_id)
    assert len(missing_delivery) == 1 and missing_delivery[0].status == "unknown"
    missing_letters = _letters(db, missing.event_id)
    assert len(missing_letters) == 1 and missing_letters[0].resolution_status == "open"
    assert missing_letters[0].consumer_name == "registry-consumer"
    # Offsets are independent per event_type; only alpha completed.
    assert _offset(db, "registry-consumer", "alpha.done").last_event_id == done.event_id
    assert _offset(db, "registry-consumer", "beta.missing") is None


def test_event_type_allow_list_claims_only_matching_events_and_leaves_others_pending(db):
    wanted = _enqueue(db, key="allow-wanted", event_type="workflow.completed")
    other = _enqueue(db, key="allow-other", event_type="workflow.instance.started")
    db.commit()
    calls = []

    def terminal_handler(item):
        calls.append((item.event_type, item.event_id))

    result = process_pending_events(
        db,
        {"workflow.completed": terminal_handler},
        "itsm-workflow-adapter",
        "adapter-worker",
        now=NOW,
        batch_size=10,
        event_types=("workflow.completed",),
    )
    assert result.claimed == 1 and result.processed == 1 and result.unknown == 0
    assert calls == [("workflow.completed", wanted.event_id)]
    assert _outbox(db, wanted.id).status == "processed"
    untouched = _outbox(db, other.id)
    assert untouched.status == "pending"
    assert untouched.attempts == 0 and untouched.lease_owner is None
    assert _deliveries(db, other.event_id) == []
    assert _letters(db, other.event_id) == []
    assert _offset(db, "itsm-workflow-adapter", "workflow.completed").last_event_id == wanted.event_id
    assert _offset(db, "itsm-workflow-adapter", "workflow.instance.started") is None
    # The unfiltered worker still sees the untouched event.
    processed_other = []
    second = process_pending_events(
        db,
        {"workflow.instance.started": lambda item: processed_other.append(item.event_id)},
        "workflow-generic-consumer",
        "generic-worker",
        now=NOW + timedelta(seconds=1),
        batch_size=10,
    )
    assert second.claimed == 1 and second.processed == 1
    assert processed_other == [other.event_id]
    assert _outbox(db, other.id).status == "processed"
    # Empty allow-list and direct filtered claim never touch pending work.
    extra = _enqueue(db, key="allow-extra", event_type="workflow.completed")
    db.commit()
    empty = process_pending_events(
        db, terminal_handler, "itsm-workflow-adapter", "adapter-worker", now=NOW + timedelta(seconds=2), event_types=()
    )
    assert empty.claimed == 0
    assert claim_next_event(db, "adapter-worker", now=NOW + timedelta(seconds=2), event_types=[]) is None
    assert _outbox(db, extra.id).status == "pending" and _outbox(db, extra.id).attempts == 0
    with pytest.raises(InvalidDomainEventError):
        claim_next_event(db, "adapter-worker", now=NOW + timedelta(seconds=2), event_types="workflow.completed")


# ---------------------------------------------------------------------------
# Transient retry -> backoff -> dead letter -> redrive
# ---------------------------------------------------------------------------


def test_transient_error_backoff_exhaustion_dead_letter_and_audited_redrive(db):
    event = _enqueue(db, key="transient-key", max_attempts=3, correlation_id="corr-transient")
    db.commit()
    calls = []

    def flaky_handler(item):
        calls.append(item.event_id)
        raise TransientError("upstream gateway 503; request rejected before commit")

    first = process_pending_events(
        db,
        flaky_handler,
        CONSUMER,
        "worker-t",
        now=NOW,
        batch_size=5,
        base_backoff_seconds=10,
        max_backoff_seconds=25,
    )
    assert (first.claimed, first.retried, first.dead_lettered, first.unknown, first.processed) == (1, 1, 0, 0, 0)
    row = _outbox(db, event.id)
    assert row.status == "failed"
    assert row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(seconds=10)
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    assert "TransientError" in row.last_error and "upstream gateway 503" in row.last_error
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts) == ("failed", 1)
    assert delivery.processed_at is None
    assert _letters(db, event.event_id) == []
    assert calls == [event.event_id]

    # Not due one second before the backoff deadline.
    before_due = process_pending_events(
        db, flaky_handler, CONSUMER, "worker-t", now=NOW + timedelta(seconds=9), batch_size=5,
        base_backoff_seconds=10, max_backoff_seconds=25,
    )
    assert before_due.claimed == 0
    assert calls == [event.event_id]

    second = process_pending_events(
        db, flaky_handler, CONSUMER, "worker-t", now=NOW + timedelta(seconds=10), batch_size=5,
        base_backoff_seconds=10, max_backoff_seconds=25,
    )
    assert second.retried == 1
    row = _outbox(db, event.id)
    assert row.status == "failed" and row.attempts == 2
    # 10 * 2^(2-1) = 20 seconds after the actual attempt time.
    assert row.next_attempt_at == NOW + timedelta(seconds=30)
    assert len(calls) == 2
    assert len(_deliveries(db, event.event_id)) == 1

    third = process_pending_events(
        db, flaky_handler, CONSUMER, "worker-t", now=NOW + timedelta(seconds=30), batch_size=5,
        base_backoff_seconds=10, max_backoff_seconds=25,
    )
    assert (third.claimed, third.retried, third.dead_lettered, third.unknown) == (1, 0, 1, 0)
    assert len(calls) == 3
    row = _outbox(db, event.id)
    assert row.status == "dead_letter"
    assert row.attempts == 3
    assert row.next_attempt_at is None
    assert row.processed_at is None
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts) == ("failed", 3)
    letters = _letters(db, event.event_id)
    assert len(letters) == 1
    letter = letters[0]
    assert letter.outbox_id == event.id
    assert letter.consumer_name == CONSUMER
    assert letter.event_type == EVENT_TYPE and letter.event_version == 1
    assert json.loads(letter.payload_json) == {"kind": "sample"}
    assert letter.attempts == 3
    assert letter.resolution_status == "open"
    assert letter.correlation_id == "corr-transient"
    assert "TransientError" in letter.error
    assert letter.resolved_by is None and letter.resolved_at is None and letter.resolution_note is None

    # Exhausted dead letters are not claimable, even far in the future.
    later = process_pending_events(
        db, flaky_handler, CONSUMER, "worker-t", now=NOW + timedelta(days=30), batch_size=5,
        base_backoff_seconds=10, max_backoff_seconds=25,
    )
    assert later.claimed == 0
    assert len(calls) == 3
    assert len(_letters(db, event.event_id)) == 1
    assert _outbox(db, event.id).status == "dead_letter"

    # Operator redrive: reset retryable state and write a durable audit row in
    # the same transaction. No acknowledgement is needed for an unambiguous
    # exhausted transient failure.
    redrive_at = NOW + timedelta(days=30, seconds=5)
    redriven = redrive_dead_letter(db, letter.id, "admin", reason="upstream gateway recovered", now=redrive_at)
    assert redriven.id == letter.id
    assert redriven.resolution_status == "redriven"
    assert redriven.resolved_by == "admin"
    assert redriven.resolved_at == redrive_at
    assert redriven.resolution_note == "upstream gateway recovered"
    assert redriven.updated_at == redrive_at
    row = _outbox(db, event.id)
    assert row.status == "pending"
    assert row.attempts == 0
    assert row.next_attempt_at == redrive_at
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    assert row.processed_at is None and row.last_error is None and row.claim_reason is None
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts) == ("failed", 0)
    assert delivery.last_error is None and delivery.processed_at is None

    audits = (
        db.query(AuditLog)
        .filter(
            AuditLog.module == "DOMAIN_EVENTS",
            AuditLog.action == "REDRIVE_DEAD_LETTER",
            AuditLog.target == event.event_id,
        )
        .all()
    )
    assert len(audits) == 1
    audit = audits[0]
    assert audit.username == "admin"
    assert audit.correlation_id == "corr-transient"
    detail = json.loads(audit.detail)
    assert detail["dead_letter_id"] == letter.id
    assert detail["event_type"] == EVENT_TYPE
    assert detail["consumer_name"] == CONSUMER
    assert detail["ambiguous_outcome"] is False
    assert detail["acknowledge_unknown"] is False
    assert detail["reason"] == "upstream gateway recovered"

    # The same dead letter is terminal for redrive: a second request conflicts
    # and cannot produce another audit entry or reset the requeued event.
    with pytest.raises(DeadLetterAlreadyResolvedError):
        redrive_dead_letter(db, letter.id, "admin", now=redrive_at + timedelta(seconds=1))
    assert len(_redrive_audits(db, event.event_id)) == 1
    assert _outbox(db, event.id).status == "pending"

    finished = []

    def healthy_handler(item):
        finished.append(item.event_id)

    retried = process_pending_events(db, healthy_handler, CONSUMER, "worker-fixed", now=redrive_at, batch_size=5)
    assert retried.processed == 1
    assert finished == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "processed" and row.attempts == 1 and row.processed_at == redrive_at
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts, delivery.processed_at) == ("processed", 1, redrive_at)
    assert redriven.id == letter.id
    db.expire_all()
    assert (
        db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == letter.id).one().resolution_status
        == "redriven"
    )
    assert _offset(db).last_event_id == event.event_id


# ---------------------------------------------------------------------------
# Ambiguous side effects / ordinary exceptions stay unknown until explicit action
# ---------------------------------------------------------------------------


def test_ambiguous_side_effect_is_unknown_not_retried_and_requires_explicit_resolution(db):
    event = _enqueue(db, key="ambiguous-key", correlation_id="corr-ambiguous")
    db.commit()
    attempts_seen = []
    completed = []
    state = {"ambiguous": True}

    def payment_handler(item):
        attempts_seen.append(item.event_id)
        if state["ambiguous"]:
            raise AmbiguousSideEffect("gateway timeout after submit; ledger outcome unknown")
        completed.append(item.event_id)

    first = process_pending_events(db, payment_handler, CONSUMER, "worker-p", now=NOW, batch_size=5, lease_seconds=60)
    assert (first.claimed, first.unknown, first.processed, first.retried, first.dead_lettered) == (1, 1, 0, 0, 0)
    assert attempts_seen == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "unknown"
    assert row.attempts == 1
    assert row.next_attempt_at is None
    assert row.processed_at is None
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    assert "AmbiguousSideEffect" in row.last_error and "ledger outcome unknown" in row.last_error
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts, delivery.last_error) == ("unknown", 1, row.last_error)
    assert delivery.processed_at is None
    letters = _letters(db, event.event_id)
    assert len(letters) == 1
    letter = letters[0]
    assert letter.resolution_status == "open"
    assert letter.attempts == 1
    assert "AmbiguousSideEffect" in letter.error
    assert letter.correlation_id == "corr-ambiguous"
    assert letter.resolved_by is None and letter.resolved_at is None and letter.resolution_note is None
    assert _offset(db) is None

    # Far beyond any backoff/lease: unknown is still not claimable and the
    # handler is not invoked a second time.
    for later in (NOW + timedelta(seconds=61), NOW + timedelta(days=7)):
        rerun = process_pending_events(db, payment_handler, CONSUMER, "worker-q", now=later, batch_size=5)
        assert rerun.claimed == 0 and rerun.processed == 0 and rerun.retried == 0
        assert attempts_seen == [event.event_id]
        assert _outbox(db, event.id).status == "unknown"
        assert len(_deliveries(db, event.event_id)) == 1
        assert len(_letters(db, event.event_id)) == 1

    # Redrive without explicit acknowledgement is refused and changes nothing.
    with pytest.raises(UnknownResolutionRequiredError):
        redrive_dead_letter(db, letter.id, "admin", reason="maybe it failed", now=NOW + timedelta(days=7))
    # A bare acknowledgement without a written resolution is also insufficient.
    with pytest.raises(UnknownResolutionRequiredError):
        redrive_dead_letter(db, letter.id, "admin", acknowledge_unknown=True, now=NOW + timedelta(days=7))
    with pytest.raises(UnknownResolutionRequiredError):
        redrive_dead_letter(
            db, letter.id, "admin", acknowledge_unknown=True, resolution_note="   ", now=NOW + timedelta(days=7)
        )
    db.expire_all()
    letter_after_refusals = db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == letter.id).one()
    assert letter_after_refusals.resolution_status == "open"
    assert letter_after_refusals.resolved_by is None and letter_after_refusals.resolved_at is None
    assert _outbox(db, event.id).status == "unknown"
    assert _deliveries(db, event.event_id)[0].status == "unknown"
    assert _offset(db) is None
    assert _redrive_audits(db, event.event_id) == []
    assert attempts_seen == [event.event_id]

    # Explicit resolution: acknowledgement + written reason persisted on the
    # dead letter, audited atomically, only then requeued.
    note = "confirmed with ledger req-pay-42: original submission was rejected; safe to submit again"
    redrive_at = NOW + timedelta(days=7, seconds=10)
    redriven = redrive_dead_letter(
        db,
        letter.id,
        "admin",
        acknowledge_unknown=True,
        resolution_note=note,
        reason="operator verified ambiguous side effect did not commit",
        now=redrive_at,
    )
    assert redriven.resolution_status == "redriven"
    assert redriven.resolved_by == "admin"
    assert redriven.resolved_at == redrive_at
    assert redriven.resolution_note == note
    row = _outbox(db, event.id)
    assert row.status == "pending" and row.attempts == 0 and row.next_attempt_at == redrive_at
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts, delivery.last_error) == ("failed", 0, None)
    audits = _redrive_audits(db, event.event_id)
    assert len(audits) == 1
    detail = json.loads(audits[0].detail)
    assert detail["ambiguous_outcome"] is True
    assert detail["acknowledge_unknown"] is True
    assert detail["resolution_note"] == note
    assert audits[0].username == "admin"
    assert audits[0].correlation_id == "corr-ambiguous"

    # Only after that explicit resolution may the handler be called again.
    state["ambiguous"] = False
    completed_run = process_pending_events(db, payment_handler, CONSUMER, "worker-p", now=redrive_at, batch_size=5)
    assert completed_run.processed == 1
    assert attempts_seen == [event.event_id, event.event_id]
    assert completed == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "processed" and row.attempts == 1 and row.processed_at == redrive_at
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts, delivery.processed_at) == ("processed", 1, redrive_at)
    # The dead letter remains as redriven history, never reopened.
    db.expire_all()
    assert (
        db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == letter.id).one().resolution_status
        == "redriven"
    )

    # Completed work cannot be redriven again, even by reusing the old letter id.
    with pytest.raises(DeadLetterAlreadyResolvedError):
        redrive_dead_letter(
            db,
            letter.id,
            "admin",
            acknowledge_unknown=True,
            resolution_note="again",
            now=redrive_at + timedelta(seconds=1),
        )
    assert attempts_seen == [event.event_id, event.event_id]
    assert completed == [event.event_id]
    assert _outbox(db, event.id).status == "processed"


def test_ordinary_handler_exception_fails_conservatively_as_unknown(db):
    event = _enqueue(db, key="ordinary-key")
    db.commit()
    calls = []

    def buggy_handler(item):
        calls.append(item.event_id)
        raise RuntimeError("unexpected bug after a non-transactional side effect")

    result = process_pending_events(db, buggy_handler, CONSUMER, "worker-bug", now=NOW, batch_size=5)
    assert (result.claimed, result.unknown, result.retried, result.dead_lettered, result.processed) == (1, 1, 0, 0, 0)
    assert calls == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "unknown"
    assert row.attempts == 1 and row.next_attempt_at is None
    assert "RuntimeError" in row.last_error
    delivery = _deliveries(db, event.event_id)[0]
    assert delivery.status == "unknown"
    letter = _letters(db, event.event_id)[0]
    assert letter.resolution_status == "open"
    assert "RuntimeError" in letter.error
    # No automatic retry on ordinary exceptions either.
    again = process_pending_events(db, buggy_handler, CONSUMER, "worker-bug", now=NOW + timedelta(days=1), batch_size=5)
    assert again.claimed == 0
    assert calls == [event.event_id]


# ---------------------------------------------------------------------------
# Lease expiry recovery
# ---------------------------------------------------------------------------


def test_expired_processing_lease_without_processed_delivery_becomes_unknown_without_handler_call(db):
    event = _enqueue(db, key="lease-crash-key")
    db.commit()
    crashed = claim_next_event(db, "worker-crashed", now=NOW, lease_seconds=60)
    assert crashed is not None
    first_token = crashed.lease_token
    handler_calls = []

    def should_not_run(item):
        handler_calls.append(item.event_id)

    # One second before lease expiry: nothing is claimable.
    early = process_pending_events(
        db, should_not_run, CONSUMER, "worker-recover", now=NOW + timedelta(seconds=59), batch_size=5
    )
    assert early.claimed == 0 and handler_calls == []
    assert _outbox(db, event.id).status == "processing"

    recovered = process_pending_events(
        db, should_not_run, CONSUMER, "worker-recover", now=NOW + timedelta(seconds=60), batch_size=5, lease_seconds=60
    )
    assert recovered.claimed == 1
    assert recovered.unknown == 1
    assert recovered.processed == 0 and recovered.skipped == 0
    # The crash may have happened after the side effect: handler is never called.
    assert handler_calls == []
    row = _outbox(db, event.id)
    assert row.status == "unknown"
    assert row.attempts == 2
    assert row.claim_reason == "lease_recovery"
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    assert row.processed_at is None and row.next_attempt_at is None
    assert row.lease_token != first_token
    assert "lease expired while processing" in row.last_error
    delivery = _deliveries(db, event.event_id)[0]
    assert (delivery.status, delivery.attempts, delivery.consumer_name) == ("unknown", 2, CONSUMER)
    letters = _letters(db, event.event_id)
    assert len(letters) == 1
    assert letters[0].resolution_status == "open"
    assert letters[0].attempts == 2
    assert letters[0].consumer_name == CONSUMER
    assert "lease expired while processing" in letters[0].error
    assert _offset(db) is None

    # Recovery is terminal until an operator explicitly resolves/redrives.
    rerun = process_pending_events(
        db, should_not_run, CONSUMER, "worker-late", now=NOW + timedelta(days=3), batch_size=5
    )
    assert rerun.claimed == 0 and handler_calls == []
    assert _outbox(db, event.id).status == "unknown"
    assert len(_letters(db, event.event_id)) == 1


def test_expired_lease_with_already_processed_delivery_reconciles_without_rerunning_handler(db):
    event = _enqueue(db, key="lease-delivered-key")
    db.commit()
    calls = []

    def handler(item):
        calls.append(item.event_id)

    assert process_pending_events(db, handler, CONSUMER, "worker-first", now=NOW, batch_size=5).processed == 1
    original_delivery = _deliveries(db, event.event_id)[0]
    original_processed_at = original_delivery.processed_at
    original_token = _outbox(db, event.id).lease_token
    assert original_token is None  # terminal state clears the fencing token

    # Simulate the narrow crash window where the delivery ledger already
    # records "processed" but the outbox row is still a stale processing lease.
    stale = _outbox(db, event.id)
    stale.status = "processing"
    stale.processed_at = None
    stale.attempts = 1
    stale.next_attempt_at = NOW
    stale.lease_owner = "crashed-after-delivery"
    stale.lease_token = "stale-lease-token"
    stale.lease_expires_at = NOW - timedelta(seconds=1)
    stale.claim_reason = "new"
    db.commit()

    recovery_at = NOW + timedelta(seconds=5)
    recovered = process_pending_events(db, handler, CONSUMER, "worker-recover", now=recovery_at, batch_size=5)
    assert recovered.claimed == 1
    assert recovered.skipped == 1
    assert recovered.processed == 0 and recovered.unknown == 0 and recovered.retried == 0
    assert calls == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "processed"
    assert row.attempts == 2
    assert row.processed_at == recovery_at
    assert row.claim_reason == "lease_recovery"
    assert row.lease_owner is row.lease_token is row.lease_expires_at is None
    assert row.last_error is None
    delivery = _deliveries(db, event.event_id)
    assert len(delivery) == 1
    assert delivery[0].status == "processed"
    assert delivery[0].processed_at == original_processed_at
    assert delivery[0].attempts == 2
    assert _letters(db, event.event_id) == []
    offset = _offset(db)
    assert offset.last_event_id == event.event_id and offset.last_outbox_id == event.id


# ---------------------------------------------------------------------------
# Completed work is never redriven
# ---------------------------------------------------------------------------


def test_redrive_refuses_dead_letter_when_event_and_delivery_already_processed(db):
    event = _enqueue(db, key="completed-redrive-key")
    db.commit()
    calls = []
    assert (
        process_pending_events(db, lambda item: calls.append(item.event_id), CONSUMER, "worker-c", now=NOW).processed
        == 1
    )
    row = _outbox(db, event.id)
    stale_letter = DomainEventDeadLetter(
        outbox_id=event.id,
        event_id=event.event_id,
        consumer_name=CONSUMER,
        event_type=event.event_type,
        event_version=event.event_version,
        payload_json=event.payload_json,
        error="stale duplicate dead letter for completed event",
        attempts=1,
        resolution_status="open",
        correlation_id=event.correlation_id,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(stale_letter)
    db.commit()

    with pytest.raises(EventAlreadyProcessedError):
        redrive_dead_letter(db, stale_letter.id, "admin", now=NOW + timedelta(seconds=1))
    db.expire_all()
    row = db.query(DomainEventOutbox).filter(DomainEventOutbox.id == event.id).one()
    assert row.status == "processed" and row.attempts == 1 and row.processed_at == NOW
    delivery = _deliveries(db, event.event_id)[0]
    assert delivery.status == "processed" and delivery.processed_at == NOW
    letter = db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == stale_letter.id).one()
    assert letter.resolution_status == "open" and letter.resolved_by is None and letter.resolved_at is None
    assert calls == [event.event_id]
    assert _redrive_audits(db, event.event_id) == []


# ---------------------------------------------------------------------------
# Transactional handler side effects and DB-error honesty
# ---------------------------------------------------------------------------


def test_handler_db_side_effect_commits_with_delivery_and_rolls_back_on_transient_error(db):
    effect_table = f"de_effects_{uuid.uuid4().hex[:12]}"
    db.execute(text(f"CREATE TABLE {effect_table} (event_uuid VARCHAR(36) NOT NULL)"))
    db.commit()
    event = _enqueue(db, key="same-session-effect-key", max_attempts=3)
    db.commit()
    calls = []
    state = {"fail": True}

    def transactional_handler(item):
        calls.append(item.event_id)
        db.execute(text(f"INSERT INTO {effect_table} (event_uuid) VALUES (:event_uuid)"), {"event_uuid": item.event_id})
        if state["fail"]:
            raise TransientError("no commit happened; retry is safe")

    first = process_pending_events(
        db, transactional_handler, CONSUMER, "worker-tx", now=NOW, batch_size=5, base_backoff_seconds=5
    )
    assert first.retried == 1 and first.processed == 0
    # The handler's uncommitted insert was rolled back with the failed attempt.
    assert db.execute(text(f"SELECT COUNT(*) FROM {effect_table}")).scalar_one() == 0
    assert len(calls) == 1
    assert _outbox(db, event.id).status == "failed"
    assert _deliveries(db, event.event_id)[0].status == "failed"

    state["fail"] = False
    second = process_pending_events(
        db,
        transactional_handler,
        CONSUMER,
        "worker-tx",
        now=NOW + timedelta(seconds=5),
        batch_size=5,
        base_backoff_seconds=5,
    )
    assert second.processed == 1
    assert len(calls) == 2
    assert db.execute(text(f"SELECT COUNT(*) FROM {effect_table}")).scalar_one() == 1
    assert db.execute(text(f"SELECT event_uuid FROM {effect_table}")).scalar_one() == event.event_id
    assert _outbox(db, event.id).status == "processed"
    assert _deliveries(db, event.event_id)[0].status == "processed"
    assert _offset(db).last_event_id == event.event_id
    db.execute(text(f"DROP TABLE {effect_table}"))
    db.commit()


def test_database_error_after_handler_success_propagates_then_lease_recovery_is_unknown(db):
    if db.get_bind().dialect.name != "sqlite":
        pytest.skip("RAISE(ABORT) trigger fault injection is SQLite-specific")
    effect_table = f"de_effects_{uuid.uuid4().hex[:12]}"
    trigger = f"de_fail_offset_{uuid.uuid4().hex[:12]}"
    db.execute(text(f"CREATE TABLE {effect_table} (event_uuid VARCHAR(36) NOT NULL)"))
    db.commit()
    event = _enqueue(db, key="db-failure-key", correlation_id="corr-db-failure")
    db.commit()
    # Make the final offset write fail at the database itself after the handler
    # returned successfully.  The delivery/outbox/offset commit must be atomic.
    db.execute(
        text(
            f"CREATE TRIGGER {trigger} BEFORE INSERT ON domain_event_consumer_offsets "
            "BEGIN SELECT RAISE(ABORT, 'offset sink unavailable'); END"
        )
    )
    db.commit()
    calls = []

    def handler(item):
        calls.append(item.event_id)
        db.execute(text(f"INSERT INTO {effect_table} (event_uuid) VALUES (:event_uuid)"), {"event_uuid": item.event_id})

    with pytest.raises(SQLAlchemyError):
        process_pending_events(db, handler, CONSUMER, "worker-dbfail", now=NOW, batch_size=5, lease_seconds=60)
    # The handler ran once; the error propagated instead of being swallowed or
    # retried locally.  Claimed processing state survives; nothing else does.
    assert calls == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "processing"
    assert row.attempts == 1
    assert row.lease_owner == "worker-dbfail"
    assert row.processed_at is None
    assert _deliveries(db, event.event_id) == []
    assert _letters(db, event.event_id) == []
    assert _offset(db) is None
    assert db.execute(text(f"SELECT COUNT(*) FROM {effect_table}")).scalar_one() == 0

    db.execute(text(f"DROP TRIGGER {trigger}"))
    db.commit()
    recovery = process_pending_events(
        db, handler, CONSUMER, "worker-recover", now=NOW + timedelta(seconds=61), batch_size=5
    )
    assert recovery.claimed == 1 and recovery.unknown == 1 and recovery.processed == 0
    # The handler is not re-invoked after the DB failure made completion ambiguous.
    assert calls == [event.event_id]
    row = _outbox(db, event.id)
    assert row.status == "unknown" and row.attempts == 2 and row.claim_reason == "lease_recovery"
    delivery = _deliveries(db, event.event_id)[0]
    assert delivery.status == "unknown" and delivery.attempts == 2
    letters = _letters(db, event.event_id)
    assert len(letters) == 1 and letters[0].resolution_status == "open"
    assert "lease expired while processing" in letters[0].error
    assert _offset(db) is None
    db.execute(text(f"DROP TABLE {effect_table}"))
    db.commit()


# ---------------------------------------------------------------------------
# Dialect portability / contract columns
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dialect", [sqlite.dialect(), postgresql.dialect()], ids=["sqlite", "postgresql"])
def test_domain_event_tables_and_indexes_compile_for_both_dialects(dialect):
    tables = [
        DomainEventOutbox.__table__,
        DomainEventConsumerOffset.__table__,
        DomainEventDelivery.__table__,
        DomainEventDeadLetter.__table__,
    ]
    for table in tables:
        assert str(CreateTable(table).compile(dialect=dialect)).strip()
        for index in table.indexes:
            assert str(CreateIndex(index).compile(dialect=dialect)).strip()


def test_contract_columns_unique_constraints_and_foreign_keys_are_registered():
    outbox = DomainEventOutbox.__table__
    assert {
        "id",
        "event_id",
        "event_type",
        "event_version",
        "aggregate_type",
        "aggregate_id",
        "payload_json",
        "correlation_id",
        "idempotency_key",
        "status",
        "attempts",
        "max_attempts",
        "next_attempt_at",
        "lease_owner",
        "lease_token",
        "lease_expires_at",
        "last_error",
        "created_at",
        "updated_at",
        "processed_at",
    }.issubset(outbox.c.keys())
    offsets = DomainEventConsumerOffset.__table__
    assert {"consumer_name", "event_type", "last_event_id", "updated_at"}.issubset(offsets.c.keys())
    deliveries = DomainEventDelivery.__table__
    assert {
        "consumer_name",
        "outbox_id",
        "event_id",
        "status",
        "attempts",
        "last_error",
        "correlation_id",
        "idempotency_key",
        "created_at",
        "processed_at",
    }.issubset(deliveries.c.keys())
    letters = DomainEventDeadLetter.__table__
    assert {
        "outbox_id",
        "event_id",
        "consumer_name",
        "event_type",
        "event_version",
        "payload_json",
        "error",
        "attempts",
        "resolution_status",
        "correlation_id",
        "created_at",
        "updated_at",
    }.issubset(letters.c.keys())

    def _unique_sets(table):
        return {
            frozenset(constraint.columns.keys())
            for constraint in table.constraints
            if constraint.__class__.__name__ == "UniqueConstraint"
        }

    assert frozenset({"event_id"}) in _unique_sets(outbox)
    assert frozenset({"idempotency_key"}) in _unique_sets(outbox)
    assert frozenset({"consumer_name", "event_type"}) in _unique_sets(offsets)
    assert frozenset({"consumer_name", "event_id"}) in _unique_sets(deliveries)
    assert frozenset({"idempotency_key"}) in _unique_sets(deliveries)
    assert {fk.target_fullname for fk in deliveries.foreign_keys} == {"domain_events_outbox.id"}
    assert {fk.target_fullname for fk in letters.foreign_keys} == {"domain_events_outbox.id"}
    assert set(Base.metadata.tables) >= {
        "domain_events_outbox",
        "domain_event_consumer_offsets",
        "domain_event_deliveries",
        "domain_event_dead_letters",
    }
