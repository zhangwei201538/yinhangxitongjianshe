"""D-20 regression: ITSM change state machine, CAB SoD/freeze gates and unified inbox."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.main import app
from backend.models.infra_ops import ChangeWindow
from backend.models.models import AlertEvent, User

pytestmark = pytest.mark.shared_database


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _ensure_user(username: str, role: str = "admin") -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password("ReviewPass-123!"),
                    full_name=username,
                    role=role,
                    email=f"{username}@bank.test",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def _create_change(client: TestClient, headers: dict[str, str], **overrides) -> dict:
    suffix = uuid.uuid4().hex[:6]
    payload = {
        "title": f"核心支付版本发布 {suffix}",
        "description": "灰度发布支付路由新版本",
        "change_type": "standard",
        "system_tier": "B",
        "impact_scope": "支付路由只读节点",
        "rollback_plan": "回切上一稳定镜像并核对交易成功率",
        "planned_start": (utc_now() + timedelta(hours=1)).isoformat(),
        "planned_end": (utc_now() + timedelta(hours=2)).isoformat(),
        "cab_approvers": ["admin"],
    }
    payload.update(overrides)
    resp = client.post("/api/v1/itsm/changes", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]


def test_change_crud_submit_cab_sod_and_pvt_close():
    _ensure_user("itsm_reviewer_a")
    from backend.services import dual_control

    class FakeVerifier:
        name = "local-test"

        def verify(self, token: str, *, username: str, operation: str, target: str) -> dict:
            return {"valid": token == "valid-dual-token", "ticket_id": "dc-itsm-001"}

    original_verifier = dual_control.get_dual_control_verifier
    original_required = dual_control.settings.DUAL_CONTROL_REQUIRED
    dual_control.settings.DUAL_CONTROL_REQUIRED = True
    dual_control.set_dual_control_verifier(FakeVerifier())
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        reviewer = _login(client, "itsm_reviewer_a", "ReviewPass-123!")
        item = _create_change(client, admin, cab_approvers=["admin", "itsm_reviewer_a"])
        change_id = item["id"]
        tid = item["change_no"]
        assert tid.startswith("CR-")

        updated = client.put(
            f"/api/v1/itsm/changes/{change_id}",
            headers=admin,
            json={"rollback_plan": "回切上一稳定镜像，停止灰度并复核清算队列"},
        )
        assert updated.status_code == 200, updated.text
        assert "清算队列" in updated.json()["item"]["rollback_plan"]

        submitted = client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=admin, json={})
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["item"]["status"] == "pending_cab"

        # Applicant cannot approve their own change even if listed as a CAB member.
        self_vote = client.post(
            f"/api/v1/itsm/changes/{change_id}/approve",
            headers=admin,
            json={"comment": "self approve"},
        )
        assert self_vote.status_code == 403
        assert "申请人" in self_vote.json()["detail"]

        approved = client.post(
            f"/api/v1/itsm/changes/{change_id}/approve",
            headers=reviewer,
            json={"comment": "CAB 审核通过，窗口与回退方案符合要求", "approval_token": "valid-dual-token"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["item"]["status"] == "approved"

        executing = client.post(f"/api/v1/itsm/changes/{change_id}/execute", headers=admin, json={})
        assert executing.status_code == 200
        assert executing.json()["item"]["status"] == "executing"
        started = client.post(f"/api/v1/itsm/changes/{change_id}/start-pvt", headers=admin, json={})
        assert started.json()["item"]["status"] == "pvt_pending"

        bad = client.post(
            f"/api/v1/itsm/changes/{change_id}/pvt",
            headers=admin,
            json={"result": "failed", "summary": "交易成功率未恢复"},
        )
        assert bad.status_code == 200
        assert bad.json()["item"]["status"] == "pvt_pending"

        closed = client.post(
            f"/api/v1/itsm/changes/{change_id}/pvt",
            headers=admin,
            json={"result": "passed", "summary": "PVT 生产验证通过"},
        )
        assert closed.status_code == 200, closed.text
        assert closed.json()["item"]["status"] == "closed"
        assert closed.json()["item"]["pvt_verified_by"] == "admin"

        # Closed changes are immutable and cannot be approved again.
        blocked = client.post(
            f"/api/v1/itsm/changes/{change_id}/approve",
            headers=reviewer,
            json={"comment": "late", "approval_token": "valid-dual-token"},
        )
        assert blocked.status_code == 409
    dual_control.set_dual_control_verifier(None)
    dual_control.settings.DUAL_CONTROL_REQUIRED = original_required
    assert dual_control.get_dual_control_verifier is original_verifier


def test_major_change_requires_rollback_and_two_distinct_cab_signoffs():
    _ensure_user("itsm_reviewer_b")
    _ensure_user("itsm_reviewer_c")
    from backend.services import dual_control

    class FakeVerifier:
        name = "local-test"

        def verify(self, token: str, *, username: str, operation: str, target: str) -> dict:
            return {"valid": token == "valid-dual-token", "ticket_id": "dc-itsm-002"}

    dual_control.set_dual_control_verifier(FakeVerifier())
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        reviewer_b = _login(client, "itsm_reviewer_b", "ReviewPass-123!")
        reviewer_c = _login(client, "itsm_reviewer_c", "ReviewPass-123!")

        no_rollback = _create_change(
            client, admin, change_type="major", system_tier="A", rollback_plan="", cab_approvers=[]
        )
        resp = client.post(f"/api/v1/itsm/changes/{no_rollback['id']}/submit", headers=admin, json={})
        assert resp.status_code == 400
        assert "回退" in resp.json()["detail"] or "回滚" in resp.json()["detail"]

        only_one = _create_change(
            client,
            admin,
            change_type="major",
            system_tier="A",
            cab_approvers=["itsm_reviewer_b"],
        )
        resp = client.post(f"/api/v1/itsm/changes/{only_one['id']}/submit", headers=admin, json={})
        assert resp.status_code == 400
        assert "双人" in resp.json()["detail"] or "两名" in resp.json()["detail"]

        item = _create_change(
            client,
            admin,
            change_type="major",
            system_tier="A",
            cab_approvers=["itsm_reviewer_b", "itsm_reviewer_c"],
        )
        assert client.post(f"/api/v1/itsm/changes/{item['id']}/submit", headers=admin, json={}).status_code == 200
        first = client.post(
            f"/api/v1/itsm/changes/{item['id']}/approve",
            headers=reviewer_b,
            json={"comment": "第一签", "approval_token": "valid-dual-token"},
        )
        assert first.status_code == 200, first.text
        assert first.json()["item"]["status"] == "pending_cab"
        # Same reviewer cannot count twice.
        again = client.post(
            f"/api/v1/itsm/changes/{item['id']}/approve", headers=reviewer_b, json={"comment": "重复"}
        )
        assert again.status_code == 409
        second = client.post(
            f"/api/v1/itsm/changes/{item['id']}/approve",
            headers=reviewer_c,
            json={"comment": "第二签", "approval_token": "valid-dual-token"},
        )
        assert second.status_code == 200, second.text
        assert second.json()["item"]["status"] == "approved"
        detail = client.get(f"/api/v1/itsm/changes/{item['id']}", headers=admin).json()["item"]
        assert len([a for a in detail["approvals"] if a["decision"] == "approved"]) == 2
    dual_control.set_dual_control_verifier(None)


def test_cab_approval_requires_valid_dual_control_token():
    _ensure_user("itsm_reviewer_dual")
    from backend.models.models import AuditLog
    from backend.services import dual_control

    calls: list[dict] = []

    class FakeVerifier:
        name = "local-test"

        def verify(self, token: str, *, username: str, operation: str, target: str) -> dict:
            calls.append({"token": token, "username": username, "operation": operation, "target": target})
            if token == "valid-dual-token":
                return {"valid": True, "ticket_id": "dc-cab-001"}
            if token == "unavailable-token":
                from backend.services.dual_control import DualControlUnavailable

                raise DualControlUnavailable("AAM 双人复核服务暂不可达")
            return {"valid": False, "reason": "令牌无效或已过期"}

    original_required = dual_control.settings.DUAL_CONTROL_REQUIRED
    dual_control.settings.DUAL_CONTROL_REQUIRED = True
    dual_control.set_dual_control_verifier(FakeVerifier())
    try:
        with TestClient(app) as client:
            admin = _login(client, "admin", "admin123")
            reviewer = _login(client, "itsm_reviewer_dual", "ReviewPass-123!")
            item = _create_change(client, admin, cab_approvers=["itsm_reviewer_dual"])
            change_id, change_no = item["id"], item["change_no"]
            assert client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=admin, json={}).status_code == 200

            missing = client.post(
                f"/api/v1/itsm/changes/{change_id}/approve", headers=reviewer, json={"comment": "missing token"}
            )
            assert missing.status_code == 409
            assert missing.json()["detail"]["code"] == "DUAL_CONTROL_REQUIRED"
            assert "valid-dual-token" not in missing.text

            invalid = client.post(
                f"/api/v1/itsm/changes/{change_id}/approve",
                headers=reviewer,
                json={"comment": "bad token", "approval_token": "bad-token"},
            )
            assert invalid.status_code == 403
            assert invalid.json()["detail"]["code"] == "INVALID_DUAL_CONTROL_TOKEN"
            assert "bad-token" not in invalid.text

            unavailable = client.post(
                f"/api/v1/itsm/changes/{change_id}/approve",
                headers=reviewer,
                json={"comment": "unavailable", "approval_token": "unavailable-token"},
            )
            assert unavailable.status_code == 503
            assert unavailable.json()["detail"]["code"] == "DUAL_CONTROL_UNAVAILABLE"

            db = SessionLocal()
            try:
                from backend.itsm_hub.models import ChangeRequest

                assert db.get(ChangeRequest, change_id).status == "pending_cab"
                assert (
                    db.query(AuditLog)
                    .filter(
                        AuditLog.action == "CHANGE_APPROVE_DENIED",
                        AuditLog.target == change_no,
                    )
                    .count()
                    >= 3
                )
            finally:
                db.close()

            ok = client.post(
                f"/api/v1/itsm/changes/{change_id}/approve",
                headers=reviewer,
                json={"comment": "valid", "approval_token": "valid-dual-token"},
            )
            assert ok.status_code == 200, ok.text
            assert ok.json()["item"]["status"] == "approved"
            assert "valid-dual-token" not in ok.text
            assert calls[-1] == {
                "token": "valid-dual-token",
                "username": "itsm_reviewer_dual",
                "operation": "ticket:ops_approve",
                "target": change_no,
            }

            db = SessionLocal()
            try:
                from backend.itsm_hub.models import ChangeApproval

                stored = (
                    db.query(ChangeApproval)
                    .filter(ChangeApproval.change_id == change_id, ChangeApproval.approver == "itsm_reviewer_dual")
                    .first()
                )
                assert stored.approval_token and stored.approval_token.startswith("sha256:")
                assert stored.approval_token != "valid-dual-token"
                assert any(
                    a.action == "CHANGE_CAB_APPROVE" and "dual_ticket=dc-cab-001" in a.detail
                    for a in db.query(AuditLog).all()
                )
            finally:
                db.close()
    finally:
        dual_control.set_dual_control_verifier(None)
        dual_control.settings.DUAL_CONTROL_REQUIRED = original_required


def test_freeze_allows_only_exempted_emergency_and_inbox_aggregates_work(request):
    _ensure_user("itsm_oncall")
    _ensure_user("itsm_other_admin")
    db = SessionLocal()
    now = utc_now()
    freeze_name = f"itsm-freeze-{uuid.uuid4().hex[:6]}"
    alert_name = f"itsm-inbox-alert-{uuid.uuid4().hex[:6]}"
    freeze_row = ChangeWindow(
        name=freeze_name,
        reason="季度结息封网",
        scope="all",
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=2),
        enabled=True,
        created_by="test",
    )
    alert_row = AlertEvent(
        rule_name=alert_name,
        severity="critical",
        metric="cpu_usage",
        current_value=99,
        threshold=85,
        message="核心节点 CPU 持续过高",
        status="firing",
    )
    db.add(
        freeze_row
    )
    db.add(
        alert_row
    )
    db.commit()
    freeze_id, alert_id = freeze_row.id, alert_row.id
    db.close()

    def _cleanup():
        cleanup = SessionLocal()
        try:
            cleanup.query(ChangeWindow).filter(ChangeWindow.id == freeze_id).delete()
            cleanup.query(AlertEvent).filter(AlertEvent.id == alert_id).delete()
            cleanup.commit()
        finally:
            cleanup.close()

    request.addfinalizer(_cleanup)

    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        other = _login(client, "itsm_other_admin", "ReviewPass-123!")
        normal = _create_change(client, admin, cab_approvers=["itsm_other_admin"])
        blocked = client.post(f"/api/v1/itsm/changes/{normal['id']}/submit", headers=admin, json={})
        assert blocked.status_code == 409
        assert "封网" in blocked.json()["detail"]

        emerg = _create_change(
            client,
            admin,
            change_type="emergency",
            cab_approvers=["itsm_other_admin"],
        )
        exemption = client.post(
            "/api/v1/itsm/emergency-exemptions",
            headers=admin,
            json={
                "ticket_id": emerg["id"],
                "reason": "监管紧急修复，已获变更委员会书面豁免",
                "expires_at": (utc_now() + timedelta(hours=1)).isoformat(),
                "reviewer": "itsm_other_admin",
            },
        )
        assert exemption.status_code == 201, exemption.text
        ok = client.post(f"/api/v1/itsm/changes/{emerg['id']}/submit", headers=admin, json={})
        assert ok.status_code == 200, ok.text

        inbox = client.get("/api/v1/itsm/inbox", headers=other)
        assert inbox.status_code == 200, inbox.text
        body = inbox.json()
        assert body["counts"]["changes"] >= 1
        change_item = next(
            i for i in body["items"] if i["type"] == "change_approval" and i.get("entity_id") == emerg["id"]
        )
        assert change_item["link"] == f"/release-audit?tab=itsm&change={emerg['id']}"
        alert_item = next(i for i in body["items"] if i["type"] == "alert")
        assert alert_item["link"] == "/obs?tab=alerts"
        # A different admin is not assigned the CAB row.
        other_inbox = client.get("/api/v1/itsm/inbox", headers=admin).json()
        assert not any(
            i.get("entity_id") == emerg["id"]
            for i in other_inbox["items"]
            if i["type"] == "change_approval"
        )


def test_major_incident_report_rca_and_action_item_closure():
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        created = client.post(
            "/api/v1/itsm/incidents",
            headers=admin,
            json={
                "title": "核心支付网银 P1 中断",
                "severity": "P1",
                "application": "core-pay",
                "summary": "09:01 起部分交易超时，09:18 恢复",
                "regulatory_report": "已按规定向监管报送重大事件快报",
                "action_items": [
                    {"title": "补充数据库连接池容量告警", "owner": "admin", "due_date": "2027-01-10"},
                    {"title": "完成全链路压测", "owner": "itsm_oncall", "due_date": "2027-01-20"},
                ],
            },
        )
        assert created.status_code == 201, created.text
        incident = created.json()["item"]
        incident_id = incident["id"]
        assert incident["status"] == "open"
        assert len(incident["action_items"]) == 2
        assert all(a["status"] == "open" for a in incident["action_items"])

        rca = client.put(
            f"/api/v1/itsm/incidents/{incident_id}",
            headers=admin,
            json={
                "root_cause": "连接池上限低于高峰连接数，重试放大导致雪崩",
                "rca": "容量评估遗漏峰值重试系数",
                "action_items": incident["action_items"],
            },
        )
        assert rca.status_code == 200, rca.text
        assert "重试放大" in rca.json()["item"]["root_cause"]

        closed_early = client.post(f"/api/v1/itsm/incidents/{incident_id}/close", headers=admin, json={})
        assert closed_early.status_code == 409

        for idx, _action in enumerate(incident["action_items"]):
            done = client.post(
                f"/api/v1/itsm/incidents/{incident_id}/actions/{idx}/close",
                headers=admin,
                json={"completion_note": "已上线验证并留存证据", "evidence": "https://cmdb.local/evidence/1"},
            )
            assert done.status_code == 200, done.text
        closed = client.post(f"/api/v1/itsm/incidents/{incident_id}/close", headers=admin, json={})
        assert closed.status_code == 200, closed.text
        assert closed.json()["item"]["status"] == "closed"
