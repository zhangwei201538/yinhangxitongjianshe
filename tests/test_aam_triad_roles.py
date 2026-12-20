"""Regression tests for A-25 AAM triad roles (three-powers separation), org claims, and strict MFA enforcement."""
from __future__ import annotations

import base64
import json
import secrets
import time
import uuid
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog
from backend.aam_portal.service import (
    compute_s256_challenge,
    ensure_aam_essentials,
    totp_code,
    verify_aam_audit_chain,
)
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_user_token
from backend.models.models import User

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
TEST_PASS = "BankTriad!2026"


def _make_user(role: str):
    db = SessionLocal()
    try:
        ensure_aam_essentials(db)
        username = f"triad_{role}_{uuid.uuid4().hex[:6]}"
        user = User(
            username=username,
            full_name=f"Triad {role}",
            email=f"{username}@bank.internal",
            password_hash=hash_password(TEST_PASS),
            role=role,
            is_active=True,
        )
        db.add(user)
        db.commit()
        token = issue_user_token(user, sid=f"tr-{uuid.uuid4().hex[:8]}")
        return {
            "username": username,
            "password": TEST_PASS,
            "headers": {"Authorization": f"Bearer {token}"},
        }
    finally:
        db.close()


def test_triad_role_assignment_mutual_exclusion_and_org_claims():
    admin = _make_user("admin")
    target = _make_user("operator")
    client_id = f"triad-client-{secrets.token_hex(3)}"
    client_secret = "triad-secret-xyz"

    with TestClient(aam_app, follow_redirects=False) as client:
        # Register OIDC client
        r_cl = client.post(
            "/api/v1/aam/clients",
            headers=admin["headers"],
            json={
                "client_id": client_id,
                "client_name": "Triad Test",
                "app_code": "TRIAD",
                "client_secret": client_secret,
                "redirect_uris": [CALLBACK],
                "require_pkce": True,
            },
        )
        assert r_cl.status_code == 201, r_cl.text

        # Assign valid triad role + department / business_line scope
        r_ok = client.put(
            f"/api/v1/aam/triad-roles/{target['username']}",
            headers=admin["headers"],
            json={
                "triad_role": "auditor",
                "department": "内控合规部",
                "business_line": "对公信贷条线",
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["triad_role"] == "auditor"
        assert body["department"] == "内控合规部"
        assert body["business_line"] == "对公信贷条线"

        # Mutually exclusive triad binding (auditor + sys_admin) must be rejected with 409
        r_conflict = client.put(
            f"/api/v1/aam/triad-roles/{target['username']}",
            headers=admin["headers"],
            json={
                "triad_role": "sys_admin",
                "department": "内控合规部",
                "business_line": "对公信贷条线",
                "held_roles": ["auditor"],
            },
        )
        assert r_conflict.status_code == 409, r_conflict.text
        assert r_conflict.json()["error"] == "triad_role_conflict"

        # Ensure OIDC token carries triad_role / department / business_line claims
        client.cookies.clear()
        verifier = secrets.token_urlsafe(32)
        auth_resp = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email roles",
                "state": "s1",
                "code_challenge": compute_s256_challenge(verifier),
                "code_challenge_method": "S256",
                "username": target["username"],
                "password": TEST_PASS,
            },
        )
        assert auth_resp.status_code == 302, auth_resp.text[:200]
        code = parse_qs(urlparse(auth_resp.headers["location"]).query)["code"][0]
        tok_resp = client.post(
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
        assert tok_resp.status_code == 200, tok_resp.text
        id_claims = json.loads(
            base64.urlsafe_b64decode(tok_resp.json()["id_token"].split(".")[1] + "==")
        )
        assert id_claims["triad_role"] == "auditor"
        assert id_claims["department"] == "内控合规部"
        assert id_claims["business_line"] == "对公信贷条线"

        ui_resp = client.get(
            "/oauth/userinfo",
            headers={"Authorization": f"Bearer {tok_resp.json()['access_token']}"},
        )
        assert ui_resp.status_code == 200
        assert ui_resp.json()["triad_role"] == "auditor"
        assert ui_resp.json()["department"] == "内控合规部"

    db = SessionLocal()
    try:
        assert verify_aam_audit_chain(db)["ok"] is True
        blocked = (
            db.query(AamAuditLog)
            .filter(
                AamAuditLog.event_type == "TRIAD_ROLE_MUTEX_BLOCKED",
                AamAuditLog.subject == target["username"],
            )
            .first()
        )
        assert blocked is not None
    finally:
        db.close()


def test_strict_mfa_policy_blocks_dual_control_and_high_risk_login():
    admin = _make_user("admin")
    requester = _make_user("operator")
    approver = _make_user("operator")
    client_id = f"strict-mfa-{secrets.token_hex(3)}"
    client_secret = "strict-secret-xyz"

    with TestClient(aam_app, follow_redirects=False) as client:
        # Turn on strict MFA enforcement policies
        upd = client.put(
            "/api/v1/aam/policies",
            headers=admin["headers"],
            json={
                "mfa_required": True,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 30,
                "idle_lock_minutes": 15,
                "max_concurrent_sessions": 3,
                "password_rotation_days": 90,
                "mfa_enforce_dual_control": True,
                "mfa_enforce_high_risk_login": True,
            },
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["mfa_enforce_dual_control"] is True
        assert upd.json()["mfa_enforce_high_risk_login"] is True

        # 1. Dual-control approve must reject an approver who has NOT enrolled TOTP
        ch = client.post(
            "/api/v1/aam/dual-control/challenge",
            headers=requester["headers"],
            json={"action": "ssh:prod_login", "resource_id": "prod-app-01"},
        )
        assert ch.status_code == 201
        r_blocked = client.post(
            "/api/v1/aam/dual-control/approve",
            headers=approver["headers"],
            json={
                "challenge_id": ch.json()["challenge_id"],
                "approver_password": approver["password"],
                "comment": "尝试无 MFA 复核",
            },
        )
        assert r_blocked.status_code == 403, r_blocked.text

        # Enroll approver MFA and verify approval now succeeds
        enroll = client.post("/api/v1/aam/mfa/enroll", headers=approver["headers"])
        assert enroll.status_code == 200
        secret = enroll.json()["secret"]
        step_prev = int(time.time()) // 30 - 1
        assert (
            client.post(
                "/api/v1/aam/mfa/verify",
                headers=approver["headers"],
                json={"code": totp_code(secret, step=step_prev)},
            ).status_code
            == 200
        )
        r_ok = client.post(
            "/api/v1/aam/dual-control/approve",
            headers=approver["headers"],
            json={
                "challenge_id": ch.json()["challenge_id"],
                "approver_password": approver["password"],
                "otp": totp_code(secret, step=int(time.time()) // 30),
                "comment": "已绑定 MFA 复核通过",
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["mfa_verified"] is True

        # 2. High-risk login (admin without TOTP) must be blocked with 403
        client.post(
            "/api/v1/aam/clients",
            headers=admin["headers"],
            json={
                "client_id": client_id,
                "client_name": "Strict MFA App",
                "app_code": "SMFA",
                "client_secret": client_secret,
                "redirect_uris": [CALLBACK],
                "require_pkce": True,
            },
        )
        client.cookies.clear()
        verifier = secrets.token_urlsafe(32)
        hr_resp = client.post(
            "/oauth/authorize",
            data={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CALLBACK,
                "scope": "openid profile email",
                "state": "hr1",
                "code_challenge": compute_s256_challenge(verifier),
                "code_challenge_method": "S256",
                "username": admin["username"],
                "password": TEST_PASS,
            },
        )
        assert hr_resp.status_code == 403

        # Restore strict flags to False so subsequent suites run with default settings
        client.put(
            "/api/v1/aam/policies",
            headers=admin["headers"],
            json={
                "mfa_required": True,
                "mfa_methods": ["totp"],
                "pkce_s256_required": True,
                "session_timeout_minutes": 30,
                "idle_lock_minutes": 15,
                "max_concurrent_sessions": 3,
                "password_rotation_days": 90,
                "mfa_enforce_dual_control": False,
                "mfa_enforce_high_risk_login": False,
            },
        )
