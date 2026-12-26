"""D-88 notification center: API permissions/audit, fan-out, time zones and on-call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.core.correlation import correlation_scope
from backend.core.security import hash_password
from backend.models.models import (
    AlertEvent,
    AuditLog,
    NotificationChannel,
    NotificationOutbox,
    User,
)
from backend.notification_center import models as notification_models  # noqa: F401
from backend.notification_center import service
from backend.notification_center.models import (
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDigest,
    NotificationOncallAgent,
    NotificationPreference,
    NotificationSubscription,
)
from backend.notification_center.router import router as notification_router
from backend.notification_center.runtime import (
    TransportResult,
    process_due_deliveries,
)
from backend.services import alert_delivery
from backend.services.audit_service import verify_audit_chain

PASSWORD = "Notify-Api-Test-123!"


def _seed_users(session_local) -> None:
    with session_local() as db:
        for username, role in (
            ("admin", "admin"),
            ("alice", "operator"),
            ("bob", "operator"),
            ("carol", "operator"),
            ("viewer", "viewer"),
        ):
            if db.query(User).filter(User.username == username).first() is not None:
                continue
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(PASSWORD),
                    full_name=username,
                    role=role,
                    is_active=True,
                )
            )
        db.commit()


def _login(app_obj, username: str) -> TestClient:
    client = TestClient(app_obj)
    response = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})
    return client


@pytest.fixture
def api(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(notification_router)
    _seed_users(session_local)
    return app_obj, session_local


def _make_user(db, username: str, role: str = "operator") -> User:
    row = User(
        username=username,
        password_hash=hash_password(PASSWORD),
        full_name=username,
        role=role,
        is_active=True,
    )
    db.add(row)
    db.commit()
    return row


def _make_event(db, *, now: datetime, severity: str = "warning", status: str = "firing") -> AlertEvent:
    event = AlertEvent(
        rule_id=None,
        rule_name=f"notify-rule-{now.timestamp()}",
        hostname="notify-node-1",
        severity=severity,
        metric="cpu_usage",
        current_value=95.0,
        threshold=90.0,
        message="通知中心测试事件",
        status=status,
        dispatch_status="",
        fired_at=now,
    )
    db.add(event)
    db.commit()
    return event


def _make_channel(db) -> NotificationChannel:
    channel = NotificationChannel(
        name="legacy-ops-webhook",
        channel_type="webhook",
        config_json="{}",
        enabled=True,
    )
    db.add(channel)
    db.commit()
    return channel


# ---------------------------------------------------------------------------
# API CRUD, ownership, admin override, audit and DTO hygiene
# ---------------------------------------------------------------------------


def test_subscription_crud_ownership_admin_override_audit_and_dto(api):
    app_obj, session_local = api
    with _login(app_obj, "alice") as alice, _login(app_obj, "admin") as admin, _login(
        app_obj, "viewer"
    ) as viewer:
        created = alice.post(
            "/api/v1/notifications/subscriptions",
            json={
                "event_type": "alert.firing",
                "min_severity": "warning",
                "channels": ["inbox", "email"],
                "delivery_mode": "immediate",
            },
            headers={"X-Correlation-ID": "corr-sub-alice-create"},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        alice_id = body["id"]
        assert body["schema_version"] == "1.0"
        assert body["correlation_id"] == "corr-sub-alice-create"
        assert body["username"] == "alice"
        assert body["channels"] == ["inbox", "email"]
        assert body["created_by"] == "alice"
        assert "claim_token" not in created.text and "password" not in created.text

        duplicate = alice.post(
            "/api/v1/notifications/subscriptions",
            json={"event_type": "alert.firing", "channels": ["inbox"]},
        )
        assert duplicate.status_code == 409, duplicate.text

        foreign = alice.post(
            "/api/v1/notifications/subscriptions",
            json={"username": "bob", "event_type": "alert.firing", "channels": ["inbox"]},
            headers={"X-Correlation-ID": "corr-forbidden-create"},
        )
        assert foreign.status_code == 403, foreign.text

        admin_created = admin.post(
            "/api/v1/notifications/subscriptions",
            json={
                "username": "bob",
                "event_type": "alert.resolved",
                "channels": ["inbox"],
                "delivery_mode": "digest",
            },
            headers={"X-Correlation-ID": "corr-sub-admin-create"},
        )
        assert admin_created.status_code == 201, admin_created.text
        bob_id = admin_created.json()["id"]
        assert admin_created.json()["created_by"] == "admin"
        assert admin_created.json()["username"] == "bob"

        assert alice.put(
            f"/api/v1/notifications/subscriptions/{bob_id}", json={"enabled": False}
        ).status_code == 403
        assert alice.delete(f"/api/v1/notifications/subscriptions/{bob_id}").status_code == 403
        assert alice.get("/api/v1/notifications/subscriptions?username=bob").status_code == 403

        own_list = alice.get("/api/v1/notifications/subscriptions")
        assert own_list.status_code == 200, own_list.text
        assert own_list.json()["total"] == 1
        assert {item["username"] for item in own_list.json()["items"]} == {"alice"}
        admin_list = admin.get("/api/v1/notifications/subscriptions")
        assert admin_list.json()["total"] == 2
        filtered = admin.get("/api/v1/notifications/subscriptions?username=bob")
        assert filtered.json()["total"] == 1 and filtered.json()["items"][0]["id"] == bob_id

        updated = alice.put(
            f"/api/v1/notifications/subscriptions/{alice_id}",
            json={"channels": ["dingtalk", "webhook"], "delivery_mode": "digest", "enabled": False},
            headers={"X-Correlation-ID": "corr-sub-alice-update"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["channels"] == ["dingtalk", "webhook"]
        assert updated.json()["delivery_mode"] == "digest"
        assert updated.json()["enabled"] is False

        bad_channel = alice.put(
            f"/api/v1/notifications/subscriptions/{alice_id}", json={"channels": ["slack"]}
        )
        assert bad_channel.status_code == 422, bad_channel.text
        extra_field = alice.put(
            f"/api/v1/notifications/subscriptions/{alice_id}",
            json={"password": "must-not-be-accepted"},
        )
        assert extra_field.status_code == 422, extra_field.text

        admin_updated = admin.put(
            f"/api/v1/notifications/subscriptions/{bob_id}",
            json={"enabled": True},
            headers={"X-Correlation-ID": "corr-sub-admin-update"},
        )
        assert admin_updated.status_code == 200, admin_updated.text
        admin_deleted = admin.delete(
            f"/api/v1/notifications/subscriptions/{bob_id}",
            headers={"X-Correlation-ID": "corr-sub-admin-delete"},
        )
        assert admin_deleted.status_code == 200, admin_deleted.text

        viewer_write = viewer.post(
            "/api/v1/notifications/subscriptions",
            json={"event_type": "alert.firing", "channels": ["inbox"]},
        )
        assert viewer_write.status_code == 403, viewer_write.text

        alice_deleted = alice.delete(
            f"/api/v1/notifications/subscriptions/{alice_id}",
            headers={"X-Correlation-ID": "corr-sub-alice-delete"},
        )
        assert alice_deleted.status_code == 200, alice_deleted.text
        assert alice.get("/api/v1/notifications/subscriptions").json()["total"] == 0

    with session_local() as db:
        logs = db.query(AuditLog).filter(AuditLog.module == "NOTIFICATIONS").all()
        by_action: dict[str, list[AuditLog]] = {}
        for log in logs:
            by_action.setdefault(log.action, []).append(log)
            assert log.correlation_id, "every management write must persist a correlation_id"
        assert len(by_action["SUBSCRIPTION_CREATE"]) == 2
        assert any(
            row.correlation_id == "corr-sub-alice-create" and "alice" in row.detail
            for row in by_action["SUBSCRIPTION_CREATE"]
        )
        assert any(
            row.correlation_id == "corr-sub-admin-update"
            for row in by_action["SUBSCRIPTION_UPDATE"]
        )
        assert any(
            row.correlation_id == "corr-sub-admin-delete"
            for row in by_action["SUBSCRIPTION_DELETE"]
        )
        assert any(
            row.correlation_id == "corr-sub-alice-delete"
            for row in by_action["SUBSCRIPTION_DELETE"]
        )
        assert all("must-not-be-accepted" not in (row.detail or "") for row in logs)
        assert verify_audit_chain(db)["ok"] is True
        assert db.query(NotificationSubscription).count() == 0


def test_preferences_current_user_validation_and_audit(api):
    app_obj, session_local = api
    with _login(app_obj, "alice") as alice, _login(app_obj, "admin") as admin:
        default = alice.get("/api/v1/notifications/preferences")
        assert default.status_code == 200, default.text
        assert default.json()["id"] is None
        assert default.json()["timezone"] == "UTC"
        assert default.json()["dnd_enabled"] is False
        assert default.json()["digest_enabled"] is True
        assert default.json()["schema_version"] == "1.0"

        saved = alice.put(
            "/api/v1/notifications/preferences",
            json={
                "timezone": "Asia/Shanghai",
                "dnd_enabled": True,
                "dnd_start": "22:00",
                "dnd_end": "07:00",
                "digest_enabled": True,
                "digest_frequency": "daily",
                "digest_hour": 8,
                "digest_minute": 30,
            },
            headers={"X-Correlation-ID": "corr-pref-alice"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["timezone"] == "Asia/Shanghai"
        assert saved.json()["dnd_start"] == "22:00" and saved.json()["dnd_end"] == "07:00"
        assert saved.json()["digest_hour"] == 8 and saved.json()["digest_minute"] == 30
        assert saved.json()["correlation_id"] == "corr-pref-alice"

        for bad in (
            {"timezone": "Mars/Olympus"},
            {"dnd_start": "25:00"},
            {"dnd_start": "08:00", "dnd_end": "08:00"},
            {"digest_frequency": "monthly"},
            {"digest_hour": 24},
            {"username": "alice", "timezone": "UTC"},
        ):
            response = alice.put("/api/v1/notifications/preferences", json=bad)
            assert response.status_code == 422, (bad, response.text)

        admin_saved = admin.put(
            "/api/v1/notifications/preferences",
            json={"timezone": "UTC", "dnd_enabled": False},
            headers={"X-Correlation-ID": "corr-pref-admin"},
        )
        assert admin_saved.status_code == 200, admin_saved.text
        after = alice.get("/api/v1/notifications/preferences").json()
        assert after["timezone"] == "Asia/Shanghai" and after["dnd_enabled"] is True

    with session_local() as db:
        rows = {
            row.username: row
            for row in db.query(NotificationPreference).all()
        }
        assert rows["alice"].digest_hour == 8 and rows["admin"].timezone == "UTC"
        logs = (
            db.query(AuditLog)
            .filter(AuditLog.module == "NOTIFICATIONS", AuditLog.action == "PREFERENCE_UPDATE")
            .all()
        )
        assert {log.correlation_id for log in logs} == {"corr-pref-alice", "corr-pref-admin"}


def test_oncall_crud_admin_only_visibility_and_audit(api):
    app_obj, session_local = api
    with _login(app_obj, "admin") as admin, _login(app_obj, "alice") as alice, _login(
        app_obj, "bob"
    ) as bob, _login(app_obj, "carol") as carol:
        payload = {
            "principal_username": "alice",
            "agent_username": "bob",
            "starts_at": "2026-12-26T00:00:00+00:00",
            "ends_at": "2026-12-26T02:00:00+00:00",
        }
        assert alice.post("/api/v1/notifications/on-call", json=payload).status_code == 403

        created = admin.post(
            "/api/v1/notifications/on-call",
            json=payload,
            headers={"X-Correlation-ID": "corr-oncall-create"},
        )
        assert created.status_code == 201, created.text
        oncall_id = created.json()["id"]
        assert created.json()["starts_at"] == "2026-12-26T00:00:00Z"
        assert created.json()["ends_at"] == "2026-12-26T02:00:00Z"
        assert created.json()["created_by"] == "admin"

        assert alice.get("/api/v1/notifications/on-call").json()["total"] == 1
        assert bob.get("/api/v1/notifications/on-call").json()["total"] == 1
        assert carol.get("/api/v1/notifications/on-call").json()["total"] == 0
        assert admin.get("/api/v1/notifications/on-call").json()["total"] == 1
        assert alice.get("/api/v1/notifications/on-call").json()["items"][0]["id"] == oncall_id

        bad_window = admin.post(
            "/api/v1/notifications/on-call",
            json={**payload, "ends_at": "2026-12-25T23:59:00+00:00"},
        )
        assert bad_window.status_code == 422, bad_window.text

        updated = admin.put(
            f"/api/v1/notifications/on-call/{oncall_id}",
            json={"enabled": False, "ends_at": "2026-12-26T03:00:00Z"},
            headers={"X-Correlation-ID": "corr-oncall-update"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["enabled"] is False
        assert updated.json()["ends_at"] == "2026-12-26T03:00:00Z"
        assert bob.get("/api/v1/notifications/on-call").json()["total"] == 1
        assert bob.put(f"/api/v1/notifications/on-call/{oncall_id}", json={"enabled": True}).status_code == 403

        deleted = admin.delete(
            f"/api/v1/notifications/on-call/{oncall_id}",
            headers={"X-Correlation-ID": "corr-oncall-delete"},
        )
        assert deleted.status_code == 200, deleted.text
        assert admin.get("/api/v1/notifications/on-call").json()["total"] == 0

    with session_local() as db:
        assert db.query(NotificationOncallAgent).count() == 0
        logs = (
            db.query(AuditLog)
            .filter(AuditLog.module == "NOTIFICATIONS", AuditLog.action.like("ONCALL_%"))
            .all()
        )
        assert {(log.action, log.correlation_id) for log in logs} == {
            ("ONCALL_CREATE", "corr-oncall-create"),
            ("ONCALL_UPDATE", "corr-oncall-update"),
            ("ONCALL_DELETE", "corr-oncall-delete"),
        }


def test_delivery_digest_lists_visibility_and_maintenance_run_api(api):
    app_obj, session_local = api
    created_at = datetime(2026, 12, 26, 8, 0)
    with session_local() as db:
        alice = db.query(User).filter(User.username == "alice").one()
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
            correlation_id="corr-api-pref",
        )
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.firing",
            channels=["inbox"],
            delivery_mode="digest",
            correlation_id="corr-api-sub",
        )
        event = _make_event(db, now=created_at)
        with correlation_scope("corr-api-sub"):
            alert_delivery.enqueue_event_notifications(
                db, event, [], title="API 摘要", message="正文", kind="trigger", now=created_at
            )
        db.commit()
        delivery_id = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.alert_event_id == event.id)
            .one()
            .id
        )

    with _login(app_obj, "alice") as alice, _login(app_obj, "bob") as bob, _login(
        app_obj, "admin"
    ) as admin:
        own = alice.get("/api/v1/notifications/deliveries")
        assert own.status_code == 200, own.text
        assert own.json()["total"] == 1
        item = own.json()["items"][0]
        assert item["id"] == delivery_id and item["recipient"] == "alice"
        assert item["status"] == "digesting" and item["correlation_id"] == "corr-api-sub"
        assert "claim_token" not in own.text
        assert bob.get("/api/v1/notifications/deliveries").json()["total"] == 0
        assert alice.get("/api/v1/notifications/deliveries?recipient=bob").status_code == 403
        assert admin.get("/api/v1/notifications/deliveries").json()["total"] == 1
        assert alice.get(f"/api/v1/notifications/deliveries/{delivery_id}/attempts").json()["total"] == 0

        forbidden_run = alice.post(
            "/api/v1/notifications/digests/run", json={"now": "2026-12-26T09:00:00Z"}
        )
        assert forbidden_run.status_code == 403, forbidden_run.text
        assert db_query_count(session_local, NotificationDigest) == 0

        run = admin.post(
            "/api/v1/notifications/digests/run",
            json={"now": "2026-12-26T09:00:00Z"},
            headers={"X-Correlation-ID": "corr-digest-run-api"},
        )
        assert run.status_code == 200, run.text
        summary = run.json()
        assert summary["schema_version"] == "1.0"
        assert summary["correlation_id"] == "corr-digest-run-api"
        assert summary["checked_at"] == "2026-12-26T09:00:00Z"
        assert summary["digests_generated"] == 1 and summary["digests_sent"] == 1
        assert summary["digests_attempted"] == 1 and summary["digest_failures"] == 0

        own_digests = alice.get("/api/v1/notifications/digests")
        assert own_digests.status_code == 200, own_digests.text
        assert own_digests.json()["total"] == 1
        digest = own_digests.json()["items"][0]
        assert digest["status"] == "sent" and digest["username"] == "alice"
        assert digest["item_count"] == 1 and digest["sent_at"] == "2026-12-26T09:00:00Z"
        assert "claim_token" not in own_digests.text
        assert bob.get("/api/v1/notifications/digests").json()["total"] == 0
        assert alice.get("/api/v1/notifications/digests?username=bob").status_code == 403
        assert admin.get("/api/v1/notifications/digests").json()["total"] == 1

        delivered = alice.get("/api/v1/notifications/deliveries?status=delivered").json()
        assert delivered["total"] == 1 and delivered["items"][0]["digest_id"] == digest["id"]
        assert delivered["items"][0]["attempts"] == 1
        assert delivered["items"][0]["delivered_at"] == "2026-12-26T09:00:00Z"
        attempts = alice.get(f"/api/v1/notifications/deliveries/{delivery_id}/attempts").json()
        assert attempts["total"] == 1
        assert attempts["items"][0]["status"] == "delivered"
        assert attempts["items"][0]["attempt_no"] == 1
        assert bob.get(f"/api/v1/notifications/deliveries/{delivery_id}/attempts").status_code == 403

    with session_local() as db:
        logs = (
            db.query(AuditLog)
            .filter(AuditLog.module == "NOTIFICATIONS", AuditLog.action == "DIGEST_RUN")
            .all()
        )
        assert len(logs) == 1
        assert logs[0].correlation_id == "corr-digest-run-api"
        assert "generated=1" in logs[0].detail


def db_query_count(session_local, model) -> int:
    with session_local() as db:
        return db.query(model).count()


# ---------------------------------------------------------------------------
# Alert outbox compatibility, fan-out dedupe, recovery kind and hook isolation
# ---------------------------------------------------------------------------


def test_alert_fanout_preserves_outbox_dedupe_source_and_resolved_kind():
    from backend.core.database import SessionLocal

    now = datetime(2026, 12, 26, 8, 0, 0)
    with SessionLocal() as db:
        alice = _make_user(db, "alice-fanout")
        channel = _make_channel(db)
        event = _make_event(db, now=now)
        event.dispatch_status = "已分发: legacy-status"
        db.commit()
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.firing",
            min_severity="warning",
            channels=["webhook", "email", "inbox"],
            delivery_mode="immediate",
            correlation_id="sub-exact",
        )
        service.create_subscription(
            db,
            actor=alice,
            event_type="*",
            min_severity="info",
            channels=["inbox"],
            delivery_mode="immediate",
            correlation_id="sub-wildcard",
        )
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.resolved",
            min_severity="info",
            channels=["inbox", "email"],
            delivery_mode="immediate",
            correlation_id="sub-resolved",
        )
        assert service.normalize_channels(["Inbox", "email", "inbox"]) == ["inbox", "email"]
        with correlation_scope("corr-alert-trigger"):
            created = alert_delivery.enqueue_event_notifications(
                db,
                event,
                [channel],
                title="[告警] fanout",
                message="CPU 95%",
                kind="trigger",
                now=now,
            )
        assert created == 1
        db.commit()

        outbox_trigger = (
            db.query(NotificationOutbox)
            .filter(NotificationOutbox.event_id == event.id, NotificationOutbox.kind == "trigger")
            .one()
        )
        deliveries = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.alert_event_id == event.id)
            .order_by(NotificationDelivery.channel.asc())
            .all()
        )
        assert [row.channel for row in deliveries] == ["email", "inbox", "webhook"]
        for row in deliveries:
            assert row.event_type == "alert.firing"
            assert row.severity == "warning"
            assert row.recipient == "alice-fanout"
            assert row.status == "pending" and row.delivery_mode == "immediate"
            assert row.correlation_id == "corr-alert-trigger"
            assert row.attempts == 0
        by_channel = {row.channel: row for row in deliveries}
        assert by_channel["webhook"].source_outbox_id == outbox_trigger.id
        assert by_channel["email"].source_outbox_id is None
        assert by_channel["inbox"].source_outbox_id is None
        assert len({row.dedupe_key for row in deliveries}) == 3
        assert service.delivery_principal(by_channel["inbox"]) == "alice-fanout"
        dto = service.serialize_delivery(by_channel["inbox"], "dto-cid")
        assert dto["schema_version"] == "1.0" and dto["principal_username"] == "alice-fanout"
        assert "claim_token" not in dto

        # Replay is idempotent for both legacy outbox and notification-center deliveries.
        replay = alert_delivery.enqueue_event_notifications(
            db,
            event,
            [channel],
            title="[告警] fanout",
            message="CPU 95%",
            kind="trigger",
            now=now,
        )
        assert replay == 0
        db.commit()
        assert (
            db.query(NotificationDelivery).filter(NotificationDelivery.alert_event_id == event.id).count()
            == 3
        )
        assert (
            db.query(NotificationOutbox).filter(NotificationOutbox.event_id == event.id).count() == 1
        )

        resolved_at = now + timedelta(minutes=5)
        with correlation_scope("corr-alert-resolved"):
            resolved_created = alert_delivery.enqueue_event_notifications(
                db,
                event,
                [channel],
                title="[已恢复] fanout",
                message="CPU normalized",
                kind="resolved",
                now=resolved_at,
            )
        assert resolved_created == 1
        db.commit()
        outbox_rows = (
            db.query(NotificationOutbox)
            .filter(NotificationOutbox.event_id == event.id)
            .order_by(NotificationOutbox.id.asc())
            .all()
        )
        assert [row.kind for row in outbox_rows] == ["trigger", "resolved"]
        all_deliveries = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.alert_event_id == event.id)
            .all()
        )
        assert len(all_deliveries) == 5
        resolved_rows = [row for row in all_deliveries if row.event_type == "alert.resolved"]
        assert sorted(row.channel for row in resolved_rows) == ["email", "inbox"]
        assert all(row.correlation_id == "corr-alert-resolved" for row in resolved_rows)
        trigger_rows = [row for row in all_deliveries if row.event_type == "alert.firing"]
        assert len(trigger_rows) == 3
        assert all(row.correlation_id == "corr-alert-trigger" for row in trigger_rows)
        assert all(row.digest_id is None for row in all_deliveries)

        with pytest.raises(ValueError):
            alert_delivery.enqueue_event_notifications(
                db, event, [channel], title="x", message="y", kind="unknown", now=now
            )


def test_fanout_failure_is_swallowed_and_never_changes_legacy_enqueue(monkeypatch):
    from backend.core.database import SessionLocal

    now = datetime(2026, 12, 26, 8, 0, 0)

    def _boom(*args, **kwargs):
        raise RuntimeError("notification center unavailable")

    monkeypatch.setattr(service, "fanout_alert_event", _boom)
    with SessionLocal() as db:
        alice = _make_user(db, "alice-hook-isolation")
        channel = _make_channel(db)
        event = _make_event(db, now=now)
        event.dispatch_status = "已分发: legacy-status"
        db.commit()
        service.create_subscription(
            db, actor=alice, event_type="alert.firing", channels=["inbox"], correlation_id="sub-x"
        )
        created = alert_delivery.enqueue_event_notifications(
            db, event, [channel], title="legacy title", message="legacy body", kind="trigger", now=now
        )
        assert created == 1
        db.commit()
        assert (
            db.query(NotificationOutbox).filter(NotificationOutbox.event_id == event.id).count() == 1
        )
        assert (
            db.query(NotificationDelivery).filter(NotificationDelivery.alert_event_id == event.id).count()
            == 0
        )
        assert event.dispatch_status == "已分发: legacy-status"


# ---------------------------------------------------------------------------
# Time zones, cross-midnight DND and delivery timing
# ---------------------------------------------------------------------------


def test_dnd_cross_midnight_timezone_and_dst_helpers():
    shanghai = service.default_preference("alice")
    shanghai.timezone = "Asia/Shanghai"
    shanghai.dnd_enabled = True
    shanghai.dnd_start = "22:00"
    shanghai.dnd_end = "07:00"
    shanghai.digest_enabled = False

    assert service.in_dnd(shanghai, datetime(2026, 12, 26, 14, 0, tzinfo=UTC)) is True
    assert service.in_dnd(shanghai, datetime(2026, 12, 26, 15, 0)) is True
    assert service.in_dnd(shanghai, datetime(2026, 12, 26, 22, 30)) is True
    assert service.in_dnd(shanghai, datetime(2026, 12, 26, 23, 0)) is False
    assert service.in_dnd(shanghai, datetime(2026, 12, 26, 5, 0)) is False
    assert service.dnd_end_utc(shanghai, datetime(2026, 12, 26, 15, 0)) == datetime(2026, 12, 26, 23, 0)
    assert service.dnd_end_utc(shanghai, datetime(2026, 12, 26, 22, 30)) == datetime(2026, 12, 26, 23, 0)

    new_york = service.default_preference("bob")
    new_york.timezone = "America/New_York"
    new_york.dnd_enabled = True
    new_york.dnd_start = "22:00"
    new_york.dnd_end = "07:00"
    # 2026-07-01 03:00 UTC is 2026-06-30 23:00 EDT (UTC-4), inside DND.
    dst_now = datetime(2026, 7, 1, 3, 0)
    assert service.in_dnd(new_york, dst_now) is True
    assert service.dnd_end_utc(new_york, dst_now) == datetime(2026, 7, 1, 11, 0)
    # 15:00 UTC is 10:00 EST in winter, outside the window.
    assert service.in_dnd(new_york, datetime(2026, 12, 26, 15, 0)) is False

    daily = service.default_preference("carol")
    daily.timezone = "Asia/Shanghai"
    daily.digest_hour = 9
    daily.digest_minute = 0
    start, end = service.digest_window_for(daily, datetime(2026, 12, 26, 0, 30))
    assert end == datetime(2026, 12, 25, 1, 0)
    assert start == datetime(2026, 12, 24, 1, 0)
    start2, end2 = service.digest_window_for(daily, datetime(2026, 12, 26, 1, 0))
    assert end2 == datetime(2026, 12, 26, 1, 0) and start2 == datetime(2026, 12, 25, 1, 0)


def test_fanout_during_dnd_defers_immediate_and_reroutes_to_digest_when_enabled():
    from backend.core.database import SessionLocal

    now = datetime(2026, 12, 26, 15, 0)  # 23:00 in Asia/Shanghai
    dnd_end = datetime(2026, 12, 26, 23, 0)  # 07:00 next local day
    with SessionLocal() as db:
        alice = _make_user(db, "alice-dnd")
        bob = _make_user(db, "bob-dnd-digest")
        service.update_preferences(
            db,
            actor=alice,
            changes={
                "timezone": "Asia/Shanghai",
                "dnd_enabled": True,
                "dnd_start": "22:00",
                "dnd_end": "07:00",
                "digest_enabled": False,
            },
            correlation_id="pref-alice",
        )
        service.update_preferences(
            db,
            actor=bob,
            changes={
                "timezone": "Asia/Shanghai",
                "dnd_enabled": True,
                "dnd_start": "22:00",
                "dnd_end": "07:00",
                "digest_enabled": True,
                "digest_hour": 9,
                "digest_minute": 0,
            },
            correlation_id="pref-bob",
        )
        service.create_subscription(
            db, actor=alice, event_type="alert.firing", channels=["inbox"], correlation_id="sub-a"
        )
        service.create_subscription(
            db, actor=bob, event_type="alert.firing", channels=["inbox"], correlation_id="sub-b"
        )
        event1 = _make_event(db, now=now)
        event2 = _make_event(db, now=now)
        alert_delivery.enqueue_event_notifications(
            db, event1, [], title="dnd immediate", message="m1", kind="trigger", now=now
        )
        alert_delivery.enqueue_event_notifications(
            db, event2, [], title="dnd digest", message="m2", kind="trigger", now=now
        )
        db.commit()

        a_row = (
            db.query(NotificationDelivery)
            .filter(
                NotificationDelivery.alert_event_id == event1.id,
                NotificationDelivery.recipient == "alice-dnd",
            )
            .one()
        )
        assert a_row.status == "pending" and a_row.delivery_mode == "immediate"
        assert a_row.next_attempt_at == dnd_end
        assert process_due_deliveries(db, now=now) == []
        db.refresh(a_row)
        assert a_row.attempts == 0 and a_row.delivered_at is None

        b_row = (
            db.query(NotificationDelivery)
            .filter(
                NotificationDelivery.alert_event_id == event2.id,
                NotificationDelivery.recipient == "bob-dnd-digest",
            )
            .one()
        )
        assert b_row.status == "digesting" and b_row.delivery_mode == "digest"
        assert process_due_deliveries(db, now=now) == []
        db.refresh(b_row)
        assert b_row.attempts == 0

        # At the DND end boundary the deferred immediate inbox item is delivered locally.
        records = process_due_deliveries(db, now=dnd_end)
        assert any(item["delivery_id"] == a_row.id and item["status"] == "delivered" for item in records)
        db.refresh(a_row)
        assert a_row.status == "delivered" and a_row.delivered_at == dnd_end and a_row.attempts == 1
        attempts = (
            db.query(NotificationDeliveryAttempt)
            .filter(NotificationDeliveryAttempt.delivery_id == a_row.id)
            .all()
        )
        assert len(attempts) == 1 and attempts[0].status == "delivered"
        db.refresh(b_row)
        assert b_row.status == "digesting" and b_row.attempts == 0


# ---------------------------------------------------------------------------
# On-call routing preserves the principal and falls back after the window
# ---------------------------------------------------------------------------


def test_oncall_routes_to_active_agent_with_principal_traceability_and_expires():
    from backend.core.database import SessionLocal

    now = datetime(2026, 12, 26, 10, 0)
    with SessionLocal() as db:
        admin = _make_user(db, "admin-oncall", role="admin")
        alice = _make_user(db, "alice-oncall")
        _make_user(db, "bob-oncall")
        sweep = service.create_oncall(
            db,
            actor=admin,
            principal_username="alice-oncall",
            agent_username="bob-oncall",
            starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
            enabled=True,
            correlation_id="oncall-create",
        )
        assert sweep.id is not None
        service.create_subscription(
            db,
            actor=alice,
            event_type="alert.firing",
            channels=["email", "inbox"],
            delivery_mode="immediate",
            correlation_id="sub-oncall",
        )
        event1 = _make_event(db, now=now)
        alert_delivery.enqueue_event_notifications(
            db, event1, [], title="oncall route", message="body", kind="trigger", now=now
        )
        db.commit()
        rows = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.alert_event_id == event1.id)
            .order_by(NotificationDelivery.channel.asc())
            .all()
        )
        assert len(rows) == 2
        assert {row.recipient for row in rows} == {"bob-oncall"}
        for row in rows:
            dto = service.serialize_delivery(row, "cid-oncall")
            assert dto["recipient"] == "bob-oncall"
            assert dto["principal_username"] == "alice-oncall"
            assert dto["on_call_routed"] is True
            assert "alice-oncall" in row.dedupe_key and "bob-oncall" not in row.dedupe_key

        seen = []

        def transport(envelope):
            seen.append(envelope)
            return TransportResult(True, "accepted")

        records = process_due_deliveries(db, now=now, transport=transport)
        assert len(records) == 2 and all(item["status"] == "delivered" for item in records)
        assert len(seen) == 1
        assert seen[0].channel == "email" and seen[0].recipient == "bob-oncall"
        assert seen[0].principal_username == "alice-oncall"
        assert service.active_oncall_agent(db, "alice-oncall", now + timedelta(hours=1)) is None

        # A replay inside the window must not create a second logical notification.
        replay = alert_delivery.enqueue_event_notifications(
            db, event1, [], title="oncall route", message="body", kind="trigger", now=now
        )
        db.commit()
        assert replay == 0
        assert (
            db.query(NotificationDelivery).filter(NotificationDelivery.alert_event_id == event1.id).count()
            == 2
        )

        # After the window the delivery falls back to the principal.
        after = now + timedelta(hours=3)
        event2 = _make_event(db, now=after)
        alert_delivery.enqueue_event_notifications(
            db, event2, [], title="fallback", message="body2", kind="trigger", now=after
        )
        db.commit()
        fallback = (
            db.query(NotificationDelivery)
            .filter(NotificationDelivery.alert_event_id == event2.id)
            .all()
        )
        assert len(fallback) == 2
        for row in fallback:
            dto = service.serialize_delivery(row, "cid-fallback")
            assert dto["recipient"] == "alice-oncall"
            assert dto["principal_username"] == "alice-oncall"
            assert dto["on_call_routed"] is False
        assert sweep.id is not None
