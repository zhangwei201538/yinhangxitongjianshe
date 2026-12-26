"""D-23 regression: route ownership, distributed leases, correlation and dual-model sync."""

from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import inspect as sa_inspect

from backend.core.correlation import correlation_headers, correlation_scope, get_correlation_id
from backend.core.database import SessionLocal
from backend.core.leases import LeaseManager
from backend.core.state_store import MemoryStateStore
from backend.dev_release_hub.main import app as dev_app
from backend.itsm_hub.main import app as itsm_app
from backend.main import app as main_app
from backend.models.bank_platform import AlertCollaboration, Application, PipelineRun, VisualPipeline
from backend.models.models import AlertRule, AuditLog, User
from backend.models.obs_collab import ObsAlertRule
from backend.release_audit_hub.main import app as audit_app


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_dev_release_only_exposes_readonly_wiki_collab_and_release_audit_routes():
    with TestClient(dev_app) as client:
        headers = _login(client)
        assert client.get("/api/v1/wiki", headers=headers, params={"app_id": 1}).status_code == 200
        assert client.get("/api/v1/collaborations", headers=headers).status_code == 200
        assert client.get("/api/v1/release-audit/approvals", headers=headers).status_code == 200
        for path, payload in (
            ("/api/v1/wiki", {"title": "x", "content_md": "x", "category": "runbook"}),
            ("/api/v1/collaborations", {"app_id": 1, "title": "x"}),
            (
                "/api/v1/release-audit/approvals",
                {"application": "x", "release_date": "2031-01-01", "title": "x", "document_content": "x"},
            ),
        ):
            response = client.post(path, headers=headers, json=payload)
            assert response.status_code == 405, (path, response.status_code, response.text)


def test_release_audit_hub_users_router_is_readonly_mapping():
    with TestClient(audit_app) as client:
        headers = _login(client)
        listed = client.get("/api/v1/users", headers=headers)
        assert listed.status_code == 200, listed.text
        assert any(item["username"] == "admin" for item in listed.json())
        created = client.post(
            "/api/v1/users",
            headers=headers,
            json={"username": "should_not_create", "password": "StrongPass-123!", "role": "admin"},
        )
        assert created.status_code == 405, created.text
        reset = client.post("/api/v1/users/1/reset-password", headers=headers, json={"new_password": "StrongPass-456!"})
        assert reset.status_code == 405, reset.text


class _Clock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def test_distributed_lease_acquire_renew_takeover_and_stale_owner_fencing():
    clock = _Clock()
    manager = LeaseManager(store=MemoryStateStore(), clock=clock, namespace="test-leases")
    first = manager.acquire("pipeline:42", owner="worker-a", ttl_seconds=10)
    assert first is not None and first.fencing_token
    denied = manager.acquire("pipeline:42", owner="worker-b", ttl_seconds=10)
    assert denied is None
    assert manager.renew("pipeline:42", owner="worker-a", fencing_token="wrong") is False

    clock.value += 4
    assert manager.renew("pipeline:42", owner="worker-a", fencing_token=first.fencing_token, ttl_seconds=10) is True
    clock.value += 7  # original expiry would be past, renewal moved it to t=14
    assert manager.inspect("pipeline:42")["owner"] == "worker-a"
    clock.value += 4  # now expired
    stolen = manager.acquire("pipeline:42", owner="worker-b", ttl_seconds=10)
    assert stolen is not None and stolen.owner == "worker-b"
    assert stolen.fencing_token != first.fencing_token
    # The stale owner is fenced out of renew and release.
    assert manager.renew("pipeline:42", owner="worker-a", fencing_token=first.fencing_token, ttl_seconds=10) is False
    assert manager.release("pipeline:42", owner="worker-a", fencing_token=first.fencing_token) is False
    assert manager.inspect("pipeline:42")["owner"] == "worker-b"
    assert manager.release("pipeline:42", owner="worker-b", fencing_token=stolen.fencing_token) is True
    assert manager.inspect("pipeline:42") is None


def test_correlation_id_flows_through_header_logs_outbound_and_audit_chain(monkeypatch):
    seen: dict[str, str] = {}

    class CaptureFilter:
        def filter(self, record):
            seen["id"] = getattr(record, "correlation_id", "")
            return True

    import logging

    capture = CaptureFilter()
    target_logger = logging.getLogger("aether.correlation")
    target_logger.addFilter(capture)
    try:
        with TestClient(main_app) as client:
            health = client.get("/health", headers={"X-Correlation-ID": "corr-e2e-12345"})
            assert health.status_code == 200
            assert health.headers["X-Correlation-ID"] == "corr-e2e-12345"
            assert seen.get("id") == "corr-e2e-12345"
            with correlation_scope("corr-e2e-12345"):
                assert get_correlation_id() == "corr-e2e-12345"
                assert correlation_headers()["X-Correlation-ID"] == "corr-e2e-12345"

            # ITSM authoritative writes moved to the sixth host; release-audit
            # remains covered above for its read-only users mapping.
            with TestClient(itsm_app) as audit_client:
                admin = _login(audit_client)
                resp = audit_client.post(
                    "/api/v1/itsm/incidents",
                    headers={**admin, "X-Correlation-ID": "corr-audit-9988"},
                    json={
                        "title": f"关联追踪重大故障 {uuid.uuid4().hex[:6]}",
                        "severity": "P2",
                        "summary": "验证关联 ID",
                    },
                )
            assert resp.status_code == 201, resp.text
            assert resp.headers["X-Correlation-ID"] == "corr-audit-9988"
            db = SessionLocal()
            try:
                assert "correlation_id" in {c["name"] for c in sa_inspect(db.get_bind()).get_columns("audit_logs")}
                row = (
                    db.query(AuditLog)
                    .filter(AuditLog.action == "MAJOR_INCIDENT_CREATE", AuditLog.correlation_id == "corr-audit-9988")
                    .order_by(AuditLog.id.desc())
                    .first()
                )
                assert row is not None and row.correlation_id == "corr-audit-9988"
                from backend.services.audit_service import verify_audit_chain

                chain = verify_audit_chain(db)
                assert chain["ok"] is True, chain
            finally:
                db.close()
            invalid = client.get("/health", headers={"X-Correlation-ID": "bad value with spaces!"})
            assert invalid.status_code == 200
            generated = invalid.headers["X-Correlation-ID"]
            assert generated and generated != "bad value with spaces!" and len(generated) == 32
    finally:
        target_logger.removeFilter(capture)


def test_unified_alert_rule_and_incident_views_plus_bidirectional_sync():
    from backend.obs_collab.unified import (
        list_unified_alert_rules,
        list_unified_incidents,
        sync_alert_collaboration_to_incident,
        sync_obs_rule_to_legacy,
    )

    suffix = uuid.uuid4().hex[:7]
    db = SessionLocal()
    try:
        obs = ObsAlertRule(
            code=f"OBS-{suffix}",
            name=f"统一规则{suffix}",
            target="GLOBAL",
            metric="cpu_usage",
            operator=">",
            threshold=88,
            severity="P1",
        )
        legacy = AlertRule(
            name=f"旧规则-{suffix}", metric="mem_usage", operator=">=", threshold=90, severity="critical"
        )
        db.add_all([obs, legacy])
        db.flush()
        synced = sync_obs_rule_to_legacy(db, obs)
        assert synced.name == f"[OBS:{obs.code}] {obs.name}"
        assert synced.metric == "cpu_usage" and synced.threshold == 88
        assert synced.channel_ids == "[]"
        assert synced.target_group == "ALL"
        rule_view = list_unified_alert_rules(db)
        assert any(r["source"] == "legacy" and r["name"] == legacy.name for r in rule_view)
        assert any(r["source"] == "obs" and r["code"] == obs.code for r in rule_view)

        app_obj = Application(code=f"sync-app-{suffix}", name="协同同步应用", tier="tier2", status="active")
        db.add(app_obj)
        db.flush()
        collab = AlertCollaboration(
            app_id=app_obj.id,
            title=f"协同单{suffix}",
            severity="critical",
            status="investigating",
            summary="排障中",
            created_by="admin",
        )
        db.add(collab)
        db.commit()
        incident = sync_alert_collaboration_to_incident(db, collab)
        assert incident.code == f"COLLAB-{collab.id}"
        assert incident.status == "investigating" and incident.title == collab.title
        collab.status = "resolved"
        collab.summary = "已恢复并复盘"
        db.commit()
        updated = sync_alert_collaboration_to_incident(db, collab)
        assert updated.id == incident.id and updated.status == "resolved"
        view = list_unified_incidents(db)
        assert any(
            i["source"] == "collaboration" and i["entity_id"] == collab.id and i["status"] == "resolved" for i in view
        )
        assert any(i["source"] == "obs" and i["code"] == incident.code for i in view)
    finally:
        db.close()

    with TestClient(main_app) as client:
        admin = _login(client)
        assert client.get("/api/v1/obs/unified/alert-rules", headers=admin).status_code == 200
        assert client.get("/api/v1/obs/unified/incidents", headers=admin).status_code == 200


def test_pipeline_lease_protects_live_worker_and_expired_run_is_reclaimed(monkeypatch):
    from backend.services import visual_pipeline_service as pipeline_service

    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        actor = db.query(User).filter(User.username == "admin").first()
        app_obj = Application(code=f"lease-app-{suffix}", name="租约接管测试应用", tier="tier2", status="active")
        db.add(app_obj)
        db.flush()
        pipeline = VisualPipeline(
            app_id=app_obj.id,
            name=f"租约测试流水线-{suffix}",
            stages_json=json.dumps([{"name": "阶段", "steps": [{"step_type": "git_build", "step_name": "构建"}]}]),
            execution_mode="simulation",
            created_by="admin",
        )
        db.add(pipeline)
        db.flush()
        run = PipelineRun(
            pipeline_id=pipeline.id,
            app_id=app_obj.id,
            version_ref="2026.12.19",
            change_summary="lease test",
            change_doc="lease test",
            status="running",
            execution_mode="simulation",
            submitted_by=actor.id,
        )
        db.add(run)
        db.commit()
        run_id = run.id
        pipeline_id = pipeline.id
        app_id = app_obj.id
    finally:
        db.close()

    # This simulation recovery unit test explicitly opts into an in-memory
    # single-process lease. Production/live managers remain fail-closed.
    manager = LeaseManager(store=MemoryStateStore(), namespace=f"pipeline-recovery-{suffix}")
    monkeypatch.setattr(pipeline_service, "get_pipeline_lease_manager", lambda: manager)
    name = pipeline_service.pipeline_lease_name(run_id)
    live = manager.acquire(name, owner="worker-live", ttl_seconds=30)
    assert live is not None
    db = SessionLocal()
    try:
        pipeline_service.mark_interrupted_runs(db)
        db.refresh(db.get(PipelineRun, run_id))
        assert db.get(PipelineRun, run_id).status == "running"
    finally:
        db.close()
    assert manager.release(name, owner="worker-live", fencing_token=live.fencing_token) is True

    captured: list[tuple[int, object]] = []

    def _fake_dispatch(target_run_id, actor_id, ctx=None, **kwargs):
        guard = kwargs["lease_guard"]
        assert guard.acquired and guard.is_valid
        captured.append((target_run_id, guard))
        guard.stop()

    monkeypatch.setattr(pipeline_service, "dispatch_pipeline_run", _fake_dispatch)
    assert pipeline_service.recover_expired_pipeline_runs(run_ids=[run_id]) == 1
    assert captured and captured[0][0] == run_id
    assert manager.inspect(name) is None
    db = SessionLocal()
    try:
        row = db.get(PipelineRun, run_id)
        if row is not None:
            db.delete(row)
            db.commit()
        pipe = db.get(VisualPipeline, pipeline_id)
        if pipe is not None:
            db.delete(pipe)
            db.commit()
        app_row = db.get(Application, app_id)
        if app_row is not None:
            db.delete(app_row)
            db.commit()
    finally:
        db.close()
