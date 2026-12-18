"""AAM/OIDC login verification integration tests against a local fake provider."""

import base64
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import User


class _FakeProvider:
    def __init__(self) -> None:
        self.claims: dict = {}
        self.token_requests: list[dict] = []
        self.userinfo_auth: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _json(self, status: int, body: dict) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                form = {k: v[0] for k, v in parse_qs(raw).items()}
                outer.token_requests.append({"form": form, "authorization": self.headers.get("Authorization", "")})
                if self.path == "/token" and form.get("code") == "good-code":
                    self._json(200, {"access_token": "aam-access-token", "token_type": "Bearer"})
                else:
                    self._json(400, {"error": "invalid_grant"})

            def do_GET(self):
                if self.path == "/userinfo":
                    outer.userinfo_auth.append(self.headers.get("Authorization", ""))
                    if self.headers.get("Authorization") == "Bearer aam-access-token":
                        self._json(200, outer.claims)
                    else:
                        self._json(401, {"error": "invalid_token"})
                elif self.path.startswith("/authorize"):
                    self._json(200, {"authorize": True})
                else:
                    self._json(404, {"error": "not_found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def aam_provider(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr(settings, "AAM_ENABLED", True)
    monkeypatch.setattr(settings, "AAM_REQUIRED", True)
    monkeypatch.setattr(settings, "AAM_PROVIDER_NAME", "AAM 测试身份源")
    monkeypatch.setattr(settings, "AAM_ISSUER", "")
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "ops-client")
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", "ops-client-secret")
    monkeypatch.setattr(settings, "AAM_AUTHORIZATION_URL", provider.base_url + "/authorize")
    monkeypatch.setattr(settings, "AAM_TOKEN_URL", provider.base_url + "/token")
    monkeypatch.setattr(settings, "AAM_USERINFO_URL", provider.base_url + "/userinfo")
    monkeypatch.setattr(settings, "AAM_REDIRECT_URI", "http://testserver/api/v1/auth/aam/callback")
    monkeypatch.setattr(settings, "AAM_SCOPES", "openid profile email")
    monkeypatch.setattr(settings, "AAM_USERNAME_CLAIM", "preferred_username")
    monkeypatch.setattr(settings, "AAM_DISPLAY_NAME_CLAIM", "name")
    monkeypatch.setattr(settings, "AAM_EMAIL_CLAIM", "email")
    monkeypatch.setattr(settings, "AAM_ROLE_CLAIM", "roles")
    monkeypatch.setattr(settings, "AAM_ROLE_MAP", json.dumps({"ops-operators": "operator", "ops-viewers": "viewer"}))
    monkeypatch.setattr(settings, "AAM_DEFAULT_ROLE", "viewer")
    monkeypatch.setattr(settings, "AAM_ALLOWED_EMAIL_DOMAINS", ["example.test"])
    monkeypatch.setattr(settings, "AAM_AUTO_CREATE_USERS", True)
    monkeypatch.setattr(settings, "AAM_TOKEN_AUTH_METHOD", "client_secret_basic")
    monkeypatch.setattr(settings, "AAM_PKCE", True)
    # Legacy userinfo-only fake provider; strict id_token/session binding is covered in
    # tests/test_aam_session_binding.py with signed RS256 tokens and real AamSession rows.
    monkeypatch.setattr(settings, "AAM_SESSION_BINDING", False)
    try:
        yield provider
    finally:
        provider.close()


def _start_aam(client: TestClient, next_path: str = "/release-audit/assets") -> str:
    response = client.get("/api/v1/auth/aam/login", params={"next": next_path}, follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("http://127.0.0.1:")
    query = parse_qs(urlsplit(location).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["ops-client"]
    assert query["code_challenge_method"] == ["S256"]
    assert "code_challenge" in query
    return query["state"][0]


def _cleanup_subject(subject: str) -> None:
    db = SessionLocal()
    try:
        db.query(User).filter(User.aam_subject == subject).delete()
        db.commit()
    finally:
        db.close()


def test_aam_callback_creates_session_and_maps_role(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-" + suffix
    username = "aamuser-" + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": username,
        "name": "AAM Tester",
        "email": f"{username}@example.test",
        "roles": ["ops-operators"],
    }
    try:
        with TestClient(app) as client:
            config = client.get("/api/v1/auth/config").json()
            assert config["aam_enabled"] is True
            assert config["aam_required"] is True
            assert config["local_login_enabled"] is False
            assert config["aam_provider_name"] == "AAM 测试身份源"

            local = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
            assert local.status_code == 403

            state = _start_aam(client)
            callback = client.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": state},
                follow_redirects=False,
            )
            assert callback.status_code == 303, callback.text
            assert callback.headers["location"] == "/release-audit/assets"
            refreshed = client.post("/api/v1/auth/refresh")
            assert refreshed.status_code == 200, refreshed.text
            data = refreshed.json()
            assert data["user"]["username"] == username
            assert data["user"]["role"] == "operator"
            me = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": "Bearer " + data["access_token"]},
            )
            assert me.status_code == 200
            assert me.json()["username"] == username

            replay = client.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": state},
                follow_redirects=False,
            )
            assert replay.status_code == 303
            assert "aam_error=aam_state_invalid" in replay.headers["location"]
        assert aam_provider.token_requests[-1]["form"]["grant_type"] == "authorization_code"
        assert aam_provider.token_requests[-1]["form"]["code_verifier"]
        expected_basic = "Basic " + base64.b64encode(b"ops-client:ops-client-secret").decode()
        assert aam_provider.token_requests[-1]["authorization"] == expected_basic
        assert aam_provider.userinfo_auth[-1] == "Bearer aam-access-token"
    finally:
        _cleanup_subject(subject)


def test_aam_state_is_bound_to_browser_cookie(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-" + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": "aamuser-" + suffix,
        "email": f"x-{suffix}@example.test",
    }
    try:
        with TestClient(app) as owner, TestClient(app) as attacker:
            state = _start_aam(owner)
            response = attacker.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": state},
                follow_redirects=False,
            )
            assert response.status_code == 303
            assert "aam_error=aam_state_invalid" in response.headers["location"]
            assert attacker.post("/api/v1/auth/refresh").status_code == 401

            # The legitimate browser can still complete its own pending flow.
            success = owner.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": state},
                follow_redirects=False,
            )
            assert success.status_code == 303
            assert success.headers["location"] == "/release-audit/assets"
            assert "aam_error" not in success.headers["location"]
            assert owner.post("/api/v1/auth/refresh").status_code == 200
    finally:
        _cleanup_subject(subject)


def test_aam_rejects_untrusted_email_domain(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-" + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": "aamuser-" + suffix,
        "email": f"{suffix}@untrusted.invalid",
    }
    with TestClient(app) as client:
        state = _start_aam(client)
        response = client.get(
            "/api/v1/auth/aam/callback",
            params={"code": "good-code", "state": state},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert "aam_error=aam_email_not_allowed" in response.headers["location"]
        assert client.post("/api/v1/auth/refresh").status_code == 401
    assert _cleanup_subject(subject) is None


def test_aam_username_collision_never_links_existing_local_account(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-" + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": "admin",
        "name": "AAM collision",
        "email": f"collision-{suffix}@example.test",
        "roles": ["ops-operators"],
    }
    try:
        with TestClient(app) as client:
            state = _start_aam(client)
            response = client.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": state},
                follow_redirects=False,
            )
            assert response.headers["location"] == "/release-audit/assets"
            assert "aam_error" not in response.headers["location"]
            refreshed = client.post("/api/v1/auth/refresh")
            assert refreshed.status_code == 200
            user = refreshed.json()["user"]
            assert user["username"].startswith("aam_")
            assert user["username"] != "admin"
            assert user["role"] == "operator"
    finally:
        _cleanup_subject(subject)


def test_aam_required_can_be_configured_and_default_stays_local(monkeypatch):
    # Default remains local/password-compatible.
    assert settings.aam_ready() is False
    with TestClient(app) as client:
        assert client.get("/api/v1/auth/aam/login", follow_redirects=False).status_code == 404

    monkeypatch.setattr(settings, "AAM_REQUIRED", True)
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "")
    message = settings.fatal_security_error()
    assert message and "AAM" in message and "配置不完整" in message


def test_aam_pkce_and_nonce_are_in_authorization_request(aam_provider):
    with TestClient(app) as client:
        response = client.get("/api/v1/auth/aam/login", params={"next": "//evil.example/steal"}, follow_redirects=False)
        query = parse_qs(urlsplit(response.headers["location"]).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["nonce"][0]
        # Unsafe next paths are sanitized before being stored/used.
        state = query["state"][0]
        callback = client.get(
            "/api/v1/auth/aam/callback",
            params={"code": "good-code", "state": state},
            follow_redirects=False,
        )
        assert callback.status_code == 303
        # No claims yet -> provider returns {} and callback must fail without leaking a session.
        assert "aam_error=" in callback.headers["location"]
        assert "evil.example" not in callback.headers["location"]
