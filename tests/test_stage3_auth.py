import re
import uuid

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.security import decode_access_token, is_access_token_revoked
from backend.main import app

COOKIE = "aether_ops_refresh"


def _login(client: TestClient, username="admin", password="admin123"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response


def _cookie_value(response) -> str:
    match = re.search(rf"{COOKIE}=([^;]+)", response.headers.get("set-cookie", ""))
    assert match, response.headers.get("set-cookie")
    return match.group(1)


def test_login_sets_httponly_lax_root_cookie_and_no_refresh_in_body():
    with TestClient(app) as client:
        response = _login(client)
        assert "refresh_token" not in response.json()
        assert "aether_ops_refresh" not in response.text
        set_cookie = response.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        # 独立子系统共用的刷新 Cookie 约定：HttpOnly + SameSite=Lax + Path=/（HTTPS 时加 Secure）。
        assert "samesite=lax" in set_cookie
        assert "path=/;" in set_cookie or set_cookie.endswith("path=/")
        assert "path=/api/v1/auth" not in set_cookie
        assert _cookie_value(response)


def test_refresh_rotates_and_old_token_cannot_be_replayed():
    with TestClient(app) as client:
        raw1 = _cookie_value(_login(client))
        rotated = client.post("/api/v1/auth/refresh")
        assert rotated.status_code == 200, rotated.text
        assert "access_token" in rotated.json()
        raw2 = _cookie_value(rotated)
        assert raw1 != raw2

        # A fresh client has no cookie jar: replaying the consumed token must fail,
        # and must not emit a Set-Cookie that could clobber another tab's rotated cookie.
        with TestClient(app) as replay:
            denied = replay.post("/api/v1/auth/refresh", headers={"Cookie": f"{COOKIE}={raw1}"})
            assert denied.status_code == 401
            assert denied.headers.get("set-cookie") is None

        # The rotated token remains usable exactly until its next rotation.
        assert client.post("/api/v1/auth/refresh").status_code == 200


def test_logout_revokes_access_jti_and_refresh_cookie():
    with TestClient(app) as client:
        response = _login(client)
        access = response.json()["access_token"]
        headers = {"Authorization": f"Bearer {access}"}
        payload = decode_access_token(access)
        assert payload and payload.get("jti") and payload.get("sid")

        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
        assert is_access_token_revoked(payload["jti"]) is True
        assert client.post("/api/v1/auth/refresh").status_code == 401


def test_logout_revokes_sibling_tab_access_immediately():
    """All tabs share one refresh cookie/session; logout must invalidate their access tokens."""
    with TestClient(app) as client:
        login = _login(client)
        access_a = login.json()["access_token"]

        # Simulate a second tab bootstrapping through the shared refresh cookie.
        refreshed = client.post("/api/v1/auth/refresh")
        assert refreshed.status_code == 200
        access_b = refreshed.json()["access_token"]
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_b}"}).status_code == 200

        sid_a = decode_access_token(access_a)["sid"]
        sid_b = decode_access_token(access_b)["sid"]
        assert sid_a == sid_b

        assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {access_a}"}).status_code == 200
        # The sibling tab's still-unexpired access token is rejected on its very next request.
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_b}"}).status_code == 401


def test_cross_site_refresh_and_logout_are_rejected():
    with TestClient(app) as client:
        _login(client)
        evil = {"Origin": "https://evil.example"}
        assert client.post("/api/v1/auth/refresh", headers=evil).status_code == 403
        assert client.post("/api/v1/auth/logout", headers=evil).status_code == 403
        # Same-origin (TestClient host) still works.
        assert client.post("/api/v1/auth/refresh").status_code == 200


def test_password_change_invalidates_refresh_token():
    with TestClient(app) as admin_client:
        admin_h = {"Authorization": f"Bearer {_login(admin_client).json()['access_token']}"}
        name = f"rf{uuid.uuid4().hex[:8]}"
        created = admin_client.post(
            "/api/v1/users",
            headers=admin_h,
            json={"username": name, "password": "Str0ng-pass1", "role": "viewer"},
        )
        assert created.status_code == 200, created.text

        with TestClient(app) as user_client:
            login = _login(user_client, name, "Str0ng-pass1")
            raw = _cookie_value(login)
            access = login.json()["access_token"]
            changed = user_client.post(
                "/api/v1/users/me/change-password",
                headers={"Authorization": f"Bearer {access}"},
                json={"old_password": "Str0ng-pass1", "new_password": "N3w-passw0rd"},
            )
            assert changed.status_code == 200

        with TestClient(app) as replay:
            assert replay.post("/api/v1/auth/refresh", headers={"Cookie": f"{COOKIE}={raw}"}).status_code == 401


def test_access_token_ttl_is_configurable(monkeypatch):
    monkeypatch.setattr(settings, "ACCESS_TOKEN_MINUTES", 1)
    with TestClient(app) as client:
        access = _login(client).json()["access_token"]
        payload = decode_access_token(access)
        assert payload is not None
        assert payload["exp"] - payload["iat"] == 60


def test_access_token_seconds_override(monkeypatch):
    """Test-only override used by the browser auth smoke; default (0) keeps minutes."""
    monkeypatch.setattr(settings, "ACCESS_TOKEN_SECONDS", 5)
    with TestClient(app) as client:
        access = _login(client).json()["access_token"]
        payload = decode_access_token(access)
        assert payload is not None
        assert payload["exp"] - payload["iat"] == 5
