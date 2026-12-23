"""D-62: grant holders can withdraw their own application permission."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.bank_platform import Application, AppPermission
from backend.models.models import AuditLog, User

DEFAULT_PASSWORD = "Pass1234!"


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(client: TestClient, role: str = "operator") -> User:
    username = f"selfrev-{role}-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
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


def _create_app(client: TestClient, admin_headers: dict) -> int:
    suffix = uuid.uuid4().hex[:6]
    resp = client.post(
        "/api/v1/apps",
        headers=admin_headers,
        json={"code": f"selfrev-app-{suffix}", "name": f"自撤销应用 {suffix}", "department": "测试部", "tier": "tier2"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _grant_directly(app_id: int, user_id: int, *, is_active: bool = True, expires_at=None) -> int:
    db = SessionLocal()
    try:
        perm = AppPermission(
            app_id=app_id,
            user_id=user_id,
            role="dev",
            envs="dev",
            granted_by="admin",
            expires_at=expires_at,
            is_active=is_active,
        )
        db.add(perm)
        db.commit()
        db.refresh(perm)
        return perm.id
    finally:
        db.close()


def test_owner_can_self_revoke_active_grant():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "operator")
        user_headers = _login(client, user.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id)

        mine = client.get("/api/v1/permissions/my", headers=user_headers)
        assert mine.status_code == 200 and any(item["id"] == perm_id for item in mine.json())

        revoked = client.post(
            f"/api/v1/permissions/my/{perm_id}/revoke",
            headers=user_headers,
            json={"reason": "任务已完成自助回收"},
        )
        assert revoked.status_code == 200, revoked.text
        assert revoked.json() == {"revoked": True, "id": perm_id}

        after = client.get("/api/v1/permissions/my", headers=user_headers)
        assert after.status_code == 200
        assert all(item["id"] != perm_id for item in after.json())

        db = SessionLocal()
        try:
            row = db.query(AppPermission).filter(AppPermission.id == perm_id).first()
            assert row is not None and row.is_active is False
            audit = (
                db.query(AuditLog)
                .filter(AuditLog.action == "self_revoke_permission", AuditLog.username == user.username)
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit is not None
            assert audit.module == "PERMISSION"
            assert f"grant_id={perm_id}" in audit.detail
            assert "任务已完成自助回收" in audit.detail
            assert "app_id=" in audit.detail
            assert audit.target.startswith("app:") and audit.target.endswith(f"/user:{user.username}")
            assert audit.app_id == app_id
        finally:
            db.close()


def test_self_revoke_without_body_records_dash_reason():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "operator")
        user_headers = _login(client, user.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id)

        revoked = client.post(f"/api/v1/permissions/my/{perm_id}/revoke", headers=user_headers)
        assert revoked.status_code == 200, revoked.text
        assert revoked.json() == {"revoked": True, "id": perm_id}

        db = SessionLocal()
        try:
            audit = (
                db.query(AuditLog)
                .filter(AuditLog.action == "self_revoke_permission", AuditLog.username == user.username)
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit is not None and "reason=-" in audit.detail
        finally:
            db.close()


def test_self_revoke_other_users_grant_returns_404():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        owner = _create_user(client, "operator")
        other = _create_user(client, "operator")
        other_headers = _login(client, other.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, owner.id)

        resp = client.post(
            f"/api/v1/permissions/my/{perm_id}/revoke",
            headers=other_headers,
            json={"reason": "越权"},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "授权记录不存在"

        missing = client.post(
            f"/api/v1/permissions/my/{perm_id + 999999}/revoke",
            headers=other_headers,
            json={"reason": "不存在"},
        )
        assert missing.status_code == 404
        assert missing.json()["detail"] == "授权记录不存在"

        db = SessionLocal()
        try:
            row = db.query(AppPermission).filter(AppPermission.id == perm_id).first()
            assert row is not None and row.is_active is True
        finally:
            db.close()


def test_self_revoke_twice_returns_409():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "operator")
        user_headers = _login(client, user.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id)

        first = client.post(f"/api/v1/permissions/my/{perm_id}/revoke", headers=user_headers, json={})
        assert first.status_code == 200, first.text
        second = client.post(f"/api/v1/permissions/my/{perm_id}/revoke", headers=user_headers, json={})
        assert second.status_code == 409


def test_self_revoke_requires_authentication():
    with TestClient(app) as client:
        resp = client.post("/api/v1/permissions/my/1/revoke", json={"reason": "匿名"})
        assert resp.status_code == 401


def test_self_revoke_allows_expired_but_still_active_grant():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "operator")
        user_headers = _login(client, user.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id, expires_at=utc_now() - timedelta(days=1))

        resp = client.post(
            f"/api/v1/permissions/my/{perm_id}/revoke",
            headers=user_headers,
            json={"reason": "过期清理"},
        )
        assert resp.status_code == 200, resp.text
        db = SessionLocal()
        try:
            row = db.query(AppPermission).filter(AppPermission.id == perm_id).first()
            assert row is not None and row.is_active is False
        finally:
            db.close()


def test_viewer_can_self_revoke_own_grant():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "viewer")
        user_headers = _login(client, user.username, DEFAULT_PASSWORD)
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id)

        resp = client.post(f"/api/v1/permissions/my/{perm_id}/revoke", headers=user_headers, json={})
        assert resp.status_code == 200, resp.text


def test_self_revoke_route_exists_on_aam_host_and_in_monolith_openapi():
    for app_obj in (app, aam_app):
        paths = app_obj.openapi()["paths"]
        assert "/api/v1/permissions/my/{perm_id}/revoke" in paths
        assert "post" in paths["/api/v1/permissions/my/{perm_id}/revoke"]


def test_reviewer_revoke_keeps_required_reason_and_app_row():
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        user = _create_user(client, "operator")
        app_id = _create_app(client, admin_headers)
        perm_id = _grant_directly(app_id, user.id)

        empty = client.post(f"/api/v1/permissions/grants/{perm_id}/revoke", headers=admin_headers, json={})
        assert empty.status_code == 422
        db = SessionLocal()
        try:
            row = db.query(AppPermission).filter(AppPermission.id == perm_id).first()
            assert row is not None and row.is_active is True
            assert db.query(Application).filter(Application.id == app_id).count() == 1
        finally:
            db.close()
