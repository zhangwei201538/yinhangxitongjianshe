"""Regression tests for AAM session policies, RBAC honesty, and policy validation (A-1)."""
from __future__ import annotations

import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamSession
from backend.aam_portal.service import compute_s256_challenge
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "PolicyPass123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_session_policies_and_rbac_honesty():
    client_id = f"pol-client-{secrets.token_hex(3)}"
    client_secret = "pol-client-secret-xyz"
    uname = f"poluser_{secrets.token_hex(3)}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        r_user = client.post(
            "/api/v1/users",
            headers=admin_h,
            json={
                "username": uname,
                "password": USER_PASS,
                "full_name": uname,
                "email": f"{uname}@bank.internal",
                "role": "operator",
            },
        )
        assert r_user.status_code in (200, 201)

        r_cli = client.post(
            "/api/v1/aam/clients",
            headers=admin_h,
            json={
                "client_id": client_id,
                "client_name": "Policy Client",
                "app_code": "POL",
                "client_secret": client_secret,
                "redirect_uris": [CALLBACK],
                "token_ttl_minutes": 120,
                "require_pkce": True,
            },
        )
        assert r_cli.status_code == 201

        # RBAC matrix honesty: the reference matrix is not a runtime gate, and the SoD
        # engine is only reachable through its check endpoint (no automatic interception).
        rbac = client.get("/api/v1/aam/rbac", headers=admin_h)
        assert rbac.status_code == 200
        assert rbac.json()["enforced"] is False
        assert rbac.json()["sod_check_available"] is True
        assert "尚无运行时拦截点" in rbac.json()["enforcement_note"]

        # Policy rejects unsupported mfa_methods (usb_key)
        bad_pol = client.put(
            "/api/v1/aam/policies",
            headers=admin_h,
            json={
                "mfa_required": True,
                "mfa_methods": ["totp", "usb_key"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 15,
                "idle_lock_minutes": 5,
                "max_concurrent_sessions": 2,
                "password_rotation_days": 90,
            },
        )
        assert bad_pol.status_code == 400

        # Valid policy: max_concurrent_sessions=2, session_timeout_minutes=15, idle_lock_minutes=5
        ok_pol = client.put(
            "/api/v1/aam/policies",
            headers=admin_h,
            json={
                "mfa_required": True,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 15,
                "idle_lock_minutes": 5,
                "max_concurrent_sessions": 2,
                "password_rotation_days": 90,
            },
        )
        assert ok_pol.status_code == 200
        assert ok_pol.json()["password_rotation_enforced"] is True

        # Issue 3 OIDC sessions -> oldest superseded
        tokens: list[str] = []
        for idx in range(3):
            client.cookies.clear()
            verifier = secrets.token_urlsafe(32)
            auth_r = client.post(
                "/oauth/authorize",
                data={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": CALLBACK,
                    "scope": "openid profile email",
                    "state": f"st-{idx}",
                    "code_challenge": compute_s256_challenge(verifier),
                    "code_challenge_method": "S256",
                    "username": uname,
                    "password": USER_PASS,
                },
            )
            assert auth_r.status_code == 302
            code = parse_qs(urlparse(auth_r.headers["location"]).query)["code"][0]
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
            assert tok.status_code == 200
            # OIDC session TTL capped by policy.session_timeout_minutes (15m vs client 120m)
            assert tok.json()["expires_in"] == 15 * 60
            tokens.append(tok.json()["access_token"])

        db = SessionLocal()
        try:
            active_cnt = (
                db.query(AamSession)
                .filter(
                    AamSession.username == uname,
                    AamSession.client_id == client_id,
                    AamSession.status == "active",
                )
                .count()
            )
            assert active_cnt == 2
            superseded_cnt = (
                db.query(AamAuditLog)
                .filter(AamAuditLog.event_type == "SESSION_SUPERSEDED", AamAuditLog.actor == uname)
                .count()
            )
            assert superseded_cnt >= 1

            # Simulate idle timeout on the newest active session
            newest = (
                db.query(AamSession)
                .filter(AamSession.username == uname, AamSession.status == "active")
                .order_by(AamSession.id.desc())
                .first()
            )
            assert newest is not None
            newest.last_seen_at = utc_now() - timedelta(minutes=10)
            db.commit()
        finally:
            db.close()

        idle_resp = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {tokens[-1]}"})
        assert idle_resp.status_code == 401
        assert idle_resp.json()["detail"] == "session_revoked"
