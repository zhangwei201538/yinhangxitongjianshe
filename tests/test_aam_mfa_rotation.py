"""A-60 regression tests: MFA rotation requires re-auth, preserves old factor, revokes sessions."""
from __future__ import annotations

import secrets
import time
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamMfaCredential
from backend.aam_portal.service import compute_s256_challenge, totp_code
from backend.core.database import SessionLocal

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankMfa60!Rot2026"


def _admin_headers(client: TestClient) -> dict[str, str]:
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_user(client: TestClient, admin_h: dict[str, str], username: str) -> None:
    r = client.post(
        "/api/v1/users",
        headers=admin_h,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": username,
            "email": f"{username}@bank.internal",
            "role": "operator",
        },
    )
    assert r.status_code in (200, 201), r.text


def _register_client(client: TestClient, admin_h: dict[str, str], client_id: str, client_secret: str) -> None:
    r = client.post(
        "/api/v1/aam/clients",
        headers=admin_h,
        json={
            "client_id": client_id,
            "client_name": "A-60 MFA Rotation RP",
            "app_code": "A60",
            "client_secret": client_secret,
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert r.status_code == 201, r.text


def test_mfa_rotation_requires_reauth_preserves_old_factor_and_revokes_sessions_on_confirm():
    suffix = secrets.token_hex(3)
    client_id = f"rp60-{suffix}"
    client_secret = f"sec60-{secrets.token_hex(8)}"
    uname = f"mfa60_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret)
        _create_user(client, admin_h, uname)

        # Ensure mfa_required=True
        cur_pol = client.get("/api/v1/aam/policies", headers=admin_h).json()
        prev_mfa = bool(cur_pol["mfa_required"])
        client.put(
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
        try:
            # First-time enrollment succeeds without password/OTP
            login = client.post("/api/v1/auth/login", json={"username": uname, "password": USER_PASS})
            assert login.status_code == 200, login.text
            user_h = {"Authorization": f"Bearer {login.json()['access_token']}"}
            old_sso_cookie = client.cookies.get("aam_sso")
            assert old_sso_cookie

            e1 = client.post("/api/v1/aam/mfa/enroll", headers=user_h)
            assert e1.status_code == 200, e1.text
            old_secret = e1.json()["secret"]
            assert e1.json().get("rotation_pending") is False

            base_step = int(time.time()) // 30
            v1_code = totp_code(old_secret, step=base_step - 1)
            v1 = client.post("/api/v1/aam/mfa/verify", headers=user_h, json={"code": v1_code})
            assert v1.status_code == 200, v1.text

            # Snapshot confirmed credential in DB
            db = SessionLocal()
            try:
                cred_before = db.query(AamMfaCredential).filter(AamMfaCredential.username == uname).first()
                assert cred_before is not None and cred_before.confirmed_at is not None
                orig_enc = cred_before.secret_encrypted
                orig_confirmed_at = cred_before.confirmed_at
                orig_last_step = cred_before.last_used_step
            finally:
                db.close()

            # 1. Re-enrolling with bearer token only -> 401 and DB untouched
            no_reauth = client.post("/api/v1/aam/mfa/enroll", headers=user_h)
            assert no_reauth.status_code == 401, no_reauth.text

            # 2. Wrong password or wrong old OTP -> 401 and DB untouched
            bad_pwd = client.post(
                "/api/v1/aam/mfa/enroll",
                headers=user_h,
                json={"current_password": "WrongPassword!1", "current_otp": totp_code(old_secret, step=base_step)},
            )
            assert bad_pwd.status_code == 401, bad_pwd.text

            bad_otp = client.post(
                "/api/v1/aam/mfa/enroll",
                headers=user_h,
                json={"current_password": USER_PASS, "current_otp": "000000"},
            )
            assert bad_otp.status_code == 401, bad_otp.text

            db = SessionLocal()
            try:
                cred_mid = db.query(AamMfaCredential).filter(AamMfaCredential.username == uname).first()
                assert cred_mid is not None
                assert cred_mid.secret_encrypted == orig_enc
                assert cred_mid.confirmed_at == orig_confirmed_at
                assert cred_mid.last_used_step == orig_last_step
                assert cred_mid.pending_secret_encrypted is None
            finally:
                db.close()

            # 3. Valid password + valid current OTP initiates pending rotation without destroying old factor
            reauth_otp = totp_code(old_secret, step=base_step)
            rot_start = client.post(
                "/api/v1/aam/mfa/enroll",
                headers=user_h,
                json={"current_password": USER_PASS, "current_otp": reauth_otp},
            )
            assert rot_start.status_code == 200, rot_start.text
            new_secret = rot_start.json()["secret"]
            assert new_secret != old_secret
            assert rot_start.json()["rotation_pending"] is True

            status_mid = client.get("/api/v1/aam/mfa/status", headers=user_h)
            assert status_mid.status_code == 200
            assert status_mid.json()["confirmed"] is True
            assert status_mid.json()["rotation_pending"] is True

            db = SessionLocal()
            try:
                cred_pend = db.query(AamMfaCredential).filter(AamMfaCredential.username == uname).first()
                assert cred_pend is not None
                assert cred_pend.secret_encrypted == orig_enc
                assert cred_pend.confirmed_at == orig_confirmed_at
                assert cred_pend.pending_secret_encrypted is not None
            finally:
                db.close()

            # Before confirming new factor, OLD factor still works for OIDC login (using step + 1)
            old_login_otp = totp_code(old_secret, step=base_step + 1)
            verifier_old = secrets.token_urlsafe(32)
            client.cookies.clear()
            oidc_old = client.post(
                "/oauth/authorize",
                data={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": CALLBACK,
                    "scope": "openid profile email",
                    "state": "st-old",
                    "code_challenge": compute_s256_challenge(verifier_old),
                    "code_challenge_method": "S256",
                    "username": uname,
                    "password": USER_PASS,
                    "otp": old_login_otp,
                },
            )
            assert oidc_old.status_code == 302, oidc_old.text[:250]
            pre_rot_sso = client.cookies.get("aam_sso")
            assert pre_rot_sso
            code_old = parse_qs(urlparse(oidc_old.headers["location"]).query)["code"][0]
            tok_old = client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code_old,
                    "redirect_uri": CALLBACK,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code_verifier": verifier_old,
                },
            )
            assert tok_old.status_code == 200, tok_old.text
            pre_rot_access = tok_old.json()["access_token"]

            # Wrong new OTP on /mfa/verify fails and preserves old factor
            bad_new = client.post("/api/v1/aam/mfa/verify", headers=user_h, json={"code": "000000"})
            assert bad_new.status_code == 400

            # 4. Valid new OTP completes rotation and revokes old sessions/tokens
            new_confirm_otp = totp_code(new_secret, step=base_step - 1)
            ok_rot = client.post("/api/v1/aam/mfa/verify", headers=user_h, json={"code": new_confirm_otp})
            assert ok_rot.status_code == 200, ok_rot.text
            assert ok_rot.json()["rotated"] is True

            db = SessionLocal()
            try:
                cred_after = db.query(AamMfaCredential).filter(AamMfaCredential.username == uname).first()
                assert cred_after is not None
                assert cred_after.secret_encrypted != orig_enc
                assert cred_after.pending_secret_encrypted is None
                assert cred_after.pending_created_at is None
            finally:
                db.close()

            # Old OIDC access token & pre-rotation SSO cookie must now be rejected
            ui_old = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {pre_rot_access}"})
            assert ui_old.status_code == 401
            client.cookies.clear()
            client.cookies.set("aam_sso", pre_rot_sso)
            chk_old_sso = client.get(
                "/oauth/authorize",
                params={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": CALLBACK,
                    "scope": "openid profile email",
                    "state": "chk-post-rot",
                    "code_challenge": compute_s256_challenge(secrets.token_urlsafe(32)),
                    "code_challenge_method": "S256",
                },
                headers={"Accept": "application/json"},
            )
            assert chk_old_sso.status_code == 200 and chk_old_sso.json()["status"] == "login_required"

            # New OTP succeeds on OIDC login
            new_login_otp = totp_code(new_secret, step=base_step)
            client.cookies.clear()
            oidc_new = client.post(
                "/oauth/authorize",
                data={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": CALLBACK,
                    "scope": "openid profile email",
                    "state": "st-new",
                    "code_challenge": compute_s256_challenge(secrets.token_urlsafe(32)),
                    "code_challenge_method": "S256",
                    "username": uname,
                    "password": USER_PASS,
                    "otp": new_login_otp,
                },
            )
            assert oidc_new.status_code == 302, oidc_new.text[:250]

            # Audit entries exist and never leak secrets or OTP codes
            db = SessionLocal()
            try:
                audits = db.query(AamAuditLog).filter(AamAuditLog.actor == uname).all()
                types = {a.event_type for a in audits}
                assert "MFA_ROTATION_DENIED" in types
                assert "MFA_ROTATION_INITIATED" in types
                assert "MFA_ROTATED" in types
                forbidden = [old_secret, new_secret, v1_code, reauth_otp, old_login_otp, new_confirm_otp, new_login_otp]
                for entry in audits:
                    for leak in forbidden:
                        assert leak not in (entry.detail or ""), f"secret/OTP leaked in audit #{entry.id}"
            finally:
                db.close()
        finally:
            client.cookies.clear()
            client.put(
                "/api/v1/aam/policies",
                headers=admin_h,
                json={
                    "mfa_required": prev_mfa,
                    "mfa_methods": ["totp"],
                    "pkce_s256_required": True,
                    "session_timeout_minutes": 30,
                    "idle_lock_minutes": 15,
                    "max_concurrent_sessions": 3,
                    "password_rotation_days": 90,
                },
            )
