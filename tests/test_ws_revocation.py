import time
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import bump_user_security_epoch
from backend.main import app
from backend.models.models import AuditLog, User


def _login(client: TestClient, username="admin", password="admin123"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _ticket(client: TestClient, token: str, purpose: str = "ssh", asset_id=None) -> str:
    payload = {"purpose": purpose}
    if asset_id is not None:
        payload["asset_id"] = asset_id
    response = client.post("/api/v1/auth/ws-ticket", headers=_headers(token), json=payload)
    assert response.status_code == 200, response.text
    return response.json()["ticket"]


def _sim_asset_id(client: TestClient, token: str) -> int:
    assets = client.get("/api/v1/cmdb/assets", headers=_headers(token)).json()
    return next(a["id"] for a in assets if a["auth_type"] == "simulated")


def _create_user(client: TestClient, admin_token: str, role: str, password: str) -> tuple[str, int]:
    username = f"ws{uuid.uuid4().hex[:8]}"
    response = client.post(
        "/api/v1/users",
        headers=_headers(admin_token),
        json={"username": username, "password": password, "role": role},
    )
    assert response.status_code == 200, response.text
    return username, response.json()["id"]


def _expect_close(ws, code=4410):
    with pytest.raises(WebSocketDisconnect) as exc:
        for _ in range(20):
            ws.receive_text()
    assert exc.value.code == code


def _audit_actions(action: str, marker: str = "") -> list[AuditLog]:
    deadline = time.time() + 2.0
    while time.time() < deadline:
        db = SessionLocal()
        try:
            query = db.query(AuditLog).filter(AuditLog.action == action)
            if marker:
                query = query.filter(AuditLog.detail.contains(marker))
            rows = query.all()
            if rows:
                return rows
        finally:
            db.close()
        time.sleep(0.05)
    return []


def test_logout_closes_ssh_ws_and_blocks_further_commands():
    with TestClient(app) as client:
        admin_token = _login(client)
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, admin_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            banner = ws.receive_text()
            assert "AETHER-OPS WEB SSH TERMINAL" in banner

            logout = client.post("/api/v1/auth/logout", headers=_headers(admin_token))
            assert logout.status_code == 200
            _expect_close(ws, 4410)

            marker = f"post-revoke-{uuid.uuid4().hex[:8]}"
            try:
                ws.send_text(marker + "\r")
            except Exception:  # noqa: BLE001 - transport may already be closed
                pass
            # Whether the client-side send is dropped or raises, the server must never
            # audit (execute) a command arriving after revocation.

        revoked = _audit_actions("SSH_SESSION_REVOKED")
        assert revoked
        assert not _audit_actions("SSH_COMMAND", marker)


def test_disabling_user_closes_ssh_ws():
    with TestClient(app) as client:
        admin_token = _login(client)
        username, user_id = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, user_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            disabled = client.put(
                f"/api/v1/users/{user_id}", headers=_headers(admin_token), json={"is_active": False}
            )
            assert disabled.status_code == 200, disabled.text
            _expect_close(ws, 4410)

        assert _audit_actions("SSH_SESSION_REVOKED")


def test_password_change_closes_ssh_ws():
    with TestClient(app) as client:
        admin_token = _login(client)
        username, _ = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, user_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            changed = client.post(
                "/api/v1/users/me/change-password",
                headers=_headers(user_token),
                json={"old_password": "Str0ng-pass1", "new_password": "N3w-passw0rd"},
            )
            assert changed.status_code == 200, changed.text
            _expect_close(ws, 4410)

        assert _audit_actions("SSH_SESSION_REVOKED")


def test_role_downgrade_closes_ssh_ws():
    with TestClient(app) as client:
        admin_token = _login(client)
        username, user_id = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, user_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            downgraded = client.put(
                f"/api/v1/users/{user_id}", headers=_headers(admin_token), json={"role": "viewer"}
            )
            assert downgraded.status_code == 200, downgraded.text
            _expect_close(ws, 4410)

        assert _audit_actions("SSH_SESSION_REVOKED")


def test_logout_closes_log_stream_ws():
    with TestClient(app) as client:
        admin_token = _login(client)
        ticket = _ticket(client, admin_token, purpose="logs")

        with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={ticket}") as ws:
            logout = client.post("/api/v1/auth/logout", headers=_headers(admin_token))
            assert logout.status_code == 200
            _expect_close(ws, 4410)

        assert _audit_actions("LOG_STREAM_REVOKED")


def test_disabling_user_closes_log_stream_ws():
    with TestClient(app) as client:
        admin_token = _login(client)
        username, user_id = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        ticket = _ticket(client, user_token, purpose="logs")

        with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={ticket}") as ws:
            disabled = client.put(
                f"/api/v1/users/{user_id}", headers=_headers(admin_token), json={"is_active": False}
            )
            assert disabled.status_code == 200
            _expect_close(ws, 4410)

        assert _audit_actions("LOG_STREAM_REVOKED")


def test_epoch_bump_from_another_worker_blocks_next_message():
    """Simulates a cross-worker revocation: no local registry event, only the shared epoch."""
    with TestClient(app) as client:
        admin_token = _login(client)
        username, _ = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, user_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            bump_user_security_epoch(username)  # no registry.close_user call
            marker = f"epoch-block-{uuid.uuid4().hex[:8]}"
            ws.send_text(marker + "\r")
            _expect_close(ws, 4410)

        assert not _audit_actions("SSH_COMMAND", marker)
        assert _audit_actions("SSH_SESSION_REVOKED")


def test_periodic_revalidation_closes_out_of_band_disabled_user(monkeypatch):
    monkeypatch.setattr(settings, "WS_REVALIDATE_SECONDS", 1)
    with TestClient(app) as client:
        admin_token = _login(client)
        username, _ = _create_user(client, admin_token, "operator", "Str0ng-pass1")
        user_token = _login(client, username, "Str0ng-pass1")
        sim_id = _sim_asset_id(client, admin_token)
        ticket = _ticket(client, user_token, asset_id=sim_id)

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            # Out-of-band DB change (no API epoch bump, no registry notification).
            db = SessionLocal()
            try:
                db.query(User).filter(User.username == username).update({"is_active": False})
                db.commit()
            finally:
                db.close()
            _expect_close(ws, 4410)

        assert _audit_actions("SSH_SESSION_REVOKED")
