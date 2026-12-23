"""D-61: unified self-service password change on every subsystem host."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.core.database import SessionLocal
from backend.dev_release_hub.main import app as dev_app
from backend.infra_ops.main import create_infra_app
from backend.main import app as main_app
from backend.models.models import AuditLog
from backend.obs_collab.main import create_obs_collab_app
from backend.release_audit_hub.main import app as audit_app

INITIAL_PASSWORD = "Str0ng-pass1"
NEW_PASSWORD = "N3w-passw0rd!"


def _login(client: TestClient, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def _admin_headers(client: TestClient) -> dict[str, str]:
    response = _login(client, "admin", "admin123")
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _create_user(client: TestClient, role: str = "operator", password: str = INITIAL_PASSWORD) -> str:
    username = f"cp-{role}-{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/api/v1/users",
        headers=_admin_headers(client),
        json={"username": username, "password": password, "role": role},
    )
    assert created.status_code == 200, created.text
    return username


def _auth_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = _login(client, username, password)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_change_password_success_invalidates_old_credentials():
    with TestClient(main_app) as client:
        username = _create_user(client)
        old_headers = _auth_headers(client, username, INITIAL_PASSWORD)
        changed = client.post(
            "/api/v1/auth/change-password",
            headers=old_headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json() == {"status": "ok"}

        # Old session is invalidated and the old password can no longer log in.
        assert client.get("/api/v1/auth/me", headers=old_headers).status_code == 401
        assert _login(client, username, INITIAL_PASSWORD).status_code == 401
        new_headers = _auth_headers(client, username, NEW_PASSWORD)
        assert client.get("/api/v1/auth/me", headers=new_headers).status_code == 200

        db = SessionLocal()
        try:
            audit = (
                db.query(AuditLog)
                .filter(
                    AuditLog.username == username,
                    AuditLog.module == "AUTH",
                    AuditLog.action == "CHANGE_PASSWORD",
                )
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit is not None
            assert audit.target == username
        finally:
            db.close()


def test_change_password_wrong_old_password_returns_400_and_audits_failure():
    with TestClient(main_app) as client:
        username = _create_user(client)
        headers = _auth_headers(client, username, INITIAL_PASSWORD)
        bad = client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": "not-the-password", "new_password": NEW_PASSWORD},
        )
        assert bad.status_code == 400
        assert bad.json()["detail"] == "原密码错误"
        # Password unchanged.
        assert _login(client, username, INITIAL_PASSWORD).status_code == 200

        db = SessionLocal()
        try:
            failures = (
                db.query(AuditLog)
                .filter(
                    AuditLog.username == username,
                    AuditLog.module == "AUTH",
                    AuditLog.action == "CHANGE_PASSWORD_FAILED",
                )
                .count()
            )
            assert failures >= 1
        finally:
            db.close()


def test_change_password_enforces_policy_and_history_reuse():
    with TestClient(main_app) as client:
        username = _create_user(client)
        headers = _auth_headers(client, username, INITIAL_PASSWORD)

        weak = client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": "123"},
        )
        assert weak.status_code == 400
        assert weak.json()["detail"]

        same = client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": INITIAL_PASSWORD},
        )
        assert same.status_code == 400
        assert same.json()["detail"]

        # Rotate twice, then attempt to reuse the original password.
        first = client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert first.status_code == 200, first.text
        headers2 = _auth_headers(client, username, NEW_PASSWORD)
        second = client.post(
            "/api/v1/auth/change-password",
            headers=headers2,
            json={"old_password": NEW_PASSWORD, "new_password": "An0ther-pass2"},
        )
        assert second.status_code == 200, second.text
        headers3 = _auth_headers(client, username, "An0ther-pass2")
        reuse = client.post(
            "/api/v1/auth/change-password",
            headers=headers3,
            json={"old_password": "An0ther-pass2", "new_password": INITIAL_PASSWORD},
        )
        assert reuse.status_code == 400
        assert "历史口令" in reuse.json()["detail"]


def test_change_password_requires_authentication():
    with TestClient(main_app) as client:
        response = client.post(
            "/api/v1/auth/change-password",
            json={"old_password": INITIAL_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 401


def test_change_password_allows_readonly_viewer_role():
    with TestClient(main_app) as client:
        username = _create_user(client, role="viewer")
        headers = _auth_headers(client, username, INITIAL_PASSWORD)
        response = client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 200, response.text
        assert _login(client, username, NEW_PASSWORD).status_code == 200


def test_all_five_hosts_expose_auth_change_password(tmp_path):
    apps = {
        "aam": aam_app,
        "dev": dev_app,
        "audit": audit_app,
        "infra": create_infra_app(frontend_dist=tmp_path / "infra-dist"),
        "obs": create_obs_collab_app(frontend_dist=tmp_path / "obs-dist"),
    }
    for name, app_obj in apps.items():
        paths = app_obj.openapi()["paths"]
        assert "/api/v1/auth/change-password" in paths, name
        assert "post" in paths["/api/v1/auth/change-password"], name
