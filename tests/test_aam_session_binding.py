"""D-1: RS256 id_token verification and AAM session binding on refresh."""

import base64
import json
import threading
import time
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.state_store import get_state_store
from backend.core.time_utils import utc_now
from backend.core.token_service import AAMSessionEndedError, _key, consume_refresh_token, create_refresh_token
from backend.infra_ops.main import app as infra_app
from backend.models.models import User
from backend.services import aam_service
from backend.services.aam_service import AAMError, _verify_id_token


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign(key, kid: str, claims: dict, alg: str = "RS256") -> str:
    header = _b64(json.dumps({"alg": alg, "kid": kid, "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    if alg != "RS256":
        return f"{header}.{payload}."
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(sig)}"


def _jwk(public_key, kid: str) -> dict:
    nums = public_key.public_numbers()
    return {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _b64(nums.n.to_bytes((nums.n.bit_length() + 7) // 8, "big")),
        "e": _b64(nums.e.to_bytes((nums.e.bit_length() + 7) // 8, "big")),
    }


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = "test-kid-1"
METADATA = {
    "authorization_endpoint": "http://127.0.0.1:9999/authorize",
    "token_endpoint": "http://127.0.0.1:9999/token",
    "userinfo_endpoint": "http://127.0.0.1:9999/userinfo",
    "jwks_uri": "http://127.0.0.1:9999/jwks",
}


def _claims(**overrides):
    now = int(time.time())
    base = {
        "iss": "http://127.0.0.1:9999",
        "aud": "binding-client",
        "sub": "sub-1",
        "sid": "aam-sid-123",
        "nonce": "nonce-123",
        "exp": now + 300,
        "iat": now,
    }
    base.update(overrides)
    return base


@pytest.fixture
def verify_env(monkeypatch):
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "binding-client")
    monkeypatch.setattr(settings, "AAM_ISSUER", "")
    monkeypatch.setattr(settings, "AAM_JWKS_URL", "")
    monkeypatch.setattr(aam_service, "_fetch_jwks", lambda uri, force_refresh=False: [_jwk(KEY.public_key(), KID)])


def test_verify_id_token_accepts_valid_id_token_and_access_token_fallback(verify_env):
    state = {"nonce": "nonce-123"}
    id_token = _sign(KEY, KID, _claims())
    verified = _verify_id_token({"id_token": id_token, "access_token": "x"}, state, METADATA)
    assert verified["sid"] == "aam-sid-123"
    access_only = _sign(KEY, KID, _claims())
    assert _verify_id_token({"access_token": access_only}, state, METADATA)["sid"] == "aam-sid-123"


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "http://evil.invalid"},
        {"aud": "another-client"},
        {"nonce": "wrong-nonce"},
        {"exp": int(time.time()) - 10},
        {"nonce": None},
    ],
)
def test_verify_id_token_rejects_claim_mismatches(verify_env, overrides):
    token = _sign(KEY, KID, _claims(**overrides))
    with pytest.raises(AAMError) as exc:
        _verify_id_token({"id_token": token}, {"nonce": "nonce-123"}, METADATA)
    assert exc.value.code == "aam_claims_invalid"


def test_verify_id_token_rejects_tampered_signature_bad_alg_missing_sid_and_jwks_failure(verify_env, monkeypatch):
    token = _sign(KEY, KID, _claims())
    h, p, s = token.split(".")
    forged = _sign(OTHER_KEY, KID, _claims())
    for bad in (f"{h}.{p}.{s[:-2]}AA", forged, _sign(KEY, KID, _claims(), alg="none")):
        with pytest.raises(AAMError) as exc:
            _verify_id_token({"id_token": bad}, {"nonce": "nonce-123"}, METADATA)
        assert exc.value.code == "aam_claims_invalid"
    with pytest.raises(AAMError) as exc:
        _verify_id_token({"id_token": _sign(KEY, KID, _claims(sid=None))}, {"nonce": "nonce-123"}, METADATA)
    assert exc.value.code == "aam_claims_invalid"
    with pytest.raises(AAMError) as exc:
        _verify_id_token({}, {"nonce": "nonce-123"}, METADATA)
    assert exc.value.code == "aam_claims_invalid"

    def fail(uri, force_refresh=False):
        raise AAMError("aam_jwks_failed", "offline")

    monkeypatch.setattr(aam_service, "_fetch_jwks", fail)
    with pytest.raises(AAMError) as exc:
        _verify_id_token({"id_token": token}, {"nonce": "nonce-123"}, METADATA)
    assert exc.value.code == "aam_jwks_failed"


def test_refresh_session_binding_checks_aam_session_status_and_expiry():
    from backend.aam_portal.models import AamSession

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == "admin").first()
        assert user is not None
        sid = "bind-" + uuid.uuid4().hex[:10]
        aam = AamSession(
            session_id=sid,
            subject="bind-sub",
            username=user.username,
            display_name="Admin",
            role="admin",
            client_id="bank-infra-ops",
            ip_address="127.0.0.1",
            user_agent="pytest",
            mfa_verified=True,
            status="active",
            created_at=utc_now(),
            expires_at=utc_now() + timedelta(minutes=30),
        )
        db.add(aam)
        db.commit()
        raw, _ = create_refresh_token(user, "local-sid", aam_sid=sid, aam_sid_exp=int(time.time()) + 300)
        record = json.loads(get_state_store().get(_key(raw)))
        assert record["aam_sid"] == sid and record["aam_sid_exp"] > int(time.time())
        assert consume_refresh_token(raw, db)[0].username == user.username
        raw2, _ = create_refresh_token(user, "local-sid", aam_sid=sid)
        aam.status = "ended"
        db.commit()
        with pytest.raises(AAMSessionEndedError):
            consume_refresh_token(raw2, db)
        aam.status = "active"
        aam.expires_at = utc_now() - timedelta(seconds=1)
        db.commit()
        raw3, _ = create_refresh_token(user, "local-sid", aam_sid=sid)
        with pytest.raises(AAMSessionEndedError):
            consume_refresh_token(raw3, db)
        raw4, _ = create_refresh_token(user, "local-sid")
        assert json.loads(get_state_store().get(_key(raw4))).get("aam_sid") is None
        assert consume_refresh_token(raw4, db)[0].username == user.username
        db.delete(aam)
        db.commit()
    finally:
        db.close()


def test_aam_callback_binds_sid_and_ended_session_returns_fixed_401(monkeypatch):
    from backend.aam_portal.models import AamSession

    suffix = uuid.uuid4().hex[:8]
    subject = "bind-sub-" + suffix
    username = "bind." + suffix
    nonce_box = {"value": ""}
    sid = "aam-sid-" + suffix
    outer = {"username": username}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def _json(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            claims = {
                "iss": outer["base_url"],
                "aud": "bind-client",
                "sub": subject,
                "sid": sid,
                "nonce": nonce_box["value"],
                "exp": int(time.time()) + 300,
            }
            token = _sign(KEY, KID, claims)
            self._json(200, {"access_token": token, "id_token": token, "token_type": "Bearer"})

        def do_GET(self):
            if self.path == "/jwks":
                self._json(200, {"keys": [_jwk(KEY.public_key(), KID)]})
            elif self.path == "/userinfo":
                self._json(
                    200,
                    {
                        "sub": subject,
                        "preferred_username": username,
                        "name": "Binding Test",
                        "email": f"{username}@example.test",
                        "role": "operator",
                    },
                )
            else:
                self._json(404, {})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    outer["base_url"] = base
    for key, value in {
        "AAM_ENABLED": True,
        "AAM_REQUIRED": True,
        "AAM_PROVIDER_NAME": "AAM",
        "AAM_ISSUER": "",
        "AAM_CLIENT_ID": "bind-client",
        "AAM_CLIENT_SECRET": "bind-secret",
        "AAM_AUTHORIZATION_URL": base + "/authorize",
        "AAM_TOKEN_URL": base + "/token",
        "AAM_USERINFO_URL": base + "/userinfo",
        "AAM_JWKS_URL": base + "/jwks",
        "AAM_REDIRECT_URI": "http://testserver/api/v1/auth/aam/callback",
        "AAM_SESSION_BINDING": True,
        "AAM_ROLE_CLAIM": "role",
        "AAM_ROLE_MAP": '{"admin":"admin","operator":"operator","viewer":"viewer"}',
        "AAM_DEFAULT_ROLE": "viewer",
        "AAM_ALLOWED_EMAIL_DOMAINS": ["example.test"],
        "AAM_AUTO_CREATE_USERS": True,
        "AAM_TOKEN_AUTH_METHOD": "client_secret_basic",
        "AAM_PKCE": True,
    }.items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(aam_service, "_JWKS_CACHE", {})
    try:
        with TestClient(infra_app) as client:
            start = client.get("/api/v1/auth/aam/login", params={"next": "/"}, follow_redirects=False)
            query = parse_qs(urlsplit(start.headers["location"]).query)
            nonce_box["value"] = query["nonce"][0]
            callback = client.get(
                "/api/v1/auth/aam/callback",
                params={"code": "good-code", "state": query["state"][0]},
                follow_redirects=False,
            )
            assert callback.status_code == 303 and callback.headers["location"] == "/", callback.headers.get("location")
            raw = client.cookies.get("aether_ops_refresh")
            record = json.loads(get_state_store().get(_key(raw)))
            assert record["aam_sid"] == sid
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.aam_subject == subject).first()
                assert user is not None
                aam_row = AamSession(
                    session_id=sid,
                    subject=subject,
                    username=user.username,
                    display_name="Binding Test",
                    role="operator",
                    client_id="bind-client",
                    ip_address="127.0.0.1",
                    user_agent="pytest",
                    mfa_verified=True,
                    status="active",
                    created_at=utc_now(),
                    expires_at=utc_now() + timedelta(minutes=30),
                )
                db.add(aam_row)
                db.commit()
            finally:
                db.close()
            refreshed = client.post("/api/v1/auth/refresh")
            assert refreshed.status_code == 200, refreshed.text
            db = SessionLocal()
            try:
                row = db.query(AamSession).filter(AamSession.session_id == sid).first()
                row.status = "revoked"
                db.commit()
                user = db.query(User).filter(User.aam_subject == subject).first()
                user_id = user.id
            finally:
                db.close()
            ended = client.post("/api/v1/auth/refresh")
            assert ended.status_code == 401
            assert ended.json()["detail"] == "统一身份会话已结束，请重新登录"
            db = SessionLocal()
            try:
                db.query(AamSession).filter(AamSession.session_id == sid).delete()
                db.query(User).filter(User.id == user_id).delete()
                db.commit()
            finally:
                db.close()
    finally:
        server.shutdown()
        server.server_close()


def test_session_binding_config_and_production_secret_requirement(monkeypatch):
    monkeypatch.setattr(settings, "AAM_SESSION_BINDING", True)
    assert settings.AAM_SESSION_BINDING is True
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "S" * 40)
    monkeypatch.setattr(settings, "DATA_KEY", "D" * 40)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Strong!Passw0rd#2026")
    monkeypatch.setattr(settings, "AAM_ENABLED", True)
    monkeypatch.setattr(settings, "AAM_REQUIRED", True)
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "client")
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "AAM_REDIRECT_URI", "https://infra.example.invalid/api/v1/auth/aam/callback")
    monkeypatch.setattr(settings, "AAM_ISSUER", "https://aam.example.invalid")
    error = settings.fatal_security_error()
    assert error and "AAM_CLIENT_SECRET" in error
