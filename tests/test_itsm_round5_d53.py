"""D-53 regression: staged ITSM approvals, calendar, executions, reviews, exemptions and metrics."""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.core import migrations
from backend.core.database import Base, SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.main import app
from backend.itsm_hub.models import (
    ChangeApproval,
    ChangeExecution,
    ChangePostReview,
    ChangeRequest,
    EmergencyExemption,
)
from backend.itsm_hub.routes import change_center
from backend.models.infra_ops import ChangeWindow
from backend.models.models import AuditLog, User
from backend.release_audit.freeze import ChangeFreezeWindow

pytestmark = pytest.mark.shared_database


def _ensure_user(username: str, role: str = "admin") -> None:
    db = SessionLocal()
    try:
        row = db.query(User).filter(User.username == username).first()
        if row is None:
            row = User(
                username=username,
                password_hash=hash_password("ReviewPass-123!"),
                full_name=username,
                role=role,
                email=f"{username}@bank.test",
                is_active=True,
            )
            db.add(row)
        else:
            row.role = role
            row.is_active = True
        db.commit()
    finally:
        db.close()


def _login(client: TestClient, username: str, password: str = "ReviewPass-123!") -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_change(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    suffix = uuid.uuid4().hex[:8]
    now = utc_now()
    payload = {
        "title": f"R5 ITSM 变更 {suffix}",
        "description": "D-53 回归样本",
        "change_type": "standard",
        "system_tier": "B",
        "impact_scope": "测试应用只读节点",
        "rollback_plan": "回切上一稳定镜像",
        "planned_start": (now + timedelta(hours=1)).isoformat(),
        "planned_end": (now + timedelta(hours=2)).isoformat(),
        "cab_approvers": [],
    }
    payload.update(overrides)
    resp = client.post("/api/v1/itsm/changes", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def _configure(client: TestClient, headers: dict[str, str], change_id: int, stages: list[dict]) -> dict:
    resp = client.post(
        f"/api/v1/itsm/changes/{change_id}/approvals", headers=headers, json={"stages": stages}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["item"]


def _approved_executing(
    client: TestClient,
    applicant: dict[str, str],
    reviewer: dict[str, str],
    *,
    change_type: str = "standard",
) -> dict:
    item = _create_change(
        client,
        applicant,
        application="r5-core-app",
        rollback_plan="回切稳定版本",
        change_type=change_type,
    )
    _configure(client, applicant, item["id"], [{"stage": "cab", "required_role": "admin"}])
    assert client.post(f"/api/v1/itsm/changes/{item['id']}/submit", headers=applicant, json={}).status_code == 200
    decided = client.post(
        f"/api/v1/itsm/changes/{item['id']}/approvals/cab/decide",
        headers=reviewer,
        json={"decision": "approved", "comment": "同意实施"},
    )
    assert decided.status_code == 200, decided.text
    executed = client.post(f"/api/v1/itsm/changes/{item['id']}/execute", headers=applicant, json={})
    assert executed.status_code == 200, executed.text
    return executed.json()["item"]


def test_v33_extends_legacy_approvals_and_creates_change_center_tables():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE itsm_change_requests ("
                "id INTEGER PRIMARY KEY, change_no VARCHAR(40) UNIQUE NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE itsm_change_approvals ("
                "id INTEGER PRIMARY KEY, change_id INTEGER NOT NULL, approver VARCHAR(64) NOT NULL, "
                "level INTEGER NOT NULL DEFAULT 1, decision VARCHAR(16) NOT NULL DEFAULT 'pending')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO itsm_change_requests (id, change_no) VALUES (1, 'CR-OLD')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO itsm_change_approvals "
                "(id, change_id, approver, level, decision) VALUES (1, 1, 'legacy_admin', 2, 'approved')"
            )
        )

    assert any(
        version == 33 and name == "itsm_change_center" and fn is migrations._m033_itsm_change_center
        for version, name, fn in migrations.MIGRATIONS
    )
    with engine.begin() as conn:
        migrations._m033_itsm_change_center(conn)
        migrations._m033_itsm_change_center(conn)

    with engine.connect() as conn:
        inspector = inspect(conn)
        assert {
            "itsm_change_requests",
            "itsm_change_approvals",
            "itsm_change_executions",
            "itsm_change_post_reviews",
            "itsm_emergency_exemptions",
        } <= set(inspector.get_table_names())
        assert "approval_mode" in {c["name"] for c in inspector.get_columns("itsm_change_requests")}
        approval_cols = {c["name"] for c in inspector.get_columns("itsm_change_approvals")}
        assert {"stage", "required_role", "approver", "level"} <= approval_cols
        row = conn.execute(
            text("SELECT stage, required_role, approver, decision FROM itsm_change_approvals WHERE id=1")
        ).one()
        assert tuple(row) == ("2", "admin", "legacy_admin", "approved")
        indexes = {item["name"] for item in inspector.get_indexes("itsm_change_approvals")}
        assert "uq_itsm_change_approvals_change_stage_reviewer" in indexes


def test_staged_approval_state_machine_sod_rbac_and_execute_gate():
    suffix = uuid.uuid4().hex[:6]
    applicant_name = f"r5_app_{suffix}"
    tech_name = f"r5_tech_{suffix}"
    cab_name = f"r5_cab_{suffix}"
    viewer_name = f"r5_view_{suffix}"
    _ensure_user(applicant_name, "operator")
    _ensure_user(tech_name, "operator")
    _ensure_user(cab_name, "admin")
    _ensure_user(viewer_name, "viewer")

    with TestClient(app) as client:
        applicant = _login(client, applicant_name)
        tech = _login(client, tech_name)
        cab = _login(client, cab_name)
        viewer = _login(client, viewer_name)
        item = _create_change(client, applicant)
        change_id, change_no = item["id"], item["change_no"]
        stages = [
            {"stage": "tech_review", "required_role": "operator"},
            {"stage": "cab_review", "required_role": "admin"},
        ]
        forbidden = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals",
            headers=tech,
            json={"stages": stages},
        )
        assert forbidden.status_code == 403
        forbidden_extra = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals",
            headers=cab,
            json={"stages": stages, "unexpected": True},
        )
        assert forbidden_extra.status_code == 422
        duplicate = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals",
            headers=cab,
            json={"stages": [stages[0], stages[0]]},
        )
        assert duplicate.status_code == 422

        configured = _configure(client, cab, change_id, stages)
        assert configured["approval_mode"] == "staged"
        assert [a["stage"] for a in configured["approvals"]] == ["tech_review", "cab_review"]
        assert [a["required_role"] for a in configured["approvals"]] == ["operator", "admin"]
        assert all(a["reviewer"] == "" and a["decision"] == "pending" for a in configured["approvals"])

        submitted = client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=applicant, json={})
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["item"]["status"] == "pending_cab"
        assert len(submitted.json()["item"]["approvals"]) == 2

        self_vote = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=applicant,
            json={"decision": "approved", "comment": "self"},
        )
        assert self_vote.status_code == 403
        db = SessionLocal()
        try:
            sod = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == "ITSM_APPROVAL_SOD_DENIED",
                    AuditLog.target == change_no,
                    AuditLog.username == applicant_name,
                )
                .first()
            )
            assert sod is not None and sod.status == "failed"
        finally:
            db.close()

        wrong_role = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/cab_review/decide",
            headers=tech,
            json={"decision": "approved", "comment": "not admin"},
        )
        assert wrong_role.status_code == 403
        viewer_vote = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=viewer,
            json={"decision": "approved", "comment": "viewer"},
        )
        assert viewer_vote.status_code == 403
        invalid_decision = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=tech,
            json={"decision": "maybe", "comment": "invalid"},
        )
        assert invalid_decision.status_code == 422
        extra_decision = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=tech,
            json={"decision": "approved", "comment": "x", "extra": 1},
        )
        assert extra_decision.status_code == 422
        missing_stage = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/nope/decide",
            headers=tech,
            json={"decision": "approved", "comment": "missing"},
        )
        assert missing_stage.status_code == 404

        legacy_endpoint = client.post(
            f"/api/v1/itsm/changes/{change_id}/approve", headers=cab, json={"comment": "legacy"}
        )
        assert legacy_endpoint.status_code == 409

        first = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=tech,
            json={"decision": "approved", "comment": "技术评审通过"},
        )
        assert first.status_code == 200, first.text
        first_item = first.json()["item"]
        assert first_item["status"] == "pending_cab"
        tech_row = next(a for a in first_item["approvals"] if a["stage"] == "tech_review")
        assert tech_row["reviewer"] == tech_name and tech_row["decision"] == "approved"
        assert tech_row["decided_at"].endswith("Z")
        again = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/tech_review/decide",
            headers=tech,
            json={"decision": "approved", "comment": "duplicate"},
        )
        assert again.status_code == 409
        early_execute = client.post(f"/api/v1/itsm/changes/{change_id}/execute", headers=applicant, json={})
        assert early_execute.status_code == 409

        # Even a tampered/legacy status flag cannot bypass an unapproved required stage.
        db = SessionLocal()
        try:
            db.execute(
                update(ChangeRequest).where(ChangeRequest.id == change_id).values(status="approved")
            )
            db.commit()
        finally:
            db.close()
        gated_execute = client.post(
            f"/api/v1/itsm/changes/{change_id}/execute", headers=applicant, json={}
        )
        assert gated_execute.status_code == 409
        assert "审批" in gated_execute.json()["detail"]
        db = SessionLocal()
        try:
            db.execute(
                update(ChangeRequest).where(ChangeRequest.id == change_id).values(status="pending_cab")
            )
            db.commit()
        finally:
            db.close()

        second = client.post(
            f"/api/v1/itsm/changes/{change_id}/approvals/cab_review/decide",
            headers=cab,
            json={"decision": "approved", "comment": "CAB 通过"},
        )
        assert second.status_code == 200, second.text
        assert second.json()["item"]["status"] == "approved"
        executed = client.post(f"/api/v1/itsm/changes/{change_id}/execute", headers=applicant, json={})
        assert executed.status_code == 200, executed.text
        assert executed.json()["item"]["status"] == "executing"


def test_concurrent_same_stage_decisions_only_one_wins(monkeypatch):
    suffix = uuid.uuid4().hex[:6]
    applicant_name = f"r5_conc_app_{suffix}"
    reviewer_a_name = f"r5_conc_a_{suffix}"
    reviewer_b_name = f"r5_conc_b_{suffix}"
    for name in (applicant_name, reviewer_a_name, reviewer_b_name):
        _ensure_user(name, "admin")
    with TestClient(app) as client:
        applicant = _login(client, applicant_name)
        item = _create_change(client, applicant)
        change_id = item["id"]
        _configure(client, applicant, change_id, [{"stage": "cab", "required_role": "admin"}])
        assert client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=applicant, json={}).status_code == 200

        barrier = threading.Barrier(2)
        original = change_center._claim_stage_decision

        def synchronized_claim(*args, **kwargs):
            barrier.wait(timeout=15)
            return original(*args, **kwargs)

        monkeypatch.setattr(change_center, "_claim_stage_decision", synchronized_claim)

        def vote(username: str):
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.username == username).one()
                request = Request(
                    {
                        "type": "http",
                        "method": "POST",
                        "path": f"/api/v1/itsm/changes/{change_id}/approvals/cab/decide",
                        "headers": [],
                        "query_string": b"",
                        "client": ("127.0.0.1", 12345),
                        "server": ("testserver", 80),
                        "scheme": "http",
                    }
                )
                payload = change_center.StageDecisionIn(decision="approved", comment=f"投票 {username}")
                try:
                    result = change_center.decide_approval_stage(
                        change_id, "cab", payload, request, db, user
                    )
                    return ("ok", result["item"]["status"])
                except HTTPException as exc:
                    return ("http", exc.status_code)
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(vote, [reviewer_a_name, reviewer_b_name])
            )
        assert sorted(results, key=str) == [("http", 409), ("ok", "approved")]
        db = SessionLocal()
        try:
            row = db.get(ChangeRequest, change_id)
            approvals = db.query(ChangeApproval).filter(ChangeApproval.change_id == change_id).all()
            assert row is not None and row.status == "approved"
            assert len(approvals) == 1
            assert approvals[0].decision == "approved"
            assert approvals[0].approver in {reviewer_a_name, reviewer_b_name}
        finally:
            db.close()


def test_legacy_reject_remains_single_stage_and_calendar_aggregates(request):
    suffix = uuid.uuid4().hex[:6]
    applicant_name = f"r5_legacy_app_{suffix}"
    reviewer_name = f"r5_legacy_rev_{suffix}"
    viewer_name = f"r5_calendar_view_{suffix}"
    _ensure_user(applicant_name, "admin")
    _ensure_user(reviewer_name, "admin")
    _ensure_user(viewer_name, "viewer")
    app_name = f"r5-cal-app-{suffix}"
    now = utc_now()
    db = SessionLocal()
    try:
        release_freeze = ChangeFreezeWindow(
            name=f"r5-release-freeze-{suffix}",
            reason="季度封网",
            application=app_name,
            starts_at=now + timedelta(minutes=30),
            ends_at=now + timedelta(minutes=90),
            enabled=True,
            created_by="pytest",
        )
        legacy_freeze = ChangeWindow(
            name=f"r5-legacy-freeze-{suffix}",
            reason="全行封网",
            scope="all",
            starts_at=now + timedelta(minutes=20),
            ends_at=now + timedelta(minutes=100),
            enabled=True,
            created_by="pytest",
        )
        db.add(release_freeze)
        db.add(legacy_freeze)
        db.commit()
        freeze_ids = (release_freeze.id, legacy_freeze.id)
    finally:
        db.close()

    def cleanup():
        cleanup_db = SessionLocal()
        try:
            cleanup_db.query(ChangeFreezeWindow).filter(ChangeFreezeWindow.id == freeze_ids[0]).delete()
            cleanup_db.query(ChangeWindow).filter(ChangeWindow.id == freeze_ids[1]).delete()
            cleanup_db.commit()
        finally:
            cleanup_db.close()

    request.addfinalizer(cleanup)
    with TestClient(app) as client:
        applicant = _login(client, applicant_name)
        reviewer = _login(client, reviewer_name)
        viewer = _login(client, viewer_name)
        legacy = _create_change(client, applicant, cab_approvers=[reviewer_name])
        assert client.post(f"/api/v1/itsm/changes/{legacy['id']}/submit", headers=applicant, json={}).status_code == 200
        rejected = client.post(
            f"/api/v1/itsm/changes/{legacy['id']}/reject",
            headers=reviewer,
            json={"comment": "窗口冲突，退回修改"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["item"]["status"] == "rejected"
        assert rejected.json()["item"]["approvals"][0]["decision"] == "rejected"
        assert rejected.json()["item"]["approvals"][0]["stage"] == "1"
        assert rejected.json()["item"]["approvals"][0]["required_role"] == "admin"

        first = _create_change(
            client,
            applicant,
            application=app_name,
            planned_start=(now + timedelta(hours=1)).isoformat(),
            planned_end=(now + timedelta(hours=3)).isoformat(),
        )
        second = _create_change(
            client,
            applicant,
            application=app_name,
            planned_start=(now + timedelta(hours=2)).isoformat(),
            planned_end=(now + timedelta(hours=4)).isoformat(),
        )
        params = {
            "application": app_name,
            "from": (now - timedelta(hours=1)).isoformat(),
            "to": (now + timedelta(hours=6)).isoformat(),
        }
        calendar = client.get("/api/v1/itsm/calendar", headers=viewer, params=params)
        assert calendar.status_code == 200, calendar.text
        body = calendar.json()
        freeze_names = {item["name"] for item in body["freeze_windows"]}
        assert f"r5-release-freeze-{suffix}" in freeze_names
        assert f"r5-legacy-freeze-{suffix}" in freeze_names
        assert {"release", "legacy"} <= {item["source"] for item in body["freeze_windows"]}
        assert {item["id"] for item in body["changes"]} >= {first["id"], second["id"]}
        conflict = next(
            item for item in body["capacity_conflicts"] if set(item["change_ids"]) == {first["id"], second["id"]}
        )
        assert conflict["application"] == app_name
        assert conflict["window_start"].endswith("Z") and conflict["window_end"].endswith("Z")
        other = client.get(
            "/api/v1/itsm/calendar",
            headers=viewer,
            params={**params, "application": f"other-{suffix}"},
        )
        assert other.status_code == 200
        assert other.json()["changes"] == []
        assert other.json()["capacity_conflicts"] == []
        assert all(
            item.get("application") in (None, "", f"other-{suffix}")
            for item in other.json()["freeze_windows"]
        )
        invalid = client.get(
            "/api/v1/itsm/calendar",
            headers=viewer,
            params={"from": now.isoformat(), "to": (now - timedelta(hours=1)).isoformat()},
        )
        assert invalid.status_code == 400


def test_executions_post_review_gate_and_emergency_exemption_linkage():
    suffix = uuid.uuid4().hex[:6]
    applicant_name = f"r5_exec_app_{suffix}"
    reviewer_name = f"r5_exec_rev_{suffix}"
    _ensure_user(applicant_name, "admin")
    _ensure_user(reviewer_name, "admin")
    with TestClient(app) as client:
        applicant = _login(client, applicant_name)
        reviewer = _login(client, reviewer_name)
        item = _approved_executing(client, applicant, reviewer, change_type="emergency")
        change_id, change_no = item["id"], item["change_no"]

        bad_exec = client.post(
            f"/api/v1/itsm/changes/{change_id}/executions",
            headers=applicant,
            json={
                "center": "release",
                "external_run_ref": f"rel-{suffix}",
                "result": "success",
                "evidence_digest": "sha256:abc",
                "extra": "forbidden",
            },
        )
        assert bad_exec.status_code == 422
        success = client.post(
            f"/api/v1/itsm/changes/{change_id}/executions",
            headers=applicant,
            json={
                "center": "release",
                "external_run_ref": f"rel-{suffix}",
                "result": "success",
                "evidence_digest": "sha256:abc",
            },
        )
        assert success.status_code == 201, success.text
        assert success.json()["item"]["center"] == "release"
        assert success.json()["item"]["external_run_ref"] == f"rel-{suffix}"
        duplicate = client.post(
            f"/api/v1/itsm/changes/{change_id}/executions",
            headers=applicant,
            json={
                "center": "release",
                "external_run_ref": f"rel-{suffix}",
                "result": "success",
                "evidence_digest": "sha256:def",
            },
        )
        assert duplicate.status_code == 409
        inactive_center = client.post(
            f"/api/v1/itsm/changes/{change_id}/executions",
            headers=applicant,
            json={
                "center": "shell",
                "external_run_ref": "x",
                "result": "success",
                "evidence_digest": "",
            },
        )
        assert inactive_center.status_code == 422

        exemption = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=applicant,
            json={
                "ticket_id": change_id,
                "reason": "监管紧急修复",
                "expires_at": (utc_now() + timedelta(hours=2)).isoformat(),
                "reviewer": reviewer_name,
            },
        )
        assert exemption.status_code == 201, exemption.text
        exemption_item = exemption.json()["item"]
        assert exemption_item["active"] is True and exemption_item["status"] == "active"
        assert exemption_item["post_review_id"] is None
        assert exemption_item["reviewer"] == reviewer_name
        again_exemption = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=applicant,
            json={
                "ticket_id": change_id,
                "reason": "重复",
                "expires_at": (utc_now() + timedelta(hours=3)).isoformat(),
                "reviewer": reviewer_name,
            },
        )
        assert again_exemption.status_code == 409
        extra_exemption = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=applicant,
            json={
                "ticket_id": change_id,
                "reason": "extra",
                "expires_at": (utc_now() + timedelta(hours=3)).isoformat(),
                "reviewer": reviewer_name,
                "unexpected": True,
            },
        )
        assert extra_exemption.status_code == 422

        assert client.post(f"/api/v1/itsm/changes/{change_id}/start-pvt", headers=applicant, json={}).status_code == 200
        blocked_close = client.post(
            f"/api/v1/itsm/changes/{change_id}/pvt",
            headers=applicant,
            json={"result": "passed", "summary": "PVT 通过但尚未复盘"},
        )
        assert blocked_close.status_code == 409
        assert "复盘" in blocked_close.json()["detail"]

        bad_review = client.post(
            f"/api/v1/itsm/changes/{change_id}/post-review",
            headers=applicant,
            json={
                "outcome": "success",
                "incident_ref": "",
                "lesson": "总结经验",
                "action_items": [],
                "extra": 1,
            },
        )
        assert bad_review.status_code == 422
        review = client.post(
            f"/api/v1/itsm/changes/{change_id}/post-review",
            headers=applicant,
            json={
                "outcome": "success",
                "incident_ref": "",
                "lesson": "紧急豁免变更需补齐演练",
                "action_items": ["补充回滚演练", {"title": "复核监控阈值"}],
            },
        )
        assert review.status_code == 201, review.text
        review_item = review.json()["item"]
        assert review_item["reviewed_by"] == applicant_name
        assert review_item["change_id"] == change_id and review_item["ticket_id"] == change_id
        assert len(review_item["action_items"]) == 2
        duplicate_review = client.post(
            f"/api/v1/itsm/changes/{change_id}/post-review",
            headers=applicant,
            json={"outcome": "failed", "incident_ref": "", "lesson": "重复", "action_items": []},
        )
        assert duplicate_review.status_code == 409
        db = SessionLocal()
        try:
            row = db.get(ChangeRequest, change_id)
            linked = (
                db.query(EmergencyExemption)
                .filter(EmergencyExemption.ticket_id == change_id)
                .one()
            )
            assert row is not None and row.status == "closed" and row.closed_at is not None
            assert linked.post_review_id == review_item["id"] and linked.reviewed_at is not None
            audit_actions = {
                action
                for (action,) in db.query(AuditLog.action).filter(AuditLog.target == change_no).all()
            }
            assert "ITSM_EMERGENCY_EXEMPTION_CREATED" in audit_actions
            assert "ITSM_POST_REVIEW_REQUIRED" in audit_actions
            assert "ITSM_POST_REVIEW_CREATED" in audit_actions
        finally:
            db.close()

        rolled_item = _approved_executing(client, applicant, reviewer)
        rolled_id = rolled_item["id"]
        rollback = client.post(
            f"/api/v1/itsm/changes/{rolled_id}/rollback",
            headers=applicant,
            json={"reason": "交易成功率未恢复"},
        )
        assert rollback.status_code == 200, rollback.text
        assert rollback.json()["item"]["status"] == "rolled_back"
        assert rollback.json()["item"]["closed_at"] is None
        early_close = client.post(
            f"/api/v1/itsm/changes/{rolled_id}/pvt",
            headers=applicant,
            json={"result": "passed", "summary": "试图跳过复盘"},
        )
        assert early_close.status_code == 409
        rolled_review = client.post(
            f"/api/v1/itsm/changes/{rolled_id}/post-review",
            headers=applicant,
            json={
                "outcome": "rolled_back",
                "incident_ref": f"INC-{suffix}",
                "lesson": "增加灰度拦截",
                "action_items": [],
            },
        )
        assert rolled_review.status_code == 201, rolled_review.text
        db = SessionLocal()
        try:
            assert db.get(ChangeRequest, rolled_id).status == "closed"
        finally:
            db.close()

        failed_item = _approved_executing(client, applicant, reviewer)
        failed_id, failed_no = failed_item["id"], failed_item["change_no"]
        failed_execution = client.post(
            f"/api/v1/itsm/changes/{failed_id}/executions",
            headers=applicant,
            json={
                "center": "pipeline",
                "external_run_ref": f"pipe-{suffix}",
                "result": "failed",
                "evidence_digest": "sha256:failed",
            },
        )
        assert failed_execution.status_code == 201, failed_execution.text
        db = SessionLocal()
        try:
            row = db.get(ChangeRequest, failed_id)
            assert row.status == "failed" and row.pvt_result == "failed"
            assert db.query(ChangeExecution).filter(ChangeExecution.change_id == failed_id).count() == 1
        finally:
            db.close()
        failed_close = client.post(
            f"/api/v1/itsm/changes/{failed_id}/pvt",
            headers=applicant,
            json={"result": "passed", "summary": "跳过复盘"},
        )
        assert failed_close.status_code == 409
        failed_review = client.post(
            f"/api/v1/itsm/changes/{failed_id}/post-review",
            headers=applicant,
            json={"outcome": "failed", "incident_ref": "", "lesson": "失败复盘", "action_items": []},
        )
        assert failed_review.status_code == 201
        db = SessionLocal()
        try:
            assert db.get(ChangeRequest, failed_id).status == "closed"
            assert db.query(AuditLog).filter(AuditLog.target == failed_no).count() >= 2
        finally:
            db.close()


def test_emergency_exemption_expires_and_renewal_requires_fresh_record(request):
    suffix = uuid.uuid4().hex[:6]
    applicant_name = f"r5_freeze_app_{suffix}"
    reviewer_name = f"r5_freeze_rev_{suffix}"
    _ensure_user(applicant_name, "admin")
    _ensure_user(reviewer_name, "admin")
    db = SessionLocal()
    try:
        freeze = ChangeWindow(
            name=f"r5-live-freeze-{suffix}",
            reason="临时封网",
            scope="all",
            starts_at=utc_now() - timedelta(minutes=5),
            ends_at=utc_now() + timedelta(hours=3),
            enabled=True,
            created_by="pytest",
        )
        db.add(freeze)
        db.commit()
        freeze_id = freeze.id
    finally:
        db.close()

    def cleanup():
        cleanup_db = SessionLocal()
        try:
            cleanup_db.query(ChangeWindow).filter(ChangeWindow.id == freeze_id).delete()
            cleanup_db.commit()
        finally:
            cleanup_db.close()

    request.addfinalizer(cleanup)
    with TestClient(app) as client:
        applicant = _login(client, applicant_name)
        emergency = _create_change(
            client,
            applicant,
            change_type="emergency",
            cab_approvers=[reviewer_name],
        )
        change_id = emergency["id"]
        first = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=applicant,
            json={
                "ticket_id": change_id,
                "reason": "紧急监管修复",
                "expires_at": (utc_now() + timedelta(hours=1)).isoformat(),
                "reviewer": reviewer_name,
            },
        )
        assert first.status_code == 201, first.text
        first_no = first.json()["item"]["exemption_no"]

        # Expire the stored row without flipping its status: effective expiry must still apply.
        db = SessionLocal()
        try:
            db.execute(
                update(EmergencyExemption)
                .where(EmergencyExemption.id == first.json()["item"]["id"])
                .values(expires_at=utc_now() - timedelta(minutes=1))
            )
            db.commit()
        finally:
            db.close()
        blocked = client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=applicant, json={})
        assert blocked.status_code == 409
        assert "封网" in blocked.json()["detail"]

        renewed = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=applicant,
            json={
                "ticket_id": change_id,
                "reason": "续期监管修复",
                "expires_at": (utc_now() + timedelta(minutes=30)).isoformat(),
                "reviewer": reviewer_name,
            },
        )
        assert renewed.status_code == 201, renewed.text
        assert renewed.json()["item"]["exemption_no"] != first_no
        db = SessionLocal()
        try:
            old = db.get(EmergencyExemption, first.json()["item"]["id"])
            assert old is not None and old.status == "expired"
            row = db.get(ChangeRequest, change_id)
            assert row.emergency_exemption_no == renewed.json()["item"]["exemption_no"]
        finally:
            db.close()
        submitted = client.post(
            f"/api/v1/itsm/changes/{change_id}/submit", headers=applicant, json={}
        )
        assert submitted.status_code == 200, submitted.text


def test_metrics_endpoint_and_exact_aggregation():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Local()
    try:
        now = utc_now()
        db.add_all(
            [
                ChangeRequest(
                    change_no="M-1",
                    title="成功变更",
                    status="closed",
                    pvt_result="passed",
                    submitted_at=now - timedelta(hours=2),
                    closed_at=now - timedelta(minutes=30),
                ),
                ChangeRequest(
                    change_no="M-2",
                    title="复盘后的回滚变更",
                    status="closed",
                    pvt_result="rolled_back",
                    submitted_at=now - timedelta(hours=4),
                    closed_at=now - timedelta(hours=1),
                ),
                ChangeRequest(
                    change_no="M-3",
                    title="已复盘失败变更",
                    status="failed",
                    pvt_result="failed",
                    submitted_at=now - timedelta(hours=6),
                ),
                ChangeRequest(
                    change_no="M-4",
                    title="执行中变更",
                    status="executing",
                    submitted_at=now - timedelta(hours=1),
                ),
                ChangeRequest(
                    change_no="M-5",
                    title="豁免待复盘变更",
                    status="executing",
                    change_type="emergency",
                ),
            ]
        )
        db.flush()
        rows = {row.change_no: row for row in db.query(ChangeRequest).all()}
        for index, (change_no, hours_after_submit) in enumerate(
            [("M-1", 1), ("M-2", 2), ("M-3", 3), ("M-4", 0)], start=1
        ):
            submitted = rows[change_no].submitted_at
            assert submitted is not None
            db.add(
                ChangeApproval(
                    change_id=rows[change_no].id,
                    approver=f"metric_admin_{index}",
                    level=1,
                    stage="1",
                    required_role="admin",
                    decision="approved",
                    decided_at=submitted + timedelta(hours=hours_after_submit),
                )
            )
        db.add_all(
            [
                ChangePostReview(
                    change_id=rows["M-2"].id,
                    outcome="rolled_back",
                    reviewed_by="metric_admin",
                    reviewed_at=now - timedelta(minutes=50),
                    lesson="复盘",
                ),
                ChangePostReview(
                    change_id=rows["M-3"].id,
                    outcome="failed",
                    reviewed_by="metric_admin",
                    reviewed_at=now - timedelta(minutes=40),
                    lesson="复盘",
                ),
                EmergencyExemption(
                    exemption_no="EX-METRIC-1",
                    ticket_id=rows["M-5"].id,
                    reason="紧急",
                    expires_at=now + timedelta(hours=1),
                    reviewer="metric_reviewer",
                    status="active",
                    created_by="metric_admin",
                ),
                ChangeFreezeWindow(
                    name="metric-release-freeze",
                    application=None,
                    starts_at=now - timedelta(minutes=5),
                    ends_at=now + timedelta(minutes=30),
                    enabled=True,
                    created_by="pytest",
                ),
                ChangeFreezeWindow(
                    name="metric-expired-freeze",
                    starts_at=now - timedelta(hours=2),
                    ends_at=now - timedelta(hours=1),
                    enabled=True,
                    created_by="pytest",
                ),
                ChangeWindow(
                    name="metric-legacy-freeze",
                    scope="all",
                    starts_at=now - timedelta(minutes=5),
                    ends_at=now + timedelta(minutes=30),
                    enabled=True,
                    created_by="pytest",
                ),
            ]
        )
        db.commit()
        metrics = change_center._compute_change_metrics(db)
        assert metrics == {
            "active_freeze_windows": 2,
            "avg_approval_hours": 1.5,
            "change_success_rate": 33.33,
            "rollback_rate": 33.33,
            "unreviewed_count": 1,
        }
    finally:
        db.close()

    viewer_name = f"r5_metric_view_{uuid.uuid4().hex[:6]}"
    _ensure_user(viewer_name, "viewer")
    with TestClient(app) as client:
        viewer = _login(client, viewer_name)
        resp = client.get("/api/v1/itsm/changes/metrics", headers=viewer)
        assert resp.status_code == 200, resp.text
        assert set(resp.json()) == {
            "active_freeze_windows",
            "avg_approval_hours",
            "change_success_rate",
            "rollback_rate",
            "unreviewed_count",
        }


def test_calendar_and_metrics_use_half_open_freeze_boundary(monkeypatch):
    fixed = utc_now()
    monkeypatch.setattr(change_center, "utc_now", lambda: fixed)
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)
    Local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Local()
    try:
        db.add_all(
            [
                ChangeFreezeWindow(
                    name="release-ended-at-now",
                    starts_at=fixed - timedelta(hours=1),
                    ends_at=fixed,
                    enabled=True,
                    created_by="pytest",
                ),
                ChangeWindow(
                    name="legacy-ended-at-now",
                    scope="all",
                    starts_at=fixed - timedelta(hours=1),
                    ends_at=fixed,
                    enabled=True,
                    created_by="pytest",
                ),
                ChangeFreezeWindow(
                    name="release-starts-at-now",
                    starts_at=fixed,
                    ends_at=fixed + timedelta(hours=1),
                    enabled=True,
                    created_by="pytest",
                ),
                ChangeWindow(
                    name="legacy-starts-at-now",
                    scope="all",
                    starts_at=fixed,
                    ends_at=fixed + timedelta(hours=1),
                    enabled=True,
                    created_by="pytest",
                ),
            ]
        )
        db.commit()
        calendar = change_center.get_change_calendar(
            application=None, from_=None, to=None, db=db, _=None
        )
        active_by_name = {
            item["name"]: item["active"] for item in calendar["freeze_windows"]
        }
        assert active_by_name == {
            "release-ended-at-now": False,
            "legacy-ended-at-now": False,
            "release-starts-at-now": True,
            "legacy-starts-at-now": True,
        }
        metrics = change_center._compute_change_metrics(db)
        assert metrics["active_freeze_windows"] == 2
    finally:
        db.close()
