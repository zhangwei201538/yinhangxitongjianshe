"""D-88 durable notification runtime: retries, digests, concurrency and scheduler wiring."""

from __future__ import annotations

import ast
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from backend.core.correlation import correlation_scope
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.models.models import AlertEvent, User
from backend.notification_center import models as notification_models  # noqa: F401
from backend.notification_center import service
from backend.notification_center.models import (
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDigest,
    NotificationSubscription,
)
from backend.notification_center.runtime import (
    DigestEnvelope,
    TransportResult,
    build_due_digests,
    process_due_deliveries,
    run_notification_cycle,
)
from backend.services import alert_delivery


def _make_user(db, username: str, role: str = "operator") -> User:
    row = User(
        username=username,
        password_hash=hash_password("Runtime-Test-123!"),
        full_name=username,
        role=role,
        is_active=True,
    )
    db.add(row)
    db.commit()
    return row


def _make_event(db, *, now: datetime, severity: str = "warning") -> AlertEvent:
    event = AlertEvent(
        rule_id=None,
        rule_name=f"runtime-rule-{now.timestamp()}",
        hostname="runtime-node-1",
        severity=severity,
        metric="cpu_usage",
        current_value=95.0,
        threshold=90.0,
        message="通知中心运行时测试事件",
        status="firing",
        dispatch_status="",
        fired_at=now,
    )
    db.add(event)
    db.commit()
    return event


def _delivery_for(
    db, event: AlertEvent, channel: str, recipient: str | None = None
) -> NotificationDelivery:
    query = db.query(NotificationDelivery).filter(
        NotificationDelivery.alert_event_id == event.id,
        NotificationDelivery.channel == channel,
    )
    if recipient is not None:
        query = query.filter(NotificationDelivery.recipient == recipient)
    return query.one()


def test_inbox_is_locally_delivered_while_unconfigured_external_fails_honestly():
    now = datetime(2026, 12, 26, 10, 0)
    with SessionLocal() as db:
        alice = _make_user(db, "alice-runtime-inbox")
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.firing",
            channels=["email", "inbox"],
            delivery_mode="immediate",
            correlation_id="sub-runtime-inbox",
        )
        event = _make_event(db, now=now)
        with correlation_scope("corr-runtime-inbox"):
            assert alert_delivery.enqueue_event_notifications(
                db, event, [], title="运行时投递", message="节点 CPU 95%", kind="trigger", now=now
            ) == 0
        db.commit()

        records = process_due_deliveries(db, now=now, transport=None)
        assert len(records) == 2
        inbox = _delivery_for(db, event, "inbox")
        email = _delivery_for(db, event, "email")
        assert inbox.status == "delivered" and inbox.delivered_at == now and inbox.attempts == 1
        assert inbox.last_error == "" and inbox.correlation_id == "corr-runtime-inbox"
        assert email.status == "failed" and email.delivered_at is None and email.attempts == 1
        assert "unconfigured" in email.last_error
        assert email.correlation_id == "corr-runtime-inbox"

        inbox_attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == inbox.id)
            .all()
        )
        email_attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == email.id)
            .all()
        )
        assert [(row.attempt_no, row.status, row.error) for row in inbox_attempts] == [
            (1, "delivered", "")
        ]
        assert len(email_attempts) == 1
        assert email_attempts[0].status == "failed" and email_attempts[0].error == "unconfigured"
        assert email_attempts[0].correlation_id == "corr-runtime-inbox"

        # Both states are terminal: neither a fake inbox success nor repeated unconfigured side effects.
        assert process_due_deliveries(db, now=now + timedelta(hours=1), transport=None) == []
        db.expire_all()
        assert _delivery_for(db, event, "inbox").attempts == 1
        assert _delivery_for(db, event, "email").attempts == 1
        assert db.query(NotificationDeliveryAttempt).count() == 2
        dto = service.serialize_delivery(email, "cid-dto")
        assert dto["status"] == "failed" and "unconfigured" in dto["last_error"]
        assert "claim_token" not in dto


def test_retry_backoff_cap_attempts_and_permanent_sanitized_failure():
    now = datetime(2026, 12, 26, 10, 0)
    with SessionLocal() as db:
        alice = _make_user(db, "alice-runtime-retry")
        bob = _make_user(db, "bob-runtime-redact")
        service.create_subscription(
            db, actor=alice, event_type="alert.firing", channels=["email"], correlation_id="sub-r"
        )
        service.create_subscription(
            db,
            actor=bob,
            event_type="alert.firing",
            channels=["email"],
            enabled=False,
            correlation_id="sub-s",
        )
        event = _make_event(db, now=now)
        with correlation_scope("corr-retry"):
            alert_delivery.enqueue_event_notifications(
                db, event, [], title="retry", message="body", kind="trigger", now=now, max_attempts=3
            )
        db.commit()

        def flaky(_envelope):
            return TransportResult(False, "HTTP 503", True)

        first = process_due_deliveries(db, now=now, transport=flaky)
        row = _delivery_for(db, event, "email", "alice-runtime-retry")
        assert len(first) == 1 and first[0]["status"] == "pending"
        db.refresh(row)
        assert row.status == "pending" and row.attempts == 1 and row.last_error == "HTTP 503"
        assert row.next_attempt_at == now + timedelta(seconds=5)
        assert row.delivered_at is None

        # Due-time gate: not retried before the exponential backoff elapses.
        assert process_due_deliveries(db, now=now + timedelta(seconds=4), transport=flaky) == []
        db.refresh(row)
        assert row.attempts == 1

        second = process_due_deliveries(db, now=now + timedelta(seconds=5), transport=flaky)
        assert len(second) == 1 and second[0]["status"] == "pending"
        db.refresh(row)
        assert row.attempts == 2 and row.next_attempt_at == now + timedelta(seconds=15)

        third = process_due_deliveries(db, now=now + timedelta(seconds=15), transport=flaky)
        assert len(third) == 1 and third[0]["status"] == "failed"
        db.refresh(row)
        assert row.status == "failed" and row.attempts == 3 == row.max_attempts
        assert row.last_error == "HTTP 503" and row.next_attempt_at == now + timedelta(seconds=15)
        assert process_due_deliveries(db, now=now + timedelta(hours=2), transport=flaky) == []
        db.refresh(row)
        assert row.attempts == 3
        attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == row.id)
            .order_by(NotificationDeliveryAttempt.attempt_no.asc())
            .all()
        )
        assert [(item.attempt_no, item.status, item.error) for item in attempts] == [
            (1, "failed", "HTTP 503"),
            (2, "failed", "HTTP 503"),
            (3, "failed", "HTTP 503"),
        ]
        assert all(item.correlation_id == "corr-retry" for item in attempts)

        alice_subscription = (
            db.query(NotificationSubscription)
            .filter(NotificationSubscription.username == "alice-runtime-retry")
            .one()
        )
        service.update_subscription(
            db,
            actor=alice,
            subscription_id=alice_subscription.id,
            changes={"enabled": False},
            correlation_id="sub-r-disable",
        )
        bob_subscription = (
            db.query(NotificationSubscription)
            .filter(NotificationSubscription.username == "bob-runtime-redact")
            .one()
        )
        service.update_subscription(
            db,
            actor=bob,
            subscription_id=bob_subscription.id,
            changes={"enabled": True},
            correlation_id="sub-s-enable",
        )
        secret_event = _make_event(db, now=now + timedelta(seconds=1))
        with correlation_scope("corr-secret-error"):
            alert_delivery.enqueue_event_notifications(
                db,
                secret_event,
                [],
                title="redact",
                message="body",
                kind="trigger",
                now=now + timedelta(seconds=1),
                max_attempts=3,
            )
        db.commit()

        def permanent_failure(_envelope):
            return TransportResult(False, "token=verysecret api_key=abc123", False)

        redact_records = process_due_deliveries(
            db, now=now + timedelta(seconds=1), transport=permanent_failure
        )
        assert len(redact_records) == 1 and redact_records[0]["status"] == "failed"
        secret_row = _delivery_for(db, secret_event, "email", "bob-runtime-redact")
        db.refresh(secret_row)
        assert secret_row.status == "failed" and secret_row.attempts == 1
        assert "[REDACTED]" in secret_row.last_error
        assert "verysecret" not in secret_row.last_error and "abc123" not in secret_row.last_error
        secret_attempt = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == secret_row.id)
            .one()
        )
        assert "verysecret" not in secret_attempt.error and "[REDACTED]" in secret_attempt.error
        dto = service.serialize_delivery(secret_row, "cid-redact")
        assert "verysecret" not in dto["last_error"] and "abc123" not in dto["last_error"]
        assert process_due_deliveries(
            db, now=now + timedelta(hours=2), transport=permanent_failure
        ) == []
        db.refresh(secret_row)
        assert secret_row.attempts == 1


def test_digest_generation_is_window_idempotent_and_local_inbox_sends_once():
    t1 = datetime(2026, 12, 26, 8, 0)
    t2 = datetime(2026, 12, 26, 9, 5)
    next_day = datetime(2026, 12, 27, 9, 0)
    with SessionLocal() as db:
        alice = _make_user(db, "alice-runtime-digest")
        service.update_preferences(
            db,
            actor=alice,
            changes={
                "timezone": "UTC",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-alice-digest",
        )
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.firing",
            channels=["inbox"],
            delivery_mode="digest",
            correlation_id="sub-digest",
        )
        event1 = _make_event(db, now=t1)
        alert_delivery.enqueue_event_notifications(
            db, event1, [], title="摘要 1", message="内容 1", kind="trigger", now=t1
        )
        db.commit()
        d1 = _delivery_for(db, event1, "inbox")
        assert d1.status == "digesting" and d1.delivery_mode == "digest" and d1.digest_id is None

        before = run_notification_cycle(db, now=datetime(2026, 12, 26, 8, 30))
        assert before["digests_generated"] == 0 and before["digests_attempted"] == 0
        assert db.query(NotificationDigest).count() == 0
        db.refresh(d1)
        assert d1.status == "digesting" and d1.attempts == 0

        due = datetime(2026, 12, 26, 9, 0)
        first = run_notification_cycle(db, now=due)
        assert first["digests_generated"] == 1
        assert first["digests_attempted"] == 1 and first["digests_sent"] == 1
        assert first["digest_failures"] == 0
        assert first["deliveries_attempted"] == 0
        digests = db.query(NotificationDigest).all()
        assert len(digests) == 1
        digest = digests[0]
        assert digest.status == "sent" and digest.item_count == 1 and digest.attempts == 1
        assert digest.sent_at == due and digest.last_error == ""
        assert digest.window_end == due and digest.scheduled_for == due
        assert digest.correlation_id == first["correlation_id"]
        db.refresh(d1)
        assert d1.status == "delivered" and d1.digest_id == digest.id
        assert d1.delivered_at == due and d1.attempts == 1 and d1.last_error == ""
        attempt_rows = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == d1.id)
            .all()
        )
        assert [(row.attempt_no, row.status, row.error) for row in attempt_rows] == [
            (1, "delivered", "")
        ]
        assert attempt_rows[0].correlation_id == d1.correlation_id

        # Re-running the same window at the same or a later instant sends nothing twice.
        repeat = run_notification_cycle(db, now=due)
        assert repeat["digests_generated"] == 0 and repeat["digests_attempted"] == 0
        later_same_window = run_notification_cycle(db, now=datetime(2026, 12, 26, 9, 10))
        assert later_same_window["digests_generated"] == 0
        assert db.query(NotificationDigest).count() == 1
        assert db.query(NotificationDeliveryAttempt).count() == 1
        db.refresh(d1)
        assert d1.attempts == 1

        # An item arriving after the boundary belongs to the next day's digest.
        event2 = _make_event(db, now=t2)
        alert_delivery.enqueue_event_notifications(
            db, event2, [], title="摘要 2", message="内容 2", kind="trigger", now=t2
        )
        db.commit()
        d2 = _delivery_for(db, event2, "inbox")
        assert d2.status == "digesting" and d2.digest_id is None
        at_0910 = run_notification_cycle(db, now=datetime(2026, 12, 26, 9, 10))
        assert at_0910["digests_generated"] == 0
        db.refresh(d2)
        assert d2.status == "digesting" and d2.digest_id is None

        next_run = run_notification_cycle(db, now=next_day)
        assert next_run["digests_generated"] == 1 and next_run["digests_sent"] == 1
        assert db.query(NotificationDigest).count() == 2
        db.refresh(d2)
        assert d2.status == "delivered" and d2.digest_id is not None
        assert d2.digest_id != digest.id and d2.delivered_at == next_day


def test_digest_transport_receives_all_items_and_idempotent_send():
    t1 = datetime(2026, 12, 26, 8, 0)
    t2 = datetime(2026, 12, 26, 8, 10)
    due = datetime(2026, 12, 26, 9, 0)
    captured: list[DigestEnvelope] = []
    with SessionLocal() as db:
        bob = _make_user(db, "bob-runtime-digest")
        service.update_preferences(
            db,
            actor=bob,
            changes={
                "timezone": "UTC",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-bob-digest",
        )
        service.create_subscription(
            db,
            actor=bob,
            event_type="alert.*",
            min_severity="info",
            channels=["email"],
            delivery_mode="digest",
            correlation_id="sub-bob-digest",
        )
        event1 = _make_event(db, now=t1, severity="warning")
        event2 = _make_event(db, now=t2, severity="critical")
        alert_delivery.enqueue_event_notifications(
            db, event1, [], title="摘要 A", message="A", kind="trigger", now=t1
        )
        alert_delivery.enqueue_event_notifications(
            db, event2, [], title="摘要 B", message="B", kind="trigger", now=t2
        )
        db.commit()

        def digest_transport(envelope):
            captured.append(envelope)
            return TransportResult(True, "digest accepted")

        first = run_notification_cycle(
            db, now=due, transport=None, digest_transport=digest_transport
        )
        assert first["digests_generated"] == 1 and first["digests_sent"] == 1
        assert len(captured) == 1
        envelope = captured[0]
        assert isinstance(envelope, DigestEnvelope)
        assert envelope.username == "bob-runtime-digest" and envelope.attempt_no == 1
        assert len(envelope.items) == 2
        assert {item.title for item in envelope.items} == {"摘要 A", "摘要 B"}
        assert {item.recipient for item in envelope.items} == {"bob-runtime-digest"}
        assert all(item.channel == "email" for item in envelope.items)
        assert envelope.window_end == due and envelope.scheduled_for == due

        digest = db.query(NotificationDigest).one()
        assert digest.status == "sent" and digest.item_count == 2 and digest.attempts == 1
        deliveries = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.digest_id == digest.id)
            .all()
        )
        assert len(deliveries) == 2
        assert all(row.status == "delivered" and row.attempts == 1 for row in deliveries)
        attempts = db.query(NotificationDeliveryAttempt).order_by(
            NotificationDeliveryAttempt.delivery_id.asc()
        ).all()
        assert len(attempts) == 2 and all(row.status == "delivered" for row in attempts)

        repeat = run_notification_cycle(
            db, now=due + timedelta(minutes=5), digest_transport=digest_transport
        )
        assert repeat["digests_generated"] == 0 and repeat["digests_attempted"] == 0
        assert len(captured) == 1
        assert db.query(NotificationDigest).count() == 1
        assert db.query(NotificationDeliveryAttempt).count() == 2


def test_digest_without_transport_fails_unconfigured_and_is_not_retried():
    created_at = datetime(2026, 12, 26, 8, 0)
    due = datetime(2026, 12, 26, 9, 0)
    with SessionLocal() as db:
        carol = _make_user(db, "carol-runtime-digest")
        service.update_preferences(
            db,
            actor=carol,
            changes={
                "timezone": "UTC",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-carol-digest",
        )
        service.create_subscription(
            db,
            actor=carol,
            event_type="alert.firing",
            channels=["email"],
            delivery_mode="digest",
            correlation_id="sub-carol-digest",
        )
        event = _make_event(db, now=created_at)
        alert_delivery.enqueue_event_notifications(
            db, event, [], title="摘要未配置", message="body", kind="trigger", now=created_at
        )
        db.commit()

        first = run_notification_cycle(db, now=due)
        assert first["digests_generated"] == 1
        assert first["digests_attempted"] == 1 and first["digests_sent"] == 0
        assert first["digest_failures"] == 1
        digest = db.query(NotificationDigest).one()
        assert digest.status == "failed" and digest.sent_at is None
        assert digest.attempts == 1 and "unconfigured" in digest.last_error
        delivery = _delivery_for(db, event, "email")
        assert delivery.status == "failed" and delivery.delivered_at is None
        assert delivery.digest_id == digest.id and "unconfigured" in delivery.last_error
        assert delivery.attempts == 1
        attempt = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == delivery.id)
            .one()
        )
        assert attempt.attempt_no == 1 and attempt.status == "failed"
        assert attempt.error == "unconfigured"

        # Non-retryable configuration failure is terminal, not a guessed success or a retry loop.
        repeat = run_notification_cycle(db, now=due + timedelta(hours=1))
        assert repeat["digests_attempted"] == 0
        db.refresh(digest)
        assert digest.status == "failed" and digest.attempts == 1
        assert db.query(NotificationDeliveryAttempt).count() == 1


def test_digest_retryable_failure_uses_bounded_backoff_and_tracks_attempts():
    created_at = datetime(2026, 12, 26, 8, 0)
    due = datetime(2026, 12, 26, 9, 0)
    outcomes = iter([False, False, True])
    calls = 0
    with SessionLocal() as db:
        dave = _make_user(db, "dave-runtime-digest")
        service.update_preferences(
            db,
            actor=dave,
            changes={
                "timezone": "UTC",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-dave-digest",
        )
        service.create_subscription(
            db,
            actor=dave,
            event_type="alert.firing",
            channels=["email"],
            delivery_mode="digest",
            correlation_id="sub-dave-digest",
        )
        event = _make_event(db, now=created_at)
        alert_delivery.enqueue_event_notifications(
            db, event, [], title="摘要重试", message="body", kind="trigger", now=created_at
        )
        db.commit()

        def digest_transport(_envelope):
            nonlocal calls
            calls += 1
            if next(outcomes):
                return TransportResult(True, "ok")
            return TransportResult(False, "HTTP 503", True)

        first = run_notification_cycle(db, now=due, digest_transport=digest_transport)
        assert first["digest_failures"] == 1 and calls == 1
        digest = db.query(NotificationDigest).one()
        delivery = _delivery_for(db, event, "email")
        assert digest.status == "failed" and digest.attempts == 1 and digest.last_error == "HTTP 503"
        assert delivery.status == "digesting" and delivery.attempts == 1
        assert delivery.last_error == "HTTP 503"

        early = run_notification_cycle(
            db, now=due + timedelta(seconds=4), digest_transport=digest_transport
        )
        assert early["digests_attempted"] == 0 and calls == 1

        second = run_notification_cycle(
            db, now=due + timedelta(seconds=5), digest_transport=digest_transport
        )
        assert second["digest_failures"] == 1 and calls == 2
        db.refresh(digest)
        db.refresh(delivery)
        assert digest.attempts == 2 and digest.status == "failed"
        assert delivery.status == "digesting" and delivery.attempts == 2

        # Second retry waits 10 seconds (bounded exponential backoff), not immediately.
        still_early = run_notification_cycle(
            db, now=due + timedelta(seconds=14), digest_transport=digest_transport
        )
        assert still_early["digests_attempted"] == 0 and calls == 2

        final = run_notification_cycle(
            db, now=due + timedelta(seconds=15), digest_transport=digest_transport
        )
        assert final["digests_sent"] == 1 and final["digest_failures"] == 0 and calls == 3
        db.refresh(digest)
        db.refresh(delivery)
        assert digest.status == "sent" and digest.attempts == 3 and digest.sent_at == due + timedelta(seconds=15)
        assert delivery.status == "delivered" and delivery.attempts == 3 and delivery.last_error == ""
        attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == delivery.id)
            .order_by(NotificationDeliveryAttempt.attempt_no.asc())
            .all()
        )
        assert [(item.attempt_no, item.status, item.error) for item in attempts] == [
            (1, "failed", "HTTP 503"),
            (2, "failed", "HTTP 503"),
            (3, "delivered", ""),
        ]


def test_build_due_digests_is_idempotent_when_called_directly():
    created_at = datetime(2026, 12, 26, 8, 0)
    due = datetime(2026, 12, 26, 9, 0)
    with SessionLocal() as db:
        erin = _make_user(db, "erin-runtime-digest")
        service.update_preferences(
            db,
            actor=erin,
            changes={
                "timezone": "UTC",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-erin-digest",
        )
        service.create_subscription(
            db,
            actor=erin,
            event_type="alert.firing",
            channels=["email"],
            delivery_mode="digest",
            correlation_id="sub-erin-digest",
        )
        event = _make_event(db, now=created_at)
        alert_delivery.enqueue_event_notifications(
            db, event, [], title="摘要构建", message="body", kind="trigger", now=created_at
        )
        db.commit()

        assert build_due_digests(db, now=datetime(2026, 12, 26, 8, 59)) == []
        built = build_due_digests(db, now=due)
        again = build_due_digests(db, now=due + timedelta(minutes=1))
        assert len(built) == 1 and again == []
        assert built[0].id == db.query(NotificationDigest).one().id
        assert db.query(NotificationDigest).count() == 1
        digest = built[0]
        assert digest.status == "ready" and digest.item_count == 1 and digest.attempts == 0
        delivery = _delivery_for(db, event, "email")
        assert delivery.digest_id == digest.id and delivery.status == "digesting"
        assert db.query(NotificationDeliveryAttempt).count() == 0


def test_two_threads_competing_for_same_delivery_only_one_sends():
    now = datetime(2026, 12, 26, 10, 0)
    with SessionLocal() as db:
        frank = _make_user(db, "frank-runtime-concurrency")
        service.create_subscription(
            db, actor=frank, event_type="alert.firing", channels=["email"], correlation_id="sub-c"
        )
        event = _make_event(db, now=now)
        alert_delivery.enqueue_event_notifications(
            db, event, [], title="并发投递", message="body", kind="trigger", now=now
        )
        db.commit()
        delivery_id = _delivery_for(db, event, "email").id
        event_id = event.id

    barrier = threading.Barrier(2)
    send_lock = threading.Lock()
    calls: list[str] = []
    outcomes: list[list[dict]] = []
    errors: list[BaseException] = []

    def transport(envelope):
        with send_lock:
            calls.append(envelope.dedupe_key)
        time.sleep(0.15)
        return TransportResult(True, "ok")

    def worker() -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            records = process_due_deliveries(session, now=now, transport=transport)
            with send_lock:
                outcomes.append(records)
        except BaseException as exc:  # noqa: BLE001
            with send_lock:
                errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(calls) == 1
    assert sum(len(records) for records in outcomes) == 1
    sent = next(item for records in outcomes for item in records)
    assert sent["delivery_id"] == delivery_id and sent["status"] == "delivered"

    with SessionLocal() as db:
        row = db.get(NotificationDelivery, delivery_id)
        assert row.status == "delivered" and row.attempts == 1 and row.claim_token is None
        attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == delivery_id)
            .all()
        )
        assert len(attempts) == 1
        assert attempts[0].attempt_no == 1 and attempts[0].status == "delivered"
        assert db.query(NotificationDelivery).filter(NotificationDelivery.alert_event_id == event_id).count() == 1


def test_run_notification_cycle_without_db_uses_sessionlocal_and_scheduler_is_leader_only():
    now = datetime(2026, 12, 26, 10, 0)
    with SessionLocal() as db:
        grace = _make_user(db, "grace-runtime-cycle")
        service.create_subscription(
            db, actor=grace, event_type="alert.firing", channels=["inbox"], correlation_id="sub-g"
        )
        event = _make_event(db, now=now)
        alert_delivery.enqueue_event_notifications(
            db, event, [], title="cycle", message="body", kind="trigger", now=now
        )
        db.commit()
        event_id = event.id

    summary = run_notification_cycle(now=now)
    assert summary["checked_at"] == "2026-12-26T10:00:00Z"
    assert summary["deliveries_attempted"] == 1 and summary["deliveries_delivered"] == 1
    assert summary["correlation_id"]
    with SessionLocal() as db:
        event_row = db.get(AlertEvent, event_id)
        assert event_row is not None
        row = _delivery_for(db, event_row, "inbox")
        assert row.status == "delivered" and row.attempts == 1

    root = Path(__file__).resolve().parent.parent
    source = (root / "backend" / "scheduler.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    run_fn = next(
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "_run"
    )
    monitor = next(
        node
        for node in ast.walk(run_fn)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_monitor_with_heartbeat"
    )
    runtime_imports = [
        node
        for node in ast.walk(monitor)
        if isinstance(node, ast.ImportFrom)
        and node.module == "backend.notification_center.runtime"
        and any(alias.name == "run_notification_cycle" for alias in node.names)
    ]
    assert len(runtime_imports) == 1

    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(monitor):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    calls = []
    for node in ast.walk(monitor):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "to_thread"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "run_notification_cycle"
        ):
            calls.append(node)
    assert len(calls) == 1
    call = calls[0]

    leader_guarded = False
    caught_by_loop = False
    current: ast.AST = call
    while current in parents:
        parent = parents[current]
        if isinstance(parent, ast.If) and isinstance(parent.test, ast.Attribute):
            test = parent.test
            if (
                isinstance(test.value, ast.Name)
                and test.value.id == "leader"
                and test.attr == "is_leader"
                and current in parent.body
            ):
                leader_guarded = True
        if isinstance(parent, ast.Try):
            for handler in parent.handlers:
                if handler.type is None or (
                    isinstance(handler.type, ast.Name) and handler.type.id == "Exception"
                ):
                    caught_by_loop = True
        current = parent
    assert leader_guarded, "run_notification_cycle must be guarded by leader.is_leader"
    assert caught_by_loop, "errors must propagate to the existing monitor-loop Exception handler"

    # The cycle is part of the post-monitor maintenance section, after the tick's monitor iteration.
    monitor_iteration_line = next(
        node.lineno
        for node in ast.walk(monitor)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "to_thread"
        and node.args
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "_run_monitor_iteration"
    )
    assert call.lineno > monitor_iteration_line
    assert "await asyncio.to_thread(run_notification_cycle)" in source
    # Local imports keep standby replicas and existing scheduler startup behavior untouched.
    assert "from backend.notification_center.runtime import run_notification_cycle" in source
