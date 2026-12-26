"""A-61 regression tests: mandatory redirect_uri, atomic auth-code claim, and cross-client revoke isolation."""
from __future__ import annotations

import base64
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuthCode, AamSession
from backend.aam_portal.routes import oidc_tokens
from backend.aam_portal.service import compute_s256_challenge
from backend.core.database import SessionLocal

CALLBACK_A = "http://localhost:8000/api/v1/auth/aam/callback"
CALLBACK_B = "http://127.0.0.1:8000/api/v1/auth/aam/callback"
USER_PASS = "BankOidc61!Pass26"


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


def _register_client(
    client: TestClient,
    admin_h: dict[str, str],
    client_id: str,
    client_secret: str,
    redirect_uris: list[str],
) -> None:
    r = client.post(
        "/api/v1/aam/clients",
        headers=admin_h,
        json={
            "client_id": client_id,
            "client_name": f"A-61 Client {client_id}",
            "app_code": "A61",
            "client_secret": client_secret,
            "redirect_uris": redirect_uris,
            "require_pkce": True,
        },
    )
    assert r.status_code == 201, r.text


def _basic_header(client_id: str, client_secret: str) -> dict[str, str]:
    raw = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {raw}"}


def _issue_code(client: TestClient, client_id: str, redirect_uri: str, username: str) -> tuple[str, str]:
    client.cookies.clear()
    verifier = secrets.token_urlsafe(32)
    auth = client.post(
        "/oauth/authorize",
        data={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid profile email",
            "state": f"st61-{secrets.token_hex(4)}",
            "code_challenge": compute_s256_challenge(verifier),
            "code_challenge_method": "S256",
            "username": username,
            "password": USER_PASS,
        },
    )
    assert auth.status_code == 302, auth.text[:250]
    code = parse_qs(urlparse(auth.headers["location"]).query)["code"][0]
    return code, verifier


def test_token_exchange_requires_non_empty_exact_redirect_uri_without_consuming_code():
    suffix = secrets.token_hex(3)
    client_id = f"rp61uri-{suffix}"
    client_secret = f"sec61-{secrets.token_hex(8)}"
    uname = f"u61uri_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret, [CALLBACK_A, CALLBACK_B])
        _create_user(client, admin_h, uname)
        code, verifier = _issue_code(client, client_id, CALLBACK_A, uname)

        # 1. Omitting redirect_uri must fail with 400 and MUST NOT consume the code
        missing = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
        )
        assert missing.status_code == 400, missing.text

        # 2. Blank redirect_uri must also fail without consuming the code
        blank = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "   ",
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
        )
        assert blank.status_code == 400, blank.text

        # 3. Wrong redirect_uri must fail without consuming the code
        mismatch = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK_B,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
        )
        assert mismatch.status_code == 400, mismatch.text
        assert mismatch.json()["detail"] == "redirect_uri_mismatch"

        # Code is still unconsumed in DB
        db = SessionLocal()
        try:
            row = db.query(AamAuthCode).filter(AamAuthCode.code == code).first()
            assert row is not None and row.consumed is False
        finally:
            db.close()

        # 4. Exact matching redirect_uri succeeds
        ok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK_A,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": verifier,
            },
        )
        assert ok.status_code == 200, ok.text


def test_concurrent_auth_code_exchange_allows_exactly_one_winner(monkeypatch):
    suffix = secrets.token_hex(3)
    client_id = f"rp61race-{suffix}"
    client_secret = f"sec61-{secrets.token_hex(8)}"
    uname = f"u61race_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_id, client_secret, [CALLBACK_A])
        _create_user(client, admin_h, uname)
        code, verifier = _issue_code(client, client_id, CALLBACK_A, uname)

        # Force both concurrent requests to reach PKCE verification before either claims the code,
        # reproducing the classic check-then-write race window deterministically.
        barrier = threading.Barrier(2, timeout=10)
        orig_verify_pkce = oidc_tokens.verify_pkce_s256

        def synced_verify_pkce(v: str, c: str) -> bool:
            ok = orig_verify_pkce(v, c)
            barrier.wait()
            return ok

        monkeypatch.setattr(oidc_tokens, "verify_pkce_s256", synced_verify_pkce)

        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK_A,
            "client_id": client_id,
            "client_secret": client_secret,
            "code_verifier": verifier,
        }

        def do_exchange() -> int:
            with TestClient(aam_app, follow_redirects=False) as worker_client:
                resp = worker_client.post("/oauth/token", data=payload)
                return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(do_exchange)
            f2 = pool.submit(do_exchange)
            statuses = sorted([f1.result(), f2.result()])

        assert statuses == [200, 400], f"expected exactly one winner [200, 400], got {statuses}"

        # Only ONE OIDC session row should exist for this user + client
        db = SessionLocal()
        try:
            sess_count = (
                db.query(AamSession)
                .filter(AamSession.username == uname, AamSession.client_id == client_id)
                .count()
            )
            assert sess_count == 1
        finally:
            db.close()


def test_cross_client_revoke_cannot_invalidate_another_clients_token_or_jti():
    suffix = secrets.token_hex(3)
    client_a = f"rp61a-{suffix}"
    secret_a = f"sec61a-{secrets.token_hex(8)}"
    client_b = f"rp61b-{suffix}"
    secret_b = f"sec61b-{secrets.token_hex(8)}"
    uname = f"u61rev_{suffix}"

    with TestClient(aam_app, follow_redirects=False) as client:
        admin_h = _admin_headers(client)
        _register_client(client, admin_h, client_a, secret_a, [CALLBACK_A])
        _register_client(client, admin_h, client_b, secret_b, [CALLBACK_A])
        _create_user(client, admin_h, uname)

        code_b, verifier_b = _issue_code(client, client_b, CALLBACK_A, uname)
        tok_b_resp = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code_b,
                "redirect_uri": CALLBACK_A,
                "client_id": client_b,
                "client_secret": secret_b,
                "code_verifier": verifier_b,
            },
        )
        assert tok_b_resp.status_code == 200, tok_b_resp.text
        token_b = tok_b_resp.json()["access_token"]

        # Client A attempts to revoke Client B's token -> RFC 7009 idempotent 200, NO side effects
        cross_rev = client.post(
            "/oauth/revoke",
            headers=_basic_header(client_a, secret_a),
            data={"token": token_b},
        )
        assert cross_rev.status_code == 200 and cross_rev.json()["ok"] is True

        # Client B's token MUST remain valid on BOTH userinfo AND introspect
        ui_after_cross = client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {token_b}"})
        assert ui_after_cross.status_code == 200, ui_after_cross.text
        intro_after_cross = client.post(
            "/oauth/introspect",
            headers=_basic_header(client_b, secret_b),
            data={"token": token_b},
        )
        assert intro_after_cross.status_code == 200
        assert intro_after_cross.json()["active"] is True

        # Client B revokes its OWN token -> succeeds and invalidates userinfo + introspect
        own_rev = client.post(
            "/oauth/revoke",
            headers=_basic_header(client_b, secret_b),
            data={"token": token_b},
        )
        assert own_rev.status_code == 200 and own_rev.json()["ok"] is True

        assert client.get("/oauth/userinfo", headers={"Authorization": f"Bearer {token_b}"}).status_code == 401
        intro_after_own = client.post(
            "/oauth/introspect",
            headers=_basic_header(client_b, secret_b),
            data={"token": token_b},
        )
        assert intro_after_own.status_code == 200
        assert intro_after_own.json()["active"] is False
