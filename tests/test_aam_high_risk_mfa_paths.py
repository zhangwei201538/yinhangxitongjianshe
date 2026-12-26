"""A-59 regression tests: unified evaluate_login_mfa_policy on existing SSO and forced change-password paths."""
from __future__ import annotations

import secrets
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal import sso as aam_sso
from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuthCode, AamPasswordPolicyState, AamSession
from backend.aam_portal.service import compute_s256_challenge, totp_code
from backend.core.database import SessionLocal
from backend.core.security import verify_password
from backend.core.time_utils import utc_now
from backend.models.models import User

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankMfa59!Init1"
NEW_PASS = "BankMfa59!New22"


def _admin_headers(client: TestClient) -> dict[str, str]:
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _set_policies(
    client: TestClient,
    admin_h: dict[str, str],
    *,
    mfa_required: bool,
    high_risk_login: bool,
) -> tuple[bool, bool]:
    cur = client.get("/api/v1/aam/policies", headers=admin_h).json()
    prev = (bool(cur["mfa_required"]), bool(cur.get("mfa_enforce_high_risk_login", False)))
    body = {
        "mfa_required": mfa_required,
        "mfa_methods": ["totp"],
        "pkce_s256_required": True,
        "session_timeout_minutes": int(cur.get("session_timeout_minutes", 30)),
        "idle_lock_minutes": int(cur.get("idle_lock_minutes", 15)),
        "max_concurrent_sessions": int(cur.get("max_concurrent_sessions", 3)),
        "password_rotation_days": int(cur.get("password_rotation_days", 90)),
        "mfa_enforce_high_risk_login": high_risk_login,
    }
    r = client.put("/api/v1/aam/policies", headers=admin_h, json=body)
    assert r.status_code == 200, r.text
    return prev


def _create_user(client: TestClient, admin_h: dict[str, str], username: str, role: str) -> None:
    r = client.post(
        "/api/v1/users",
        headers=admin_h,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": username,
            "email": f"{username}@bank.internal",
            "role": role,
        },
    )
    assert r.status_code in (200, 201), r.text


def _register_client(client: TestClient, admin_h: dict[str, str], client_id: str) -> None:
    r = client.post(
        "/api/v1/aam/clients",
        headers=admin_h,
        json={
            "client_id": client_id,
            "client_name": "A-59 MFA Path RP",
            "app_code": "A59",
            "client_secret": f"sec59-{secrets.token_hex(8)}",
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert r.status_code == 201, r.text


def _flag_must_change(username: str, flag: bool = True) -> None:
    db = SessionLocal()
    try:
        st = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == username).first()
        if st is None:
            st = AamPasswordPolicyState(
                username=username,
                password_changed_at=utc_now(),
                must_change_password=flag,
                history_hashes=[],
            )
            db.add(st)
        else:
            st.must_change_password = flag
        db.commit()
    finally:
        db.close()


def _mint_sso_cookie(username: str, *, mfa_verified: bool) -> str:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None
        fake_req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"user-agent": "pytest"})
        cookie_val, _ = aam_sso.create_sso_session(db, user, fake_req, mfa_verified=mfa_verified)
        db.commit()
        return cookie_val
    finally:
        db.close()


def _enroll_totp(client: TestClient, username: str) -> str:
    client.cookies.clear()
    login = client.post("/api/v1/auth/login", json={"username": username, "password": USER_PASS})
    assert login.status_code == 200, login.text
    u_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    enroll = client.post("/api/v1/aam/mfa/enroll", headers=u_h)
    assert enroll.status_code == 200, enroll.text
    secret = enroll.json()["secret"]
    ver = client.post(
        "/api/v1/aam/mfa/verify",
        headers=u_h,
        json={"code": totp_code(secret, step=int(time.time()) // 30 - 1)},
    )
    assert ver.status_code == 200, ver.text
    client.cookies.clear()
    return secret


def _auth_params(client_id: str) -> dict[str, str]:
    verifier = secrets.token_urlsafe(32)
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "scope": "openid profile email",
        "state": f"st59-{secrets.token_hex(4)}",
        "code_challenge": compute_s256_challenge(verifier),
        "code_challenge_method": "S256",
    }


def test_high_risk_unenrolled_blocked_on_existing_sso_and_before_forced_change_password():
    suffix = secrets.token_hex(3)
    client_id = f"rp59un-{suffix}"
    uname = f"hr59un_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id)
        _create_user(client, admin_h, uname, role="admin")
        # Global mfa_required=False, but high-risk login policy is ON
        prev = _set_policies(client, admin_h, mfa_required=False, high_risk_login=True)
        try:
            # 1. Existing SSO cookie must NOT auto-issue a code for unenrolled high-risk user
            stale_cookie = _mint_sso_cookie(uname, mfa_verified=False)
            client.cookies.clear()
            client.cookies.set(aam_sso.SSO_COOKIE_NAME, stale_cookie)
            sso_html = client.get("/oauth/authorize", params=_auth_params(client_id), headers={"Accept": "text/html"})
            assert sso_html.status_code == 403, f"expected 403, got {sso_html.status_code}: {sso_html.headers}"
            assert "code=" not in sso_html.headers.get("location", "")
            assert "TOTP MFA" in sso_html.text

            sso_json = client.get(
                "/oauth/authorize", params=_auth_params(client_id), headers={"Accept": "application/json"}
            )
            assert sso_json.status_code == 403
            assert sso_json.json()["status"] == "mfa_enrollment_required"

            # 2. Forced password change must NOT preempt high-risk unenrolled block on POST /oauth/authorize
            _flag_must_change(uname, True)
            client.cookies.clear()
            params = _auth_params(client_id)
            login_post = client.post(
                "/oauth/authorize",
                data={**params, "username": uname, "password": USER_PASS},
            )
            assert login_post.status_code == 403
            assert 'action="/oauth/change-password"' not in login_post.text
            assert "TOTP MFA" in login_post.text

            # 3. Direct POST /oauth/change-password must also block high-risk unenrolled user
            direct_chg = client.post(
                "/oauth/change-password",
                data={
                    **params,
                    "username": uname,
                    "current_password": USER_PASS,
                    "new_password": NEW_PASS,
                    "confirm_password": NEW_PASS,
                },
            )
            assert direct_chg.status_code == 403, direct_chg.text[:250]
            assert "code=" not in direct_chg.headers.get("location", "")
            assert "aam_sso" not in client.cookies
            db = SessionLocal()
            try:
                u = db.query(User).filter(User.username == uname).first()
                assert u is not None and verify_password(USER_PASS, u.password_hash)
            finally:
                db.close()
        finally:
            client.cookies.clear()
            _set_policies(client, admin_h, mfa_required=prev[0], high_risk_login=prev[1])


def test_high_risk_enrolled_must_verify_totp_on_existing_sso_and_forced_change_when_global_mfa_off():
    suffix = secrets.token_hex(3)
    client_id = f"rp59en-{suffix}"
    uname = f"hr59en_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id)
        _create_user(client, admin_h, uname, role="admin")
        # Enroll while high-risk enforcement is off, then turn global mfa_required=False & high_risk=True
        prev = _set_policies(client, admin_h, mfa_required=False, high_risk_login=False)
        try:
            secret = _enroll_totp(client, uname)
            _set_policies(client, admin_h, mfa_required=False, high_risk_login=True)

            # 1. Existing unverified SSO cookie must NOT auto-issue a code when global mfa_required=False
            unverified_cookie = _mint_sso_cookie(uname, mfa_verified=False)
            client.cookies.clear()
            client.cookies.set(aam_sso.SSO_COOKIE_NAME, unverified_cookie)
            sso_resp = client.get("/oauth/authorize", params=_auth_params(client_id), headers={"Accept": "text/html"})
            assert sso_resp.status_code == 200, f"unverified SSO must not redirect with code: {sso_resp.headers}"
            assert "code=" not in sso_resp.headers.get("location", "")
            assert 'name="otp"' in sso_resp.text

            # 2. Forced password change must render OTP input and enforce TOTP even when global mfa_required=False
            _flag_must_change(uname, True)
            client.cookies.clear()
            params = _auth_params(client_id)
            prompt_chg = client.post(
                "/oauth/authorize",
                data={**params, "username": uname, "password": USER_PASS},
            )
            assert prompt_chg.status_code == 403
            assert 'action="/oauth/change-password"' in prompt_chg.text
            assert 'name="otp"' in prompt_chg.text

            # Submitting forced password change without OTP -> 401, no password change, no cookie/code
            no_otp = client.post(
                "/oauth/change-password",
                data={
                    **params,
                    "username": uname,
                    "current_password": USER_PASS,
                    "new_password": NEW_PASS,
                    "confirm_password": NEW_PASS,
                },
            )
            assert no_otp.status_code == 401
            assert "code=" not in no_otp.headers.get("location", "")
            assert "aam_sso" not in client.cookies

            # Submitting with valid OTP -> 302 with code and mfa_verified=True SSO cookie
            valid_otp = totp_code(secret, step=int(time.time()) // 30)
            ok = client.post(
                "/oauth/change-password",
                data={
                    **params,
                    "username": uname,
                    "current_password": USER_PASS,
                    "new_password": NEW_PASS,
                    "confirm_password": NEW_PASS,
                    "otp": valid_otp,
                },
            )
            assert ok.status_code == 302, ok.text[:250]
            code = parse_qs(urlparse(ok.headers["location"]).query)["code"][0]
            new_sso_cookie = client.cookies.get(aam_sso.SSO_COOKIE_NAME)
            assert new_sso_cookie

            db = SessionLocal()
            try:
                code_row = db.query(AamAuthCode).filter(AamAuthCode.code == code).first()
                sess_row = db.query(AamSession).filter(AamSession.session_id == new_sso_cookie).first()
                assert code_row is not None and code_row.mfa_verified is True
                assert sess_row is not None and sess_row.mfa_verified is True
            finally:
                db.close()

            # Now the MFA-verified SSO cookie CAN auto-issue a code on GET /oauth/authorize
            reuse = client.get("/oauth/authorize", params=_auth_params(client_id), headers={"Accept": "text/html"})
            assert reuse.status_code == 302 and "code=" in reuse.headers["location"]
        finally:
            client.cookies.clear()
            _set_policies(client, admin_h, mfa_required=prev[0], high_risk_login=prev[1])
