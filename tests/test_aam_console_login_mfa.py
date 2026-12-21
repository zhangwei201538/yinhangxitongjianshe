"""A-43 regression tests: AAM console login enforces the same MFA and password policy as /oauth/authorize."""
from __future__ import annotations

import secrets
import time
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamGovernancePolicy, AamPasswordPolicyState, AamSession
from backend.aam_portal.service import totp_code
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import login_ip_limiter, login_limiter
from backend.core.time_utils import utc_now

USER_PASS = "BankConsoleMfa123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_user(client: TestClient, headers: dict[str, str], username: str, role: str = "operator") -> None:
    r = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": username,
            "email": f"{username}@bank.internal",
            "role": role,
        },
    )
    assert r.status_code in (200, 201), r.text


def _set_mfa_required(client: TestClient, headers: dict[str, str], enabled: bool) -> bool:
    current = client.get("/api/v1/aam/policies", headers=headers).json()
    prev = bool(current["mfa_required"])
    body = {
        key: current[key]
        for key in (
            "mfa_methods",
            "pkce_s256_required",
            "session_timeout_minutes",
            "idle_lock_minutes",
            "max_concurrent_sessions",
            "password_rotation_days",
        )
    }
    body["mfa_required"] = enabled
    r = client.put("/api/v1/aam/policies", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return prev


def _enroll_totp(client: TestClient, username: str) -> str:
    login = client.post("/api/v1/auth/login", json={"username": username, "password": USER_PASS})
    assert login.status_code == 200, login.text
    user_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
    enroll = client.post("/api/v1/aam/mfa/enroll", headers=user_h)
    assert enroll.status_code == 200, enroll.text
    secret = enroll.json()["secret"]
    verified = client.post(
        "/api/v1/aam/mfa/verify",
        headers=user_h,
        json={"code": totp_code(secret, step=int(time.time()) // 30 - 1)},
    )
    assert verified.status_code == 200, verified.text
    client.cookies.clear()
    return secret


def _reset_limiters(username: str = "") -> None:
    if username:
        login_limiter.reset(f"testclient|{username}")
        login_limiter.reset(f"testclient|aam|{username}")
    login_ip_limiter.reset("testclient")


def test_console_login_requires_totp_when_enrolled_and_policy_enabled():
    uname = f"conmfa_{secrets.token_hex(3)}"
    _reset_limiters(uname)
    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        prev_mfa = _set_mfa_required(client, admin_h, True)
        try:
            _create_user(client, admin_h, uname)
            secret = _enroll_totp(client, uname)

            # Password-only login must be rejected with 401 and must NOT issue aam_sso cookie.
            no_otp = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
            assert no_otp.status_code == 401, no_otp.text
            detail = no_otp.json().get("detail", {})
            assert isinstance(detail, dict) and detail.get("mfa_required") is True
            assert "aam_sso" not in client.cookies

            # Wrong OTP rejected with 401 and no cookie.
            bad_otp = client.post(
                "/api/v1/auth/login", json={"username": uname, "password": USER_PASS, "otp": "000000"}
            )
            assert bad_otp.status_code == 401, bad_otp.text
            assert "aam_sso" not in client.cookies

            # Valid OTP succeeds and creates an mfa_verified=True SSO session.
            ok = client.post(
                "/api/v1/auth/login",
                json={"username": uname, "password": USER_PASS, "otp": totp_code(secret, step=int(time.time()) // 30)},
            )
            assert ok.status_code == 200, ok.text
            assert ok.json()["access_token"]
            sso_cookie = client.cookies.get("aam_sso")
            assert sso_cookie
            db = SessionLocal()
            try:
                sess = db.query(AamSession).filter(AamSession.session_id == sso_cookie).first()
                assert sess is not None and sess.mfa_verified is True
                assert (
                    db.query(AamAuditLog)
                    .filter(AamAuditLog.event_type == "SSO_MFA_FAILED", AamAuditLog.actor == uname)
                    .count()
                    >= 1
                )
            finally:
                db.close()
        finally:
            client.cookies.clear()
            _set_mfa_required(client, admin_h, prev_mfa)
            _reset_limiters(uname)


def test_console_login_wrong_totp_counts_toward_login_rate_limit():
    uname = f"conrl_{secrets.token_hex(3)}"
    _reset_limiters(uname)
    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        prev_mfa = _set_mfa_required(client, admin_h, True)
        try:
            _create_user(client, admin_h, uname)
            secret = _enroll_totp(client, uname)

            for _ in range(settings.LOGIN_MAX_FAILURES):
                bad = client.post(
                    "/api/v1/auth/login", json={"username": uname, "password": USER_PASS, "otp": "000000"}
                )
                assert bad.status_code == 401, bad.text

            # Even the valid OTP is now blocked by the shared login limiter.
            blocked = client.post(
                "/api/v1/auth/login",
                json={"username": uname, "password": USER_PASS, "otp": totp_code(secret, step=int(time.time()) // 30)},
            )
            assert blocked.status_code == 429, blocked.text
            assert "aam_sso" not in client.cookies
        finally:
            client.cookies.clear()
            _set_mfa_required(client, admin_h, prev_mfa)
            _reset_limiters(uname)


def test_console_login_expired_password_withholds_sso_cookie_and_flags_change():
    uname = f"conpwd_{secrets.token_hex(3)}"
    _reset_limiters(uname)
    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        client.cookies.clear()

        db = SessionLocal()
        try:
            state = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == uname).first()
            if state is None:
                state = AamPasswordPolicyState(
                    username=uname,
                    password_changed_at=utc_now() - timedelta(days=120),
                    must_change_password=False,
                    history_hashes=[],
                )
                db.add(state)
            else:
                state.password_changed_at = utc_now() - timedelta(days=120)
            db.commit()
        finally:
            db.close()

        resp = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["password_change_required"] is True
        assert body["password_change_reason"]
        # Must NOT issue an SSO cookie while password change is mandatory.
        assert "aam_sso" not in client.cookies

        db = SessionLocal()
        try:
            assert (
                db.query(AamAuditLog)
                .filter(AamAuditLog.event_type == "PASSWORD_CHANGE_REQUIRED", AamAuditLog.actor == uname)
                .count()
                >= 1
            )
        finally:
            db.close()


def test_console_login_unenrolled_user_unaffected_when_not_high_risk():
    uname = f"connor_{secrets.token_hex(3)}"
    _reset_limiters(uname)
    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        prev_mfa = _set_mfa_required(client, admin_h, True)
        try:
            _create_user(client, admin_h, uname, role="operator")
            client.cookies.clear()

            # Ensure high-risk login enforcement is off for this check.
            db = SessionLocal()
            try:
                gov = db.query(AamGovernancePolicy).filter(AamGovernancePolicy.policy_key == "default").first()
                prev_hr = bool(gov.mfa_enforce_high_risk_login) if gov else False
                if gov:
                    gov.mfa_enforce_high_risk_login = False
                    db.commit()
            finally:
                db.close()

            try:
                resp = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
                assert resp.status_code == 200, resp.text
                assert resp.json()["password_change_required"] is False
                sso_cookie = client.cookies.get("aam_sso")
                assert sso_cookie
                db = SessionLocal()
                try:
                    sess = db.query(AamSession).filter(AamSession.session_id == sso_cookie).first()
                    assert sess is not None and sess.mfa_verified is False
                finally:
                    db.close()
            finally:
                db = SessionLocal()
                try:
                    gov = db.query(AamGovernancePolicy).filter(AamGovernancePolicy.policy_key == "default").first()
                    if gov:
                        gov.mfa_enforce_high_risk_login = prev_hr
                        db.commit()
                finally:
                    db.close()
        finally:
            client.cookies.clear()
            _set_mfa_required(client, admin_h, prev_mfa)
            _reset_limiters(uname)


def test_console_login_does_not_leak_mfa_enrollment_on_wrong_password():
    uname = f"conleak_{secrets.token_hex(3)}"
    _reset_limiters(uname)
    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        prev_mfa = _set_mfa_required(client, admin_h, True)
        try:
            _create_user(client, admin_h, uname)
            _enroll_totp(client, uname)

            resp = client.post("/api/v1/auth/login", json={"username": uname, "password": "WrongPassword!99"})
            assert resp.status_code == 401
            assert "mfa_required" not in str(resp.json().get("detail", ""))
            assert "aam_sso" not in client.cookies
        finally:
            client.cookies.clear()
            _set_mfa_required(client, admin_h, prev_mfa)
            _reset_limiters(uname)
