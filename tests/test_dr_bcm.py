"""D-35: Business Continuity & Chaos DR Center (``backend/dr_bcm``) tests.

Every test runs against a brand-new isolated SQLite database created by the shared
``isolated_api_factory`` fixture; this router + the real auth router are mounted
independently of ``backend.main`` integration.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.security import hash_password, issue_user_token
from backend.core.time_utils import utc_now
from backend.core.token_service import new_session_id
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget
from backend.dr_bcm.router import router as dr_bcm_router
from backend.dr_bcm.service import (
    ALLOWED_TRANSITIONS,
    EXECUTION_STATUSES,
    InvalidTransitionError,
    assert_transition,
    build_execution_evidence,
    can_transition,
    collect_dr_bcm_compliance,
    evaluate_hook,
    evaluate_rto_rpo,
    is_within_target,
    serialize_execution,
    serialize_runbook,
    serialize_target,
)
from backend.models.models import AuditLog, User
from backend.services.audit_service import verify_audit_chain

API = "/api/v1/dr-bcm"
PASSWORD = "DrBcm-Pass123!"
_PASSWORD_HASH = hash_password(PASSWORD)


@pytest.fixture
def api(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(dr_bcm_router)
    db = session_local()
    tokens: dict[str, dict[str, str]] = {}
    try:
        for username, role in (("admin", "admin"), ("ops", "operator"), ("viewer", "viewer")):
            user = User(
                username=username,
                password_hash=_PASSWORD_HASH,
                full_name=f"测试{role}",
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.flush()
            tokens[username] = {"Authorization": f"Bearer {issue_user_token(user, new_session_id())}"}
        db.commit()
    finally:
        db.close()
    with TestClient(app_obj) as client:
        yield SimpleNamespace(
            client=client,
            session_local=session_local,
            admin=tokens["admin"],
            operator=tokens["ops"],
            viewer=tokens["viewer"],
        )


def _suffix() -> str:
    return uuid.uuid4().hex[:8].upper()


def _create_target(api, *, headers=None, code=None, **overrides) -> dict:
    suffix = _suffix()
    payload = {
        "code": code or f"DRT-{suffix}",
        "application": f"core-banking-{suffix.lower()}",
        "application_name": "核心账务系统",
        "system_tier": "A",
        "rto_seconds": 300,
        "rpo_seconds": 60,
        "owner": "基础架构部",
        "primary_datacenter": "张江主数据中心",
        "standby_datacenter": "亦庄灾备中心",
        "primary_cluster": "db-primary-k8s",
        "standby_cluster": "db-dr-k8s",
        "topology": {"sync_mode": "semi-sync", "vip": "10.0.0.10"},
        "description": "pytest 灾备目标",
    }
    payload.update(overrides)
    resp = api.client.post(f"{API}/targets", headers=headers or api.operator, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def _default_steps() -> list[dict]:
    return [
        {
            "name": "冻结写入并完成数据同步",
            "action": "确认主备复制延迟归零后冻结写入",
            "executor_role": "DBA",
            "auto_check_hook": "operator_confirm",
            "estimated_seconds": 60,
        },
        {
            "name": "切换流量到灾备集群",
            "action": "切换 DNS / VIP 到灾备集群并验证路由",
            "executor_role": "网络管理员",
            "auto_check_hook": "faults_recovered",
            "estimated_seconds": 120,
        },
    ]


def _create_runbook(api, *, headers=None, code=None, target_id=None, steps=None, **overrides) -> dict:
    suffix = _suffix()
    payload = {
        "code": code or f"DRB-{suffix}",
        "name": f"核心系统切换 Runbook {suffix}",
        "target_id": target_id,
        "mode": "switchover",
        "version": "1.0",
        "description": "pytest 标准切换预案",
        "steps": _default_steps() if steps is None else steps,
    }
    payload.update(overrides)
    resp = api.client.post(f"{API}/runbooks", headers=headers or api.operator, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def _create_execution(api, target_id: int, runbook_id: int, *, headers=None, **overrides) -> dict:
    payload = {"target_id": target_id, "runbook_id": runbook_id, "mode": "drill", "notes": "pytest 演练"}
    payload.update(overrides)
    resp = api.client.post(f"{API}/executions", headers=headers or api.operator, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def _post(api, path: str, *, headers=None, json_body=None, expect: int = 200):
    kwargs: dict = {"headers": headers or api.operator}
    if json_body is not None:
        kwargs["json"] = json_body
    resp = api.client.post(f"{API}{path}", **kwargs)
    assert resp.status_code == expect, resp.text
    return resp.json()


def _complete_drill(api, *, actual_rto: float = 120, actual_rpo: float = 30) -> tuple[dict, dict, dict]:
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"], steps=[_default_steps()[0]])
    execution = _create_execution(api, target["id"], runbook["id"])
    _post(api, f"/executions/{execution['id']}/start", json_body={})
    _post(api, f"/executions/{execution['id']}/steps/1/advance", json_body={"actual_seconds": 15})
    _post(
        api,
        f"/executions/{execution['id']}/switch",
        json_body={"actual_rto_seconds": actual_rto, "actual_rpo_seconds": actual_rpo},
    )
    result = _post(api, f"/executions/{execution['id']}/verify", json_body={})
    assert result["completed"] is True
    return target, runbook, result["item"]


def _audit_actions(session_local) -> list[str]:
    db = session_local()
    try:
        rows = db.query(AuditLog).filter(AuditLog.module == "DR_BCM").order_by(AuditLog.id.asc()).all()
        return [row.action for row in rows]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Models / pure domain rules
# ---------------------------------------------------------------------------


def test_models_register_tables_and_typed_columns(api):
    engine = api.session_local.kw["bind"]
    inspector = inspect(engine)
    assert {"dr_bcm_targets", "dr_bcm_runbooks", "dr_bcm_drill_executions"} <= set(inspector.get_table_names())
    target_columns = {c["name"] for c in inspector.get_columns("dr_bcm_targets")}
    assert {
        "application",
        "system_tier",
        "rto_seconds",
        "rpo_seconds",
        "primary_datacenter",
        "standby_datacenter",
        "primary_cluster",
        "standby_cluster",
        "topology_json",
        "last_drill_status",
        "last_drill_passed",
    } <= target_columns
    runbook_columns = {c["name"] for c in inspector.get_columns("dr_bcm_runbooks")}
    assert {"steps_json", "mode", "version", "target_id"} <= runbook_columns
    execution_columns = {c["name"] for c in inspector.get_columns("dr_bcm_drill_executions")}
    assert {
        "status",
        "target_rto_seconds",
        "target_rpo_seconds",
        "actual_rto_seconds",
        "actual_rpo_seconds",
        "rto_met",
        "rpo_met",
        "overall_passed",
        "step_logs_json",
        "fault_injections_json",
        "archived",
        "archived_at",
        "archived_by",
        "conclusion",
    } <= execution_columns


def test_state_transition_matrix_is_explicit():
    assert set(ALLOWED_TRANSITIONS) == set(EXECUTION_STATUSES)
    legal = [
        ("planned", "running"),
        ("planned", "aborted"),
        ("running", "switched"),
        ("running", "aborted"),
        ("switched", "verifying"),
        ("switched", "rolled_back"),
        ("switched", "aborted"),
        ("verifying", "completed"),
        ("verifying", "rolled_back"),
        ("verifying", "aborted"),
    ]
    for current, target in legal:
        assert can_transition(current, target) is True
    illegal = [
        ("planned", "switched"),
        ("planned", "verifying"),
        ("planned", "completed"),
        ("planned", "rolled_back"),
        ("running", "verifying"),
        ("running", "completed"),
        ("running", "rolled_back"),
        ("switched", "completed"),
        ("verifying", "switched"),
        ("verifying", "running"),
        ("completed", "running"),
        ("completed", "rolled_back"),
        ("rolled_back", "completed"),
        ("aborted", "running"),
        ("unknown", "running"),
    ]
    for current, target in illegal:
        assert can_transition(current, target) is False
        with pytest.raises(InvalidTransitionError):
            assert_transition(current, target)
    for terminal in ("completed", "rolled_back", "aborted"):
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()


@pytest.mark.parametrize(
    ("actual_rto", "actual_rpo", "target_rto", "target_rpo", "rto_met", "rpo_met", "metrics_met"),
    [
        (300, 60, 300, 60, True, True, True),  # boundary: equality counts as met
        (299.9, 59.9, 300, 60, True, True, True),
        (0, 0, 300, 60, True, True, True),
        (301, 30, 300, 60, False, True, False),
        (120, 61, 300, 60, True, False, False),
        (301, 61, 300, 60, False, False, False),
        (None, 30, 300, 60, None, True, False),
        (120, None, 300, 60, True, None, False),
        (None, None, 300, 60, None, None, False),
    ],
)
def test_evaluate_rto_rpo_rule(actual_rto, actual_rpo, target_rto, target_rpo, rto_met, rpo_met, metrics_met):
    result = evaluate_rto_rpo(actual_rto, actual_rpo, target_rto, target_rpo)
    assert result["rto_met"] is rto_met
    assert result["rpo_met"] is rpo_met
    assert result["metrics_met"] is metrics_met
    assert result["overall_passed"] is metrics_met
    assert is_within_target(actual_rto, target_rto) is rto_met


def test_evaluate_hook_statuses_are_honest():
    base = {
        "steps": [{"step_no": 1, "status": "passed"}],
        "faults": [],
        "actual_rto_seconds": 100,
        "actual_rpo_seconds": 20,
        "target_rto_seconds": 300,
        "target_rpo_seconds": 60,
        "switched_at": "2026-12-20T00:00:00Z",
        "manual_confirmed": True,
        "checked_at": "2026-12-20T00:00:00Z",
    }
    assert evaluate_hook("operator_confirm", base)["status"] == "passed"
    assert evaluate_hook("all_steps_passed", base)["status"] == "passed"
    assert evaluate_hook("faults_recovered", base)["status"] == "passed"
    assert evaluate_hook("switch_completed", base)["status"] == "passed"
    assert evaluate_hook("rto_rpo_within_target", base)["status"] == "passed"
    assert evaluate_hook("rto_within_target", {**base, "actual_rto_seconds": 301})["status"] == "failed"
    assert evaluate_hook("rpo_within_target", {**base, "actual_rpo_seconds": 61})["status"] == "failed"
    assert evaluate_hook("rto_within_target", {**base, "actual_rto_seconds": None})["status"] == "deferred"
    assert evaluate_hook("switch_completed", {**base, "switched_at": None})["status"] == "deferred"
    assert evaluate_hook("external:sap_hana_replication_probe", base)["status"] == "unconfigured"
    assert evaluate_hook("", base)["status"] == "unconfigured"
    assert (
        evaluate_hook("faults_recovered", {**base, "faults": [{"id": 1, "status": "active"}]})["status"]
        == "failed"
    )
    assert (
        evaluate_hook("all_steps_passed", {**base, "steps": [{"step_no": 1, "status": "pending"}]})["status"]
        == "failed"
    )
    assert evaluate_hook("operator_confirm", {**base, "manual_confirmed": False})["status"] == "deferred"
    assert evaluate_hook("all_steps_passed", {**base, "steps": []})["status"] == "passed"


# ---------------------------------------------------------------------------
# End-to-end workflow, metrics, compliance evidence and audit chain
# ---------------------------------------------------------------------------


def test_full_drill_workflow_rto_rpo_met_target_status_archive_audit_and_compliance(api):
    target = _create_target(api, rto_seconds=300, rpo_seconds=60, system_tier="A")
    assert target["last_drill_status"] == "untested"
    assert target["last_drill_passed"] is None
    assert target["system_tier_label"] == "核心"
    assert target["topology"] == {"sync_mode": "semi-sync", "vip": "10.0.0.10"}

    runbook = _create_runbook(api, target_id=target["id"])
    assert runbook["step_count"] == 2
    assert [step["step_no"] for step in runbook["steps"]] == [1, 2]
    assert runbook["steps"][0]["executor_role"] == "DBA"
    assert runbook["steps"][1]["auto_check_hook"] == "faults_recovered"
    assert runbook["estimated_total_seconds"] == 180

    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    assert execution["status"] == "planned"
    assert execution["target_rto_seconds"] == 300
    assert execution["target_rpo_seconds"] == 60
    assert execution["application"] == target["application"]
    assert execution["system_tier"] == "A"
    assert [step["status"] for step in execution["steps"]] == ["pending", "pending"]
    assert execution["steps"][0]["executor_role"] == "DBA"
    assert execution["started_at"] is None

    started = _post(api, f"/executions/{execution_id}/start", json_body={"note": "演练开始"})
    assert started["item"]["status"] == "running"
    assert started["item"]["started_by"] == "ops"
    assert started["item"]["started_at"].endswith("Z")

    # Step 1: manual confirmation hook passes and records attempt/duration/executor.
    step1 = _post(
        api,
        f"/executions/{execution_id}/steps/1/advance",
        json_body={"actual_seconds": 12.5, "note": "主库已冻结写入"},
    )
    step1_log = step1["step"]
    assert step1_log["status"] == "passed"
    assert step1_log["executed_by"] == "ops"
    assert step1_log["executed_role"] == "operator"
    assert step1_log["duration_seconds"] == 12.5
    assert step1_log["note"] == "主库已冻结写入"
    assert step1_log["attempts"][0]["passed"] is True
    assert step1["check"]["hook"] == "operator_confirm"
    assert step1["check"]["status"] == "passed"

    # Explicit step auto-check on the pending step 2 before injecting a fault is green.
    precheck = _post(api, f"/executions/{execution_id}/steps/2/check", json_body={})
    assert precheck["check"]["hook"] == "faults_recovered"
    assert precheck["check"]["status"] == "passed"
    assert precheck["step"]["status"] == "pending"

    # Inject a fault: step 2's automatic check must veto the attempt.
    injected = _post(
        api,
        f"/executions/{execution_id}/faults",
        json_body={
            "fault_type": "replication_lag",
            "component": "mysql-primary",
            "description": "人为注入 30s 复制延迟",
        },
        expect=201,
    )
    assert injected["fault"]["id"] == 1
    assert injected["fault"]["status"] == "active"
    assert injected["fault"]["injected_by"] == "ops"
    assert [f["status"] for f in injected["item"]["fault_injections"]] == ["active"]

    failed_step2 = _post(
        api,
        f"/executions/{execution_id}/steps/2/advance",
        json_body={"note": "故障尚在注入中"},
    )
    assert failed_step2["step"]["status"] == "failed"
    assert failed_step2["check"]["status"] == "failed"
    assert "故障注入记录" in failed_step2["check"]["detail"]
    assert len(failed_step2["step"]["attempts"]) == 1
    assert failed_step2["item"]["status"] == "running"

    # Switch is blocked while a runbook step is not passed.
    blocked_switch = api.client.post(
        f"{API}/executions/{execution_id}/switch", headers=api.operator, json={"actual_rpo_seconds": 30}
    )
    assert blocked_switch.status_code == 409
    assert "步骤未通过" in blocked_switch.json()["detail"]
    assert failed_step2["item"]["switched_at"] is None

    recovered = _post(
        api,
        f"/executions/{execution_id}/faults/1/recover",
        json_body={"note": "取消注入，复制延迟归零"},
    )
    assert recovered["fault"]["status"] == "recovered"
    assert recovered["fault"]["recovered_by"] == "ops"
    assert recovered["fault"]["recovered_at"].endswith("Z")
    duplicate_recover = api.client.post(
        f"{API}/executions/{execution_id}/faults/1/recover", headers=api.operator, json={}
    )
    assert duplicate_recover.status_code == 409

    retried = _post(
        api,
        f"/executions/{execution_id}/steps/2/advance",
        json_body={"actual_seconds": 40, "note": "故障恢复后重试成功"},
    )
    assert retried["step"]["status"] == "passed"
    assert retried["check"]["status"] == "passed"
    assert len(retried["step"]["attempts"]) == 2
    assert [a["passed"] for a in retried["step"]["attempts"]] == [False, True]

    # Boundary metrics: actual == target counts as attained.
    switched = _post(
        api,
        f"/executions/{execution_id}/switch",
        json_body={"actual_rto_seconds": 300, "actual_rpo_seconds": 60, "note": "流量已切至亦庄"},
    )
    assert switched["item"]["status"] == "switched"
    assert switched["item"]["actual_rto_seconds"] == 300
    assert switched["item"]["actual_rpo_seconds"] == 60
    assert switched["item"]["rto_met"] is True
    assert switched["item"]["rpo_met"] is True
    assert switched["item"]["overall_passed"] is None
    assert switched["item"]["switched_at"].endswith("Z")
    assert switched["item"]["verifying_at"] is None

    verified = _post(api, f"/executions/{execution_id}/verify", json_body={"note": "核验通过"})
    assert verified["completed"] is True
    item = verified["item"]
    assert item["status"] == "completed"
    assert item["overall_passed"] is True
    assert item["conclusion"] == "passed"
    assert item["rto_met"] is True
    assert item["rpo_met"] is True
    assert item["metrics_met"] is True
    assert item["verifying_at"] is not None
    assert item["finished_at"] is not None
    assert len(item["check_results"]) == 1
    assert item["latest_verification"]["hard_gates_passed"] is True
    assert all(check["status"] == "passed" for check in item["latest_verification"]["checks"])
    assert [check["hook"] for check in item["check_results"][0]["checks"]] == [
        "operator_confirm",
        "faults_recovered",
    ]
    assert item["fault_injections"][0]["status"] == "recovered"

    # Target tracks the latest drill attainment.
    target_after = api.client.get(f"{API}/targets/{target['id']}", headers=api.viewer)
    assert target_after.status_code == 200
    target_item = target_after.json()["item"]
    assert target_item["last_drill_status"] == "passed"
    assert target_item["last_drill_passed"] is True
    assert target_item["last_drill_id"] == execution_id
    assert target_item["last_drill_at"].endswith("Z")

    # Archive conclusion (idempotent second call does not duplicate the audit row).
    archived = _post(
        api,
        f"/executions/{execution_id}/archive",
        json_body={"summary": "核心账务系统季度灾备演练达标，RTO/RPO 均为目标边界值。"},
    )
    assert archived["archived"] is True
    assert archived["already_archived"] is False
    archived_item = archived["item"]
    assert archived_item["archived"] is True
    assert archived_item["archived_by"] == "ops"
    assert archived_item["archived_at"].endswith("Z")
    assert "季度灾备演练达标" in archived_item["archive_summary"]
    repeated = _post(api, f"/executions/{execution_id}/archive", json_body={"summary": "重复归档"})
    assert repeated["archived"] is True
    assert repeated["already_archived"] is True
    assert repeated["item"]["archive_summary"] == archived_item["archive_summary"]

    # Report endpoint returns the same evidence shape as the compliance collector.
    report = api.client.get(f"{API}/executions/{execution_id}/report", headers=api.viewer)
    assert report.status_code == 200
    report_item = report.json()["item"]
    assert report_item["evidence_type"] == "dr_bcm_drill_execution"
    assert report_item["code"] == execution["code"]

    db = api.session_local()
    try:
        rows = db.query(AuditLog).filter(AuditLog.module == "DR_BCM").order_by(AuditLog.id.asc()).all()
        actions = [row.action for row in rows]
        assert actions == [
            "DR_TARGET_CREATED",
            "DR_RUNBOOK_CREATED",
            "DR_DRILL_CREATED",
            "DR_DRILL_STARTED",
            "DR_DRILL_STEP_ADVANCED",
            "DR_DRILL_STEP_CHECKED",
            "DR_DRILL_FAULT_INJECTED",
            "DR_DRILL_STEP_ADVANCED",
            "DR_DRILL_FAULT_RECOVERED",
            "DR_DRILL_STEP_ADVANCED",
            "DR_DRILL_SWITCHED",
            "DR_DRILL_COMPLETED",
            "DR_DRILL_ARCHIVED",
        ]
        assert actions.count("DR_DRILL_ARCHIVED") == 1
        assert all(row.prev_hash and row.entry_hash for row in rows)
        assert all(row.username == "ops" for row in rows)
        chain = verify_audit_chain(db)
        assert chain["ok"] is True
        assert chain["first_break_id"] is None
        assert chain["checked"] >= len(rows)

        now = utc_now()
        evidence = collect_dr_bcm_compliance(db, now - timedelta(hours=1), now + timedelta(hours=1))
        assert len(evidence) == 1
        record = evidence[0]
        assert record["code"] == execution["code"]
        assert record["status"] == "completed"
        assert record["archived"] is True
        assert record["archived_by"] == "ops"
        assert record["conclusion"] == "passed"
        assert record["overall_passed"] is True
        assert record["actual_rto_seconds"] == 300
        assert record["actual_rpo_seconds"] == 60
        assert record["target_rto_seconds"] == 300
        assert record["target_rpo_seconds"] == 60
        assert record["rto_met"] is True
        assert record["rpo_met"] is True
        assert len(record["step_logs"]) == 2
        assert record["step_logs"][1]["attempts"][0]["passed"] is False
        assert record["step_logs"][1]["attempts"][1]["passed"] is True
        assert record["fault_injections"][0]["status"] == "recovered"
        assert record["runbook_snapshot"]["code"] == runbook["code"]
        assert "季度" in record["archive_summary"]
        assert collect_dr_bcm_compliance(db, now + timedelta(hours=2), now + timedelta(hours=3)) == []
    finally:
        db.close()


def test_drill_misses_rto_and_rpo_marks_failed_and_exports_evidence(api):
    # Scenario A: RTO missed, RPO exactly on the boundary; a metric hook also reports failure.
    target = _create_target(api, rto_seconds=300, rpo_seconds=60)
    steps = [
        {
            "name": "切换并校验指标",
            "action": "切换后核对 RTO/RPO",
            "executor_role": "SRE",
            "auto_check_hook": "rto_rpo_within_target",
            "estimated_seconds": 30,
        }
    ]
    runbook = _create_runbook(api, target_id=target["id"], steps=steps)
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})
    advanced = _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={})
    # Metric-dependent hook is deferred while still running, never falsely reported as passed.
    assert advanced["step"]["status"] == "passed"
    assert advanced["check"]["status"] == "deferred"
    switched = _post(
        api,
        f"/executions/{execution_id}/switch",
        json_body={"actual_rto_seconds": 301, "actual_rpo_seconds": 60},
    )
    assert switched["item"]["rto_met"] is False
    assert switched["item"]["rpo_met"] is True
    verified = _post(api, f"/executions/{execution_id}/verify", json_body={})
    assert verified["completed"] is True
    item = verified["item"]
    assert item["status"] == "completed"
    assert item["actual_rto_seconds"] == 301
    assert item["actual_rpo_seconds"] == 60
    assert item["rto_met"] is False
    assert item["rpo_met"] is True
    assert item["metrics_met"] is False
    assert item["overall_passed"] is False
    assert item["conclusion"] == "failed"
    assert item["latest_verification"]["hard_gates_passed"] is True
    assert item["latest_verification"]["checks"][0]["status"] == "failed"
    assert "指标未达标" in item["latest_verification"]["checks"][0]["detail"]
    assert "RTO 301.0s/目标 300.0s" in item["latest_verification"]["checks"][0]["detail"]
    # Even a missed target can be archived as a failed-conclusion evidence record.
    archived = _post(api, f"/executions/{execution_id}/archive", json_body={"summary": "RTO 超目标 1 秒，整改"})
    assert archived["item"]["conclusion"] == "failed"
    target_item = api.client.get(f"{API}/targets/{target['id']}", headers=api.viewer).json()["item"]
    assert target_item["last_drill_status"] == "failed"
    assert target_item["last_drill_passed"] is False

    # Scenario B: RTO exactly on the boundary (met) but RPO missed by 1 second.
    target_b = _create_target(api, rto_seconds=300, rpo_seconds=60)
    runbook_b = _create_runbook(api, target_id=target_b["id"], steps=[])
    execution_b = _create_execution(api, target_b["id"], runbook_b["id"])
    execution_b_id = execution_b["id"]
    _post(api, f"/executions/{execution_b_id}/start", json_body={})
    _post(
        api,
        f"/executions/{execution_b_id}/switch",
        json_body={"actual_rto_seconds": 300, "actual_rpo_seconds": 61},
    )
    verified_b = _post(api, f"/executions/{execution_b_id}/verify", json_body={})
    assert verified_b["completed"] is True
    item_b = verified_b["item"]
    assert item_b["status"] == "completed"
    assert item_b["rto_met"] is True
    assert item_b["rpo_met"] is False
    assert item_b["metrics_met"] is False
    assert item_b["overall_passed"] is False
    assert item_b["conclusion"] == "failed"
    assert verified_b["verification"]["checks"] == []  # no runbook hooks configured on scenario B

    db = api.session_local()
    try:
        now = utc_now()
        evidence = collect_dr_bcm_compliance(db, now - timedelta(hours=1), now + timedelta(hours=1))
        by_code = {record["code"]: record for record in evidence}
        assert set(by_code) == {item["code"], item_b["code"]}
        assert by_code[item["code"]]["rto_met"] is False
        assert by_code[item["code"]]["rpo_met"] is True
        assert by_code[item["code"]]["overall_passed"] is False
        assert by_code[item["code"]]["archived"] is True
        assert by_code[item_b["code"]]["rto_met"] is True
        assert by_code[item_b["code"]]["rpo_met"] is False
        assert by_code[item_b["code"]]["overall_passed"] is False
        assert by_code[item_b["code"]]["conclusion"] == "failed"
        assert by_code[item_b["code"]]["archived"] is False
    finally:
        db.close()


def test_unknown_hook_is_unconfigured_and_cannot_fake_pass(api):
    target = _create_target(api)
    steps = [
        {
            "name": "外部复制探针校验",
            "action": "调用尚未接入的外部探针",
            "executor_role": "DBA",
            "auto_check_hook": "external:sap_hana_replication_probe",
            "estimated_seconds": 20,
        }
    ]
    runbook = _create_runbook(api, target_id=target["id"], steps=steps)
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})
    advanced = _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={})
    assert advanced["check"]["status"] == "unconfigured"
    assert advanced["check"]["passed"] is False
    assert advanced["step"]["status"] == "passed"  # human action recorded, probe honestly unconfigured

    explicit = _post(api, f"/executions/{execution_id}/steps/1/check", json_body={})
    assert explicit["check"]["status"] == "unconfigured"
    assert explicit["check"]["hook"] == "external:sap_hana_replication_probe"

    _post(
        api,
        f"/executions/{execution_id}/switch",
        json_body={"actual_rto_seconds": 100, "actual_rpo_seconds": 10},
    )
    verified = _post(api, f"/executions/{execution_id}/verify", json_body={})
    item = verified["item"]
    assert verified["completed"] is True
    assert item["status"] == "completed"
    assert item["rto_met"] is True and item["rpo_met"] is True
    assert item["latest_verification"]["checks_passed"] is False
    assert item["latest_verification"]["checks"][0]["status"] == "unconfigured"
    assert item["overall_passed"] is False
    assert item["conclusion"] == "failed"


def test_step_without_hook_reports_unconfigured_on_check_and_does_not_block(api):
    target = _create_target(api)
    steps = [
        {
            "name": "人工确认业务只读",
            "action": "业务方确认只读模式正常",
            "executor_role": "应用运维",
            "auto_check_hook": "",
            "estimated_seconds": 10,
        }
    ]
    runbook = _create_runbook(api, target_id=target["id"], steps=steps)
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})
    checked = _post(api, f"/executions/{execution_id}/steps/1/check", json_body={})
    assert checked["check"]["status"] == "unconfigured"
    assert "未配置" in checked["check"]["detail"]
    advanced = _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={})
    assert advanced["check"] is None
    assert advanced["step"]["status"] == "passed"
    _post(
        api,
        f"/executions/{execution_id}/switch",
        json_body={"actual_rto_seconds": 100, "actual_rpo_seconds": 10},
    )
    verified = _post(api, f"/executions/{execution_id}/verify", json_body={})
    assert verified["item"]["overall_passed"] is True
    assert verified["item"]["latest_verification"]["checks_passed"] is True
    assert verified["item"]["latest_verification"]["checks"] == []


# ---------------------------------------------------------------------------
# Illegal state transitions through the API (409) and terminal immutability
# ---------------------------------------------------------------------------


def test_illegal_transitions_from_planned_and_terminal_aborted(api):
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"])
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]

    for path, body, word in [
        (f"/executions/{execution_id}/switch", {}, "切换"),
        (f"/executions/{execution_id}/verify", {}, "校验"),
        (f"/executions/{execution_id}/rollback", {}, "回切"),
        (f"/executions/{execution_id}/steps/1/advance", {}, "推进步骤"),
        (f"/executions/{execution_id}/archive", {}, "归档"),
        (f"/executions/{execution_id}/steps/1/check", {}, "自动校验"),
        (f"/executions/{execution_id}/faults", {"fault_type": "net", "description": "x"}, "注入故障"),
    ]:
        resp = api.client.post(f"{API}{path}", headers=api.operator, json=body)
        assert resp.status_code == 409, (path, resp.status_code, resp.text)
        assert word in resp.json()["detail"]
        assert "planned" in resp.json()["detail"]

    aborted = _post(api, f"/executions/{execution_id}/abort", json_body={"reason": "计划取消"})
    assert aborted["item"]["status"] == "aborted"
    assert aborted["item"]["conclusion"] == "aborted"
    assert aborted["item"]["finished_at"] is not None
    assert aborted["item"]["overall_passed"] is None
    for path, body in [
        (f"/executions/{execution_id}/start", {}),
        (f"/executions/{execution_id}/switch", {}),
        (f"/executions/{execution_id}/verify", {}),
        (f"/executions/{execution_id}/rollback", {}),
        (f"/executions/{execution_id}/abort", {}),
    ]:
        resp = api.client.post(f"{API}{path}", headers=api.operator, json=body)
        assert resp.status_code == 409, (path, resp.status_code, resp.text)
        assert "aborted" in resp.json()["detail"]
    # A drill aborted before it ever started must not overwrite the target's last drill result.
    target_item = api.client.get(f"{API}/targets/{target['id']}", headers=api.viewer).json()["item"]
    assert target_item["last_drill_status"] == "untested"
    assert target_item["last_drill_id"] is None
    # Aborted is terminal but can still be archived as an evidence record.
    archived = _post(api, f"/executions/{execution_id}/archive", json_body={"summary": "计划取消留档"})
    assert archived["item"]["archived"] is True


def test_running_guards_block_skip_ahead_and_abort_from_running(api):
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"])
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})

    for path, body, word in [
        (f"/executions/{execution_id}/start", {}, "开始"),
        (f"/executions/{execution_id}/verify", {}, "校验"),
        (f"/executions/{execution_id}/rollback", {}, "回切"),
        (f"/executions/{execution_id}/archive", {}, "归档"),
    ]:
        resp = api.client.post(f"{API}{path}", headers=api.operator, json=body)
        assert resp.status_code == 409, (path, resp.status_code, resp.text)
        assert word in resp.json()["detail"]
        assert "running" in resp.json()["detail"]

    # Switch before all runbook steps pass is a state conflict too.
    early_switch = api.client.post(
        f"{API}/executions/{execution_id}/switch",
        headers=api.operator,
        json={"actual_rto_seconds": 10, "actual_rpo_seconds": 5},
    )
    assert early_switch.status_code == 409
    assert "Runbook 步骤未通过" in early_switch.json()["detail"]

    # Out-of-order step and nonexistent step.
    out_of_order = api.client.post(
        f"{API}/executions/{execution_id}/steps/2/advance", headers=api.operator, json={}
    )
    assert out_of_order.status_code == 409
    assert "请先执行步骤 1" in out_of_order.json()["detail"]
    missing_step = api.client.post(
        f"{API}/executions/{execution_id}/steps/9/advance", headers=api.operator, json={}
    )
    assert missing_step.status_code == 404
    assert "步骤 9 不存在" in missing_step.json()["detail"]
    missing_check = api.client.post(
        f"{API}/executions/{execution_id}/steps/9/check", headers=api.operator, json={}
    )
    assert missing_check.status_code == 404

    # Record a failed manual step then retry it; a passed step is immutable.
    failed = _post(
        api, f"/executions/{execution_id}/steps/1/advance", json_body={"passed": False, "note": "检查未通过"}
    )
    assert failed["step"]["status"] == "failed"
    passed = _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={"note": "整改后重试"})
    assert passed["step"]["status"] == "passed"
    repeat = api.client.post(
        f"{API}/executions/{execution_id}/steps/1/advance", headers=api.operator, json={}
    )
    assert repeat.status_code == 409
    assert "不可重复执行" in repeat.json()["detail"]

    # Missing fault record returns 404.
    missing_fault = api.client.post(
        f"{API}/executions/{execution_id}/faults/99/recover", headers=api.operator, json={}
    )
    assert missing_fault.status_code == 404
    assert "故障注入记录不存在" in missing_fault.json()["detail"]

    aborted = _post(api, f"/executions/{execution_id}/abort", json_body={"reason": "基础环境异常"})
    assert aborted["item"]["status"] == "aborted"
    target_item = api.client.get(f"{API}/targets/{target['id']}", headers=api.viewer).json()["item"]
    assert target_item["last_drill_status"] == "aborted"
    assert target_item["last_drill_passed"] is None


def test_verify_blocked_stays_verifying_then_completes_and_terminal_blocks(api):
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"], steps=[_default_steps()[0]])
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})
    _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={})

    # Switch without RPO: allowed to record switch, but verification must remain blocked.
    switched = _post(api, f"/executions/{execution_id}/switch", json_body={"actual_rto_seconds": 120})
    assert switched["item"]["status"] == "switched"
    assert switched["item"]["actual_rpo_seconds"] is None
    assert switched["item"]["rpo_met"] is None

    blocked = _post(api, f"/executions/{execution_id}/verify", json_body={})
    assert blocked["completed"] is False
    assert blocked["item"]["status"] == "verifying"
    assert blocked["item"]["overall_passed"] is None
    assert blocked["item"]["verifying_at"] is not None
    assert blocked["verification"]["hard_gates_passed"] is False
    assert any("缺少实际 RPO" in msg for msg in blocked["verification"]["blockers"])
    blocked_again = _post(api, f"/executions/{execution_id}/verify", json_body={})
    assert blocked_again["completed"] is False
    assert blocked_again["item"]["status"] == "verifying"
    assert len(blocked_again["item"]["check_results"]) == 2

    # Inject a fault during verifying: still blocked until recovered.
    _post(
        api,
        f"/executions/{execution_id}/faults",
        json_body={"fault_type": "network_partition", "component": "vip"},
        expect=201,
    )
    still_blocked = _post(
        api,
        f"/executions/{execution_id}/verify",
        json_body={"actual_rpo_seconds": 30},
    )
    assert still_blocked["completed"] is False
    assert still_blocked["item"]["status"] == "verifying"
    assert still_blocked["verification"]["rto_met"] is True
    assert still_blocked["verification"]["rpo_met"] is True
    assert any("尚未恢复" in msg for msg in still_blocked["verification"]["blockers"])
    _post(api, f"/executions/{execution_id}/faults/1/recover", json_body={})

    completed = _post(api, f"/executions/{execution_id}/verify", json_body={"note": "指标齐备"})
    assert completed["completed"] is True
    item = completed["item"]
    assert item["status"] == "completed"
    assert item["overall_passed"] is True
    assert item["rto_met"] is True and item["rpo_met"] is True
    assert len(item["check_results"]) == 4

    # Completed is terminal: every workflow write is rejected with 409.
    for path, body in [
        (f"/executions/{execution_id}/start", {}),
        (f"/executions/{execution_id}/switch", {}),
        (f"/executions/{execution_id}/verify", {}),
        (f"/executions/{execution_id}/rollback", {}),
        (f"/executions/{execution_id}/abort", {}),
        (f"/executions/{execution_id}/steps/1/advance", {}),
        (f"/executions/{execution_id}/faults", {"fault_type": "x"}),
    ]:
        resp = api.client.post(f"{API}{path}", headers=api.operator, json=body)
        assert resp.status_code == 409, (path, resp.status_code, resp.text)
        assert "completed" in resp.json()["detail"]


def test_one_click_rollback_from_verifying_and_switched(api):
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"], steps=[_default_steps()[0]])
    execution = _create_execution(api, target["id"], runbook["id"])
    execution_id = execution["id"]
    _post(api, f"/executions/{execution_id}/start", json_body={})
    _post(api, f"/executions/{execution_id}/steps/1/advance", json_body={})
    _post(
        api,
        f"/executions/{execution_id}/switch",
        json_body={"actual_rto_seconds": 100, "actual_rpo_seconds": 10},
    )
    # A fault injected before verification keeps the execution in verifying.
    _post(api, f"/executions/{execution_id}/faults", json_body={"fault_type": "dns_outage"}, expect=201)
    blocked = _post(api, f"/executions/{execution_id}/verify", json_body={})
    assert blocked["item"]["status"] == "verifying"

    rollback = _post(
        api, f"/executions/{execution_id}/rollback", json_body={"reason": "校验发现 DNS 异常，一键回切"}
    )
    item = rollback["item"]
    assert item["status"] == "rolled_back"
    assert item["conclusion"] == "rolled_back"
    assert "DNS" in item["conclusion_note"]
    assert item["overall_passed"] is False
    assert item["finished_at"] is not None
    target_item = api.client.get(f"{API}/targets/{target['id']}", headers=api.viewer).json()["item"]
    assert target_item["last_drill_status"] == "failed"
    assert target_item["last_drill_passed"] is False
    for path, body in [
        (f"/executions/{execution_id}/verify", {}),
        (f"/executions/{execution_id}/rollback", {}),
        (f"/executions/{execution_id}/abort", {}),
        (f"/executions/{execution_id}/switch", {}),
        (f"/executions/{execution_id}/start", {}),
    ]:
        resp = api.client.post(f"{API}{path}", headers=api.operator, json=body)
        assert resp.status_code == 409, (path, resp.status_code, resp.text)
        assert "rolled_back" in resp.json()["detail"]
    # Rolled back is terminal and archiveable.
    archived = _post(api, f"/executions/{execution_id}/archive", json_body={})
    assert archived["item"]["archived"] is True
    assert archived["item"]["conclusion"] == "rolled_back"

    # Direct one-click rollback from switched (before verification starts).
    execution_b = _create_execution(api, target["id"], runbook["id"])
    execution_b_id = execution_b["id"]
    _post(api, f"/executions/{execution_b_id}/start", json_body={})
    _post(api, f"/executions/{execution_b_id}/steps/1/advance", json_body={})
    _post(
        api,
        f"/executions/{execution_b_id}/switch",
        json_body={"actual_rto_seconds": 50, "actual_rpo_seconds": 5},
    )
    rolled = _post(api, f"/executions/{execution_b_id}/rollback", json_body={})
    assert rolled["item"]["status"] == "rolled_back"
    assert rolled["item"]["conclusion_note"] == "已执行一键回切"
    db = api.session_local()
    try:
        actions = [row.action for row in db.query(AuditLog).filter(AuditLog.module == "DR_BCM").all()]
        assert actions.count("DR_DRILL_ROLLBACK") == 2
        assert "DR_DRILL_VERIFY_BLOCKED" in actions
        assert verify_audit_chain(db)["ok"] is True
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Compliance collector: time range, naive UTC normalization, missing table
# ---------------------------------------------------------------------------


def test_collect_dr_bcm_compliance_time_range_naive_utc_and_non_terminal_exclusion(api):
    _target, _runbook, finished = _complete_drill(api)
    target2 = _create_target(api)
    runbook2 = _create_runbook(api, target_id=target2["id"], steps=[])
    planned = _create_execution(api, target2["id"], runbook2["id"])

    db = api.session_local()
    try:
        row = db.get(DrDrillExecution, finished["id"])
        assert row is not None
        row.finished_at = datetime(2026, 1, 10, 12, 0, 0)
        row.archived = False
        row.archived_at = None
        db.commit()

        # Inclusive [start, end] on finished_at (naive UTC).
        assert [
            e["code"]
            for e in collect_dr_bcm_compliance(
                db, datetime(2026, 1, 10, 12, 0, 0), datetime(2026, 1, 10, 12, 0, 0)
            )
        ] == [finished["code"]]
        assert (
            collect_dr_bcm_compliance(
                db, datetime(2026, 1, 10, 12, 0, 1), datetime(2026, 1, 10, 23, 59, 59)
            )
            == []
        )
        assert (
            collect_dr_bcm_compliance(
                db, datetime(2026, 1, 9, 0, 0, 0), datetime(2026, 1, 10, 11, 59, 59)
            )
            == []
        )

        # Aware datetimes are normalized to naive UTC before comparison.
        tz_plus8 = timezone(timedelta(hours=8))
        assert (
            collect_dr_bcm_compliance(
                db,
                datetime(2026, 1, 10, 20, 30, tzinfo=tz_plus8),  # 12:30 UTC -> after finished_at
                datetime(2026, 1, 10, 23, 0, tzinfo=tz_plus8),
            )
            == []
        )
        assert [
            e["code"]
            for e in collect_dr_bcm_compliance(
                db,
                datetime(2026, 1, 10, 19, 0, tzinfo=tz_plus8),  # 11:00 UTC
                datetime(2026, 1, 10, 21, 0, tzinfo=tz_plus8),  # 13:00 UTC
            )
        ] == [finished["code"]]
        assert [
            e["code"]
            for e in collect_dr_bcm_compliance(
                db, datetime(2026, 1, 10, 11, 0, tzinfo=UTC), datetime(2026, 1, 10, 13, 0, tzinfo=UTC)
            )
        ] == [finished["code"]]

        # Archived later: the archive timestamp brings earlier-finished evidence into range.
        row.archived = True
        row.archived_at = datetime(2026, 1, 12, 8, 30, 0)
        db.commit()
        assert [
            e["code"]
            for e in collect_dr_bcm_compliance(
                db, datetime(2026, 1, 11, 0, 0, 0), datetime(2026, 1, 12, 23, 59, 59)
            )
        ] == [finished["code"]]
        assert [
            e["code"]
            for e in collect_dr_bcm_compliance(db, "2026-01-10T11:00:00Z", "2026-01-10T13:00:00Z")
        ] == [finished["code"]]
        # ISO strings with timezone offset also normalize correctly.
        assert (
            collect_dr_bcm_compliance(db, "2026-01-10T20:30:00+08:00", "2026-01-10T23:00:00+08:00")
            == []
        )

        # Non-terminal execution is never exported even though it was created within the range.
        big_start = datetime(2020, 1, 1, 0, 0, 0)
        big_end = datetime(2030, 1, 1, 0, 0, 0)
        evidence_all = collect_dr_bcm_compliance(db, big_start, big_end)
        codes = [e["code"] for e in evidence_all]
        assert finished["code"] in codes
        assert planned["code"] not in codes
        assert codes == [e["code"] for e in sorted(evidence_all, key=lambda e: e["id"])]

        with pytest.raises(ValueError):
            collect_dr_bcm_compliance(db, datetime(2026, 1, 12), datetime(2026, 1, 10))
    finally:
        db.close()

    # Older DB without DR/BCM tables degrades to an empty evidence list.
    bare_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    BareSession = sessionmaker(autocommit=False, autoflush=False, bind=bare_engine)
    bare = BareSession()
    try:
        assert collect_dr_bcm_compliance(bare, datetime(2026, 1, 1), datetime(2026, 1, 2)) == []
    finally:
        bare.close()
        bare_engine.dispose()


# ---------------------------------------------------------------------------
# RBAC, validation, CRUD, 404s and audit coverage
# ---------------------------------------------------------------------------


def test_authentication_and_rbac_permissions(api):
    # Anonymous access is rejected across reads and writes.
    assert api.client.get(f"{API}/targets").status_code == 401
    assert api.client.get(f"{API}/runbooks").status_code == 401
    assert api.client.get(f"{API}/executions").status_code == 401
    assert api.client.get(f"{API}/compliance").status_code == 401
    assert (
        api.client.post(
            f"{API}/targets", json={"application": "x", "rto_seconds": 1, "rpo_seconds": 1}
        ).status_code
        == 401
    )
    assert api.client.post(f"{API}/runbooks", json={"name": "x"}).status_code == 401
    assert (
        api.client.post(f"{API}/executions", json={"target_id": 1, "runbook_id": 1}).status_code == 401
    )

    target = _create_target(api, headers=api.operator)
    runbook = _create_runbook(api, headers=api.operator, target_id=target["id"])
    execution = _create_execution(api, target["id"], runbook["id"], headers=api.operator)
    execution_id = execution["id"]

    # Viewer can read everything but cannot write or advance any workflow.
    for path in (
        "/targets",
        "/runbooks",
        "/executions",
        f"/targets/{target['id']}",
        f"/executions/{execution_id}",
    ):
        resp = api.client.get(f"{API}{path}", headers=api.viewer)
        assert resp.status_code == 200, (path, resp.text)
    assert api.client.get(f"{API}/compliance", headers=api.viewer).status_code == 200
    viewer_writes = [
        ("/targets", {"application": "viewer-app", "rto_seconds": 60, "rpo_seconds": 10}),
        (f"/targets/{target['id']}", {"application": "viewer-app"}),
        ("/runbooks", {"name": "viewer-runbook"}),
        (f"/runbooks/{runbook['id']}", {"name": "viewer-runbook"}),
        ("/executions", {"target_id": target["id"], "runbook_id": runbook["id"]}),
        (f"/executions/{execution_id}/start", {}),
        (f"/executions/{execution_id}/steps/1/advance", {}),
        (f"/executions/{execution_id}/switch", {}),
        (f"/executions/{execution_id}/verify", {}),
        (f"/executions/{execution_id}/rollback", {}),
        (f"/executions/{execution_id}/abort", {}),
        (f"/executions/{execution_id}/archive", {}),
        (f"/executions/{execution_id}/faults", {"fault_type": "x"}),
    ]
    put_paths = {f"/targets/{target['id']}", f"/runbooks/{runbook['id']}"}
    for path, body in viewer_writes:
        method = api.client.put if path in put_paths else api.client.post
        resp = method(f"{API}{path}", headers=api.viewer, json=body)
        assert resp.status_code == 403, (path, resp.status_code, resp.text)
        assert "权限不足" in resp.json()["detail"]
    # Viewer mutations never changed the execution state.
    assert (
        api.client.get(f"{API}/executions/{execution_id}", headers=api.admin).json()["item"]["status"]
        == "planned"
    )

    # Operator is allowed to run workflows and CRUD, but deletion is admin-only.
    assert api.client.delete(f"{API}/targets/{target['id']}", headers=api.operator).status_code == 403
    assert api.client.delete(f"{API}/runbooks/{runbook['id']}", headers=api.operator).status_code == 403
    assert "DR_TARGET_DELETED" not in _audit_actions(api.session_local)

    # Create an unreferenced pair as operator, then delete in admin order (runbook -> target).
    disposable_target = _create_target(api, headers=api.operator)
    disposable_runbook = _create_runbook(api, headers=api.operator, target_id=disposable_target["id"])
    # Admin cannot delete a target still referenced by a runbook.
    refused = api.client.delete(f"{API}/targets/{disposable_target['id']}", headers=api.admin)
    assert refused.status_code == 409
    assert "关联 Runbook" in refused.json()["detail"]
    # Admin cannot delete a runbook referenced by an execution.
    referenced = api.client.delete(f"{API}/runbooks/{runbook['id']}", headers=api.admin)
    assert referenced.status_code == 409
    assert "演练执行引用" in referenced.json()["detail"]
    ok_runbook = api.client.delete(f"{API}/runbooks/{disposable_runbook['id']}", headers=api.admin)
    assert ok_runbook.status_code == 200
    assert ok_runbook.json() == {"ok": True}
    ok_target = api.client.delete(f"{API}/targets/{disposable_target['id']}", headers=api.admin)
    assert ok_target.status_code == 200
    assert (
        api.client.get(f"{API}/targets/{disposable_target['id']}", headers=api.admin).status_code == 404
    )
    # Admin can also execute workflows (role hierarchy operator <= admin).
    started = _post(api, f"/executions/{execution_id}/start", headers=api.admin, json_body={})
    assert started["item"]["status"] == "running"

    db = api.session_local()
    try:
        actions = [row.action for row in db.query(AuditLog).filter(AuditLog.module == "DR_BCM").all()]
        assert "DR_RUNBOOK_DELETED" in actions
        assert "DR_TARGET_DELETED" in actions
        assert "DR_DRILL_STARTED" in actions
        assert verify_audit_chain(db)["ok"] is True
        denied = (
            db.query(AuditLog)
            .filter(AuditLog.action.in_(["ROLE_DENIED", "PERMISSION_DENIED"]))
            .count()
        )
        assert denied > 0
    finally:
        db.close()


def test_crud_validation_conflicts_and_404_details(api):
    # Validation: tier, negative/finite, extra fields, duplicate code.
    bad_tier = api.client.post(
        f"{API}/targets",
        headers=api.operator,
        json={"application": "x", "system_tier": "D", "rto_seconds": 1, "rpo_seconds": 1},
    )
    assert bad_tier.status_code == 400
    assert "A / B / C" in bad_tier.json()["detail"]
    negative = api.client.post(
        f"{API}/targets",
        headers=api.operator,
        json={"application": "x", "rto_seconds": -1, "rpo_seconds": 1},
    )
    assert negative.status_code == 422
    extra = api.client.post(
        f"{API}/targets",
        headers=api.operator,
        json={"application": "x", "rto_seconds": 1, "rpo_seconds": 1, "unknown_field": 1},
    )
    assert extra.status_code == 422
    blank_app = api.client.post(
        f"{API}/targets",
        headers=api.operator,
        json={"application": "   ", "rto_seconds": 1, "rpo_seconds": 1},
    )
    assert blank_app.status_code == 400

    code = f"DRT-UNIQ-{_suffix()}"
    target = _create_target(api, code=code, system_tier="b")
    assert target["system_tier"] == "B"
    duplicate = api.client.post(
        f"{API}/targets",
        headers=api.operator,
        json={"code": code, "application": "dup", "rto_seconds": 1, "rpo_seconds": 1},
    )
    assert duplicate.status_code == 409
    assert "已存在" in duplicate.json()["detail"]

    # Update target with partial fields, clearing optional string fields and replacing topology.
    updated = api.client.put(
        f"{API}/targets/{target['id']}",
        headers=api.operator,
        json={
            "tier": "C",
            "rto_seconds": 900,
            "owner": "",
            "topology": {"sync_mode": "async"},
            "application": "payments-clearing",
        },
    )
    assert updated.status_code == 200, updated.text
    updated_item = updated.json()["item"]
    assert updated_item["system_tier"] == "C"
    assert updated_item["rto_seconds"] == 900
    assert updated_item["rpo_seconds"] == 60
    assert updated_item["owner"] == ""
    assert updated_item["topology"] == {"sync_mode": "async"}
    assert updated_item["application"] == "payments-clearing"
    # Changing code to an existing code conflicts.
    conflict_code = _create_target(api)
    try_dup = api.client.put(
        f"{API}/targets/{conflict_code['id']}", headers=api.operator, json={"code": code}
    )
    assert try_dup.status_code == 409
    # Listing filters.
    listed = api.client.get(f"{API}/targets?tier=C&application=payments-clearing", headers=api.viewer)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [target["id"]]
    assert listed.json()["total"] == 1
    assert api.client.get(f"{API}/targets?tier=Z", headers=api.viewer).status_code == 400

    # Runbook validation + aliases for step fields, then update reorders/replaces steps.
    bad_mode = api.client.post(
        f"{API}/runbooks", headers=api.operator, json={"name": "x", "mode": "bogus"}
    )
    assert bad_mode.status_code == 400
    missing_target = api.client.post(
        f"{API}/runbooks", headers=api.operator, json={"name": "x", "target_id": 999999}
    )
    assert missing_target.status_code == 404
    assert missing_target.json()["detail"] == "灾备目标不存在"
    runbook = _create_runbook(
        api,
        target_id=target["id"],
        steps=[
            {
                "title": "第一步",
                "instruction": "执行动作",
                "role": "DBA",
                "check_hook": "operator_confirm",
                "estimated_duration_seconds": 11,
            },
            {"name": "第二步", "executor_role": "网络", "estimated_seconds": 22},
        ],
    )
    assert runbook["steps"][0] == {
        "step_no": 1,
        "name": "第一步",
        "action": "执行动作",
        "executor_role": "DBA",
        "auto_check_hook": "operator_confirm",
        "estimated_seconds": 11.0,
    }
    assert runbook["steps"][1]["auto_check_hook"] == ""
    assert runbook["estimated_total_seconds"] == 33.0
    updated_runbook = api.client.put(
        f"{API}/runbooks/{runbook['id']}",
        headers=api.operator,
        json={
            "name": "回切 Runbook v2",
            "mode": "failback",
            "version": "2.0",
            "steps": [
                {"name": "唯一回切步骤", "executor_role": "SRE", "auto_check_hook": "switch_completed"}
            ],
        },
    )
    assert updated_runbook.status_code == 200, updated_runbook.text
    rb_item = updated_runbook.json()["item"]
    assert rb_item["mode"] == "failback"
    assert rb_item["version"] == "2.0"
    assert rb_item["step_count"] == 1
    assert rb_item["steps"][0]["step_no"] == 1
    rb_get = api.client.get(f"{API}/runbooks/{runbook['id']}", headers=api.viewer)
    assert rb_get.status_code == 200 and rb_get.json()["item"]["name"] == "回切 Runbook v2"
    rb_list = api.client.get(f"{API}/runbooks?target_id={target['id']}&mode=failback", headers=api.viewer)
    assert [item["id"] for item in rb_list.json()["items"]] == [runbook["id"]]
    assert api.client.get(f"{API}/runbooks?mode=bad", headers=api.viewer).status_code == 400

    # Execution creation validates references, binding conflict, duplicate code, unknown extras.
    missing_target_exec = api.client.post(
        f"{API}/executions", headers=api.operator, json={"target_id": 999999, "runbook_id": runbook["id"]}
    )
    assert missing_target_exec.status_code == 404
    assert missing_target_exec.json()["detail"] == "灾备目标不存在"
    missing_runbook_exec = api.client.post(
        f"{API}/executions", headers=api.operator, json={"target_id": target["id"], "runbook_id": 999999}
    )
    assert missing_runbook_exec.status_code == 404
    assert missing_runbook_exec.json()["detail"] == "Runbook 预案不存在"
    other_target = _create_target(api)
    conflict_bind = api.client.post(
        f"{API}/executions",
        headers=api.operator,
        json={"target_id": other_target["id"], "runbook_id": runbook["id"]},
    )
    assert conflict_bind.status_code == 409
    assert "未绑定该灾备目标" in conflict_bind.json()["detail"]
    exec_code = f"DRE-UNIQ-{_suffix()}"
    execution = _create_execution(
        api,
        target["id"],
        runbook["id"],
        code=exec_code,
        name="",
        fault_injections=[{"kind": "cpu_pressure", "target": "app-node-01", "note": "预置故障注入"}],
    )
    assert execution["code"] == exec_code
    assert "payments-clearing" in execution["name"]
    assert execution["fault_injections"][0]["fault_type"] == "cpu_pressure"
    assert execution["fault_injections"][0]["component"] == "app-node-01"
    duplicate_exec = api.client.post(
        f"{API}/executions",
        headers=api.operator,
        json={"code": exec_code, "target_id": target["id"], "runbook_id": runbook["id"]},
    )
    assert duplicate_exec.status_code == 409
    bad_exec_extra = api.client.post(
        f"{API}/executions",
        headers=api.operator,
        json={"target_id": target["id"], "runbook_id": runbook["id"], "unexpected": True},
    )
    assert bad_exec_extra.status_code == 422
    bad_exec_mode = api.client.post(
        f"{API}/executions",
        headers=api.operator,
        json={"target_id": target["id"], "runbook_id": runbook["id"], "mode": "chaos"},
    )
    assert bad_exec_mode.status_code == 400

    # Runbook snapshot is frozen: the execution captured the updated runbook version.
    assert execution["steps"][0]["name"] == "唯一回切步骤"
    assert execution["runbook_snapshot"]["version"] == "2.0"

    # List filters, report, 404 details.
    listed_exec = api.client.get(
        f"{API}/executions?status=planned&target_id={target['id']}", headers=api.viewer
    )
    assert [item["id"] for item in listed_exec.json()["items"]] == [execution["id"]]
    assert api.client.get(f"{API}/executions?status=bogus", headers=api.viewer).status_code == 400
    # Hidden alias /drills serves the same collection.
    alias_list = api.client.get(f"{API}/drills?status=planned", headers=api.viewer)
    assert alias_list.status_code == 200
    assert [item["id"] for item in alias_list.json()["items"]] == [execution["id"]]
    assert api.client.get(f"{API}/drills/{execution['id']}", headers=api.viewer).status_code == 200
    assert api.client.get(f"{API}/targets/999999", headers=api.viewer).status_code == 404
    assert (
        api.client.get(f"{API}/targets/999999", headers=api.viewer).json()["detail"] == "灾备目标不存在"
    )
    assert (
        api.client.get(f"{API}/runbooks/999999", headers=api.viewer).json()["detail"] == "Runbook 预案不存在"
    )
    assert (
        api.client.get(f"{API}/executions/999999", headers=api.viewer).json()["detail"] == "演练执行记录不存在"
    )
    assert api.client.put(f"{API}/targets/999999", headers=api.operator, json={"owner": "x"}).status_code == 404
    assert api.client.put(f"{API}/runbooks/999999", headers=api.operator, json={"name": "x"}).status_code == 404
    assert api.client.post(f"{API}/executions/999999/start", headers=api.operator).status_code == 404
    assert api.client.delete(f"{API}/targets/999999", headers=api.admin).status_code == 404
    assert api.client.delete(f"{API}/runbooks/999999", headers=api.admin).status_code == 404
    bad_range = api.client.get(
        f"{API}/compliance?start=2026-12-20T00:00:00Z&end=2026-12-19T00:00:00Z", headers=api.viewer
    )
    assert bad_range.status_code == 400
    assert api.client.get(f"{API}/compliance?start=not-a-date", headers=api.viewer).status_code == 400
    compliance_view = api.client.get(f"{API}/compliance", headers=api.viewer)
    assert compliance_view.status_code == 200
    assert compliance_view.json()["total"] == 0  # nothing terminal yet

    assert (
        api.client.post(
            f"{API}/executions/{execution['id']}/archive", headers=api.operator, json={}
        ).status_code
        == 409
    )
    db = api.session_local()
    try:
        actions = [row.action for row in db.query(AuditLog).filter(AuditLog.module == "DR_BCM").all()]
        assert "DR_TARGET_UPDATED" in actions
        assert "DR_RUNBOOK_UPDATED" in actions
        assert "DR_DRILL_CREATED" in actions
        assert verify_audit_chain(db)["ok"] is True
    finally:
        db.close()


def test_serializers_handle_corrupt_json_and_evidence_shape(api):
    target = _create_target(api)
    runbook = _create_runbook(api, target_id=target["id"], steps=[])
    execution = _create_execution(api, target["id"], runbook["id"])
    db = api.session_local()
    try:
        target_row = db.get(DrSystemTarget, target["id"])
        runbook_row = db.get(DrRunbook, runbook["id"])
        execution_row = db.get(DrDrillExecution, execution["id"])
        assert target_row is not None and runbook_row is not None and execution_row is not None
        # Corrupt JSON columns never crash serializers/evidence builders.
        target_row.topology_json = "{not-json"
        runbook_row.steps_json = "[]"
        execution_row.step_logs_json = "{broken"
        execution_row.fault_injections_json = "not-json"
        execution_row.check_results_json = "{}"
        execution_row.runbook_snapshot_json = "[]"
        db.flush()
        assert serialize_target(target_row)["topology"] == {}
        assert serialize_runbook(runbook_row)["steps"] == []
        serialized = serialize_execution(execution_row)
        assert serialized["steps"] == []
        assert serialized["fault_injections"] == []
        assert serialized["check_results"] == []
        assert serialized["latest_verification"] is None
        assert serialized["runbook_snapshot"] == {}
        evidence = build_execution_evidence(execution_row)
        assert evidence["evidence_type"] == "dr_bcm_drill_execution"
        assert evidence["code"] == execution["code"]
    finally:
        db.close()
