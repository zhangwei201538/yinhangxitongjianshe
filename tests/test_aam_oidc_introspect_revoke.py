"""A-47 regression tests: RFC 7662 introspect, RFC 7009 revoke, discovery fields, and dual-key JWKS rotation."""
from __future__ import annotations

import base64
import json
import secrets
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamSession, AamSigningKey
from backend.aam_portal.scripts.rotate_jwks import rotate_keys
from backend.aam_portal.service import compute_s256_challenge, verify_rs256_jwt
from backend.core.database import SessionLocal

CALLBACK = "http://localhost:8000/api/v1/auth/aam/callback"
USER_PASS = "BankIntrospect123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _issue_tokens(client: TestClient, client_id: str, client_secret: str, username: str) -> dict:
    verifier = secrets.token_urlsafe(32)
    auth = client.post(
        "/oauth/authorize",
        data={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK,
            "scope": "openid profile email",
            "state": "st-47",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "username": username,
            "password": USER_PASS,
        },
    )
    assert auth.status_code == 302, auth.text[:200]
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
    return tok.json()


def _setup_client_and_user(client: TestClient) -> tuple[str, str, str]:
    admin_h = _admin_headers(client)
    client_id = f"rp47-{secrets.token_hex(3)}"
    client_secret = f"sec47-{secrets.token_hex(8)}"
    username = f"u47_{secrets.token_hex(3)}"
    r_c = client.post(
        "/api/v1/aam/clients",
        headers=admin_h,
        json={
            "client_id": client_id,
            "client_name": "A-47 Test RP",
            "app_code": "A47",
            "client_secret": client_secret,
            "redirect_uris": [CALLBACK],
            "require_pkce": True,
        },
    )
    assert r_c.status_code == 201, r_c.text
    r_u = client.post(
        "/api/v1/users",
        headers=admin_h,
        json={
            "username": username,
            "password": USER_PASS,
            "full_name": "A-47 User",
            "email": f"{username}@bank.internal",
            "role": "operator",
        },
    )
    assert r_u.status_code in (200, 201), r_u.text
    client.cookies.clear()
    return client_id, client_secret, username


def _basic_header(client_id: str, client_secret: str) -> dict[str, str]:
    raw = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {raw}"}


def test_discovery_includes_introspection_and_revocation_endpoints():
    with TestClient(aam_app, follow_redirects=False) as client:
        resp = client.get("/.well-known/openid-configuration")
        assert resp.status_code == 200
        data = resp.json()
        base = data["issuer"]
        assert data["introspection_endpoint"] == f"{base}/oauth/introspect"
        assert data["revocation_endpoint"] == f"{base}/oauth/revoke"


def test_introspect_and_revoke_require_client_auth():
    with TestClient(aam_app, follow_redirects=False) as client:
        client_id, _secret, _user = _setup_client_and_user(client)

        no_auth_i = client.post("/oauth/introspect", data={"token": "abc"})
        assert no_auth_i.status_code == 401
        bad_auth_i = client.post(
            "/oauth/introspect",
            data={"token": "abc", "client_id": client_id, "client_secret": "wrong"},
        )
        assert bad_auth_i.status_code == 401

        no_auth_r = client.post("/oauth/revoke", data={"token": "abc"})
        assert no_auth_r.status_code == 401
        bad_auth_r = client.post(
            "/oauth/revoke",
            data={"token": "abc", "client_id": client_id, "client_secret": "wrong"},
        )
        assert bad_auth_r.status_code == 401


def test_introspect_active_inactive_and_revoke_idempotent():
    with TestClient(aam_app, follow_redirects=False) as client:
        client_id, client_secret, username = _setup_client_and_user(client)
        tokens = _issue_tokens(client, client_id, client_secret, username)
        access_token = tokens["access_token"]
        basic_h = _basic_header(client_id, client_secret)

        # Active token -> active=True with standard non-sensitive fields only
        active_r = client.post("/oauth/introspect", headers=basic_h, data={"token": access_token})
        assert active_r.status_code == 200, active_r.text
        info = active_r.json()
        assert info["active"] is True
        assert info["sid"]
        assert info["exp"] > 0
        assert info["client_id"] == client_id
        for sensitive in ("email", "password", "password_hash", "client_secret", "groups"):
            assert sensitive not in info

        # Garbage token -> active=False (200 per RFC 7662)
        garbage_r = client.post("/oauth/introspect", headers=basic_h, data={"token": "not-a-jwt"})
        assert garbage_r.status_code == 200
        assert garbage_r.json() == {"active": False}

        # Revoke via client_secret_post -> 200; session revoked & userinfo rejected
        rev1 = client.post(
            "/oauth/revoke",
            data={"token": access_token, "client_id": client_id, "client_secret": client_secret},
        )
        assert rev1.status_code == 200
        assert rev1.json()["ok"] is True

        # Idempotent second revoke -> still 200
        rev2 = client.post("/oauth/revoke", headers=basic_h, data={"token": access_token})
        assert rev2.status_code == 200

        # Unknown token revoke -> still 200 per RFC 7009
        rev3 = client.post("/oauth/revoke", headers=basic_h, data={"token": "unknown-token"})
        assert rev3.status_code == 200

        # Introspect after revoke -> active=False
        after_i = client.post("/oauth/introspect", headers=basic_h, data={"token": access_token})
        assert after_i.status_code == 200
        assert after_i.json() == {"active": False}

        # Userinfo after revoke -> 401
        ui = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"})
        assert ui.status_code == 401

        db = SessionLocal()
        try:
            sess = db.query(AamSession).filter(AamSession.session_id == info["sid"]).first()
            assert sess is not None and sess.status == "revoked"
        finally:
            db.close()


def test_jwks_dual_key_rotation_verifies_old_and_new_tokens():
    with TestClient(aam_app, follow_redirects=False) as client:
        client_id, client_secret, username = _setup_client_and_user(client)
        old_tokens = _issue_tokens(client, client_id, client_secret, username)
        old_jwt = old_tokens["access_token"]
        old_kid = json.loads(base64.urlsafe_b64decode(old_jwt.split(".")[0] + "=="))["kid"]

        # Explicit rotation script rotates active key while keeping retired key in JWKS
        db = SessionLocal()
        try:
            res = rotate_keys(db, actor="ops-cli", dry_run=False)
            assert res["rotated"] is True
            new_kid = res["new_kid"]
            assert new_kid != old_kid
        finally:
            db.close()

        jwks = client.get("/.well-known/jwks.json")
        assert jwks.status_code == 200
        kids = [k["kid"] for k in jwks.json()["keys"]]
        assert old_kid in kids and new_kid in kids

        # New token signed with new_kid
        new_tokens = _issue_tokens(client, client_id, client_secret, username)
        new_jwt = new_tokens["access_token"]
        assert json.loads(base64.urlsafe_b64decode(new_jwt.split(".")[0] + "=="))["kid"] == new_kid

        # Both old and new tokens verify cleanly during the rotation window
        db = SessionLocal()
        try:
            assert verify_rs256_jwt(db, old_jwt) is not None
            assert verify_rs256_jwt(db, new_jwt) is not None
            old_row = db.query(AamSigningKey).filter(AamSigningKey.kid == old_kid).first()
            assert old_row is not None and old_row.status == "retired"
        finally:
            db.close()
