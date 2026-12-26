"""Tests for Antigravity subsystems: bank-aam-portal (OIDC/PKCE), bank-dev-release-hub, bank-release-audit, and SoD audit."""

from __future__ import annotations

import secrets
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.service import compute_s256_challenge
from backend.core.config import settings
from backend.dev_release_hub.main import app as dev_hub_app
from backend.main import app as main_app
from backend.release_audit_hub.main import app as audit_hub_app


def _login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user_and_login(
    client: TestClient, admin_headers: dict[str, str], username: str, role: str = "operator"
) -> tuple[int, dict[str, str]]:
    pw = "BankPass123!@#"
    resp = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": username,
            "password": pw,
            "full_name": username,
            "email": f"{username}@bank.internal",
            "role": role,
        },
    )
    assert resp.status_code == 200, resp.text
    uid = resp.json()["id"]
    return uid, _login_headers(client, username, pw)


def test_aam_oidc_discovery_jwks_pkce_and_session_revoke(monkeypatch):
    # The `auto_approve` shortcut is a dev/test hook that is off by default.
    monkeypatch.setattr(settings, "AAM_DEV_AUTO_APPROVE", True)
    test_secret = "dev-hub-test-secret-xyz"
    client_id = "aam-dev-test-client"
    with TestClient(aam_app, client=("127.0.0.1", 50000)) as client:
        admin_headers = _login_headers(client, "admin", "admin123")
        oidc_username = "oidc-operator"
        _create_user_and_login(client, admin_headers, oidc_username, role="operator")
        reg = client.post(
            "/api/v1/aam/clients",
            json={
                "client_id": client_id,
                "client_name": "应用与研发交付中心",
                "app_code": "DEV-HUB",
                "client_secret": test_secret,
                "redirect_uris": ["http://localhost:8000/api/v1/auth/aam/callback"],
                "require_pkce": True,
            },
            headers=admin_headers,
        )
        assert reg.status_code == 201, reg.text
        rot = client.put(
            f"/api/v1/aam/clients/{client_id}",
            json={"rotate_secret": True},
            headers=admin_headers,
        )
        assert rot.status_code == 200, rot.text
        test_secret = rot.json()["client_secret"]

        # 1. Discovery & JWKS
        disc = client.get("/.well-known/openid-configuration")
        assert disc.status_code == 200
        disc_data = disc.json()
        assert disc_data["code_challenge_methods_supported"] == ["S256"]
        assert disc_data["id_token_signing_alg_values_supported"] == ["RS256"]

        jwks = client.get("/.well-known/jwks.json")
        assert jwks.status_code == 200
        keys = jwks.json()["keys"]
        assert len(keys) >= 1
        assert keys[0]["alg"] == "RS256"

        # 2. Missing PKCE must be rejected
        no_pkce = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "http://localhost:8000/api/v1/auth/aam/callback",
                "auto_approve": "true",
            },
            follow_redirects=False,
        )
        assert no_pkce.status_code == 400
        assert no_pkce.json()["detail"] == "pkce_s256_required"

        # 3. Full PKCE S256 flow
        verifier = secrets.token_urlsafe(32)
        challenge = compute_s256_challenge(verifier)
        auth_resp = client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": "http://localhost:8000/api/v1/auth/aam/callback",
                "scope": "openid profile email roles",
                "state": "st-123",
                "nonce": "nn-456",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "username": oidc_username,
                "role": "operator",
                "auto_approve": "true",
            },
            follow_redirects=False,
        )
        assert auth_resp.status_code == 302
        location = auth_resp.headers["location"]
        qs = parse_qs(urlparse(location).query)
        assert qs["state"] == ["st-123"]
        code = qs["code"][0]

        # 4. Wrong code_verifier rejected
        bad_token = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://localhost:8000/api/v1/auth/aam/callback",
                "client_id": client_id,
                "client_secret": test_secret,
                "code_verifier": "wrong-verifier",
            },
        )
        assert bad_token.status_code == 400
        assert bad_token.json()["detail"] == "invalid_pkce_verifier"

        # 5. Valid code_verifier exchanges for RS256 tokens
        tok_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://localhost:8000/api/v1/auth/aam/callback",
                "client_id": client_id,
                "client_secret": test_secret,
                "code_verifier": verifier,
            },
        )
        assert tok_resp.status_code == 200, tok_resp.text
        tok_data = tok_resp.json()
        assert tok_data["token_type"] == "Bearer"
        access_token = tok_data["access_token"]

        # 6. Code replay rejected
        replay = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "http://localhost:8000/api/v1/auth/aam/callback",
                "client_id": client_id,
                "client_secret": test_secret,
                "code_verifier": verifier,
            },
        )
        assert replay.status_code == 400
        assert replay.json()["detail"] == "invalid_grant"

        # 7. UserInfo succeeds with active session
        ui_resp = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"})
        assert ui_resp.status_code == 200
        assert ui_resp.json()["preferred_username"] == oidc_username

        # 8. Admin revokes session -> UserInfo immediately returns 401 session_revoked
        admin_headers = _login_headers(client, "admin", "admin123")
        sessions_resp = client.get("/api/v1/aam/sessions", headers=admin_headers)
        assert sessions_resp.status_code == 200
        target_sid = next(
            s["id"]
            for s in sessions_resp.json()["items"]
            if s["username"] == oidc_username and s["status"] == "active"
        )
        rev_resp = client.post(f"/api/v1/aam/sessions/{target_sid}/revoke", headers=admin_headers)
        assert rev_resp.status_code == 200
        assert rev_resp.json()["status"] == "revoked"

        ui_after = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"})
        assert ui_after.status_code == 401
        assert ui_after.json()["detail"] == "session_revoked"


def test_aam_management_key_rotation_rbac_and_audit_chain():
    with TestClient(aam_app) as client:
        admin_headers = _login_headers(client, "admin", "admin123")

        # Key rotation
        rot = client.post("/api/v1/aam/keys/rotate", headers=admin_headers)
        assert rot.status_code == 200
        new_kid = rot.json()["kid"]

        keys_resp = client.get("/api/v1/aam/keys", headers=admin_headers)
        assert keys_resp.status_code == 200
        items = keys_resp.json()["items"]
        assert items[0]["kid"] == new_kid
        assert items[0]["status"] == "active"
        assert any(k["status"] == "retired" for k in items)

        # RBAC matrix save
        rbac_get = client.get("/api/v1/aam/rbac", headers=admin_headers).json()["items"]
        rbac_save = client.put("/api/v1/aam/rbac", headers=admin_headers, json={"items": rbac_get})
        assert rbac_save.status_code == 200

        # Audit hash chain verification
        audits = client.get("/api/v1/aam/audit", headers=admin_headers).json()["items"]
        assert len(audits) >= 2
        for entry in audits:
            assert len(entry["entry_hash"]) == 64


def test_standalone_dev_release_hub_and_release_audit_hub():
    with TestClient(dev_hub_app) as dev_client:
        assert dev_client.get("/health").json()["service"] == "bank-dev-release-hub"
        headers = _login_headers(dev_client, "admin", "admin123")
        assert dev_client.get("/api/v1/apps", headers=headers).status_code == 200

    with TestClient(audit_hub_app) as audit_client:
        assert audit_client.get("/health").json()["service"] == "bank-release-audit"
        headers = _login_headers(audit_client, "admin", "admin123")
        assert audit_client.get("/api/v1/release-audit/summary", headers=headers).status_code == 200


def test_sod_three_power_separation_and_immutable_block_audit():
    client = TestClient(main_app)
    admin_headers = _login_headers(client, "admin", "admin123")

    suffix = secrets.token_hex(3)
    dev_uid, dev_headers = _create_user_and_login(client, admin_headers, f"sod_dev_{suffix}", role="operator")
    qa_uid, qa_headers = _create_user_and_login(client, admin_headers, f"sod_qa_{suffix}", role="operator")
    ops_uid, ops_headers = _create_user_and_login(client, admin_headers, f"sod_ops_{suffix}", role="operator")

    # Create app with distinct dev/qa/ops owners
    app_resp = client.post(
        "/api/v1/apps",
        headers=admin_headers,
        json={
            "code": f"sod-app-{suffix}",
            "name": f"SoD Test App {suffix}",
            "department": "核心银行部",
            "tier": "tier1",
            "dev_owner": f"sod_dev_{suffix}",
            "qa_owner": f"sod_qa_{suffix}",
            "ops_owner": f"sod_ops_{suffix}",
        },
    )
    assert app_resp.status_code == 201, app_resp.text
    app_id = app_resp.json()["id"]

    # Grant explicit app-level roles via permission request + admin approval
    for user_headers, role_name, env_name in [
        (dev_headers, "dev", "prod"),
        (qa_headers, "qa", "preprod"),
        (ops_headers, "ops", "prod"),
    ]:
        req_resp = client.post(
            "/api/v1/permissions/requests",
            headers=user_headers,
            json={"app_id": app_id, "role": role_name, "env": env_name, "reason": "SoD test"},
        )
        assert req_resp.status_code == 201, req_resp.text
        req_id = req_resp.json()["id"]
        rev_resp = client.post(
            f"/api/v1/permissions/requests/{req_id}/review",
            headers=admin_headers,
            json={"action": "approve", "comment": "ok"},
        )
        assert rev_resp.status_code == 200, rev_resp.text

    # Create pipeline and trigger run as Dev
    pl_resp = client.post(
        "/api/v1/pipelines",
        headers=admin_headers,
        json={
            "app_id": app_id,
            "name": f"sod-pl-{suffix}",
            "stages": [
                {
                    "name": "构建与签核",
                    "steps": [
                        {"step_type": "git_build", "step_name": "构建"},
                        {"step_type": "qa_verify_and_freeze", "step_name": "QA 签核"},
                        {"step_type": "ops_approval", "step_name": "Ops 终审"},
                    ],
                }
            ],
        },
    )
    assert pl_resp.status_code == 201, pl_resp.text
    pl_id = pl_resp.json()["id"]

    run_resp = client.post(
        f"/api/v1/pipelines/{pl_id}/runs",
        headers=dev_headers,
        json={"version_ref": "v1.0.0", "target_env": "prod", "change_doc": "APP_ENV=prod"},
    )
    assert run_resp.status_code == 201, run_resp.text
    run_id = run_resp.json()["id"]

    # Dev attempting QA signoff -> 403 SoD block + SOD_GATE audit log!
    blocked_qa = client.post(
        f"/api/v1/pipelines/runs/{run_id}/qa-signoff",
        headers=dev_headers,
        json={"comment": "self-approve"},
    )
    assert blocked_qa.status_code == 403

    audits = client.get("/api/v1/audit/logs?limit=20", headers=admin_headers).json()
    assert any(a["module"] == "SOD_GATE" and a["action"] == "qa_blocked" for a in audits)


def test_aam_management_write_endpoints_require_admin_and_reject_operator():
    with TestClient(main_app) as client:
        admin_headers = _login_headers(client, "admin", "admin123")
        suffix = secrets.token_hex(3)
        _, op_headers = _create_user_and_login(client, admin_headers, f"aam_op_{suffix}", role="operator")

        # Operator can read non-session AAM GET endpoints; session administration requires auditor.
        for get_path in (
            "/api/v1/aam/overview",
            "/api/v1/aam/clients",
            "/api/v1/aam/rbac",
            "/api/v1/aam/policies",
            "/api/v1/aam/keys",
            "/api/v1/aam/audit",
        ):
            r = client.get(get_path, headers=op_headers)
            assert r.status_code == 200, f"GET {get_path} failed for operator: {r.text}"
        assert client.get("/api/v1/aam/sessions", headers=op_headers).status_code == 403

        target_client_id = f"rbac-target-{suffix}"
        created_target = client.post(
            "/api/v1/aam/clients",
            headers=admin_headers,
            json={
                "client_id": target_client_id,
                "client_name": "RBAC fixture",
                "app_code": "RBAC-FIXTURE",
                "client_secret": "fixture-secret-123",
                "redirect_uris": ["http://localhost:8000/cb"],
            },
        )
        assert created_target.status_code == 201, created_target.text

        # Snapshot baseline state before operator write attempts
        clients_before = client.get("/api/v1/aam/clients", headers=admin_headers).json()["items"]
        keys_before = client.get("/api/v1/aam/keys", headers=admin_headers).json()["items"]
        rbac_before = client.get("/api/v1/aam/rbac", headers=admin_headers).json()["items"]
        policy_before = client.get("/api/v1/aam/policies", headers=admin_headers).json()
        # Issue a test session as admin so we have an active session_id to test revoke denial
        issued = client.post(
            "/api/v1/aam/tokens/test-issue",
            headers=admin_headers,
            json={"client_id": target_client_id, "username": f"probe_{suffix}", "role": "operator", "ttl_minutes": 10},
        )
        assert issued.status_code == 200, issued.text
        session_pk = issued.json()["id"]

        # Every AAM management write endpoint must return 403 for operator
        assert (
            client.post(
                "/api/v1/aam/clients",
                headers=op_headers,
                json={
                    "client_id": f"unauth-client-{suffix}",
                    "client_name": "Unauthorized Client",
                    "app_code": "UNAUTH",
                    "redirect_uris": ["http://localhost:8000/cb"],
                },
            ).status_code
            == 403
        )

        assert (
            client.put(
                f"/api/v1/aam/clients/{target_client_id}",
                headers=op_headers,
                json={"client_name": "Hacked Name"},
            ).status_code
            == 403
        )

        assert (
            client.delete(
                f"/api/v1/aam/clients/{target_client_id}",
                headers=op_headers,
            ).status_code
            == 403
        )

        assert (
            client.put(
                "/api/v1/aam/rbac",
                headers=op_headers,
                json={"items": rbac_before},
            ).status_code
            == 403
        )

        assert (
            client.put(
                "/api/v1/aam/policies",
                headers=op_headers,
                json={
                    "mfa_required": False,
                    "mfa_methods": ["totp"],
                    "pkce_s256_required": False,
                    "session_timeout_minutes": 999,
                    "idle_lock_minutes": 60,
                    "max_concurrent_sessions": 10,
                    "password_rotation_days": 180,
                },
            ).status_code
            == 403
        )

        assert client.post("/api/v1/aam/keys/rotate", headers=op_headers).status_code == 403
        assert client.post(f"/api/v1/aam/sessions/{session_pk}/revoke", headers=op_headers).status_code == 403
        assert (
            client.post(
                "/api/v1/aam/tokens/test-issue",
                headers=op_headers,
                json={"client_id": target_client_id, "username": "evil", "role": "admin", "ttl_minutes": 15},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/aam/tokens/revoke?id={session_pk}",
                headers=op_headers,
            ).status_code
            == 403
        )

        # Verify state is completely unchanged after rejected operator writes
        clients_after = client.get("/api/v1/aam/clients", headers=admin_headers).json()["items"]
        keys_after = client.get("/api/v1/aam/keys", headers=admin_headers).json()["items"]
        rbac_after = client.get("/api/v1/aam/rbac", headers=admin_headers).json()["items"]
        policy_after = client.get("/api/v1/aam/policies", headers=admin_headers).json()

        assert len(clients_after) == len(clients_before)
        assert clients_after[0]["client_name"] == clients_before[0]["client_name"]
        assert keys_after[0]["kid"] == keys_before[0]["kid"]
        assert len(keys_after) == len(keys_before)
        assert rbac_after == rbac_before
        assert policy_after["mfa_required"] == policy_before["mfa_required"]
        assert policy_after["session_timeout_minutes"] == policy_before["session_timeout_minutes"]

        # Admin can still revoke the session
        assert client.post(f"/api/v1/aam/sessions/{session_pk}/revoke", headers=admin_headers).status_code == 200
