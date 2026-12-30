"""A-58 regression tests: v35 session security epoch and fail-closed SSO/OIDC invalidation."""
from __future__ import annotations

import base64
import secrets
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamPasswordPolicyState, AamSession
from backend.aam_portal.service import compute_s256_challenge, sign_rs256_jwt
from backend.core import migrations
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
INIT_PASS = "BankEpoch58!Init1"
NEW_PASS = "BankEpoch58!New22"
RESET_PASS = "BankEpoch58!Rst33"


def _admin_headers(client: TestClient) -> dict[str, str]:
    client.cookies.clear()
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(client: TestClient, admin_h: dict[str, str], username: str, role: str = "operator") -> int:
    resp = client.post(
        "/api/v1/users",
        headers=admin_h,
        json={
            "username": username,
            "password": INIT_PASS,
            "full_name": f"Epoch {username}",
            "email": f"{username}@bank.internal",
            "role": role,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _register_client(client: TestClient, admin_h: dict[str, str], client_id: str, client_secret: str) -> None:
    resp = client.post(
        "/api/v1/aam/clients",
        headers=admin_h,
        json={
            "client_id": client_id,
            "client_name": "A-58 Epoch RP",
            "app_code": "A58",
            "client_secret": client_secret,
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert resp.status_code == 201, resp.text


def _basic_header(client_id: str, client_secret: str) -> dict[str, str]:
    raw = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {raw}"}


def _oauth_login(
    client: TestClient,
    client_id: str,
    client_secret: str,
    username: str,
    password: str,
) -> tuple[str, str]:
    """Perform full OIDC password login and return (aam_sso_cookie, access_token)."""
    client.cookies.clear()
    verifier = secrets.token_urlsafe(32)
    auth = client.post(
        "/oauth/authorize",
        data={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email roles",
            "state": f"st-{secrets.token_hex(4)}",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "username": username,
            "password": password,
        },
    )
    assert auth.status_code == 302, auth.text[:300]
    sso_cookie = client.cookies.get("aam_sso")
    assert sso_cookie
    code = parse_qs(urlparse(auth.headers["location"]).query)["code"][0]
    tok = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": verifier,
        },
    )
    assert tok.status_code == 200, tok.text
    return sso_cookie, tok.json()["access_token"]


def _assert_session_and_token_active(
    client: TestClient,
    client_id: str,
    client_secret: str,
    sso_cookie: str,
    access_token: str,
    expected_role: str,
) -> None:
    client.cookies.clear()
    client.cookies.set("aam_sso", sso_cookie)
    verifier = secrets.token_urlsafe(32)
    auth = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "state": "chk-active",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
        },
        headers={"Accept": "application/json"},
    )
    assert auth.status_code == 302, auth.text

    ui = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"})
    assert ui.status_code == 200, ui.text
    assert ui.json()["role"] == expected_role

    intro = client.post(
        "/oauth/introspect",
        headers=_basic_header(client_id, client_secret),
        data={"token": access_token},
    )
    assert intro.status_code == 200, intro.text
    assert intro.json()["active"] is True


def _assert_session_and_token_invalid(
    client: TestClient,
    client_id: str,
    client_secret: str,
    sso_cookie: str,
    access_token: str,
) -> None:
    client.cookies.clear()
    client.cookies.set("aam_sso", sso_cookie)
    verifier = secrets.token_urlsafe(32)
    auth = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "state": "chk-invalid",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
        },
        headers={"Accept": "application/json"},
    )
    assert auth.status_code == 200, f"stale SSO cookie must not issue code: {auth.status_code} {auth.headers}"
    assert auth.json()["status"] == "login_required"

    ui = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"})
    assert ui.status_code == 401, ui.text

    intro = client.post(
        "/oauth/introspect",
        headers=_basic_header(client_id, client_secret),
        data={"token": access_token},
    )
    assert intro.status_code == 200, intro.text
    assert intro.json()["active"] is False


def test_v35_migration_adds_epoch_and_mfa_rotation_columns_and_legacy_null_fails_closed():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE schema_migrations ("
                "version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, applied_at VARCHAR(40) NOT NULL)"
            )
        )
        for v in range(1, 35):
            c.execute(
                text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                {"v": v, "n": f"m{v}", "t": "2026-01-01T00:00:00"},
            )
        c.execute(
            text(
                "CREATE TABLE aam_sessions ("
                "id INTEGER PRIMARY KEY, session_id VARCHAR(64) UNIQUE NOT NULL, "
                "username VARCHAR(64) NOT NULL, status VARCHAR(24) NOT NULL)"
            )
        )
        c.execute(
            text(
                "CREATE TABLE aam_mfa_credentials ("
                "id INTEGER PRIMARY KEY, username VARCHAR(64) UNIQUE NOT NULL, "
                "secret_encrypted TEXT NOT NULL, confirmed_at DATETIME, "
                "last_used_step INTEGER NOT NULL DEFAULT -1, created_at DATETIME NOT NULL)"
            )
        )
        c.execute(text("INSERT INTO aam_sessions VALUES (1, 'sso-legacy-row', 'admin', 'active')"))

    applied = migrations.run_migrations(eng)
    # A pre-v35 database receives all pending platform migrations: v35/v36
    # from the original epoch work plus Stage A v37 (AAM/IGA line), v38/v39 and bank governance v40.
    assert applied == [35, 36, 37, 38, 39, 40]
    assert migrations.run_migrations(eng) == []

    with eng.connect() as c:
        assert migrations.column_exists(c, "aam_sessions", "user_token_version")
        assert migrations.column_exists(c, "aam_mfa_credentials", "pending_secret_encrypted")
        assert migrations.column_exists(c, "aam_mfa_credentials", "pending_created_at")
        # Legacy pre-v35 session row must remain NULL so runtime rejects it fail-closed
        legacy_tv = c.execute(text("SELECT user_token_version FROM aam_sessions WHERE id = 1")).scalar()
        assert legacy_tv is None


def test_missing_sid_deleted_session_and_legacy_null_epoch_fail_closed():
    suffix = secrets.token_hex(3)
    client_id = f"rp58null-{suffix}"
    client_secret = f"sec58-{secrets.token_hex(8)}"
    uname = f"u58null_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret)
        _create_user(client, admin_h, uname, role="operator")
        sso_cookie, access_token = _oauth_login(client, client_id, client_secret, uname, INIT_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, sso_cookie, access_token, "operator")

        # 1. Legacy NULL user_token_version on SSO & OIDC sessions must fail closed
        db = SessionLocal()
        try:
            for row in db.query(AamSession).filter(AamSession.username == uname).all():
                row.user_token_version = None
            db.commit()
        finally:
            db.close()

        _assert_session_and_token_invalid(client, client_id, client_secret, sso_cookie, access_token)

        # 2. Signed JWT referencing a non-existent SID or missing SID must fail closed
        db = SessionLocal()
        try:
            ghost_jwt = sign_rs256_jwt(
                db,
                {
                    "iss": "http://testserver",
                    "sub": f"aam-{uname}",
                    "aud": client_id,
                    "sid": f"sess-missing-{suffix}",
                    "preferred_username": uname,
                    "role": "operator",
                },
                ttl_seconds=300,
            )
            no_sid_jwt = sign_rs256_jwt(
                db,
                {
                    "iss": "http://testserver",
                    "sub": f"aam-{uname}",
                    "aud": client_id,
                    "preferred_username": uname,
                    "role": "operator",
                },
                ttl_seconds=300,
            )
        finally:
            db.close()

        for tok in (ghost_jwt, no_sid_jwt):
            assert client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
            intro = client.post(
                "/oauth/introspect",
                headers=_basic_header(client_id, client_secret),
                data={"token": tok},
            )
            assert intro.status_code == 200 and intro.json()["active"] is False


def test_self_change_password_invalidates_sso_and_oidc_tokens():
    suffix = secrets.token_hex(3)
    client_id = f"rp58self-{suffix}"
    client_secret = f"sec58-{secrets.token_hex(8)}"
    uname = f"u58self_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret)
        _create_user(client, admin_h, uname, role="operator")
        old_sso, old_tok = _oauth_login(client, client_id, client_secret, uname, INIT_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, old_sso, old_tok, "operator")

        # Self-service password change via /api/v1/auth/change-password
        login = client.post("/api/v1/auth/login", json={"username": uname, "password": INIT_PASS})
        assert login.status_code == 200
        u_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        chg = client.post(
            "/api/v1/auth/change-password",
            headers=u_h,
            json={"old_password": INIT_PASS, "new_password": NEW_PASS},
        )
        assert chg.status_code == 200, chg.text

        _assert_session_and_token_invalid(client, client_id, client_secret, old_sso, old_tok)

        # Fresh login with new password works normally
        new_sso, new_tok = _oauth_login(client, client_id, client_secret, uname, NEW_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, new_sso, new_tok, "operator")


def test_forced_password_change_invalidates_prior_sso_and_oidc_tokens():
    suffix = secrets.token_hex(3)
    client_id = f"rp58force-{suffix}"
    client_secret = f"sec58-{secrets.token_hex(8)}"
    uname = f"u58force_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret)
        _create_user(client, admin_h, uname, role="operator")
        old_sso, old_tok = _oauth_login(client, client_id, client_secret, uname, INIT_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, old_sso, old_tok, "operator")

        # Require forced password change on next login
        db = SessionLocal()
        try:
            state = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == uname).first()
            if state is None:
                state = AamPasswordPolicyState(
                    username=uname,
                    password_changed_at=utc_now() - timedelta(days=1),
                    must_change_password=True,
                    history_hashes=[],
                )
                db.add(state)
            else:
                state.must_change_password = True
            db.commit()
        finally:
            db.close()

        client.cookies.clear()
        verifier = secrets.token_urlsafe(32)
        chg = client.post(
            "/oauth/change-password",
            data={
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "response_type": "code",
                "scope": "openid profile email",
                "state": "force-58",
                "code_challenge": compute_s256_challenge(verifier),
                "code_challenge_method": "S256",
                "username": uname,
                "current_password": INIT_PASS,
                "new_password": NEW_PASS,
                "confirm_password": NEW_PASS,
            },
        )
        assert chg.status_code == 302, chg.text[:300]
        new_sso = client.cookies.get("aam_sso")
        assert new_sso and new_sso != old_sso
        code = parse_qs(urlparse(chg.headers["location"]).query)["code"][0]
        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
        )
        assert tok.status_code == 200, tok.text
        new_tok = tok.json()["access_token"]

        _assert_session_and_token_invalid(client, client_id, client_secret, old_sso, old_tok)
        _assert_session_and_token_active(client, client_id, client_secret, new_sso, new_tok, "operator")


def test_admin_reset_disable_and_role_demotion_invalidate_sso_and_oidc_tokens():
    suffix = secrets.token_hex(3)
    client_id = f"rp58mat-{suffix}"
    client_secret = f"sec58-{secrets.token_hex(8)}"
    uname = f"u58mat_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret)
        uid = _create_user(client, admin_h, uname, role="operator")

        # Case 1: Admin password reset
        sso1, tok1 = _oauth_login(client, client_id, client_secret, uname, INIT_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, sso1, tok1, "operator")
        rst = client.post(
            f"/api/v1/users/{uid}/reset-password",
            headers=admin_h,
            json={"new_password": RESET_PASS},
        )
        assert rst.status_code == 200, rst.text
        _assert_session_and_token_invalid(client, client_id, client_secret, sso1, tok1)

        # Case 2: Role demotion (operator -> viewer)
        sso2, tok2 = _oauth_login(client, client_id, client_secret, uname, RESET_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, sso2, tok2, "operator")
        demote = client.put(f"/api/v1/users/{uid}", headers=admin_h, json={"role": "viewer"})
        assert demote.status_code == 200, demote.text
        _assert_session_and_token_invalid(client, client_id, client_secret, sso2, tok2)

        # Re-login reflects demoted role
        sso3, tok3 = _oauth_login(client, client_id, client_secret, uname, RESET_PASS)
        _assert_session_and_token_active(client, client_id, client_secret, sso3, tok3, "viewer")

        # Case 3: Disable user
        dis = client.put(f"/api/v1/users/{uid}", headers=admin_h, json={"is_active": False})
        assert dis.status_code == 200, dis.text
        _assert_session_and_token_invalid(client, client_id, client_secret, sso3, tok3)
        _ = time.time()
