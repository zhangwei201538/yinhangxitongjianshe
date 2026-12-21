"""D-28: executive DORA/compliance aggregation and six-stage release journeys."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.api import metrics as metrics_module
from backend.api.metrics import router as metrics_router
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeRequest, MajorIncidentReport
from backend.models.bank_platform import Application, ImageRecord, PipelineRun, VisualPipeline
from backend.models.models import AuditLog, ServerAsset, User
from backend.models.obs_collab import ObsIncident
from backend.models.release_audit import ReleaseBatchDeployment, ReleaseProductionApproval
from backend.qa_gate.gate import compute_uat_signature
from backend.qa_gate.models import TestGateRecord as GateRecord
from backend.qa_gate.models import UatSignoff
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import record_audit


def _seed_admin(session_local) -> int:
    db = session_local()
    try:
        user = User(
            username="admin",
            password_hash=hash_password("Metrics-123!"),
            role="admin",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id
    finally:
        db.close()


def _login(client: TestClient) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Metrics-123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_metrics_empty_database_is_explicit_and_requires_auth(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(metrics_router)
    _seed_admin(session_local)
    with TestClient(app_obj) as client:
        assert client.get("/api/v1/metrics/executive").status_code == 401
        assert client.get("/api/v1/metrics/release-journey").status_code == 401
        headers = _login(client)
        executive = client.get("/api/v1/metrics/executive", headers=headers)
        assert executive.status_code == 200, executive.text
        body = executive.json()
        dora = body["dora"]
        for key in ("deploy_frequency_per_week", "lead_time_hours", "change_failure_rate_pct", "mttr_minutes"):
            assert dora[key] is None
        assert dora["trend"] == []
        assert dora["status"] == "unconfigured"
        assert body["source"] != "live"
        assert [row["tier"] for row in body["tier_sla"]] == ["A", "B", "C"]
        assert [row["label"] for row in body["tier_sla"]] == [
            "核心系统（A 类）",
            "重要系统（B 类）",
            "一般系统（C 类）",
        ]
        assert [row["target_sla_pct"] for row in body["tier_sla"]] == [99.99, 99.9, 99.5]
        assert all(row["status"] == "unconfigured" for row in body["tier_sla"])
        assert all(row["actual_sla_pct"] is None for row in body["tier_sla"])
        assert all(row["error_budget_used_pct"] is None for row in body["tier_sla"])
        compliance = body["compliance"]
        assert compliance["unconfirmed_ssh_hosts"] == 0
        assert compliance["overdue_password_users"] == 0
        assert compliance["freeze_window_active"] is False
        assert compliance["freeze_window_name"] == ""
        assert compliance["aam_audit_chain_ok"] is True
        assert compliance["business_audit_chain_ok"] is True
        assert compliance["updated_at"].endswith("Z")
        assert isinstance(body["message"], str) and body["message"]
        assert client.get("/api/v1/metrics/release-journey", headers=headers).json() == {"items": []}


def test_executive_metrics_compute_dora_trend_and_compliance(isolated_api_factory, monkeypatch):
    app_obj, session_local = isolated_api_factory(metrics_router)
    _seed_admin(session_local)
    # Thursday: the previous-day deployment stays inside the current ISO week even
    # on Mondays. Using the real wall clock made this test fail every Monday before
    # the first deployment of the new week.
    now = datetime(2026, 12, 17, 12, 0, 0)
    monkeypatch.setattr(metrics_module, "utc_now", lambda: now)
    db = session_local()
    try:
        approval_success = ReleaseProductionApproval(
            application="core-pay",
            release_date=(now - timedelta(days=1)).date().isoformat(),
            title="成功发布审批",
            document_content="方案",
            status="approved",
            submitted_by="admin",
            reviewed_by="reviewer",
            created_at=now - timedelta(days=1, hours=2),
            reviewed_at=now - timedelta(days=1, hours=1),
        )
        approval_failed = ReleaseProductionApproval(
            application="core-pay",
            release_date=(now - timedelta(days=2)).date().isoformat(),
            title="失败发布审批",
            document_content="方案",
            status="approved",
            submitted_by="admin",
            reviewed_by="reviewer",
            created_at=now - timedelta(days=2, hours=4),
            reviewed_at=now - timedelta(days=2, hours=3),
        )
        db.add_all([approval_success, approval_failed])
        db.flush()
        db.add_all(
            [
                ReleaseBatchDeployment(
                    application="core-pay",
                    release_date=approval_success.release_date,
                    environment="production",
                    status="success",
                    approval_id=approval_success.id,
                    created_at=now - timedelta(days=1, hours=2),
                    started_at=now - timedelta(days=1, hours=2),
                    finished_at=now - timedelta(days=1),
                ),
                ReleaseBatchDeployment(
                    application="core-pay",
                    release_date=approval_failed.release_date,
                    environment="production",
                    status="failed",
                    approval_id=approval_failed.id,
                    created_at=now - timedelta(days=2, hours=4),
                    started_at=now - timedelta(days=2, hours=4),
                    finished_at=now - timedelta(days=2),
                ),
                ObsIncident(
                    code="OBS-MTTR-1",
                    title="支付超时",
                    severity="P1",
                    status="resolved",
                    created_at=now - timedelta(hours=3),
                    resolved_at=now - timedelta(hours=1),
                ),
                MajorIncidentReport(
                    incident_no="MIR-MTTR-1",
                    title="核心批量积压",
                    severity="P2",
                    status="closed",
                    detected_at=now - timedelta(days=2, hours=2),
                    resolved_at=now - timedelta(days=2, hours=1, minutes=30),
                    created_at=now - timedelta(days=2, hours=2),
                ),
                ServerAsset(
                    hostname="ssh-unconfirmed",
                    ip="10.0.0.11",
                    auth_type="password",
                    ssh_host_key_fingerprint="",
                ),
                ServerAsset(
                    hostname="ssh-confirmed",
                    ip="10.0.0.12",
                    auth_type="key",
                    ssh_host_key_fingerprint="SHA256:confirmed",
                ),
                ServerAsset(hostname="simulated-host", ip="10.0.0.13", auth_type="simulated"),
                ChangeFreezeWindow(
                    name="年度结息封板",
                    reason="年度结息",
                    starts_at=now - timedelta(hours=1),
                    ends_at=now + timedelta(hours=2),
                    enabled=True,
                ),
            ]
        )
        from backend.aam_portal.models import AamPasswordPolicyState

        db.add(
            AamPasswordPolicyState(
                username="admin",
                password_changed_at=now - timedelta(days=100),
                must_change_password=False,
                history_hashes=[],
            )
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app_obj) as client:
        headers = _login(client)
        response = client.get("/api/v1/metrics/executive", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        dora = body["dora"]
        assert dora["deploy_frequency_per_week"] == 1
        assert dora["lead_time_hours"] == 3.0
        assert dora["change_failure_rate_pct"] == 50.0
        assert dora["mttr_minutes"] == 75.0
        assert dora["status"] == "live"
        assert len(dora["trend"]) == 4
        current = dora["trend"][-1]
        assert current["deploy_frequency"] == 1
        assert current["lead_time_hours"] == 3.0
        assert current["change_failure_rate"] == 50.0
        assert current["mttr_minutes"] == 75.0
        assert all(row["period"] for row in dora["trend"])
        compliance = body["compliance"]
        assert compliance["unconfirmed_ssh_hosts"] == 1
        assert compliance["overdue_password_users"] == 1
        assert compliance["freeze_window_active"] is True
        assert compliance["freeze_window_name"] == "年度结息封板"
        assert compliance["aam_audit_chain_ok"] is True
        assert compliance["business_audit_chain_ok"] is True
        # SLA has no backing source yet, so even fully populated DORA stays honestly partial.
        assert body["source"] == "partial"
        assert isinstance(body["message"], str) and body["message"]


def test_changed_business_audit_row_breaks_chain_health(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(metrics_router)
    _seed_admin(session_local)
    db = session_local()
    try:
        record_audit(db, username="admin", module="TEST", action="ROUND2_AUDIT", target="chain", detail="original")
        db.commit()
    finally:
        db.close()
    with TestClient(app_obj) as client:
        headers = _login(client)
        assert client.get("/api/v1/metrics/executive", headers=headers).json()["compliance"][
            "business_audit_chain_ok"
        ] is True
        db = session_local()
        try:
            row = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
            assert row is not None
            row.detail = "tampered-after-write"
            db.commit()
        finally:
            db.close()
        assert client.get("/api/v1/metrics/executive", headers=headers).json()["compliance"][
            "business_audit_chain_ok"
        ] is False


def _add_gate(
    db,
    app_code: str,
    version: str,
    *,
    scanner_status: str = "passed",
    with_uat: bool = True,
    created_by: str = "admin",
) -> GateRecord:
    now = utc_now()
    gate = GateRecord(
        application=app_code,
        version=version,
        image_digest="sha256:" + "d" * 64,
        test_plan="回归 + 安全扫描",
        automation_pass_rate=99.0,
        coverage=90.0,
        sast_status=scanner_status,
        sast_summary_json=json.dumps({"critical": 0, "high": 0} if scanner_status == "passed" else {}),
        sca_status="passed",
        sca_summary_json=json.dumps({"critical": 0, "high": 0}),
        image_scan_status="passed",
        image_scan_summary_json=json.dumps({"critical": 0, "high": 0}),
        sbom_attachment="bom.cdx.json",
        sbom_digest="sha256:" + hashlib.sha256(b"bom").hexdigest(),
        signature_status="signed",
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    db.add(gate)
    db.flush()
    if with_uat:
        uat = UatSignoff(
            test_gate_id=gate.id,
            application=app_code,
            version=version,
            image_digest=gate.image_digest,
            business_owner="业务负责人",
            qa_owner="测试负责人",
            conclusion="passed",
            opinion="同意发布",
            signed_at=now,
            created_by=created_by,
            created_at=now,
            signature_hash="",
        )
        uat.signature_hash = compute_uat_signature(uat)
        db.add(uat)
    return gate


def _add_application(db, code: str, name: str, tier: str = "A") -> Application:
    app_obj = Application(code=code, name=name, tier=tier, status="active")
    db.add(app_obj)
    db.flush()
    return app_obj


def _add_pipeline_run(db, app_obj: Application, version: str, admin_id: int, **overrides) -> PipelineRun:
    now = utc_now()
    pipeline = VisualPipeline(app_id=app_obj.id, name=f"pipeline-{version}", created_by="admin")
    db.add(pipeline)
    db.flush()
    values = {
        "pipeline_id": pipeline.id,
        "app_id": app_obj.id,
        "version_ref": version,
        "change_summary": "发布变更摘要",
        "status": "succeeded",
        "submitted_by": admin_id,
        "started_at": now - timedelta(hours=3),
        "finished_at": now - timedelta(hours=2),
    }
    values.update(overrides)
    run = PipelineRun(**values)
    db.add(run)
    db.flush()
    return run


def test_release_journey_aggregates_six_passed_stages_deduplicates_and_filters(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(metrics_router)
    admin_id = _seed_admin(session_local)
    now = utc_now()
    db = session_local()
    try:
        app_record = _add_application(db, "core-pay", "核心支付", tier="A")
        digest = "sha256:" + "e" * 64
        image = ImageRecord(
            app_id=app_record.id,
            env="dev",
            image_name="core-pay",
            image_tag="2026.12.19",
            image_digest=digest,
        )
        db.add(image)
        db.flush()
        run = _add_pipeline_run(
            db,
            app_record,
            "2026.12.19",
            admin_id,
            dev_image_id=image.id,
            started_at=now - timedelta(hours=3),
            finished_at=now - timedelta(hours=2),
        )
        assert run.status == "succeeded"
        # Gate stores the application display name and mixed-case letters to prove canonical matching.
        gate = _add_gate(db, "核心支付", "2026.12.19")
        change = ChangeRequest(
            change_no="CR-JOURNEY-1",
            title="核心支付发布 2026.12.19",
            description="灰度发布",
            change_type="standard",
            application="core-pay",
            system_tier="A",
            applicant="admin",
            status="closed",
            pvt_result="passed",
            pvt_summary="交易成功率恢复正常",
            pvt_verified_by="admin",
            pvt_verified_at=now - timedelta(minutes=30),
            created_at=now - timedelta(hours=4),
            updated_at=now - timedelta(minutes=30),
        )
        approval = ReleaseProductionApproval(
            application="core-pay",
            release_date=now.date().isoformat(),
            title="投产审核 2026.12.19",
            document_content="完整投产方案",
            status="approved",
            submitted_by="admin",
            reviewed_by="reviewer",
            created_at=now - timedelta(hours=3),
            reviewed_at=now - timedelta(hours=2, minutes=30),
        )
        deployment = ReleaseBatchDeployment(
            application="core-pay",
            release_date=now.date().isoformat(),
            environment="production",
            status="success",
            requested_by="admin",
            total_hosts=4,
            success_count=4,
            created_at=now - timedelta(hours=2),
            started_at=now - timedelta(hours=2),
            finished_at=now - timedelta(hours=1),
        )
        db.add_all([change, approval, deployment])
        db.commit()
        gate_id, approval_id, deployment_id = gate.id, approval.id, deployment.id
    finally:
        db.close()

    with TestClient(app_obj) as client:
        headers = _login(client)
        response = client.get("/api/v1/metrics/release-journey", headers=headers)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert len(items) == 1
        item = items[0]
        assert item["app_code"] == "core-pay" and item["version_ref"] == "2026.12.19"
        assert item["overall_status"] == "passed"
        assert [stage["key"] for stage in item["stages"]] == [
            "cr",
            "build",
            "qa_uat",
            "audit",
            "canary",
            "prod_verify",
        ]
        stages = {stage["key"]: stage for stage in item["stages"]}
        assert all(stage["status"] == "passed" for stage in stages.values())
        assert stages["cr"]["ref"] == "CR-JOURNEY-1" and stages["cr"]["owner"] == "admin"
        assert stages["build"]["ref"] == digest and stages["build"]["owner"] == "admin"
        assert stages["build"]["timestamp"] and stages["build"]["timestamp"].endswith("Z")
        assert stages["qa_uat"]["ref"] == f"GATE-{gate_id}" and stages["qa_uat"]["owner"] == "admin"
        assert stages["qa_uat"]["summary"] == "质量门禁校验通过"
        assert stages["audit"]["ref"] == f"APR-{approval_id}"
        assert stages["canary"]["ref"] == f"DEP-{deployment_id}"
        assert stages["prod_verify"]["ref"] == "CR-JOURNEY-1"
        assert stages["prod_verify"]["summary"] == "交易成功率恢复正常"

        for filter_value in ("core-pay", "CORE-PAY", "核心支付", " 核心支付 "):
            filtered = client.get(
                "/api/v1/metrics/release-journey", headers=headers, params={"app_code": filter_value}
            )
            assert filtered.status_code == 200, (filter_value, filtered.text)
            assert [row["version_ref"] for row in filtered.json()["items"]] == ["2026.12.19"]
        for filter_value in ("", "no-such-app"):
            filtered = client.get(
                "/api/v1/metrics/release-journey", headers=headers, params={"app_code": filter_value}
            )
            assert filtered.status_code == 200
            expected = 1 if filter_value == "" else 0
            assert len(filtered.json()["items"]) == expected


def test_release_journey_maps_blocked_unconfigured_and_pending_states(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(metrics_router)
    admin_id = _seed_admin(session_local)
    now = utc_now()
    db = session_local()
    try:
        blocked_app = _add_application(db, "blocked-pay", "阻断支付", tier="B")
        _add_pipeline_run(db, blocked_app, "v-bad", admin_id, status="failed")
        _add_gate(db, "blocked-pay", "v-bad", with_uat=False)
        db.add_all(
            [
                ChangeRequest(
                    change_no="CR-BLOCKED-1",
                    title="阻断支付发布 v-bad",
                    description="",
                    change_type="standard",
                    application="blocked-pay",
                    system_tier="B",
                    applicant="admin",
                    status="rolled_back",
                    pvt_result="rolled_back",
                    pvt_summary="回滚完成",
                    created_at=now,
                    updated_at=now,
                ),
                ReleaseProductionApproval(
                    application="blocked-pay",
                    release_date=now.date().isoformat(),
                    title="审核 v-bad",
                    document_content="方案",
                    status="rejected",
                    submitted_by="admin",
                    reviewed_by="reviewer",
                    created_at=now,
                    reviewed_at=now,
                ),
                ReleaseBatchDeployment(
                    application="blocked-pay",
                    release_date=now.date().isoformat(),
                    environment="production",
                    status="failed",
                    requested_by="admin",
                    created_at=now,
                    started_at=now,
                    finished_at=now,
                ),
            ]
        )

        progress_app = _add_application(db, "flow-pay", "流程支付", tier="B")
        _add_pipeline_run(db, progress_app, "v-flow", admin_id, status="waiting_qa")
        _add_gate(db, "flow-pay", "v-flow", scanner_status="unconfigured")
        db.add_all(
            [
                ChangeRequest(
                    change_no="CR-FLOW-1",
                    title="流程支付发布 v-flow",
                    description="",
                    change_type="standard",
                    application="flow-pay",
                    system_tier="B",
                    applicant="admin",
                    status="pending_cab",
                    pvt_result="",
                    created_at=now,
                    updated_at=now,
                ),
                ReleaseProductionApproval(
                    application="flow-pay",
                    release_date=now.date().isoformat(),
                    title="审核 v-flow",
                    document_content="方案",
                    status="pending",
                    submitted_by="admin",
                    created_at=now,
                ),
                ReleaseBatchDeployment(
                    application="flow-pay",
                    release_date=now.date().isoformat(),
                    environment="production",
                    status="running",
                    requested_by="admin",
                    created_at=now,
                    started_at=now,
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app_obj) as client:
        headers = _login(client)
        items = client.get("/api/v1/metrics/release-journey", headers=headers).json()["items"]
        by_app = {item["app_code"]: item for item in items}
        blocked = by_app["blocked-pay"]
        blocked_stages = {stage["key"]: stage["status"] for stage in blocked["stages"]}
        assert blocked_stages == {
            "cr": "blocked",
            "build": "blocked",
            "qa_uat": "blocked",
            "audit": "blocked",
            "canary": "blocked",
            "prod_verify": "blocked",
        }
        assert blocked["overall_status"] == "blocked"
        build = next(stage for stage in blocked["stages"] if stage["key"] == "build")
        assert build["ref"].startswith("RUN-")

        progress = by_app["flow-pay"]
        progress_stages = {stage["key"]: stage["status"] for stage in progress["stages"]}
        assert progress_stages == {
            "cr": "in_progress",
            "build": "in_progress",
            "qa_uat": "unconfigured",
            "audit": "in_progress",
            "canary": "in_progress",
            "prod_verify": "pending",
        }
        assert progress["overall_status"] == "in_progress"
        qa_stage = next(stage for stage in progress["stages"] if stage["key"] == "qa_uat")
        assert "未配置校验项" in qa_stage["summary"] and "sast" in qa_stage["summary"]
