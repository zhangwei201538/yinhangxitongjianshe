"""D-29: unified inbox includes pending dual-control reviews and tolerates old schemas."""
from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.models import AamDualControlChallenge
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeApproval, ChangeRequest
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import User


def _seed_users(session_local) -> None:
    db = session_local()
    try:
        db.add_all(
            [
                User(
                    username="admin",
                    password_hash=hash_password("InboxPass-123!"),
                    role="admin",
                    is_active=True,
                ),
                User(
                    username="reviewer",
                    password_hash=hash_password("InboxPass-123!"),
                    role="operator",
                    is_active=True,
                ),
            ]
        )
        db.commit()
    finally:
        db.close()


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": "InboxPass-123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _add_challenge(session_local, challenge_id: str, **overrides) -> None:
    now = utc_now()
    values = {
        "challenge_id": challenge_id,
        "action": "change.approve",
        "resource_id": "RES-9",
        "requester": "admin",
        "change_request_id": "42",
        "reason": "生产核心变更须双人复核" + "，核对审批范围与回退方案" * 8,
        "status": "pending",
        "expires_at": now + timedelta(minutes=15),
        "created_at": now,
    }
    values.update(overrides)
    db = session_local()
    try:
        db.add(AamDualControlChallenge(**values))
        db.commit()
    finally:
        db.close()


def test_inbox_lists_only_actionable_dual_control_reviews_for_other_users(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(itsm_router)
    _seed_users(session_local)
    now = utc_now()
    db = session_local()
    try:
        change = ChangeRequest(
            change_no="CR-INBOX-1",
            title="核心支付发布",
            description="回归变更审批项仍应存在",
            change_type="major",
            application="core-pay",
            system_tier="A",
            applicant="admin",
            status="pending_cab",
            created_at=now,
            updated_at=now,
        )
        db.add(change)
        db.flush()
        db.add(ChangeApproval(change_id=change.id, approver="admin", level=1, decision="pending", created_at=now))
        db.commit()
    finally:
        db.close()
    _add_challenge(session_local, "dc-valid-admin")
    _add_challenge(session_local, "dc-expired", expires_at=now - timedelta(seconds=1))
    _add_challenge(session_local, "dc-consumed", status="consumed")
    _add_challenge(session_local, "dc-from-reviewer", requester="reviewer", change_request_id="", resource_id="RES-77")

    with TestClient(app_obj) as client:
        reviewer = _login(client, "reviewer")
        response = client.get("/api/v1/itsm/inbox", headers=reviewer)
        assert response.status_code == 200, response.text
        body = response.json()
        dual_items = [item for item in body["items"] if item["type"] == "dual_control"]
        assert {item["entity_id"] for item in dual_items} == {"dc-valid-admin"}
        item = dual_items[0]
        assert item["id"] == "dual-control:dc-valid-admin"
        assert item["source"] == "release-audit"
        assert item["title"] == "双人复核：change.approve"
        assert item["description"].startswith("RES-9 · 申请人 admin · 生产核心变更须双人复核")
        assert item["priority"] == "P2" and item["status"] == "pending"
        assert item["link"] == "/release-audit?tab=itsm&cr=42"
        assert item["actions"] == ["review"]
        assert item["created_at"].endswith("Z")
        assert body["counts"]["dual_control"] == 1
        assert {
            "changes",
            "permissions",
            "releases",
            "alerts",
            "incidents",
            "dual_control",
            "total",
        } <= set(body["counts"])
        assert body["counts"]["total"] == len(body["items"])

        admin = _login(client, "admin")
        admin_body = client.get("/api/v1/itsm/inbox", headers=admin).json()
        admin_dual = [item for item in admin_body["items"] if item["type"] == "dual_control"]
        assert {item["entity_id"] for item in admin_dual} == {"dc-from-reviewer"}
        assert admin_dual[0]["link"] == "/release-audit?tab=itsm&cr=RES-77"
        assert admin_body["counts"]["dual_control"] == 1
        assert admin_body["counts"]["changes"] == 1
        old_item = next(item for item in admin_body["items"] if item["type"] == "change_approval")
        assert set(old_item) == {
            "id",
            "type",
            "source",
            "entity_id",
            "approval_id",
            "title",
            "description",
            "priority",
            "status",
            "created_at",
            "link",
            "actions",
            "read",
        }


def test_inbox_degrades_to_zero_when_dual_control_table_is_absent(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(itsm_router)
    _seed_users(session_local)
    db = session_local()
    try:
        AamDualControlChallenge.__table__.drop(bind=db.get_bind())
    finally:
        db.close()
    with TestClient(app_obj) as client:
        reviewer = _login(client, "reviewer")
        response = client.get("/api/v1/itsm/inbox", headers=reviewer)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["counts"]["dual_control"] == 0
        assert not any(item["type"] == "dual_control" for item in body["items"])
        assert body["counts"]["total"] == len(body["items"])
