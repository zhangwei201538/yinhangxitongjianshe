from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import AlertEvent, AlertRule, ServerAsset
from backend.services.alert_service import clear_pending_alert_state, evaluate_alert_rules


def _naive_utc(base: datetime) -> datetime:
    return base.replace(tzinfo=None)


def _for_pair(events, rule_id: int, asset_id: int):
    return [e for e in events if e.rule_id == rule_id and e.asset_id == asset_id]


def test_alert_rule_for_seconds_waits_and_resets_on_recovery(monkeypatch):
    clear_pending_alert_state()
    t0 = datetime(2026, 12, 5, 0, 0, 0, tzinfo=timezone.utc)
    clock = {"now": _naive_utc(t0)}
    monkeypatch.setattr("backend.services.alert_service.utc_now", lambda: clock["now"])

    db = SessionLocal()
    try:
        asset = ServerAsset(
            hostname="for-dur-host-01",
            ip="10.99.0.10",
            status="online",
            cpu_usage=95.0,
        )
        rule = AlertRule(
            name="for-dur-cpu-high",
            metric="cpu_usage",
            operator=">=",
            threshold=90.0,
            severity="warning",
            target_group="ALL",
            denoise_window_seconds=180,
            for_seconds=30,
            enabled=True,
            channel_ids="[]",
        )
        db.add_all([asset, rule])
        db.commit()
        db.refresh(asset)
        db.refresh(rule)

        # t=0s: initial breach -> pending, should not fire
        events, skipped = evaluate_alert_rules(db)
        assert not skipped
        assert _for_pair(events, rule.id, asset.id) == []

        # t=20s: still under 30s -> should not fire
        clock["now"] = _naive_utc(t0 + timedelta(seconds=20))
        events, _ = evaluate_alert_rules(db)
        assert _for_pair(events, rule.id, asset.id) == []

        # t=25s: drops below threshold -> pending state resets
        asset.cpu_usage = 50.0
        db.commit()
        clock["now"] = _naive_utc(t0 + timedelta(seconds=25))
        events, _ = evaluate_alert_rules(db)
        assert _for_pair(events, rule.id, asset.id) == []

        # t=35s: breaches again -> timer restarts from t=35s (not t=0s!)
        asset.cpu_usage = 96.0
        db.commit()
        clock["now"] = _naive_utc(t0 + timedelta(seconds=35))
        events, _ = evaluate_alert_rules(db)
        assert _for_pair(events, rule.id, asset.id) == []

        # t=64s (29s elapsed since t=35s) -> still not fired
        clock["now"] = _naive_utc(t0 + timedelta(seconds=64))
        events, _ = evaluate_alert_rules(db)
        assert _for_pair(events, rule.id, asset.id) == []

        # t=65s (30s elapsed since t=35s) -> fires!
        clock["now"] = _naive_utc(t0 + timedelta(seconds=65))
        events, _ = evaluate_alert_rules(db)
        assert len(_for_pair(events, rule.id, asset.id)) == 1
        assert (
            db.query(AlertEvent)
            .filter(AlertEvent.rule_id == rule.id, AlertEvent.asset_id == asset.id)
            .count()
            == 1
        )
    finally:
        clear_pending_alert_state()
        db.close()


def test_alert_rule_for_seconds_api_crud_and_null_guard():
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        created = client.post(
            "/api/v1/alerts/rules",
            json={
                "name": "api-for-seconds-rule",
                "metric": "mem_usage",
                "operator": ">=",
                "threshold": 85.0,
                "severity": "warning",
                "for_seconds": 45,
            },
            headers=headers,
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["for_seconds"] == 45

        updated = client.put(
            f"/api/v1/alerts/rules/{body['id']}",
            json={"for_seconds": 90},
            headers=headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["for_seconds"] == 90

        null_rejected = client.put(
            f"/api/v1/alerts/rules/{body['id']}",
            json={"for_seconds": None},
            headers=headers,
        )
        assert null_rejected.status_code == 422
