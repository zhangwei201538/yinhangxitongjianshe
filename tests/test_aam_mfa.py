"""Regression tests for AAM RFC 6238 TOTP MFA enrollment, verification, anti-replay, and OIDC flow (A-1)."""
from __future__ import annotations

import base64
import json
import secrets
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog
from backend.aam_portal.service import compute_s256_challenge, totp_code, verify_totp
from backend.core.database import SessionLocal

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankMfaPass123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_user(client: TestClient, headers: dict[str, str], username: str) -> None:
    r = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": username,
            "email": f"{username}@bank.internal",
            "role": "operator",
        },
    )
    assert r.status_code in (200, 201), r.text


def _register_client(client: TestClient, headers: dict[str, str], client_id: str, secret: str) -> None:
    r = client.post(
        "/api/v1/aam/clients",
        headers=headers,
        json={
            "client_id": client_id,
            "client_name": "MFA Test Client",
            "app_code": "MFA-TEST",
            "client_secret": secret,
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert r.status_code == 201, r.text


def test_rfc6238_known_vectors_and_replay_rejection():
    # RFC 6238 Appendix B SHA-1 test vector secret: "12345678901234567890"
    secret = base64.b32encode(b"12345678901234567890").decode("ascii")
    assert totp_code(secret, step=59 // 30) == "287082"
    assert totp_code(secret, step=1111111109 // 30) == "081804"
    assert totp_code(secret, step=1234567890 // 30) == "005924"

    now = 1234567890.0
    step = int(now // 30)
    code = totp_code(secret, step=step)
    matched = verify_totp(secret, code, last_used_step=-1, now=now)
    assert matched == step
    # Replay of the same or earlier step must be rejected
    assert verify_totp(secret, code, last_used_step=matched, now=now) is None


def test_mfa_enroll_verify_oidc_login_and_reset():
    client_id = f"mfa-client-{secrets.token_hex(3)}"
    client_secret = "mfa-client-secret-xyz"
    uname = f"mfauser_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id, client_secret)
        client.cookies.clear()

        # Login as user to enroll MFA
        u_login = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert u_login.status_code == 200
        u_headers = {"Authorization": f"Bearer {u_login.json()['access_token']}"}
        client.cookies.clear()

        # Unenrolled user with mfa_required=True can still log in via password, mfa_verified=False
        verifier1 = secrets.token_urlsafe(32)
        resp_unenrolled = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email",
                "state": "s1",
                "code_challenge": compute_s256_challenge(verifier1),
                "code_challenge_method": "S256",
                "username": uname,
                "password": USER_PASS,
            },
        )
        assert resp_unenrolled.status_code == 302
        code1 = parse_qs(urlparse(resp_unenrolled.headers["location"]).query)["code"][0]
        tok1 = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code1,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier1,
            },
        )
        assert tok1.status_code == 200
        ui1 = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {tok1.json()['access_token']}"})
        assert ui1.status_code == 200
        assert ui1.json()["mfa_verified"] is False
        client.cookies.clear()

        # Enroll & verify TOTP
        enroll = client.post("/api/v1/aam/mfa/enroll", headers=u_headers)
        assert enroll.status_code == 200
        secret = enroll.json()["secret"]
        assert enroll.json()["otpauth_uri"].startswith(f"otpauth://totp/AAM:{uname}?secret={secret}&issuer=AAM")

        # Verify with current step code (use step - 1 so next step is fresh for OIDC login)
        import time
        step_prev = int(time.time()) // 30 - 1
        verify_r = client.post(
            "/api/v1/aam/mfa/verify",
            headers=u_headers,
            json={"code": totp_code(secret, step=step_prev)},
        )
        assert verify_r.status_code == 200
        assert verify_r.json()["confirmed_at"] is not None

        # Wrong OTP on OIDC login -> 401 + SSO_MFA_FAILED audit
        verifier2 = secrets.token_urlsafe(32)
        bad_otp = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email",
                "state": "s2",
                "code_challenge": compute_s256_challenge(verifier2),
                "code_challenge_method": "S256",
                "username": uname,
                "password": USER_PASS,
                "otp": "000000",
            },
        )
        assert bad_otp.status_code == 401
        assert 'name="otp"' in bad_otp.text
        db = SessionLocal()
        try:
            assert db.query(AamAuditLog).filter(AamAuditLog.event_type == "SSO_MFA_FAILED", AamAuditLog.actor == uname).count() >= 1
        finally:
            db.close()

        # Valid OTP on OIDC login -> 302 and mfa_verified=True
        step_now = int(time.time()) // 30
        good_otp = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email",
                "state": "s3",
                "code_challenge": compute_s256_challenge(verifier2),
                "code_challenge_method": "S256",
                "username": uname,
                "password": USER_PASS,
                "otp": totp_code(secret, step=step_now),
            },
        )
        assert good_otp.status_code == 302
        code2 = parse_qs(urlparse(good_otp.headers["location"]).query)["code"][0]
        tok2 = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code2,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier2,
            },
        )
        assert tok2.status_code == 200
        id_payload = json.loads(
            base64.urlsafe_b64decode(tok2.json()["id_token"].split(".")[1] + "==")
        )
        assert id_payload["mfa_verified"] is True

        # mfa_required=False -> no OTP required, mfa_verified=False
        upd = client.put(
            "/api/v1/aam/policies",
            headers=admin_h,
            json={
                "mfa_required": False,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 30,
                "idle_lock_minutes": 15,
                "max_concurrent_sessions": 3,
                "password_rotation_days": 90,
            },
        )
        assert upd.status_code == 200
        client.cookies.clear()
        verifier3 = secrets.token_urlsafe(32)
        no_mfa_resp = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email",
                "state": "s4",
                "code_challenge": compute_s256_challenge(verifier3),
                "code_challenge_method": "S256",
                "username": uname,
                "password": USER_PASS,
            },
        )
        assert no_mfa_resp.status_code == 302
        code3 = parse_qs(urlparse(no_mfa_resp.headers["location"]).query)["code"][0]
        tok3 = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code3,
                "redirect_uri": CALLBACK,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier3,
            },
        )
        assert tok3.status_code == 200
        ui3 = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {tok3.json()['access_token']}"})
        assert ui3.json()["mfa_verified"] is False

        # Self reset requires current_password; wrong password fails, right password succeeds
        bad_del = client.request("DELETE", "/api/v1/aam/mfa", headers=u_headers, json={"current_password": "wrong"})
        assert bad_del.status_code == 401
        ok_del = client.request("DELETE", "/api/v1/aam/mfa", headers=u_headers, json={"current_password": USER_PASS})
        assert ok_del.status_code == 200


def test_console_login_sso_cookie_does_not_bypass_enrolled_mfa():
    """A console (password-only) login sets an unverified aam_sso cookie; it must not
    auto-issue an authorization code for a user who has confirmed TOTP while MFA is required."""
    import time

    client_id = f"mfa-bypass-{secrets.token_hex(3)}"
    client_secret = "mfa-bypass-secret-xyz"
    uname = f"mfabypass_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id, client_secret)
        client.cookies.clear()

        # Earlier tests may have switched mfa_required off on the shared policy row.
        policy_resp = client.put(
            "/api/v1/aam/policies",
            headers=admin_h,
            json={
                "mfa_required": True,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 30,
                "idle_lock_minutes": 15,
                "max_concurrent_sessions": 3,
                "password_rotation_days": 90,
            },
        )
        assert policy_resp.status_code == 200

        login = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert login.status_code == 200
        user_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        enroll = client.post("/api/v1/aam/mfa/enroll", headers=user_h)
        assert enroll.status_code == 200
        secret = enroll.json()["secret"]
        verify_r = client.post(
            "/api/v1/aam/mfa/verify",
            headers=user_h,
            json={"code": totp_code(secret, step=int(time.time()) // 30 - 1)},
        )
        assert verify_r.status_code == 200
        client.cookies.clear()

        # A-43: password-only console login is now rejected for enrolled MFA users (no unverified aam_sso cookie).
        console = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert console.status_code == 401
        assert "aam_sso" not in client.cookies

        # Even if an unverified aam_sso cookie exists (e.g. minted before MFA enrollment),
        # /oauth/authorize must still refuse to auto-issue an authorization code without TOTP.
        from types import SimpleNamespace

        from backend.aam_portal import sso as aam_sso

        db = SessionLocal()
        try:
            from backend.models.models import User

            u_row = db.query(User).filter(User.username == uname).first()
            assert u_row is not None
            fake_req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"user-agent": "pytest"})
            cookie_val, _ = aam_sso.create_sso_session(db, u_row, fake_req, mfa_verified=False)
            db.commit()
        finally:
            db.close()
        client.cookies.set(aam_sso.SSO_COOKIE_NAME, cookie_val)

        verifier = secrets.token_urlsafe(32)
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "state": "bypass1",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
        }
        page = client.get("/oauth/authorize", params=params, headers={"Accept": "text/html"})
        assert page.status_code == 200, page.headers.get("location")
        assert "code=" not in page.headers.get("location", "")

        # Completing the flow still requires the TOTP code.
        step_now = int(time.time()) // 30
        ok = client.post(
            "/oauth/authorize",
            data={**params, "username": uname, "password": USER_PASS, "otp": totp_code(secret, step=step_now)},
        )
        assert ok.status_code == 302, ok.text[:200]
        assert "code=" in ok.headers["location"]


def test_failed_totp_attempts_count_toward_login_rate_limit():
    import time

    client_id = f"mfa-rl-{secrets.token_hex(3)}"
    client_secret = "mfa-rl-secret-xyz"
    uname = f"mfaratelim_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id, client_secret)
        client.cookies.clear()

        # Earlier tests may have switched mfa_required off on the shared policy row.
        policy_resp = client.put(
            "/api/v1/aam/policies",
            headers=admin_h,
            json={
                "mfa_required": True,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 30,
                "idle_lock_minutes": 15,
                "max_concurrent_sessions": 3,
                "password_rotation_days": 90,
            },
        )
        assert policy_resp.status_code == 200

        login = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert login.status_code == 200
        user_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        enroll = client.post("/api/v1/aam/mfa/enroll", headers=user_h)
        assert enroll.status_code == 200
        secret = enroll.json()["secret"]
        verify_r = client.post(
            "/api/v1/aam/mfa/verify",
            headers=user_h,
            json={"code": totp_code(secret, step=int(time.time()) // 30 - 1)},
        )
        assert verify_r.status_code == 200
        client.cookies.clear()

        verifier = secrets.token_urlsafe(32)
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "state": "rl1",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
        }
        for _ in range(5):
            bad = client.post(
                "/oauth/authorize",
                data={**params, "username": uname, "password": USER_PASS, "otp": "000000"},
            )
            assert bad.status_code == 401, bad.text[:200]

        # Even the correct code is rejected once the failure budget is exhausted.
        step_now = int(time.time()) // 30
        blocked = client.post(
            "/oauth/authorize",
            data={**params, "username": uname, "password": USER_PASS, "otp": totp_code(secret, step=step_now)},
        )
        assert blocked.status_code == 401
        assert "登录失败次数过多" in blocked.text
