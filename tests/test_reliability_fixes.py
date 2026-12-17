"""Regression tests for reliability, data integrity, Windows PTY, and alert state machine fixes."""
import asyncio
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base, SessionLocal
from backend.core.migrations import run_migrations
from backend.main import app
from backend.models.models import (
    AlertEvent,
    AlertRule,
    BatchJob,
    BatchJobResult,
    MetricSnapshot,
    NotificationChannel,
    ServerAsset,
    SystemLog,
)
from backend.services import alert_service, batch_service, ssh_service
from backend.services.alert_service import clear_pending_alert_state, dispatch_notification, evaluate_alert_rules
from backend.services.retention_service import purge_old_data

ROOT = Path(__file__).resolve().parent.parent


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _utc_naive(offset_seconds: int = 0) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).replace(tzinfo=None)


# ---------- 1. Windows compatibility & local PTY explicit error ----------
def test_windows_local_pty_returns_explicit_error_without_simulating(monkeypatch):
    sent = []
    closed = []

    class FakeWs:
        async def send_text(self, text_val: str):
            sent.append(text_val)

        async def close(self, code: int = 1000, reason: str = ""):
            closed.append((code, reason))

    async def fail_if_simulated(*args, **kwargs):
        raise AssertionError("Windows local PTY must not fall back to simulated shell")

    monkeypatch.setattr(ssh_service, "pty", None)
    monkeypatch.setattr(ssh_service, "handle_simulated_ssh_session", fail_if_simulated)

    asset = ServerAsset(hostname="win-local", ip="127.0.0.1", auth_type="local", status="online")
    asyncio.run(ssh_service.handle_local_pty_session(FakeWs(), asset, "admin", "127.0.0.1"))

    assert any("当前平台不支持本地 PTY" in msg for msg in sent)
    assert len(closed) == 1
    assert closed[0][0] == 4400


def test_start_ps1_safe_defaults():
    text_ps1 = (ROOT / "start.ps1").read_text(encoding="utf-8")
    assert "127.0.0.1" in text_ps1
    assert "0.0.0.0" not in text_ps1
    assert "OPS_RUN_COLLECTOR" in text_ps1
    assert "admin123" not in text_ps1
    assert "ops123456" not in text_ps1


# ---------- 2. Batch atomic claim, idempotency, target validation, bounded output ----------
def test_batch_duplicate_dispatch_executes_only_once(monkeypatch):
    db = SessionLocal()
    calls = []
    try:
        asset = ServerAsset(
            hostname=f"batch-idem-{uuid.uuid4().hex[:8]}",
            ip="10.90.0.10",
            auth_type="simulated",
            status="online",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)

        job = BatchJob(
            name="idem-job",
            execution_type="command",
            command="echo ok",
            target_asset_ids=json.dumps([asset.id]),
            status="pending",
            total_targets=1,
            operator="admin",
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        job_id, asset_id = job.id, asset.id
    finally:
        db.close()

    def fake_runner(snapshot, command, operator="system"):
        calls.append(snapshot["id"])
        return {
            "asset_id": snapshot["id"],
            "hostname": snapshot["hostname"],
            "ip": snapshot["ip"],
            "status": "success",
            "exit_code": 0,
            "stdout": "ok\n",
            "stderr": "",
            "duration_ms": 1,
        }

    monkeypatch.setattr(batch_service, "_run_on_single_asset", fake_runner)
    try:
        batch_service.execute_batch_job_sync(job_id)
        batch_service.execute_batch_job_sync(job_id)

        assert len(calls) == 1
        db = SessionLocal()
        try:
            assert db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).count() == 1
            refreshed = db.get(BatchJob, job_id)
            assert refreshed.status == "completed"
        finally:
            db.close()
    finally:
        db = SessionLocal()
        try:
            db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).delete()
            db.query(BatchJob).filter(BatchJob.id == job_id).delete()
            db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete()
            db.commit()
        finally:
            db.close()


def test_batch_job_deduplicates_targets_and_rejects_missing_ids():
    with TestClient(app) as client:
        headers = _admin(client)
        sim_asset = next(
            a for a in client.get("/api/v1/cmdb/assets", headers=headers).json() if a["auth_type"] == "simulated"
        )
        missing_id = 999999
        resp = client.post(
            "/api/v1/batch/jobs",
            headers=headers,
            json={
                "name": "partial-missing",
                "execution_type": "command",
                "command": "echo hi",
                "target_asset_ids": [sim_asset["id"], sim_asset["id"], missing_id],
            },
        )
        assert resp.status_code == 400
        assert str(missing_id) in resp.json()["detail"]

        # Duplicate valid IDs are deduplicated to 1 target
        ok = client.post(
            "/api/v1/batch/jobs",
            headers=headers,
            json={
                "name": "dedup-targets",
                "execution_type": "command",
                "command": "echo hi",
                "target_asset_ids": [sim_asset["id"], sim_asset["id"]],
            },
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["total_targets"] == 1
        assert ok.json()["target_asset_ids"] == [sim_asset["id"]]


def test_local_command_output_is_streamed_and_bounded():
    cmd = f'"{sys.executable}" -c "import sys; sys.stdout.write(\'A\' * 25000); sys.stderr.write(\'B\' * 12000)"'
    code, out, err = batch_service._execute_local(cmd, timeout=10)
    assert code == 0
    assert len(out) <= 8000
    assert len(err) <= 4000


# ---------- 3. Alert state machine, notification retry, retention ----------
def test_alert_does_not_duplicate_after_denoise_window_and_auto_resolves(monkeypatch):
    clear_pending_alert_state()
    monkeypatch.setattr(alert_service, "dispatch_notification", lambda ch, t, m: (False, "stubbed"))
    t0 = datetime(2026, 12, 5, 0, 0, 0)
    clock = {"now": t0}
    monkeypatch.setattr(alert_service, "utc_now", lambda: clock["now"])

    group = f"sm-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        asset = ServerAsset(hostname=f"sm-host-{group}", ip="10.91.1.1", group_name=group, status="online", cpu_usage=95.0)
        rule = AlertRule(
            name=f"sm-rule-{group}",
            metric="cpu_usage",
            operator=">=",
            threshold=80.0,
            severity="critical",
            target_group=group,
            denoise_window_seconds=60,
            enabled=True,
            channel_ids="[]",
        )
        db.add_all([asset, rule])
        db.commit()
        db.refresh(asset)
        db.refresh(rule)

        # 1. t=0: fires 1 event
        events, _ = evaluate_alert_rules(db)
        assert len([e for e in events if e.rule_id == rule.id]) == 1

        # 2. t=300s (well past 60s denoise window): still firing -> must NOT create a 2nd event
        clock["now"] = t0 + timedelta(seconds=300)
        events, _ = evaluate_alert_rules(db)
        assert [e for e in events if e.rule_id == rule.id] == []
        assert db.query(AlertEvent).filter(AlertEvent.rule_id == rule.id).count() == 1

        # 3. Acknowledge -> still open -> t=600s must NOT create a 2nd event
        ev = db.query(AlertEvent).filter(AlertEvent.rule_id == rule.id).first()
        ev.status = "acknowledged"
        db.commit()
        clock["now"] = t0 + timedelta(seconds=600)
        events, _ = evaluate_alert_rules(db)
        assert [e for e in events if e.rule_id == rule.id] == []
        assert db.query(AlertEvent).filter(AlertEvent.rule_id == rule.id).count() == 1

        # 4. Metric recovers -> auto-resolved
        asset.cpu_usage = 20.0
        db.commit()
        clock["now"] = t0 + timedelta(seconds=610)
        evaluate_alert_rules(db)
        db.refresh(ev)
        assert ev.status == "resolved"
        assert ev.resolved_at is not None

        # 5. Metric breaches again after recovery -> creates a new event
        asset.cpu_usage = 92.0
        db.commit()
        clock["now"] = t0 + timedelta(seconds=620)
        events, _ = evaluate_alert_rules(db)
        assert len([e for e in events if e.rule_id == rule.id]) == 1
        assert db.query(AlertEvent).filter(AlertEvent.rule_id == rule.id).count() == 2
    finally:
        db.query(AlertEvent).filter(AlertEvent.rule_name.like(f"sm-rule-{group}%")).delete(synchronize_session=False)
        db.query(AlertRule).filter(AlertRule.name.like(f"sm-rule-{group}%")).delete(synchronize_session=False)
        db.query(ServerAsset).filter(ServerAsset.hostname.like(f"sm-host-{group}%")).delete(synchronize_session=False)
        db.commit()
        clear_pending_alert_state()
        db.close()


def test_notification_retries_transient_5xx_and_records_failure_reason(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])

    attempts = {"count": 0}

    class FakeResp:
        def __init__(self, code: int):
            self.status_code = code

        def json(self):
            return {"errcode": 0, "errmsg": "ok"} if self.status_code == 200 else {"errcode": 500, "errmsg": "busy"}

    def flaky_post(*args, **kwargs):
        attempts["count"] += 1
        return FakeResp(503 if attempts["count"] == 1 else 200)

    monkeypatch.setattr(alert_service, "_post_json_pinned", flaky_post)
    ch = NotificationChannel(
        name="retry-hook",
        channel_type="webhook",
        config_json=json.dumps({"webhook_url": "https://example.com/hook"}),
    )
    ok, detail = dispatch_notification(ch, "t", "m")
    assert ok is True
    assert attempts["count"] == 2
    assert "200" in detail

    # Persistent ConnectError also records reason without crashing
    def broken_post(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(alert_service, "_post_json_pinned", broken_post)
    ok2, detail2 = dispatch_notification(ch, "t", "m")
    assert ok2 is False
    assert "ConnectError" in detail2


def test_retention_purges_old_resolved_alerts_and_terminal_jobs(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'ret.db').as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        monkeypatch.setattr(settings, "MAX_METRIC_POINTS_PER_HOST", 2)
        monkeypatch.setattr(settings, "MAX_LOG_ENTRIES", 2)
        monkeypatch.setattr(settings, "AUDIT_RETENTION_DAYS", 0)
        monkeypatch.setattr(settings, "ALERT_EVENT_RETENTION_DAYS", 30)
        monkeypatch.setattr(settings, "BATCH_RESULT_RETENTION_DAYS", 30)
        with factory() as db:
            old_ts = _utc_naive(-40 * 86400)
            asset = ServerAsset(hostname="ret-node", ip="10.1.1.1")
            db.add(asset)
            db.commit()
            db.refresh(asset)
            for _ in range(5):
                db.add(MetricSnapshot(asset_id=asset.id, hostname=asset.hostname))
                db.add(SystemLog(hostname=asset.hostname, message="m"))
            db.add(AlertEvent(rule_name="r", hostname="ret-node", message="old", status="resolved", fired_at=old_ts))
            db.add(AlertEvent(rule_name="r", hostname="ret-node", message="open", status="firing", fired_at=old_ts))
            db.add(BatchJob(name="old-job", command="echo 1", status="completed", created_at=old_ts))
            db.add(BatchJob(name="run-job", command="echo 1", status="running", created_at=old_ts))
            db.commit()

            res = purge_old_data(db)
            assert res["metric_snapshots"] == 3
            assert res["system_logs"] == 3
            assert res["alert_events"] == 1
            assert res["batch_jobs"] == 1
            assert db.query(AlertEvent).filter(AlertEvent.status == "firing").count() == 1
            assert db.query(BatchJob).filter(BatchJob.status == "running").count() == 1
    finally:
        engine.dispose()


# ---------- 4. 409 conflicts, IntegrityError rollback, validation, cascade & orphan cleanup ----------
def test_duplicate_hostname_rule_channel_return_409_and_integrity_error_rolls_back(monkeypatch):
    with TestClient(app) as client:
        headers = _admin(client)
        suffix = uuid.uuid4().hex[:8]
        h = f"dup-host-{suffix}"
        r = client.post("/api/v1/cmdb/assets", headers=headers, json={"hostname": h, "ip": "10.95.0.1", "auth_type": "simulated"})
        assert r.status_code == 200
        aid = r.json()["id"]

        dup_host = client.post("/api/v1/cmdb/assets", headers=headers, json={"hostname": h, "ip": "10.95.0.2", "auth_type": "simulated"})
        assert dup_host.status_code == 409

        ch_name = f"dup-ch-{suffix}"
        c = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": ch_name, "channel_type": "webhook", "config": {"webhook_url": "https://example.com/h"}},
        )
        assert c.status_code == 200
        cid = c.json()["id"]
        assert (
            client.post(
                "/api/v1/alerts/channels",
                headers=headers,
                json={"name": ch_name, "channel_type": "webhook", "config": {"webhook_url": "https://example.com/h"}},
            ).status_code
            == 409
        )

        rule_name = f"dup-rule-{suffix}"
        ru = client.post(
            "/api/v1/alerts/rules",
            headers=headers,
            json={"name": rule_name, "metric": "cpu_usage", "operator": ">=", "threshold": 80, "channel_ids": [cid]},
        )
        assert ru.status_code == 200
        rid = ru.json()["id"]
        assert (
            client.post(
                "/api/v1/alerts/rules",
                headers=headers,
                json={"name": rule_name, "metric": "cpu_usage", "operator": ">=", "threshold": 80},
            ).status_code
            == 409
        )

        # Nonexistent channel_id and target_group rejected with 400
        bad_ch = client.post(
            "/api/v1/alerts/rules",
            headers=headers,
            json={"name": f"bad-ch-{suffix}", "metric": "cpu_usage", "channel_ids": [999999]},
        )
        assert bad_ch.status_code == 400
        bad_grp = client.post(
            "/api/v1/alerts/rules",
            headers=headers,
            json={"name": f"bad-grp-{suffix}", "metric": "cpu_usage", "target_group": "nonexistent-group"},
        )
        assert bad_grp.status_code == 400

        # Invalid enums/ranges rejected with 422
        assert (
            client.post(
                "/api/v1/cmdb/assets",
                headers=headers,
                json={"hostname": f"bad-auth-{suffix}", "ip": "10.95.0.3", "auth_type": "telnet"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/observability/logs",
                headers=headers,
                json={"hostname": h, "level": "BOGUS", "message": "x"},
            ).status_code
            == 422
        )

        # Simulate concurrent IntegrityError on commit -> rolls back and returns 409
        from sqlalchemy.orm import Session as OrmSession

        orig_commit = OrmSession.commit

        def raise_integrity(self):
            if any(isinstance(obj, ServerAsset) for obj in self.new):
                raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
            return orig_commit(self)

        monkeypatch.setattr(OrmSession, "commit", raise_integrity)
        try:
            conc = client.post(
                "/api/v1/cmdb/assets",
                headers=headers,
                json={"hostname": f"race-host-{suffix}", "ip": "10.95.0.4", "auth_type": "simulated"},
            )
            assert conc.status_code == 409
        finally:
            monkeypatch.setattr(OrmSession, "commit", orig_commit)

        assert client.delete(f"/api/v1/alerts/rules/{rid}", headers=headers).status_code == 200
        assert client.delete(f"/api/v1/alerts/channels/{cid}", headers=headers).status_code == 200
        assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=headers).status_code == 200


def test_delete_asset_cascades_metrics_and_cleans_orphans(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'fk.db').as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        with factory() as db:
            asset = ServerAsset(hostname="fk-node", ip="10.2.2.2")
            db.add(asset)
            db.commit()
            db.refresh(asset)
            aid = asset.id
            db.add(MetricSnapshot(asset_id=aid, hostname="fk-node", cpu_usage=50))
            db.add(SystemLog(asset_id=aid, hostname="fk-node", message="hi"))
            db.add(AlertEvent(asset_id=aid, rule_name="r", hostname="fk-node", message="m"))
            job = BatchJob(name="j", command="echo 1", status="completed")
            db.add(job)
            db.commit()
            db.refresh(job)
            db.add(BatchJobResult(job_id=job.id, asset_id=aid, hostname="fk-node", ip="10.2.2.2"))
            db.commit()

            db.delete(asset)
            db.commit()

            assert db.query(MetricSnapshot).filter(MetricSnapshot.asset_id == aid).count() == 0
            assert db.query(SystemLog).first().asset_id is None
            assert db.query(AlertEvent).first().asset_id is None
            assert db.query(BatchJobResult).first().asset_id is None

        # Verify migration 15 cleans historical orphan rows (inserted with FK off)
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            conn.execute(text("INSERT INTO metric_snapshots (asset_id, hostname, cpu_usage) VALUES (88888, 'ghost', 10.0)"))
            conn.commit()
        run_migrations(engine)
        with factory() as db:
            assert db.query(MetricSnapshot).filter(MetricSnapshot.asset_id == 88888).count() == 0
    finally:
        engine.dispose()
