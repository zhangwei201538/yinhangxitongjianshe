"""D-74 isolated regressions: canonical rules, durable alert delivery, and secret closure."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

import backend.main  # noqa: F401 - register every ORM table on Base
from backend.core.database import Base
from backend.models.models import AlertEvent, AlertRule, NotificationChannel, NotificationOutbox, ServerAsset, User
from backend.models.obs_collab import ObsAlertRule
from backend.obs_collab.routes import rules as obs_rule_routes
from backend.obs_collab.routes.schemas import RoutingCreate, RuleCreate, RuleEvaluate, RuleUpdate
from backend.secrets_center.expiry_scan import run_secret_expiry_scan
from backend.secrets_center.models import SecretsAsset
from backend.secrets_center.schemas import SecretAssetUpdate, SecretStatus
from backend.secrets_center.service import update_asset
from backend.services import alert_service

NOW = datetime(2026, 12, 24, 0, 0, 0)
pytestmark = pytest.mark.shared_database


@pytest.fixture
def isolated_db(tmp_path):
    path = tmp_path / "round7_qa_alert.db"
    engine = create_engine(
        f"sqlite:///{path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    Base.metadata.create_all(engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = session_local()
    alert_service.clear_pending_alert_state()
    try:
        yield db, session_local
    finally:
        db.close()
        engine.dispose()
        alert_service.clear_pending_alert_state()


@pytest.fixture(autouse=True)
def _fast_retry(monkeypatch):
    monkeypatch.setattr(alert_service, "OUTBOX_RETRY_BASE_SECONDS", 10.0)
    monkeypatch.setattr(alert_service, "OUTBOX_RETRY_MAX_SECONDS", 60.0)
    monkeypatch.setattr(alert_service, "OUTBOX_CLAIM_TIMEOUT_SECONDS", 300.0)


def _request(method: str = "POST", path: str = "/api/v1/obs/rules") -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
            "scheme": "http",
        }
    )


def _user() -> User:
    return User(username="round7-operator", role="operator", is_active=True)


def _channel(db, name: str, channel_type: str = "webhook") -> NotificationChannel:
    row = NotificationChannel(name=name, channel_type=channel_type, config_json="{}", enabled=True)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _asset(db, *, cpu: float = 95.0, group: str = "nodes") -> ServerAsset:
    row = ServerAsset(hostname="round7-node", ip="127.0.0.1", group_name=group, cpu_usage=cpu, status="online")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _legacy_rule(db, channels: list[NotificationChannel], *, group: str = "ALL") -> AlertRule:
    row = AlertRule(
        name="round7-legacy",
        metric="cpu_usage",
        operator=">",
        threshold=80.0,
        severity="warning",
        target_group=group,
        denoise_window_seconds=0,
        for_seconds=0,
        notify_on_resolve=True,
        enabled=True,
        channel_ids=json.dumps([channel.id for channel in channels]),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _create_obs_rule(db, channels: list[str]) -> dict:
    return obs_rule_routes.create_rule(
        RuleCreate(
            name="round7-obs",
            target="GLOBAL",
            metric="cpu_usage",
            operator=">",
            threshold=80.0,
            duration_seconds=0,
            severity="P1",
            enabled=True,
            channels=channels,
        ),
        _request(),
        db,
        _user(),
    )


def _secret(db, *, expires_at: datetime, name: str = "round7-secret") -> SecretsAsset:
    row = SecretsAsset(
        name=name,
        kind="api_secret",
        environment="test",
        owner="tester",
        provider="manual",
        provider_ref=f"round7:{name}",
        version="1",
        fingerprint="",
        status="active",
        labels_json="{}",
        source_table_ref="",
        expires_at=expires_at,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_obs_projection_scheduler_routes_delivery_resolve_and_delete(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    dingtalk = _channel(db, "round7-dingtalk", "dingtalk")
    webhook = _channel(db, "round7-webhook", "webhook")
    created = _create_obs_rule(db, ["钉钉"])
    obs_rule_routes.create_routing_rule(
        RoutingCreate(
            name="round7-route",
            match_severity="P1",
            match_target="ALL",
            channels=["Webhook"],
            dedup_window_seconds=0,
            enabled=True,
        ),
        _request(path="/api/v1/obs/routing-rules"),
        db,
        _user(),
    )
    _asset(db)
    legacy = db.query(AlertRule).one()
    assert legacy.target_group == "ALL"
    assert json.loads(legacy.channel_ids) == [dingtalk.id]

    calls = []

    def fake_transport(channel, title, message):
        calls.append((channel.id, title, message))
        return True, "fake-ok"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    monkeypatch.setattr(alert_service, "utc_now", lambda: NOW)
    events, skipped = alert_service.evaluate_alert_rules(db)
    assert skipped == []
    assert len(events) == 1
    assert {call[0] for call in calls} == {dingtalk.id, webhook.id}
    assert db.query(NotificationOutbox).filter_by(kind="trigger", status="delivered").count() == 2
    assert db.query(ObsAlertRule).one().state == "firing"

    updated = obs_rule_routes.update_rule(
        created["id"],
        RuleUpdate(name="round7-obs-renamed", threshold=100.0),
        _request(method="PUT", path=f"/api/v1/obs/rules/{created['id']}"),
        db,
        _user(),
    )
    assert updated["name"] == "round7-obs-renamed"
    assert db.query(AlertRule).count() == 1
    assert db.query(AlertRule).one().name.endswith("round7-obs-renamed")
    alert_service.evaluate_alert_rules(db)
    event = db.query(AlertEvent).one()
    assert event.status == "resolved"
    assert db.query(NotificationOutbox).filter_by(kind="resolved", status="delivered").count() == 2
    assert len(calls) == 4
    assert sum("[已恢复]" in call[1] for call in calls) == 2

    obs_rule_routes.delete_rule(
        created["id"],
        _request(method="DELETE", path=f"/api/v1/obs/rules/{created['id']}"),
        db,
        _user(),
    )
    assert db.query(ObsAlertRule).count() == 0
    assert db.query(AlertRule).count() == 0


def test_manual_obs_evaluate_dedups_event_and_sends_resolve(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    channel = _channel(db, "round7-manual")
    created = _create_obs_rule(db, ["Webhook"])
    calls = []

    def fake_transport(ch, title, message):
        calls.append((ch.id, title, message))
        return True, "fake-ok"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    for value in (90.0, 95.0):
        result = obs_rule_routes.evaluate_rule(
            created["id"],
            RuleEvaluate(value=value),
            _request(path=f"/api/v1/obs/rules/{created['id']}/evaluate"),
            db,
            _user(),
        )
        assert result["firing"] is True
    assert db.query(AlertEvent).count() == 1
    assert len(calls) == 1

    result = obs_rule_routes.evaluate_rule(
        created["id"],
        RuleEvaluate(value=10.0),
        _request(path=f"/api/v1/obs/rules/{created['id']}/evaluate"),
        db,
        _user(),
    )
    assert result["firing"] is False
    assert db.query(AlertEvent).one().status == "resolved"
    assert len(calls) == 2
    assert calls[-1][0] == channel.id and "[已恢复]" in calls[-1][1]
    assert {(row.kind, row.status) for row in db.query(NotificationOutbox)} == {
        ("trigger", "delivered"),
        ("resolved", "delivered"),
    }


def test_outbox_retries_only_failed_channel_with_persistent_backoff(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    flaky = _channel(db, "round7-flaky")
    stable = _channel(db, "round7-stable")
    _asset(db)
    _legacy_rule(db, [flaky, stable])
    clock = {"now": NOW}
    monkeypatch.setattr(alert_service, "utc_now", lambda: clock["now"])
    calls = []

    def fake_transport(channel, title, message):
        calls.append((channel.id, clock["now"]))
        if channel.id == flaky.id and sum(call[0] == flaky.id for call in calls) < 3:
            return False, "fake-503"
        return True, "fake-ok"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    alert_service.evaluate_alert_rules(db)
    assert [call[0] for call in calls].count(flaky.id) == 1
    assert [call[0] for call in calls].count(stable.id) == 1
    flaky_row = db.query(NotificationOutbox).filter_by(channel_id=flaky.id).one()
    stable_row = db.query(NotificationOutbox).filter_by(channel_id=stable.id).one()
    assert (flaky_row.status, flaky_row.attempts, flaky_row.next_attempt_at) == (
        "pending",
        1,
        NOW + timedelta(seconds=10),
    )
    assert (stable_row.status, stable_row.attempts) == ("delivered", 1)

    clock["now"] = NOW + timedelta(seconds=1)
    alert_service.evaluate_alert_rules(db)
    assert len(calls) == 2
    clock["now"] = NOW + timedelta(seconds=10)
    alert_service.evaluate_alert_rules(db)
    assert [call[0] for call in calls].count(flaky.id) == 2
    assert [call[0] for call in calls].count(stable.id) == 1
    assert flaky_row.next_attempt_at == NOW + timedelta(seconds=30)

    clock["now"] = NOW + timedelta(seconds=30)
    alert_service.evaluate_alert_rules(db)
    assert [call[0] for call in calls].count(flaky.id) == 3
    assert [call[0] for call in calls].count(stable.id) == 1
    assert flaky_row.status == "delivered" and flaky_row.attempts == 3
    clock["now"] = NOW + timedelta(seconds=100)
    alert_service.evaluate_alert_rules(db)
    assert len(calls) == 4


def test_outbox_stops_after_finite_attempts(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    channel = _channel(db, "round7-exhausted")
    _asset(db)
    _legacy_rule(db, [channel])
    clock = {"now": NOW}
    monkeypatch.setattr(alert_service, "utc_now", lambda: clock["now"])
    calls = []

    def fake_transport(ch, title, message):
        calls.append((ch.id, clock["now"]))
        return False, "fake-permanent-outage"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    for offset in (0, 10, 30, 100):
        clock["now"] = NOW + timedelta(seconds=offset)
        alert_service.evaluate_alert_rules(db)
    row = db.query(NotificationOutbox).one()
    assert len(calls) == 3
    assert row.status == "exhausted" and row.attempts == row.max_attempts == 3
    assert row.last_error == "fake-permanent-outage"


def test_concurrent_scheduler_ticks_create_one_active_event_and_delivery(isolated_db, monkeypatch):
    db, session_local = isolated_db
    channel = _channel(db, "round7-concurrent")
    _asset(db)
    _legacy_rule(db, [channel])
    barrier = threading.Barrier(2)
    original_compare = alert_service._compare

    def synchronized_compare(value, operator, threshold):
        result = original_compare(value, operator, threshold)
        if threshold == 80.0:
            barrier.wait(timeout=10)
        return result

    monkeypatch.setattr(alert_service, "_compare", synchronized_compare)
    calls = []

    def fake_transport(ch, title, message):
        calls.append(ch.id)
        return True, "fake-ok"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)

    def tick():
        session = session_local()
        try:
            return alert_service.evaluate_alert_rules(session)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _item: tick(), range(2)))
    assert sum(len(result[0]) for result in results) == 1
    assert db.query(AlertEvent).filter(AlertEvent.status == "firing").count() == 1
    assert db.query(NotificationOutbox).count() == 1
    assert calls == [channel.id]


def test_rule_failure_rolls_back_only_its_savepoint(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    channel = _channel(db, "round7-savepoint")
    asset = _asset(db)
    good = _legacy_rule(db, [channel])
    bad = AlertRule(
        name="round7-bad-rule",
        metric="hostname",
        operator=">",
        threshold=0.0,
        severity="warning",
        target_group="ALL",
        enabled=True,
        channel_ids="[]",
    )
    db.add(bad)
    db.commit()
    monkeypatch.setattr(alert_service, "dispatch_notification", lambda ch, title, message: (True, "fake-ok"))

    events, skipped = alert_service.evaluate_alert_rules(db)

    assert [item["rule_id"] for item in skipped] == [bad.id]
    assert [(item.rule_id, item.asset_id) for item in events] == [(good.id, asset.id)]
    assert db.get(AlertRule, bad.id) is not None
    assert db.get(ServerAsset, asset.id) is not None


def test_secret_expiry_retries_then_extension_closes_old_event(isolated_db, monkeypatch):
    db, _session_local = isolated_db
    channel = _channel(db, "round7-secret-retry")
    asset = _secret(db, expires_at=NOW + timedelta(days=2))
    calls = []

    def fake_transport(ch, title, message):
        calls.append(ch.id)
        return (len(calls) > 1, "fake-retry")

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    first = run_secret_expiry_scan(now=NOW, db=db)
    assert first["alerts_created"] == 1 and first["dispatch_failures"] == 1
    event = db.query(AlertEvent).one()
    outbox = db.query(NotificationOutbox).one()
    assert outbox.status == "pending" and outbox.attempts == 1

    second = run_secret_expiry_scan(now=NOW + timedelta(seconds=10), db=db)
    assert second["alerts_created"] == 0 and second["deduped"] == 1
    assert len(second["retry_dispatches"]) == 1 and second["dispatches"] == []
    assert outbox.status == "delivered" and calls == [channel.id, channel.id]

    update_asset(db, asset.id, SecretAssetUpdate(expires_at=NOW + timedelta(days=60)), actor="tester")
    assert event.status == "resolved" and event.resolved_at is not None
    assert "延期" in event.message
    third = run_secret_expiry_scan(now=NOW + timedelta(seconds=20), db=db)
    assert third["alerts_created"] == 0
    assert db.query(AlertEvent).count() == 1
    assert db.query(AlertEvent).filter(AlertEvent.status == "firing").count() == 0
    assert len(calls) == 2


@pytest.mark.parametrize("status", [SecretStatus.disabled, SecretStatus.revoked])
def test_secret_disable_and_revoke_cancel_pending_old_events(isolated_db, monkeypatch, status):
    db, _session_local = isolated_db
    _channel(db, f"round7-secret-{status.value}")
    asset = _secret(db, expires_at=NOW + timedelta(days=1), name=f"round7-{status.value}")
    calls = []

    def fake_transport(ch, title, message):
        calls.append(ch.id)
        return False, "fake-outage"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_transport)
    run_secret_expiry_scan(now=NOW, db=db)
    event = db.query(AlertEvent).one()
    outbox = db.query(NotificationOutbox).one()
    assert event.status == "firing" and outbox.status == "pending"

    update_asset(db, asset.id, SecretAssetUpdate(status=status), actor="tester")
    assert event.status == "resolved"
    assert outbox.status == "cancelled"
    assert db.query(AlertEvent).filter(AlertEvent.status == "firing").count() == 0
    run_secret_expiry_scan(now=NOW + timedelta(seconds=30), db=db)
    assert len(calls) == 1
