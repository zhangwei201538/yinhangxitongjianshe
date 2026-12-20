"""D-44 regression tests for local login password-change flags and self-service rotation."""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.models import AamAuditLog, AamPasswordPolicyState
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import User

INITIAL_PASSWORD = "Str0ng-pass1"
HISTORY_PASSWORD = "Strong-pass2"
FIRST_CHANGE = "N3w-passw0rd!"


def _login(client: TestClient, username: str, password: str):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def _admin_headers(client: TestClient) -> dict[str, str]:
    response = _login(client, "admin", "admin123")
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _create_user(client: TestClient, password: str = INITIAL_PASSWORD) -> str:
    username = f"d44{uuid.uuid4().hex[:10]}"
    created = client.post(
        "/api/v1/users",
        headers=_admin_headers(client),
        json={"username": username, "password": password, "role": "viewer"},
    )
    assert created.status_code == 200, created.text
    return username


def _set_state(username: str, *, must_change: bool = False, changed_at=None) -> None:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None
        state = (
            db.query(AamPasswordPolicyState)
            .filter(AamPasswordPolicyState.username == username)
            .first()
        )
        if state is None:
            state = AamPasswordPolicyState(username=username, history_hashes=[])
            db.add(state)
        state.must_change_password = must_change
        state.password_changed_at = changed_at or user.created_at or utc_now()
        db.commit()
    finally:
        db.close()


def _state(username: str) -> AamPasswordPolicyState | None:
    db = SessionLocal()
    try:
        return (
            db.query(AamPasswordPolicyState)
            .filter(AamPasswordPolicyState.username == username)
            .first()
        )
    finally:
        db.close()


def test_login_response_defaults_are_backward_compatible_without_password_state():
    with TestClient(app) as client:
        username = _create_user(client)
        response = _login(client, username, INITIAL_PASSWORD)
        assert response.status_code == 200, response.text
        assert response.json()["password_change_required"] is False
        assert response.json()["password_change_reason"] is None


def test_login_reports_forced_password_change_flag():
    with TestClient(app) as client:
        username = _create_user(client)
        _set_state(username, must_change=True)

        response = _login(client, username, INITIAL_PASSWORD)
        assert response.status_code == 200, response.text
        assert response.json()["password_change_required"] is True
        assert response.json()["password_change_reason"]


def test_login_reports_rotation_expiry_flag():
    with TestClient(app) as client:
        username = _create_user(client)
        _set_state(username, changed_at=utc_now() - timedelta(days=91))

        response = _login(client, username, INITIAL_PASSWORD)
        assert response.status_code == 200, response.text
        assert response.json()["password_change_required"] is True
        assert "轮换" in response.json()["password_change_reason"]


def test_successful_password_change_clears_flag_and_updates_aam_state():
    with TestClient(app) as client:
        username = _create_user(client)
        _set_state(username, must_change=True)
        login = _login(client, username, INITIAL_PASSWORD)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        changed = client.post(
            "/api/v1/users/me/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": FIRST_CHANGE},
        )
        assert changed.status_code == 200, changed.text

        state = _state(username)
        assert state is not None
        assert state.must_change_password is False
        assert state.password_changed_at is not None
        assert len(state.history_hashes) == 1
        assert state.history_hashes[0].startswith("pbkdf2_sha256$")
        assert FIRST_CHANGE not in state.history_hashes[0]

        relogin = _login(client, username, FIRST_CHANGE)
        assert relogin.status_code == 200, relogin.text
        assert relogin.json()["password_change_required"] is False

        db = SessionLocal()
        try:
            assert (
                db.query(AamAuditLog)
                .filter(AamAuditLog.event_type == "PASSWORD_CHANGED", AamAuditLog.subject == username)
                .count()
                >= 1
            )
        finally:
            db.close()


def test_recent_password_reuse_rejected_without_leaking_hash():
    with TestClient(app) as client:
        username = _create_user(client)
        login = _login(client, username, INITIAL_PASSWORD)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        first = client.post(
            "/api/v1/users/me/change-password",
            headers=headers,
            json={"old_password": INITIAL_PASSWORD, "new_password": HISTORY_PASSWORD},
        )
        assert first.status_code == 200, first.text
        reauth = _login(client, username, HISTORY_PASSWORD)
        headers = {"Authorization": f"Bearer {reauth.json()['access_token']}"}

        second = client.post(
            "/api/v1/users/me/change-password",
            headers=headers,
            json={"old_password": HISTORY_PASSWORD, "new_password": FIRST_CHANGE},
        )
        assert second.status_code == 200, second.text
        reauth = _login(client, username, FIRST_CHANGE)
        headers = {"Authorization": f"Bearer {reauth.json()['access_token']}"}

        replay = client.post(
            "/api/v1/users/me/change-password",
            headers=headers,
            json={"old_password": FIRST_CHANGE, "new_password": INITIAL_PASSWORD},
        )
        assert replay.status_code == 400, replay.text
        assert "历史口令" in replay.json()["detail"]
        assert "pbkdf2" not in replay.text.lower()
        assert _login(client, username, INITIAL_PASSWORD).status_code == 401
