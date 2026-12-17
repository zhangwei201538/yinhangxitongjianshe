from datetime import timedelta
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(username: str, password: str = "Pass1234!", role: str = "viewer") -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(password),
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


def _create_server(hostname: str, ip: str) -> int:
    db = SessionLocal()
    try:
        srv = db.query(ServerAsset).filter(ServerAsset.hostname == hostname).first()
        if srv is None:
            srv = ServerAsset(
                hostname=hostname,
                ip=ip,
                port=22,
                auth_type="simulated",
                group_name="核心业务集群",
                status="online",
            )
            db.add(srv)
            db.commit()
            db.refresh(srv)
        return srv.id
    finally:
        db.close()


def test_create_app_in_cmdb_and_bind_servers():
    suffix = uuid.uuid4().hex[:6]
    srv1_id = _create_server(f"bank-core-node-{suffix}-1", "10.88.1.11")
    srv2_id = _create_server(f"bank-core-node-{suffix}-2", "10.88.1.12")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        resp = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"core-pay-{suffix}",
                "name": "核心支付清结算系统",
                "department": "核心银行部",
                "tier": "tier1",
                "description": "负责行内跨行清算与支付路由",
                "dev_registry": "harbor-dev.bank.local/core-pay",
                "preprod_registry": "harbor-pre.bank.local/core-pay",
                "prod_registry": "harbor-prod.bank.local/core-pay",
                "servers": [
                    {"server_id": srv1_id, "env": "prod", "role_label": "app"},
                    {"server_id": srv2_id, "env": "preprod", "role_label": "app"},
                ],
            },
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        app_id = created["id"]
        assert created["code"] == f"core-pay-{suffix}"
        assert created["dev_registry"] == "harbor-dev.bank.local/core-pay"
        assert created["preprod_registry"] == "harbor-pre.bank.local/core-pay"
        assert created["prod_registry"] == "harbor-prod.bank.local/core-pay"

        srv_resp = client.get(f"/api/v1/apps/{app_id}/servers", headers=admin_headers)
        assert srv_resp.status_code == 200, srv_resp.text
        bound = srv_resp.json()
        bound_ids = {item["server_id"] for item in bound}
        assert bound_ids == {srv1_id, srv2_id}


def test_unauthorized_user_blocked_from_app_detail():
    suffix = uuid.uuid4().hex[:6]
    unauth_user = f"viewer_unauth_{suffix}"
    _create_user(unauth_user, "Pass1234!", role="viewer")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        create_resp = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"credit-risk-{suffix}",
                "name": "信贷风控引擎",
                "department": "风控科技部",
                "tier": "tier1",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        app_id = create_resp.json()["id"]

        user_headers = _login(client, unauth_user, "Pass1234!")
        # Review Focus #4: unauthorized user requesting another app's detail MUST get 403
        detail_resp = client.get(f"/api/v1/apps/{app_id}", headers=user_headers)
        assert detail_resp.status_code == 403, detail_resp.text

        servers_resp = client.get(f"/api/v1/apps/{app_id}/servers", headers=user_headers)
        assert servers_resp.status_code == 403, servers_resp.text

        # ?scope=all still allows picking basic app info in the permission request modal
        all_resp = client.get("/api/v1/apps?scope=all", headers=user_headers)
        assert all_resp.status_code == 200, all_resp.text
        assert any(item["id"] == app_id and item["code"] == f"credit-risk-{suffix}" for item in all_resp.json())


def test_permission_request_approval_grants_access_and_respects_expiry():
    from backend.api.permissions import assert_app_role
    from backend.models.bank_platform import AppPermission

    suffix = uuid.uuid4().hex[:6]
    dev_username = f"dev_alice_{suffix}"
    dev_user = _create_user(dev_username, "Pass1234!", role="operator")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        create_resp = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"mobile-bank-{suffix}",
                "name": "手机银行网关",
                "department": "数字金融部",
                "tier": "tier1",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        app_id = create_resp.json()["id"]

        user_headers = _login(client, dev_username, "Pass1234!")

        # Before approval -> 403
        assert client.get(f"/api/v1/apps/{app_id}", headers=user_headers).status_code == 403

        # User submits permission request (role=dev, envs=dev,preprod)
        req_resp = client.post(
            "/api/v1/permissions/requests",
            headers=user_headers,
            json={
                "app_id": app_id,
                "role": "dev",
                "envs": "dev,preprod",
                "duration_days": 7,
                "reason": "参与手机银行 Q2 版本开发联调",
            },
        )
        assert req_resp.status_code == 201, req_resp.text
        req_id = req_resp.json()["id"]
        assert req_resp.json()["status"] == "pending"

        # Visible in mine & admin pending
        mine_reqs = client.get("/api/v1/permissions/requests/mine", headers=user_headers)
        assert mine_reqs.status_code == 200
        assert any(r["id"] == req_id for r in mine_reqs.json())

        pending_reqs = client.get("/api/v1/permissions/requests/pending", headers=admin_headers)
        assert pending_reqs.status_code == 200
        assert any(r["id"] == req_id for r in pending_reqs.json())

        # Admin approves request
        review_resp = client.post(
            f"/api/v1/permissions/requests/{req_id}/review",
            headers=admin_headers,
            json={"action": "approve", "comment": "同意授权开发与预生产环境"},
        )
        assert review_resp.status_code == 200, review_resp.text
        assert review_resp.json()["status"] == "approved"

        # User can now access app detail and sees app in /api/v1/apps/my and /api/v1/permissions/my
        detail_resp = client.get(f"/api/v1/apps/{app_id}", headers=user_headers)
        assert detail_resp.status_code == 200, detail_resp.text
        assert detail_resp.json()["id"] == app_id

        my_apps = client.get("/api/v1/apps/my", headers=user_headers)
        assert my_apps.status_code == 200, my_apps.text
        assert any(a["id"] == app_id for a in my_apps.json())

        my_perms = client.get("/api/v1/permissions/my", headers=user_headers)
        assert my_perms.status_code == 200, my_perms.text
        assert any(p["app_id"] == app_id and p["role"] == "dev" for p in my_perms.json())

        # Verify env scope enforcement via assert_app_role (dev/preprod allowed, prod denied)
        db = SessionLocal()
        try:
            db_user = db.query(User).filter(User.id == dev_user.id).first()
            assert assert_app_role(db, db_user, app_id, {"dev"}, env="dev") is not None
            assert assert_app_role(db, db_user, app_id, {"dev"}, env="preprod") is not None
            try:
                assert_app_role(db, db_user, app_id, {"dev"}, env="prod")
                raise AssertionError("Expected 403 for ungranted prod env")
            except Exception as exc:
                assert getattr(exc, "status_code", None) == 403

            # Verify AuditLog recorded the approval
            audit_row = (
                db.query(AuditLog)
                .filter(AuditLog.module == "PERMISSION", AuditLog.action == "approve_permission")
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit_row is not None

            # Expire the permission in DB
            perm = (
                db.query(AppPermission)
                .filter(AppPermission.app_id == app_id, AppPermission.user_id == dev_user.id)
                .first()
            )
            assert perm is not None
            perm.expires_at = utc_now() - timedelta(minutes=5)
            db.commit()
        finally:
            db.close()

        # After expiry -> 403 and no longer in /api/v1/apps/my
        expired_detail = client.get(f"/api/v1/apps/{app_id}", headers=user_headers)
        assert expired_detail.status_code == 403, expired_detail.text
        my_apps_after = client.get("/api/v1/apps/my", headers=user_headers)
        assert my_apps_after.status_code == 200
        assert not any(a["id"] == app_id for a in my_apps_after.json())


def test_app_architecture_diagram_and_announcement():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        create_resp = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"ledger-core-{suffix}",
                "name": "总账核心系统",
                "department": "会计核算部",
                "tier": "tier1",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        app_id = create_resp.json()["id"]

        mermaid_text = "graph TD\n  Gateway[API网关] --> Ledger[总账服务]\n  Ledger --> DB[(核心数据库)]"
        arch_resp = client.put(
            f"/api/v1/apps/{app_id}/architecture",
            headers=admin_headers,
            json={"architecture_type": "mermaid", "architecture_mermaid": mermaid_text},
        )
        assert arch_resp.status_code == 200, arch_resp.text
        assert arch_resp.json()["architecture_mermaid"] == mermaid_text

        detail_resp = client.get(f"/api/v1/apps/{app_id}", headers=admin_headers)
        assert detail_resp.status_code == 200
        assert detail_resp.json()["architecture_type"] == "mermaid"
        assert detail_resp.json()["architecture_mermaid"] == mermaid_text

        # Reject invalid extension on upload
        bad_upload = client.post(
            f"/api/v1/apps/{app_id}/architecture/upload",
            headers=admin_headers,
            files={"file": ("malware.exe", b"MZ\x90\x00", "application/octet-stream")},
        )
        assert bad_upload.status_code == 400, bad_upload.text

        # Accept valid SVG upload and serve with sandbox CSP header
        svg_bytes = b"<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'></svg>"
        good_upload = client.post(
            f"/api/v1/apps/{app_id}/architecture/upload",
            headers=admin_headers,
            files={"file": ("arch.svg", svg_bytes, "image/svg+xml")},
        )
        assert good_upload.status_code == 200, good_upload.text
        assert good_upload.json()["architecture_type"] == "image"

        img_resp = client.get(f"/api/v1/apps/{app_id}/architecture/image", headers=admin_headers)
        assert img_resp.status_code == 200, img_resp.text
        assert img_resp.headers.get("content-security-policy") == "sandbox"

        # Save announcement with planned_update_time
        planned_time = "2026-12-20T02:00:00Z"
        ann_post = client.post(
            f"/api/v1/apps/{app_id}/announcements",
            headers=admin_headers,
            json={
                "title": "总账核心 2026Q4 常规发版窗口",
                "content": "预计周日凌晨 02:00-03:00 进行灰度升级，期间只读查询不受影响。",
                "planned_update_time": planned_time,
                "env": "prod",
                "severity": "warning",
                "is_pinned": True,
            },
        )
        assert ann_post.status_code == 201, ann_post.text
        ann_id = ann_post.json()["id"]

        ann_list = client.get(f"/api/v1/apps/{app_id}/announcements", headers=admin_headers)
        assert ann_list.status_code == 200, ann_list.text
        items = ann_list.json()
        matched = [item for item in items if item["id"] == ann_id]
        assert len(matched) == 1
        assert matched[0]["title"] == "总账核心 2026Q4 常规发版窗口"
        assert matched[0]["planned_update_time"] == planned_time
        assert matched[0]["is_pinned"] is True


def test_expired_prod_permission_not_resurrected_by_dev_approval():
    from backend.api.permissions import assert_app_role
    from backend.models.bank_platform import AppPermission, PermissionRequest

    suffix = uuid.uuid4().hex[:6]
    ops_username = f"ops_bob_{suffix}"
    ops_user = _create_user(ops_username, "Pass1234!", role="operator")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        create_resp = client.post(
            "/api/v1/apps",
            headers=admin_headers,
            json={
                "code": f"settlement-{suffix}",
                "name": "资金清算平台",
                "department": "清算中心",
                "tier": "tier1",
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        app_id = create_resp.json()["id"]

        user_headers = _login(client, ops_username, "Pass1234!")

        # 1. Grant prod ops permission, then expire it
        r1 = client.post(
            "/api/v1/permissions/requests",
            headers=user_headers,
            json={"app_id": app_id, "role": "ops", "envs": "prod", "duration_days": 1, "reason": "应急变更"},
        )
        assert r1.status_code == 201, r1.text
        rev1 = client.post(
            f"/api/v1/permissions/requests/{r1.json()['id']}/review",
            headers=admin_headers,
            json={"action": "approve", "comment": "临时放行"},
        )
        assert rev1.status_code == 200, rev1.text

        db = SessionLocal()
        try:
            perm = (
                db.query(AppPermission)
                .filter(
                    AppPermission.app_id == app_id,
                    AppPermission.user_id == ops_user.id,
                    AppPermission.role == "ops",
                )
                .first()
            )
            assert perm is not None
            perm.expires_at = utc_now() - timedelta(minutes=10)
            db.commit()
        finally:
            db.close()

        # 2. Submit a dev-only request for the same (app_id, user_id, role)
        r2 = client.post(
            "/api/v1/permissions/requests",
            headers=user_headers,
            json={"app_id": app_id, "role": "ops", "envs": "dev", "duration_days": 7, "reason": "仅开发环境排障"},
        )
        assert r2.status_code == 201, r2.text
        r2_id = r2.json()["id"]

        # Approving with a past expires_at must be rejected with 400
        past_iso = (utc_now() - timedelta(minutes=1)).isoformat() + "Z"
        bad_rev = client.post(
            f"/api/v1/permissions/requests/{r2_id}/review",
            headers=admin_headers,
            json={"action": "approve", "expires_at": past_iso},
        )
        assert bad_rev.status_code == 400, bad_rev.text

        # Approving normally grants ONLY dev (must NOT resurrect expired prod)
        ok_rev = client.post(
            f"/api/v1/permissions/requests/{r2_id}/review",
            headers=admin_headers,
            json={"action": "approve", "comment": "仅批准开发环境"},
        )
        assert ok_rev.status_code == 200, ok_rev.text
        assert ok_rev.json()["permission"]["env_list"] == ["dev"]

        db = SessionLocal()
        try:
            db_user = db.query(User).filter(User.id == ops_user.id).first()
            assert assert_app_role(db, db_user, app_id, {"ops"}, env="dev") is not None
            try:
                assert_app_role(db, db_user, app_id, {"ops"}, env="prod")
                raise AssertionError("Expired prod permission must NOT be resurrected")
            except Exception as exc:
                assert getattr(exc, "status_code", None) == 403
        finally:
            db.close()

        # 3. Stale requested_expires_at (without duration_days) cannot be approved without a new expiry
        r3 = client.post(
            "/api/v1/permissions/requests",
            headers=user_headers,
            json={
                "app_id": app_id,
                "role": "qa",
                "envs": "dev",
                "expires_at": (utc_now() + timedelta(hours=1)).isoformat() + "Z",
                "reason": "短期测试",
            },
        )
        assert r3.status_code == 201, r3.text
        r3_id = r3.json()["id"]
        db = SessionLocal()
        try:
            req3 = db.query(PermissionRequest).filter(PermissionRequest.id == r3_id).first()
            req3.requested_expires_at = utc_now() - timedelta(minutes=5)
            db.commit()
        finally:
            db.close()

        stale_rev = client.post(
            f"/api/v1/permissions/requests/{r3_id}/review",
            headers=admin_headers,
            json={"action": "approve"},
        )
        assert stale_rev.status_code == 400, stale_rev.text
