"""AAM as identity provider: HTML login page, users-table password check, `aam_sso` cookie."""
from __future__ import annotations

import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.service import compute_s256_challenge
from backend.core.config import settings

HTML = {"Accept": "text/html,application/xhtml+xml"}
CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASSWORD = "BankPass123!@#"


def _params(client_id: str = "bank-dev-release-hub", **extra) -> dict:
    verifier = secrets.token_urlsafe(32)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "scope": "openid profile email roles",
        "state": "st-sso",
        "code_challenge": compute_s256_challenge(verifier),
        "code_challenge_method": "S256",
    }
    params.update(extra)
    return params


def _form(client_id: str = "bank-dev-release-hub", **extra) -> dict:
    data = _params(client_id)
    data.update(extra)
    return data


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    with TestClient(aam_app, follow_redirects=False) as test_client:
        yield test_client


@pytest.fixture()
def sso_user(client):
    """A normal (operator) account created through the user API."""
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    username = f"sso_{secrets.token_hex(3)}"
    created = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": username,
            "password": USER_PASSWORD,
            "full_name": "SSO Tester",
            "email": f"{username}@bank.internal",
            "role": "operator",
        },
    )
    assert created.status_code in (200, 201), created.text
    client.cookies.clear()  # drop the admin console's aam_sso cookie from the fixture login
    return username


def test_browser_authorize_get_without_cookie_renders_html_login_page(client):
    resp = client.get("/oauth/authorize", params=_params(), headers=HTML)

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    body = resp.text
    assert 'name="username"' in body and 'name="password"' in body
    assert 'value="bank-dev-release-hub"' in body
    assert "st-sso" in body
    # self-contained page: no scripts and no external origin; the only linked resource is the
    # same-origin stylesheet (an inline <style> would be refused under `style-src 'self'`).
    head = body.split("</head>")[0]
    assert "<script" not in body
    assert "https://" not in head and "http://" not in head
    assert body.count("<link") == 1 and 'href="/oauth/login.css"' in body


def test_non_html_authorize_get_keeps_json_login_required(client):
    resp = client.get("/oauth/authorize", params=_params(), headers={"Accept": "application/json"})

    assert resp.status_code == 200
    assert resp.json()["status"] == "login_required"


def test_correct_password_redirects_with_code_state_and_sso_cookie(client, sso_user):
    resp = client.post("/oauth/authorize", data=_form(username=sso_user, password=USER_PASSWORD))

    assert resp.status_code == 302
    qs = parse_qs(urlparse(resp.headers["location"]).query)
    assert qs["state"] == ["st-sso"] and qs["code"][0].startswith("aam_code_")
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("aam_sso=")
    assert "httponly" in cookie.lower() and "samesite=lax" in cookie.lower()


def test_wrong_password_returns_401_html_and_creates_no_session(client, sso_user):
    resp = client.post("/oauth/authorize", data=_form(username=sso_user, password="nope-nope-nope"))

    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith("text/html")
    assert "用户名或密码错误" in resp.text
    assert "aam_sso" not in resp.headers.get("set-cookie", "")

    # still not signed in: another authorize request must show the login page again
    again = client.get("/oauth/authorize", params=_params(), headers=HTML)
    assert again.status_code == 200 and again.headers["content-type"].startswith("text/html")


def test_role_comes_from_users_table_not_the_form(client, sso_user):
    resp = client.post(
        "/oauth/authorize", data=_form(username=sso_user, password=USER_PASSWORD, role="admin")
    )
    assert resp.status_code == 302
    code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]

    from backend.aam_portal.models import AamAuthCode
    from backend.core.database import SessionLocal

    db = SessionLocal()
    try:
        row = db.query(AamAuthCode).filter(AamAuthCode.code == code).first()
        assert row.role == "operator" and row.display_name == "SSO Tester"
    finally:
        db.close()


def test_sso_cookie_lets_other_client_skip_login_and_prompt_login_forces_it(client, sso_user):
    login = client.post("/oauth/authorize", data=_form(username=sso_user, password=USER_PASSWORD))
    assert login.status_code == 302

    # different client, same browser (cookie jar) -> straight to a code, no login page
    other = client.get("/oauth/authorize", params=_params("bank-release-audit"), headers=HTML)
    assert other.status_code == 302, other.text
    assert "code=" in other.headers["location"]

    forced = client.get("/oauth/authorize", params=_params(prompt="login"), headers=HTML)
    assert forced.status_code == 200 and forced.headers["content-type"].startswith("text/html")


def test_logout_clears_cookie_and_only_whitelisted_redirects(client, sso_user):
    client.post("/oauth/authorize", data=_form(username=sso_user, password=USER_PASSWORD))

    evil = client.get("/oauth/logout", params={"post_logout_redirect_uri": "https://evil.example/x"})
    assert evil.status_code == 302 and "evil.example" not in evil.headers["location"]
    assert "aam_sso=" in evil.headers["set-cookie"]

    # cookie is gone from the jar -> sso no longer applies
    assert client.get("/oauth/authorize", params=_params(), headers=HTML).status_code == 200

    client.post("/oauth/authorize", data=_form(username=sso_user, password=USER_PASSWORD))
    ok = client.get(
        "/oauth/logout", params={"post_logout_redirect_uri": "http://dev.localhost:8182/"}
    )
    assert ok.headers["location"] == "http://dev.localhost:8182/"
    after = client.get("/oauth/authorize", params=_params(), headers=HTML)
    assert after.status_code == 200 and after.headers["content-type"].startswith("text/html")


def test_auto_approve_is_ignored_unless_dev_flag_enabled(client, monkeypatch):
    params = _params(auto_approve="true", username="chenyu.cs")
    monkeypatch.setattr(settings, "AAM_DEV_AUTO_APPROVE", False)
    off = client.get("/oauth/authorize", params=params, headers=HTML)
    assert off.status_code == 200 and off.headers["content-type"].startswith("text/html")


def test_auto_approve_restricted_to_loopback_and_dedicated_test_client(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "AAM_DEV_AUTO_APPROVE", True)
    test_client_id = "aam-dev-test-client"

    with TestClient(aam_app, follow_redirects=False, client=("127.0.0.1", 50000)) as loopback_client:
        login = loopback_client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200
        admin_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        reg = loopback_client.post(
            "/api/v1/aam/clients",
            headers=admin_h,
            json={
                "client_id": test_client_id,
                "client_name": "Dedicated Auto-Approve Test Client",
                "app_code": "TEST-AUTO",
                "client_secret": "auto-test-secret-123",
                "redirect_uris": [CALLBACK],
                "require_pkce": True,
            },
        )
        assert reg.status_code in (201, 409)
        loopback_client.cookies.clear()

        # 1. Loopback + dedicated test client -> allowed
        ok = loopback_client.get(
            "/oauth/authorize",
            params=_params(test_client_id, auto_approve="true", username="chenyu.cs"),
            headers=HTML,
        )
        assert ok.status_code == 302 and "code=" in ok.headers["location"]

        # 2. Loopback + ordinary subsystem client -> rejected 403
        wrong_client = loopback_client.get(
            "/oauth/authorize",
            params=_params("bank-dev-release-hub", auto_approve="true", username="chenyu.cs"),
            headers=HTML,
        )
        assert wrong_client.status_code == 403, wrong_client.text
        assert "code=" not in wrong_client.headers.get("location", "")

        # 3. Loopback peer carrying non-loopback X-Forwarded-For -> rejected 403
        proxied = loopback_client.get(
            "/oauth/authorize",
            params=_params(test_client_id, auto_approve="true", username="chenyu.cs"),
            headers={**HTML, "X-Forwarded-For": "203.0.113.42"},
        )
        assert proxied.status_code == 403, proxied.text

    # 4. Non-loopback peer IP + dedicated test client -> rejected 403 even with flag enabled
    with TestClient(aam_app, follow_redirects=False, client=("10.24.18.99", 50000)) as remote_client:
        remote_resp = remote_client.get(
            "/oauth/authorize",
            params=_params(test_client_id, auto_approve="true", username="chenyu.cs"),
            headers=HTML,
        )
        assert remote_resp.status_code == 403, remote_resp.text
        assert "code=" not in remote_resp.headers.get("location", "")


def test_production_refuses_dev_auto_approve(monkeypatch):
    # A otherwise valid production configuration...
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", secrets.token_urlsafe(48))
    monkeypatch.setattr(settings, "DATA_KEY", secrets.token_urlsafe(48))
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://aam.localhost"])
    monkeypatch.setattr(settings, "AAM_DEV_AUTO_APPROVE", False)
    assert settings.fatal_security_error() is None

    # ...must be refused as soon as the auto-approve hook is on.
    monkeypatch.setattr(settings, "AAM_DEV_AUTO_APPROVE", True)
    error = settings.fatal_security_error()
    assert error is not None and "AAM_DEV_AUTO_APPROVE" in error


def test_console_login_on_aam_domain_also_sets_sso_cookie(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})

    assert resp.status_code == 200 and resp.json()["access_token"]
    cookies = resp.headers.get_list("set-cookie")
    assert any(c.startswith("aam_sso=") for c in cookies)
    assert any(c.startswith("aether_ops_refresh=") for c in cookies)

    # admin is now signed in to AAM: any registered client gets a code without a password
    jump = client.get("/oauth/authorize", params=_params("bank-release-audit"), headers=HTML)
    assert jump.status_code == 302 and "code=" in jump.headers["location"]


def test_openid_configuration_uses_configured_issuer_over_host_header(monkeypatch, client):
    monkeypatch.setattr(settings, "AAM_ISSUER", "https://aam.example.com")
    resp = client.get("/.well-known/openid-configuration", headers={"Host": "evil.example"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["issuer"] == "https://aam.example.com"
    for key in (
        "authorization_endpoint",
        "token_endpoint",
        "userinfo_endpoint",
        "end_session_endpoint",
        "jwks_uri",
    ):
        assert data[key].startswith("https://aam.example.com/"), f"{key}={data[key]}"
    assert data["end_session_endpoint"] == "https://aam.example.com/oauth/logout"
    assert "sid" in data["claims_supported"]


def test_server_rendered_login_pages_link_external_stylesheet(client):
    """Under `style-src 'self'` (OPS_CSP_STRICT_STYLE) the browser refuses the inline
    ``<style>`` of the AAM login / forced-change pages and they render unstyled. The pages
    link a same-origin stylesheet instead, which the AAM app serves as text/css."""
    from backend.aam_portal import sso

    page = client.get("/oauth/authorize", params=_params("bank-dev-release-hub"), headers=HTML)
    assert page.status_code == 200
    assert "<style" not in page.text and " style=" not in page.text
    assert 'rel="stylesheet" href="/oauth/login.css"' in page.text

    change = sso.render_password_change_page(
        {"state": "st-1"}, client_name="研发交付", username="alice", reason="口令已超过 90 天轮换周期"
    )
    assert "<style" not in change and " style=" not in change
    assert 'rel="stylesheet" href="/oauth/login.css"' in change

    css = client.get("/oauth/login.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert ".card" in css.text and "input" in css.text
