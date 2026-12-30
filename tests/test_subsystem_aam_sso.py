"""子系统级 AAM OIDC/PKCE 登录态与 RBAC 集成测试（infra-ops / obs-collab）。"""

import base64
import hashlib
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.infra_ops.main import app as infra_app
from backend.models.models import User
from backend.obs_collab.main import app as obs_app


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
    monkeypatch.setattr(settings, "AAM_PROVIDER_NAME", "AAM 子系统测试身份源")
    monkeypatch.setattr(settings, "AAM_ISSUER", "")
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "bank-infra-ops")
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", "infra-client-secret")
    monkeypatch.setattr(settings, "AAM_AUTHORIZATION_URL", provider.base_url + "/authorize")
    monkeypatch.setattr(settings, "AAM_TOKEN_URL", provider.base_url + "/token")
    monkeypatch.setattr(settings, "AAM_USERINFO_URL", provider.base_url + "/userinfo")
    monkeypatch.setattr(settings, "AAM_REDIRECT_URI", "http://testserver/api/v1/auth/aam/callback")
    monkeypatch.setattr(settings, "AAM_SCOPES", "openid profile email roles")
    monkeypatch.setattr(settings, "AAM_USERNAME_CLAIM", "preferred_username")
    monkeypatch.setattr(settings, "AAM_DISPLAY_NAME_CLAIM", "name")
    monkeypatch.setattr(settings, "AAM_EMAIL_CLAIM", "email")
    monkeypatch.setattr(settings, "AAM_ROLE_CLAIM", "role")
    monkeypatch.setattr(
        settings, "AAM_ROLE_MAP", json.dumps({"admin": "admin", "operator": "operator", "viewer": "viewer"})
    )
    monkeypatch.setattr(settings, "AAM_DEFAULT_ROLE", "viewer")
    monkeypatch.setattr(settings, "AAM_ALLOWED_EMAIL_DOMAINS", ["example.test"])
    monkeypatch.setattr(settings, "AAM_AUTO_CREATE_USERS", True)
    monkeypatch.setattr(settings, "AAM_TOKEN_AUTH_METHOD", "client_secret_basic")
    monkeypatch.setattr(settings, "AAM_PKCE", True)
    monkeypatch.setattr(settings, "AAM_SESSION_BINDING", False)
    try:
        yield provider
    finally:
        provider.close()


def _cleanup_subject(subject: str) -> None:
    db = SessionLocal()
    try:
        db.query(User).filter(User.aam_subject == subject).delete()
        db.commit()
    finally:
        db.close()


def _sso_login(client: TestClient, provider: _FakeProvider, next_path: str) -> tuple[dict, str]:
    start = client.get("/api/v1/auth/aam/login", params={"next": next_path}, follow_redirects=False)
    assert start.status_code == 302, start.text
    location = start.headers["location"]
    assert location.startswith(provider.base_url + "/authorize")
    query = parse_qs(urlsplit(location).query)
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["code_challenge"] and query["state"] and query["nonce"]
    state = query["state"][0]
    callback = client.get(
        "/api/v1/auth/aam/callback", params={"code": "good-code", "state": state}, follow_redirects=False
    )
    assert callback.status_code == 303, callback.text
    assert callback.headers["location"] == next_path, callback.headers["location"]
    set_cookie = "\n".join(callback.headers.get_list("set-cookie")).lower()
    refresh_cookie = "\n".join(line for line in set_cookie.splitlines() if line.startswith("aether_ops_refresh="))
    assert refresh_cookie and "httponly" in refresh_cookie and "samesite=lax" in refresh_cookie
    assert "path=/;" in refresh_cookie or refresh_cookie.endswith("path=/")
    state_cookie = "\n".join(line for line in set_cookie.splitlines() if line.startswith("aether_ops_aam_state="))
    assert state_cookie and (
        "max-age=0" in state_cookie
        or 'aether_ops_aam_state=""' in state_cookie
        or state_cookie.startswith("aether_ops_aam_state=;")
    )

    # PKCE verifier sent to token endpoint must hash to the S256 challenge from the redirect.
    last = provider.token_requests[-1]
    verifier = last["form"]["code_verifier"]
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    )
    assert expected_challenge == query["code_challenge"][0]
    expected_basic = (
        "Basic " + base64.b64encode(f"{settings.AAM_CLIENT_ID}:{settings.AAM_CLIENT_SECRET}".encode()).decode()
    )
    assert last["authorization"] == expected_basic
    assert last["form"]["redirect_uri"] == "http://testserver/api/v1/auth/aam/callback"
    assert provider.userinfo_auth[-1] == "Bearer aam-access-token"

    refreshed = client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    data = refreshed.json()
    # Replaying the consumed state must fail and must not create a session.
    replay = client.get(
        "/api/v1/auth/aam/callback", params={"code": "good-code", "state": state}, follow_redirects=False
    )
    assert replay.status_code == 303
    assert "aam_error=aam_state_invalid" in replay.headers["location"]
    return data, query["state"][0]


def test_infra_ops_aam_operator_login_and_rbac(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-infra-" + suffix
    username = "infra.ss." + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": username,
        "name": "基础设施值班员",
        "email": f"{username}@example.test",
        "role": "operator",
    }
    try:
        with TestClient(infra_app) as client:
            config = client.get("/api/v1/auth/config").json()
            assert config["aam_enabled"] is True
            assert config["aam_required"] is True
            assert config["local_login_enabled"] is False
            assert config["aam_provider_name"] == "AAM 子系统测试身份源"
            assert (
                client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).status_code == 403
            )
            assert client.get("/api/v1/infra/overview").status_code == 401

            data, _ = _sso_login(client, aam_provider, "/")
            assert data["user"]["username"] == username
            assert data["user"]["role"] == "operator"
            assert data["user"]["full_name"] == "基础设施值班员"
            headers = {"Authorization": f"Bearer {data['access_token']}"}
            me = client.get("/api/v1/auth/me", headers=headers)
            assert me.status_code == 200 and me.json()["username"] == username
            assert client.get("/api/v1/infra/overview", headers=headers).status_code == 200
            created = client.post(
                "/api/v1/infra/clusters",
                headers=headers,
                json={
                    "code": f"CL-SSO-{suffix}",
                    "name": f"AAM登录创建集群-{suffix}",
                    "description": "operator via AAM",
                },
            )
            assert created.status_code == 201, created.text
            assert created.json()["code"] == f"CL-SSO-{suffix}"
            tampered = data["access_token"][:-1] + ("A" if data["access_token"][-1] != "A" else "B")
            assert (
                client.get("/api/v1/infra/overview", headers={"Authorization": f"Bearer {tampered}"}).status_code == 401
            )
            assert client.get("/api/v1/infra/overview", headers={}).status_code == 401
    finally:
        _cleanup_subject(subject)


def test_obs_collab_aam_viewer_is_read_only(aam_provider, monkeypatch):
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "bank-observability-collab")
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", "obs-client-secret")
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-obs-" + suffix
    username = "obs.viewer." + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": username,
        "name": "可观测只读值班员",
        "email": f"{username}@example.test",
        "role": "viewer",
    }
    try:
        with TestClient(obs_app) as client:
            assert client.get("/api/v1/auth/config").json()["aam_required"] is True
            assert client.get("/api/v1/obs/overview").status_code == 401
            data, _ = _sso_login(client, aam_provider, "/")
            assert data["user"]["username"] == username
            assert data["user"]["role"] == "viewer"
            headers = {"Authorization": f"Bearer {data['access_token']}"}
            assert client.get("/api/v1/obs/overview", headers=headers).status_code == 200
            assert client.get("/api/v1/obs/rules", headers=headers).status_code == 200
            assert client.get("/api/v1/obs/logs", headers=headers).status_code == 200
            denied = client.post(
                "/api/v1/obs/rules",
                headers=headers,
                json={"name": "viewer不应创建", "target": "CBS", "metric": "x", "threshold": 1, "severity": "P2"},
            )
            assert denied.status_code == 403
            assert (
                client.post(
                    "/api/v1/obs/incidents", headers=headers, json={"title": "viewer不应发起", "severity": "P2"}
                ).status_code
                == 403
            )
            assert client.post("/api/v1/obs/wiki", headers=headers, json={"title": "viewer不应创建"}).status_code == 403
            assert (
                client.put("/api/v1/obs/oncall/2099-01-05", headers=headers, json={"primary_name": "x"}).status_code
                == 403
            )
    finally:
        _cleanup_subject(subject)


def test_subsystem_aam_rejects_untrusted_email_domain(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-bad-domain-" + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": "bad.domain." + suffix,
        "email": f"{suffix}@untrusted.invalid",
        "role": "operator",
    }
    with TestClient(infra_app) as client:
        start = client.get("/api/v1/auth/aam/login", params={"next": "/"}, follow_redirects=False)
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        callback = client.get(
            "/api/v1/auth/aam/callback", params={"code": "good-code", "state": state}, follow_redirects=False
        )
        assert callback.status_code == 303
        assert "aam_error=aam_email_not_allowed" in callback.headers["location"]
        assert client.post("/api/v1/auth/refresh").status_code == 401
    assert _cleanup_subject(subject) is None


def test_browser_aam_login_unconfigured_returns_html_503_and_api_client_keeps_json_404(monkeypatch):
    monkeypatch.setattr(settings, "AAM_ENABLED", False)
    monkeypatch.setattr(settings, "AAM_REQUIRED", False)
    with TestClient(infra_app) as client:
        config = client.get("/api/v1/auth/config").json()
        assert config["aam_enabled"] is False
        browser = client.get("/api/v1/auth/aam/login", headers={"Accept": "text/html,application/xhtml+xml"})
        assert browser.status_code == 503
        assert browser.headers["content-type"].startswith("text/html")
        assert "AAM 统一身份未配置" in browser.text
        assert "<form" not in browser.text
        assert not browser.text.lstrip().startswith("{")
        assert 'href="/"' in browser.text
        # Under `style-src 'self'` (OPS_CSP_STRICT_STYLE) the browser refuses an inline
        # <style>, so the page must link a same-origin stylesheet that the app serves.
        assert "<style" not in browser.text and " style=" not in browser.text
        assert 'rel="stylesheet" href="/api/v1/auth/aam/unconfigured.css"' in browser.text
        css = client.get("/api/v1/auth/aam/unconfigured.css")
        assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
        assert ".card" in css.text
        api = client.get("/api/v1/auth/aam/login", headers={"Accept": "application/json"})
        assert api.status_code == 404
        assert api.json()["detail"] == "AAM 登录未启用"


def test_subsystem_aam_login_default_next_is_root_and_state_cookie_flags(aam_provider, monkeypatch):
    monkeypatch.setattr(settings, "AAM_VERIFY_TLS", True)
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-root-" + suffix
    username = "root.next." + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": username,
        "name": "默认根路径",
        "email": f"{username}@example.test",
        "role": "viewer",
    }
    try:
        with TestClient(infra_app) as client:
            start = client.get("/api/v1/auth/aam/login", follow_redirects=False)
            assert start.status_code == 302, start.text
            state_cookie = start.headers.get("set-cookie", "").lower()
            assert (
                "httponly" in state_cookie
                and "samesite=lax" in state_cookie
                and "path=/api/v1/auth/aam" in state_cookie
            )
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = client.get(
                "/api/v1/auth/aam/callback", params={"code": "good-code", "state": state}, follow_redirects=False
            )
            assert callback.status_code == 303
            assert callback.headers["location"] == "/"
            assert client.post("/api/v1/auth/refresh").status_code == 200
    finally:
        _cleanup_subject(subject)


def test_subsystem_logout_clears_refresh_cookie_and_revokes_session(aam_provider):
    suffix = uuid.uuid4().hex[:10]
    subject = "aam-sub-logout-" + suffix
    username = "logout.ss." + suffix
    aam_provider.claims = {
        "sub": subject,
        "preferred_username": username,
        "name": "退出测试",
        "email": f"{username}@example.test",
        "role": "operator",
    }
    try:
        with TestClient(infra_app) as client:
            data, _ = _sso_login(client, aam_provider, "/")
            headers = {"Authorization": f"Bearer {data['access_token']}"}
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
            logout = client.post("/api/v1/auth/logout", headers=headers)
            assert logout.status_code == 200
            clear_cookie = logout.headers.get("set-cookie", "").lower()
            assert "aether_ops_refresh=" in clear_cookie and "max-age=0" in clear_cookie
            assert client.post("/api/v1/auth/refresh").status_code == 401
            assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    finally:
        _cleanup_subject(subject)


def test_aam_url_validation_accepts_localhost_subdomains():
    from backend.services.aam_service import _validate_url

    assert (
        _validate_url("http://aam.localhost:8181/oauth/authorize", "authorization_endpoint")
        == "http://aam.localhost:8181/oauth/authorize"
    )


def test_aam_url_validation_allows_internal_service_names_but_not_public_http(monkeypatch):
    import pytest

    from backend.core.config import settings
    from backend.services.aam_service import AAMError, _validate_url, get_aam_metadata

    assert _validate_url("http://aam-portal:8000/oauth/token", "token_endpoint") == "http://aam-portal:8000/oauth/token"
    assert (
        _validate_url("http://aam-portal:8000/oauth/userinfo", "userinfo_endpoint")
        == "http://aam-portal:8000/oauth/userinfo"
    )
    with pytest.raises(AAMError):
        _validate_url("http://aam.example.com/oauth/token", "token_endpoint")

    monkeypatch.setattr(settings, "AAM_AUTHORIZATION_URL", "https://aam.example.com/oauth/authorize")
    monkeypatch.setattr(settings, "AAM_TOKEN_URL", "http://aam-portal:8000/oauth/token")
    monkeypatch.setattr(settings, "AAM_USERINFO_URL", "http://aam-portal:8000/oauth/userinfo")
    meta = get_aam_metadata()
    assert meta["authorization_endpoint"] == "https://aam.example.com/oauth/authorize"
    assert meta["token_endpoint"] == "http://aam-portal:8000/oauth/token"
    assert meta["userinfo_endpoint"] == "http://aam-portal:8000/oauth/userinfo"


def test_html_callback_failure_stops_sso_loop_and_preserves_retry_target(aam_provider):
    target = "/apps?app=42&env=test"
    with TestClient(infra_app, follow_redirects=False) as client:
        start = client.get("/api/v1/auth/aam/login", params={"next": target})
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        response = client.get(
            "/api/v1/auth/aam/callback",
            params={"state": state, "error": "access_denied", "code": "sensitive-test-code"},
            headers={"Accept": "text/html"},
        )
        assert response.status_code == 401
        assert "location" not in response.headers
        assert "no-store" in response.headers["cache-control"]
        assert "aether_ops_aam_state" not in client.cookies
        assert "sensitive-test-code" not in response.text and state not in response.text
        assert "/auth/aam/login?next=%2Fapps%3Fapp%3D42%26env%3Dtest" in response.text
