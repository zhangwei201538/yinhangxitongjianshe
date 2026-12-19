"""Regression tests: the forced password-change endpoint must not be a weaker login door.

``POST /oauth/change-password`` re-authenticates the account with the current password and
then signs an SSO session plus an authorization code, so it has to carry exactly the gates of
``POST /oauth/authorize``: the login rate limit, TOTP when the policy requires MFA and the user
enrolled it, and failure audits. It must also refuse accounts that are not in a forced-change
state, and the console JSON change API must be throttled the same way.
"""
from __future__ import annotations

import secrets
import time

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamAuthCode, AamPasswordPolicyState
from backend.aam_portal.service import compute_s256_challenge, totp_code
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import verify_password
from backend.core.time_utils import utc_now
from backend.models.models import User

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankGatePass123!"
NEW_PASS = "BankGateNew!Pass2026"
WRONG_PASS = "Wrong!Pass999"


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


def _register_client(client: TestClient, headers: dict[str, str], client_id: str) -> None:
    r = client.post(
        "/api/v1/aam/clients",
        headers=headers,
        json={
            "client_id": client_id,
            "client_name": "Password Gate Test Client",
            "app_code": "PWGATE",
            "client_secret": "pwgate-client-secret-xyz",
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert r.status_code == 201, r.text


def _set_mfa_required(client: TestClient, headers: dict[str, str], enabled: bool) -> None:
    current = client.get("/api/v1/aam/policies", headers=headers).json()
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
    # Drop the console session's SSO cookie: the endpoint under test must stand on its own.
    client.cookies.clear()
    return secret


def _flag_must_change(username: str, must_change: bool) -> None:
    db = SessionLocal()
    try:
        state = db.query(AamPasswordPolicyState).filter(AamPasswordPolicyState.username == username).first()
        if state is None:
            # The row is created lazily on the first policy check; a brand-new user has none yet.
            state = AamPasswordPolicyState(
                username=username, password_changed_at=utc_now(), must_change_password=False, history_hashes=[]
            )
            db.add(state)
        state.must_change_password = must_change
        db.commit()
    finally:
        db.close()


def _assert_password(username: str, expected: str) -> None:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        assert user is not None
        assert verify_password(expected, user.password_hash), f"password of {username} changed unexpectedly"
    finally:
        db.close()


def _audit_count(event_type: str, actor: str) -> int:
    db = SessionLocal()
    try:
        return (
            db.query(AamAuditLog)
            .filter(AamAuditLog.event_type == event_type, AamAuditLog.actor == actor)
            .count()
        )
    finally:
        db.close()


def _form(client_id: str, username: str, current: str, new: str, otp: str | None = None) -> dict[str, str]:
    data = {
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "response_type": "code",
        "scope": "openid profile email",
        "state": "pwgate",
        "code_challenge": compute_s256_challenge("g" * 48),
        "code_challenge_method": "S256",
        "username": username,
        "current_password": current,
        "new_password": new,
        "confirm_password": new,
    }
    if otp is not None:
        data["otp"] = otp
    return data


def _assert_no_session_or_code(client: TestClient, response) -> None:
    assert "code=" not in response.headers.get("location", ""), response.headers.get("location")
    assert "aam_sso" not in client.cookies


def test_change_password_endpoint_does_not_bypass_enrolled_totp():
    client_id = f"pwgate-mfa-{secrets.token_hex(3)}"
    uname = f"pwgatemfa_{secrets.token_hex(3)}"
    admin_h: dict[str, str] = {}

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id)
        mfa_before = client.get("/api/v1/aam/policies", headers=admin_h).json()["mfa_required"]
        _set_mfa_required(client, admin_h, True)
        try:
            secret = _enroll_totp(client, uname)

            # The password alone must never mint an SSO session or an authorization code.
            no_otp = client.post("/oauth/change-password", data=_form(client_id, uname, USER_PASS, NEW_PASS))
            assert no_otp.status_code == 401, no_otp.text[:200]
            assert "动态口令" in no_otp.text
            _assert_no_session_or_code(client, no_otp)
            _assert_password(uname, USER_PASS)

            wrong_otp = client.post(
                "/oauth/change-password", data=_form(client_id, uname, USER_PASS, NEW_PASS, otp="000000")
            )
            assert wrong_otp.status_code == 401, wrong_otp.text[:200]
            _assert_no_session_or_code(client, wrong_otp)
            _assert_password(uname, USER_PASS)

            # Only an account that must change its password can finish the flow, and then
            # only with a valid TOTP: the resulting authorization code is MFA-verified.
            _flag_must_change(uname, True)
            ok = client.post(
                "/oauth/change-password",
                data=_form(client_id, uname, USER_PASS, NEW_PASS, otp=totp_code(secret, step=int(time.time()) // 30)),
            )
            assert ok.status_code == 302, ok.text[:200]
            assert "code=" in ok.headers["location"]
            _assert_password(uname, NEW_PASS)
            db = SessionLocal()
            try:
                issued = (
                    db.query(AamAuthCode)
                    .filter(AamAuthCode.username == uname)
                    .order_by(AamAuthCode.id.desc())
                    .first()
                )
                assert issued is not None and issued.mfa_verified is True
            finally:
                db.close()
        finally:
            client.cookies.clear()
            _set_mfa_required(client, admin_h, bool(mfa_before))


def test_change_password_wrong_current_password_is_throttled_and_audited():
    client_id = f"pwgate-rl-{secrets.token_hex(3)}"
    uname = f"pwgaterl_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id)
        _flag_must_change(uname, True)
        client.cookies.clear()

        for _ in range(settings.LOGIN_MAX_FAILURES):
            bad = client.post("/oauth/change-password", data=_form(client_id, uname, WRONG_PASS, NEW_PASS))
            assert bad.status_code == 401, bad.text[:200]
            assert "当前口令错误" in bad.text
        assert _audit_count("SSO_LOGIN_FAILED", uname) == settings.LOGIN_MAX_FAILURES

        # The failure budget is spent: even the correct current password no longer gets through.
        blocked = client.post("/oauth/change-password", data=_form(client_id, uname, USER_PASS, NEW_PASS))
        assert blocked.status_code == 401, blocked.text[:200]
        assert "登录失败次数过多" in blocked.text
        _assert_no_session_or_code(client, blocked)
        _assert_password(uname, USER_PASS)


def test_change_password_endpoint_refuses_accounts_not_required_to_change():
    client_id = f"pwgate-notreq-{secrets.token_hex(3)}"
    uname = f"pwgatenotreq_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        _register_client(client, admin_h, client_id)
        client.cookies.clear()

        resp = client.post("/oauth/change-password", data=_form(client_id, uname, USER_PASS, NEW_PASS))
        assert resp.status_code == 400, resp.text[:200]
        assert "无需" in resp.text
        _assert_no_session_or_code(client, resp)
        _assert_password(uname, USER_PASS)
        assert _audit_count("PASSWORD_CHANGE_REJECTED", uname) == 1


def test_console_password_change_api_is_throttled():
    uname = f"pwgateapi_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _create_user(client, admin_h, uname)
        login = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
        assert login.status_code == 200, login.text
        user_h = {"Authorization": f"Bearer {login.json()['access_token']}"}

        for _ in range(settings.LOGIN_MAX_FAILURES):
            bad = client.post(
                "/api/v1/aam/password/change",
                headers=user_h,
                json={"current_password": WRONG_PASS, "new_password": NEW_PASS},
            )
            assert bad.status_code == 401, bad.text

        blocked = client.post(
            "/api/v1/aam/password/change",
            headers=user_h,
            json={"current_password": USER_PASS, "new_password": NEW_PASS},
        )
        assert blocked.status_code == 429, blocked.text
        _assert_password(uname, USER_PASS)
