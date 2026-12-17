"""应用级权限加固：禁止自批、admin 专属档案字段、三角色负责人、授权撤销与应用成员。

每条用例对应审查报告 P0 项：
- 应用负责人不得审批本人申请（含全局 admin），杜绝"自提自批"。
- 负责人、三库地址、状态、等级仅全局 admin 可改，切断"ops 改负责人再自批"的提权链。
- dev/qa/ops 三负责人作为审批人；新增按应用查看授权、撤销授权、应用成员接口。
"""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.core import migrations
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import AuditLog, User

ADMIN = ("admin", "admin123")
DEFAULT_PASSWORD = "Pass1234!"


def _login(client: TestClient, username: str, password: str = DEFAULT_PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(username: str, role: str = "operator") -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(DEFAULT_PASSWORD),
                full_name=username,
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        return user
    finally:
        db.close()


def _create_app(client: TestClient, headers: dict, suffix: str, **extra) -> int:
    payload = {"code": f"app-{suffix}", "name": f"应用 {suffix}", "department": "测试部", "tier": "tier2"}
    payload.update(extra)
    resp = client.post("/api/v1/apps", headers=headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _request(client: TestClient, headers: dict, app_id: int, role: str, envs: str = "dev,preprod,prod") -> dict:
    resp = client.post(
        "/api/v1/permissions/requests",
        headers=headers,
        json={"app_id": app_id, "role": role, "envs": envs, "reason": "测试授权"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _review(client: TestClient, headers: dict, req_id: int, action: str = "approve"):
    return client.post(
        f"/api/v1/permissions/requests/{req_id}/review",
        headers=headers,
        json={"action": action, "comment": "测试审批"},
    )


def _grant(
    client: TestClient,
    admin_headers: dict,
    user_headers: dict,
    app_id: int,
    role: str,
    envs: str = "dev,preprod,prod",
) -> None:
    req = _request(client, user_headers, app_id, role, envs=envs)
    resp = _review(client, admin_headers, req["id"])
    assert resp.status_code == 200, resp.text


def _latest_audit(action: str, module: str = "PERMISSION") -> AuditLog:
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog)
            .filter(AuditLog.module == module, AuditLog.action == action)
            .order_by(AuditLog.id.desc())
            .first()
        )
    finally:
        db.close()


def test_self_approval_is_blocked_even_for_admin():
    suffix = uuid.uuid4().hex[:6]
    owner = _create_user(f"owner_{suffix}")
    second_admin = _create_user(f"admin2_{suffix}", role="admin")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix, owner_user_id=owner.id)
        owner_headers = _login(client, owner.username)
        second_admin_headers = _login(client, second_admin.username)

        owner_req = _request(client, owner_headers, app_id, "ops")
        denied = _review(client, owner_headers, owner_req["id"])
        assert denied.status_code == 403, denied.text
        assert _request_state(owner_req["id"]) == "pending"

        admin_req = _request(client, admin_headers, app_id, "qa", envs="dev")
        admin_denied = _review(client, admin_headers, admin_req["id"])
        assert admin_denied.status_code == 403, admin_denied.text
        assert _request_state(admin_req["id"]) == "pending"

        audit_row = _latest_audit("review_permission_denied")
        assert audit_row is not None
        assert audit_row.status == "failed"

        assert _review(client, second_admin_headers, owner_req["id"]).status_code == 200
        assert _review(client, second_admin_headers, admin_req["id"]).status_code == 200


def _request_state(req_id: int) -> str:
    db = SessionLocal()
    try:
        from backend.models.bank_platform import PermissionRequest

        return db.query(PermissionRequest).filter(PermissionRequest.id == req_id).first().status
    finally:
        db.close()


def test_role_owners_review_requests_and_list_grants():
    suffix = uuid.uuid4().hex[:6]
    qa_owner = _create_user(f"qa_owner_{suffix}")
    dev_user = _create_user(f"dev_user_{suffix}")
    outsider = _create_user(f"outsider_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix, qa_owner_user_id=qa_owner.id)

        detail = client.get(f"/api/v1/apps/{app_id}", headers=admin_headers).json()
        assert detail["qa_owner_user_id"] == qa_owner.id
        assert detail["qa_owner_username"] == qa_owner.username
        assert detail["ops_owner_username"] == ""

        qa_headers = _login(client, qa_owner.username)
        dev_headers = _login(client, dev_user.username)
        outsider_headers = _login(client, outsider.username)

        req = _request(client, dev_headers, app_id, "dev", envs="dev,preprod")
        pending_for_owner = client.get("/api/v1/permissions/requests/pending", headers=qa_headers)
        assert pending_for_owner.status_code == 200
        assert any(r["id"] == req["id"] for r in pending_for_owner.json())

        approved = _review(client, qa_headers, req["id"])
        assert approved.status_code == 200, approved.text

        grants = client.get(f"/api/v1/permissions/apps/{app_id}/grants", headers=qa_headers)
        assert grants.status_code == 200, grants.text
        rows = grants.json()
        assert len(rows) == 1
        assert rows[0]["username"] == dev_user.username
        assert rows[0]["role"] == "dev"
        assert rows[0]["env_list"] == ["dev", "preprod"]
        assert rows[0]["is_expired"] is False

        assert client.get(f"/api/v1/permissions/apps/{app_id}/grants", headers=dev_headers).status_code == 403
        assert client.get(f"/api/v1/permissions/apps/{app_id}/grants", headers=outsider_headers).status_code == 403

        paged = client.get(
            f"/api/v1/permissions/apps/{app_id}/grants",
            headers=admin_headers,
            params={"page": 1, "page_size": 20},
        )
        assert paged.status_code == 200
        assert paged.json()["total"] == 1
        assert len(paged.json()["items"]) == 1


def test_grant_revocation_is_audited_and_enforces_access():
    suffix = uuid.uuid4().hex[:6]
    owner = _create_user(f"own_{suffix}")
    member = _create_user(f"member_{suffix}")
    outsider = _create_user(f"nobody_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix, owner_user_id=owner.id)
        owner_headers = _login(client, owner.username)
        member_headers = _login(client, member.username)
        outsider_headers = _login(client, outsider.username)

        _grant(client, admin_headers, member_headers, app_id, "dev")
        _grant(client, admin_headers, owner_headers, app_id, "ops")
        assert client.get(f"/api/v1/apps/{app_id}", headers=member_headers).status_code == 200

        grants = client.get(f"/api/v1/permissions/apps/{app_id}/grants", headers=admin_headers).json()
        member_grant = next(row for row in grants if row["username"] == member.username)
        owner_grant = next(row for row in grants if row["username"] == owner.username)

        no_reason = client.post(f"/api/v1/permissions/grants/{member_grant['id']}/revoke", headers=owner_headers, json={})
        assert no_reason.status_code == 422

        forbidden = client.post(
            f"/api/v1/permissions/grants/{member_grant['id']}/revoke",
            headers=outsider_headers,
            json={"reason": "越权"},
        )
        assert forbidden.status_code == 403

        own_grant = client.post(
            f"/api/v1/permissions/grants/{owner_grant['id']}/revoke",
            headers=owner_headers,
            json={"reason": "自己撤自己"},
        )
        assert own_grant.status_code == 403

        revoked = client.post(
            f"/api/v1/permissions/grants/{member_grant['id']}/revoke",
            headers=owner_headers,
            json={"reason": "项目结束"},
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json() == {"revoked": True, "id": member_grant["id"], "revoked_by": owner.username}

        assert client.get(f"/api/v1/apps/{app_id}", headers=member_headers).status_code == 403
        remaining = client.get(f"/api/v1/permissions/apps/{app_id}/grants", headers=admin_headers).json()
        assert all(row["username"] != member.username for row in remaining)

        audit_row = _latest_audit("revoke_permission")
        assert audit_row is not None
        assert audit_row.username == owner.username
        assert member.username in audit_row.target
        assert "项目结束" in audit_row.detail


def test_app_level_ops_cannot_change_admin_only_fields():
    suffix = uuid.uuid4().hex[:6]
    ops_user = _create_user(f"ops_{suffix}")
    someone = _create_user(f"someone_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix)
        ops_headers = _login(client, ops_user.username)
        _grant(client, admin_headers, ops_headers, app_id, "ops")

        for field, value in (
            ("owner_user_id", ops_user.id),
            ("dev_owner_user_id", ops_user.id),
            ("qa_owner_user_id", someone.id),
            ("ops_owner_user_id", ops_user.id),
            ("prod_registry", "harbor-evil.bank.local/proj"),
            ("status", "archived"),
            ("tier", "tier3"),
        ):
            resp = client.put(f"/api/v1/apps/{app_id}", headers=ops_headers, json={field: value})
            assert resp.status_code == 403, f"{field}: {resp.text}"

        detail = client.get(f"/api/v1/apps/{app_id}", headers=admin_headers).json()
        assert detail["owner_user_id"] != ops_user.id
        assert detail["prod_registry"] == ""
        assert detail["status"] == "active"

        audit_row = _latest_audit("update_app_denied", module="APP")
        assert audit_row is not None
        assert audit_row.status == "failed"

        rename = client.put(f"/api/v1/apps/{app_id}", headers=ops_headers, json={"name": "仅改名"})
        assert rename.status_code == 200, rename.text
        assert rename.json()["name"] == "仅改名"

        admin_edit = client.put(
            f"/api/v1/apps/{app_id}", headers=admin_headers, json={"prod_registry": "harbor-prod.bank.local/app"}
        )
        assert admin_edit.status_code == 200, admin_edit.text
        assert admin_edit.json()["prod_registry"] == "harbor-prod.bank.local/app"


def test_application_input_is_validated():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)

        for bad_code in (f"bad code {suffix}", f"-lead-{suffix}", f"a", f"非法{suffix}"):
            resp = client.post(
                "/api/v1/apps",
                headers=admin_headers,
                json={"code": bad_code, "name": "x"},
            )
            assert resp.status_code in (400, 422), f"{bad_code}: {resp.text}"

        bad_tier = client.post(
            "/api/v1/apps", headers=admin_headers, json={"code": f"t-{suffix}", "name": "x", "tier": "tier9"}
        )
        assert bad_tier.status_code == 400, bad_tier.text

        for bad_registry in ("javascript:alert(1)", "harbor dev bank", "ftp://harbor.bank.local/x", "   "):
            resp = client.post(
                "/api/v1/apps",
                headers=admin_headers,
                json={"code": f"r-{suffix}", "name": "x", "dev_registry": bad_registry},
            )
            assert resp.status_code == 400, f"{bad_registry}: {resp.text}"

        # Drill-mode registry addresses used by the simulation adapter stay valid.
        sim_registry = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={"code": f"sim_{suffix}", "name": "演练应用", "dev_registry": "sim://dev-harbor.bank.local/proj"},
        )
        assert sim_registry.status_code == 201, sim_registry.text

        good = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"ok_{suffix}",
                "name": "合法应用",
                "tier": "tier1",
                "dev_registry": "harbor-dev.bank.local/proj",
                "preprod_registry": "https://harbor-pre.bank.local:8443/proj",
            },
        )
        assert good.status_code == 201, good.text
        app_id = good.json()["id"]

        bad_status = client.put(f"/api/v1/apps/{app_id}", headers=admin_headers, json={"status": "deleted"})
        assert bad_status.status_code == 400, bad_status.text

        unknown_owner = client.put(f"/api/v1/apps/{app_id}", headers=admin_headers, json={"qa_owner_user_id": 999999})
        assert unknown_owner.status_code == 404, unknown_owner.text


def test_scope_all_listing_hides_owner_fields():
    suffix = uuid.uuid4().hex[:6]
    owner = _create_user(f"ownerleak_{suffix}")
    reader = _create_user(f"reader_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix, owner_user_id=owner.id, qa_owner_user_id=owner.id)
        reader_headers = _login(client, reader.username)

        listing = client.get("/api/v1/apps?scope=all", headers=reader_headers)
        assert listing.status_code == 200, listing.text
        row = next(item for item in listing.json() if item["id"] == app_id)
        assert row["code"] == f"app-{suffix}"
        for hidden in ("owner_user_id", "owner_username", "dev_owner_user_id", "dev_owner_username"):
            assert hidden not in row


def test_application_members_list_active_grants_and_role_owners():
    suffix = uuid.uuid4().hex[:6]
    dev_owner = _create_user(f"downer_{suffix}")
    qa_member = _create_user(f"qamember_{suffix}")
    expired_member = _create_user(f"expiredmember_{suffix}")
    outsider = _create_user(f"outsider2_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix, dev_owner_user_id=dev_owner.id)
        dev_owner_headers = _login(client, dev_owner.username)
        qa_headers = _login(client, qa_member.username)
        expired_headers = _login(client, expired_member.username)

        _grant(client, admin_headers, dev_owner_headers, app_id, "dev")
        _grant(client, admin_headers, qa_headers, app_id, "qa")
        _grant(client, admin_headers, expired_headers, app_id, "ops")
        _expire_grant(app_id, expired_member.id)

        members = client.get(f"/api/v1/apps/{app_id}/members", headers=qa_headers)
        assert members.status_code == 200, members.text
        by_name = {row["username"]: row for row in members.json()}
        assert set(by_name) == {dev_owner.username, qa_member.username}
        assert by_name[dev_owner.username]["roles"] == ["dev"]
        assert by_name[dev_owner.username]["owner_roles"] == ["dev"]
        assert by_name[qa_member.username]["roles"] == ["qa"]
        assert by_name[qa_member.username]["owner_roles"] == []
        assert by_name[qa_member.username]["is_global_admin"] is False

        outsider_headers = _login(client, outsider.username)
        assert client.get(f"/api/v1/apps/{app_id}/members", headers=outsider_headers).status_code == 403


def _expire_grant(app_id: int, user_id: int) -> None:
    from datetime import timedelta

    from backend.core.time_utils import utc_now

    db = SessionLocal()
    try:
        perm = (
            db.query(AppPermission)
            .filter(AppPermission.app_id == app_id, AppPermission.user_id == user_id)
            .first()
        )
        assert perm is not None
        perm.expires_at = utc_now() - timedelta(minutes=5)
        db.commit()
    finally:
        db.close()


def test_viewer_cannot_create_collaboration_but_dev_can():
    suffix = uuid.uuid4().hex[:6]
    viewer = _create_user(f"vwr_{suffix}")
    dev_user = _create_user(f"devc_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix)
        viewer_headers = _login(client, viewer.username)
        dev_headers = _login(client, dev_user.username)
        _grant(client, admin_headers, viewer_headers, app_id, "viewer")
        _grant(client, admin_headers, dev_headers, app_id, "dev")

        denied = client.post(
            "/api/v1/collaborations",
            headers=viewer_headers,
            json={"app_id": app_id, "title": "只读用户尝试发起", "summary": "x"},
        )
        assert denied.status_code == 403, denied.text

        allowed = client.post(
            "/api/v1/collaborations",
            headers=dev_headers,
            json={"app_id": app_id, "title": "开发发起协同", "summary": "排查中"},
        )
        assert allowed.status_code == 201, allowed.text


def test_qa_role_can_maintain_architecture_and_announcements():
    suffix = uuid.uuid4().hex[:6]
    qa_user = _create_user(f"qamaint_{suffix}")

    with TestClient(app) as client:
        admin_headers = _login(client, *ADMIN)
        app_id = _create_app(client, admin_headers, suffix)
        qa_headers = _login(client, qa_user.username)
        _grant(client, admin_headers, qa_headers, app_id, "qa", envs="preprod")

        arch = client.put(
            f"/api/v1/apps/{app_id}/architecture",
            headers=qa_headers,
            json={"architecture_type": "mermaid", "architecture_mermaid": "graph TD\n A --> B"},
        )
        assert arch.status_code == 200, arch.text

        ann = client.post(
            f"/api/v1/apps/{app_id}/announcements",
            headers=qa_headers,
            json={"title": "测试环境维护公告", "env": "preprod", "severity": "info"},
        )
        assert ann.status_code == 201, ann.text


def test_role_owner_migration_backfills_legacy_owner():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE applications (id INTEGER PRIMARY KEY, owner_user_id INTEGER, owner_username VARCHAR(64))"))
        c.execute(text("INSERT INTO applications (id, owner_user_id, owner_username) VALUES (1, 7, 'legacy_owner'), (2, NULL, '')"))
        migrations._m017_bank_platform_role_owners(c)
        migrations._m017_bank_platform_role_owners(c)  # idempotent
        row = c.execute(
            text(
                "SELECT dev_owner_user_id, dev_owner_username, qa_owner_user_id, qa_owner_username, "
                "ops_owner_user_id, ops_owner_username FROM applications WHERE id = 1"
            )
        ).one()
        assert tuple(row) == (7, "legacy_owner", 7, "legacy_owner", 7, "legacy_owner")
        empty = c.execute(text("SELECT dev_owner_user_id, dev_owner_username FROM applications WHERE id = 2")).one()
        assert tuple(empty) == (None, "")
