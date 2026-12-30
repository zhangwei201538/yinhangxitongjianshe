"""A-57 regression tests: AAM session list/revoke never exposes raw session_id / aam_sso cookie."""
from __future__ import annotations

import json
import secrets

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamSession
from backend.aam_portal.service import compute_s256_challenge
from backend.core.config import settings
from backend.core.database import SessionLocal

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankSess57!Pass2026"


def _login_console(client: TestClient, username: str, password: str) -> tuple[dict[str, str], str | None]:
    client.cookies.clear()
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    sso_cookie = client.cookies.get("aam_sso")
    return {"Authorization": f"Bearer {token}"}, sso_cookie


def _create_user(client: TestClient, admin_headers: dict[str, str], username: str, role: str) -> None:
    resp = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": f"User {username}",
            "email": f"{username}@bank.internal",
            "role": role,
        },
    )
    assert resp.status_code in (200, 201), resp.text


def _register_client(client: TestClient, admin_headers: dict[str, str], client_id: str) -> None:
    resp = client.post(
        "/api/v1/aam/clients",
        headers=admin_headers,
        json={
            "client_id": client_id,
            "client_name": "A-57 Test Client",
            "app_code": "A57",
            "client_secret": f"sec-{secrets.token_hex(8)}",
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _authorize_params(client_id: str) -> dict[str, str]:
    verifier = secrets.token_urlsafe(32)
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "scope": "openid profile email",
        "state": f"st-{secrets.token_hex(4)}",
        "code_challenge": compute_s256_challenge(verifier),
        "code_challenge_method": "S256",
    }


def test_viewer_and_operator_cannot_enumerate_sessions_or_steal_admin_sso_cookie():
    suffix = secrets.token_hex(3)
    viewer_name = f"v57_{suffix}"
    operator_name = f"op57_{suffix}"
    auditor_name = f"aud57_{suffix}"
    client_id = f"rp57-{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h, admin_sso_cookie = _login_console(client, "admin", "admin123")
        assert admin_sso_cookie and admin_sso_cookie.startswith("sso-")
        _register_client(client, admin_h, client_id)
        _create_user(client, admin_h, viewer_name, "viewer")
        _create_user(client, admin_h, operator_name, "operator")
        _create_user(client, admin_h, auditor_name, "auditor")

        # Viewer cannot enumerate sessions and receives no aam_sso secret
        viewer_h, _ = _login_console(client, viewer_name, USER_PASS)
        v_resp = client.get("/api/v1/aam/sessions", headers=viewer_h)
        assert v_resp.status_code == 403, v_resp.text
        assert admin_sso_cookie not in v_resp.text

        # Operator cannot enumerate sessions either
        op_h, _ = _login_console(client, operator_name, USER_PASS)
        op_resp = client.get("/api/v1/aam/sessions", headers=op_h)
        assert op_resp.status_code == 403, op_resp.text
        assert admin_sso_cookie not in op_resp.text

        # Auditor can inspect sessions, but response never exposes raw session_id / cookie
        aud_h, _ = _login_console(client, auditor_name, USER_PASS)
        aud_resp = client.get("/api/v1/aam/sessions", headers=aud_h)
        assert aud_resp.status_code == 200, aud_resp.text
        assert admin_sso_cookie not in aud_resp.text
        for item in aud_resp.json()["items"]:
            assert "session_id" not in item
            assert isinstance(item["id"], int)
            assert item["session_ref"] == f"SESS-{item['id']}"

        # Admin list also omits raw session_id completely
        a_resp = client.get("/api/v1/aam/sessions", headers=admin_h)
        assert a_resp.status_code == 200, a_resp.text
        raw_json = json.dumps(a_resp.json())
        assert admin_sso_cookie not in raw_json
        assert "sso-" not in raw_json
        for item in a_resp.json()["items"]:
            assert "session_id" not in item


def test_admin_revokes_session_by_public_id_and_raw_cookie_never_in_url_or_audit():
    suffix = secrets.token_hex(3)
    victim_name = f"vic57_{suffix}"
    bystander_name = f"bys57_{suffix}"
    client_id = f"rp57rev-{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h, _ = _login_console(client, "admin", "admin123")
        _register_client(client, admin_h, client_id)
        _create_user(client, admin_h, victim_name, "operator")
        _create_user(client, admin_h, bystander_name, "operator")

        _, victim_cookie = _login_console(client, victim_name, USER_PASS)
        _, bystander_cookie = _login_console(client, bystander_name, USER_PASS)
        assert victim_cookie and bystander_cookie

        # Confirm both SSO cookies currently work for /oauth/authorize
        client.cookies.clear()
        client.cookies.set("aam_sso", victim_cookie)
        assert client.get("/oauth/authorize", params=_authorize_params(client_id)).status_code == 302
        client.cookies.clear()
        client.cookies.set("aam_sso", bystander_cookie)
        assert client.get("/oauth/authorize", params=_authorize_params(client_id)).status_code == 302

        # Admin finds victim's SSO session via public numeric id (never raw session_id)
        sessions = client.get("/api/v1/aam/sessions", headers=admin_h).json()["items"]
        victim_entry = next(
            s
            for s in sessions
            if s["username"] == victim_name and s["client_id"] == "aam-sso" and s["status"] == "active"
        )
        assert "session_id" not in victim_entry
        victim_pk = victim_entry["id"]

        # Passing raw cookie string in URL must fail validation (not accept bearer secret in URL)
        raw_url_resp = client.post(f"/api/v1/aam/sessions/{victim_cookie}/revoke", headers=admin_h)
        assert raw_url_resp.status_code == 422

        # Revoking by public numeric ID succeeds and returns no raw session_id
        rev_resp = client.post(f"/api/v1/aam/sessions/{victim_pk}/revoke", headers=admin_h)
        assert rev_resp.status_code == 200, rev_resp.text
        rev_body = rev_resp.json()
        assert rev_body["ok"] is True
        assert rev_body["id"] == victim_pk
        assert rev_body["status"] == "revoked"
        assert "session_id" not in rev_body
        assert victim_cookie not in rev_resp.text

        # Victim's SSO cookie is immediately invalidated
        client.cookies.clear()
        client.cookies.set("aam_sso", victim_cookie)
        revoked_check = client.get(
            "/oauth/authorize",
            params=_authorize_params(client_id),
            headers={"Accept": "application/json"},
        )
        assert revoked_check.status_code == 200
        assert revoked_check.json()["status"] == "login_required"

        # Bystander's SSO cookie remains unaffected
        client.cookies.clear()
        client.cookies.set("aam_sso", bystander_cookie)
        bystander_check = client.get("/oauth/authorize", params=_authorize_params(client_id))
        assert bystander_check.status_code == 302

        # Issue a test token and verify response/audit never leak raw session_id
        test_tok = client.post(
            "/api/v1/aam/tokens/test-issue",
            headers=admin_h,
            json={"client_id": client_id, "username": victim_name, "role": "operator", "ttl_minutes": 10},
        )
        assert test_tok.status_code == 200, test_tok.text
        assert "session_id" not in test_tok.json()
        assert isinstance(test_tok.json()["id"], int)

        # Verify no audit log detail contains any raw AamSession.session_id
        db = SessionLocal()
        try:
            raw_session_ids = [
                row.session_id
                for row in db.query(AamSession).filter(AamSession.username.in_([victim_name, bystander_name])).all()
            ]
            assert raw_session_ids
            audits = db.query(AamAuditLog).order_by(AamAuditLog.id.desc()).limit(100).all()
            for entry in audits:
                for raw_sid in raw_session_ids:
                    assert raw_sid not in (entry.detail or ""), f"raw session_id leaked in audit #{entry.id}"
        finally:
            db.close()


def test_test_token_issue_is_disabled_in_production(monkeypatch):
    previous_environment = settings.ENVIRONMENT
    previous_admin_pass = settings.DEFAULT_ADMIN_PASS
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "ProductionOnly!A57Strong")
    try:
        with TestClient(aam_app, follow_redirects=False) as client:
            admin_headers, _ = _login_console(client, "admin", "ProductionOnly!A57Strong")
            response = client.post(
                "/api/v1/aam/tokens/test-issue",
                headers=admin_headers,
                json={"client_id": "bank-dev-release-hub", "username": "admin", "role": "admin"},
            )
            assert response.status_code == 404, response.text
    finally:
        settings.ENVIRONMENT = previous_environment
        settings.DEFAULT_ADMIN_PASS = previous_admin_pass
