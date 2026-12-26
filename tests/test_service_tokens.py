"""D-88 relying-party service token verification tests (real RSA + MockTransport)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.service_tokens import (
    AuthenticationError,
    DependencyUnavailable,
    ScopeDenied,
    ServicePrincipal,
    ServiceTokenError,
    ServiceTokenVerifier,
    default_verifier,
    require_service_token,
)

ISSUER = "https://aam.test"
TARGET_AUDIENCE = "bank-itsm-service-hub"
CALLER_CLIENT_ID = "svc-itsm-agent"
SUBJECT = "sa-itsm-agent"
RP_CLIENT_ID = "bank-itsm-service-hub"
RP_CLIENT_SECRET = "rp-introspect-secret-123"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
INTROSPECT_URL = f"{ISSUER}/oauth/introspect"
NOW = 1_800_000_000
KID1 = "aam-rsa-20261226-aaaa"
KID2 = "aam-rsa-20261226-bbbb"
OMIT = object()


def _new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


KEY1 = _new_key()
KEY2 = _new_key()

# Pure in-process unit tests: no database is touched, so skip conftest's per-test migrated DB.
pytestmark = pytest.mark.shared_database


# ---------------------------------------------------------------------------
# JWT / JWK helpers
# ---------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_b64url(value: int) -> str:
    return _b64url(value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big"))


def _public_jwk(private_key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    numbers = private_key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _int_b64url(numbers.n),
        "e": _int_b64url(numbers.e),
    }


JWK1 = _public_jwk(KEY1, KID1)
JWK2 = _public_jwk(KEY2, KID2)


def _sign(
    private_key: rsa.RSAPrivateKey,
    claims: dict[str, Any],
    *,
    kid: str = KID1,
    alg: str = "RS256",
    typ: str | None = "JWT",
    extra_header: dict[str, Any] | None = None,
    raw_header: str | None = None,
    raw_payload: str | None = None,
) -> str:
    header: dict[str, Any] = {"alg": alg, "kid": kid}
    if typ is not None:
        header["typ"] = typ
    if extra_header:
        header.update(extra_header)
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode()) if raw_header is None else raw_header
    p_b64 = (
        _b64url(json.dumps(claims, separators=(",", ":")).encode()) if raw_payload is None else raw_payload
    )
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    if alg == "RS256":
        signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        s_b64 = _b64url(signature)
    elif alg == "HS256":
        s_b64 = _b64url(hmac.new(b"public-secret", signing_input, hashlib.sha256).digest())
    elif alg in {"none", "None", "NONE", ""}:
        s_b64 = ""
    else:
        s_b64 = _b64url(b"garbage-signature")
    return f"{h_b64}.{p_b64}.{s_b64}"


def _claims(**overrides: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "sub": SUBJECT,
        "aud": TARGET_AUDIENCE,
        "client_id": CALLER_CLIENT_ID,
        "scope": "itsm:read itsm:write",
        "iat": NOW - 10,
        "nbf": NOW - 10,
        "exp": NOW + 120,
        "jti": "jti-001",
        "tv": 3,
    }
    for key, value in overrides.items():
        if value is OMIT:
            claims.pop(key, None)
        else:
            claims[key] = value
    return claims


def _token(**overrides: Any) -> str:
    return _sign(KEY1, _claims(**overrides))


def _payload_of(token: str) -> dict[str, Any]:
    segment = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


EPOCH_NAMES = (
    "tv",
    "sepoch",
    "token_version",
    "version",
    "epoch",
    "security_epoch",
    "service_epoch",
    "service_account_epoch",
    "sa_epoch",
    "account_epoch",
    "user_token_version",
)


# ---------------------------------------------------------------------------
# Mock AAM provider
# ---------------------------------------------------------------------------


class Provider:
    def __init__(self) -> None:
        self.jwks_payload: Any = {"keys": [JWK1]}
        self.jwks_calls = 0
        self.jwks_error: str | None = None
        self.jwks_status = 200
        self.jwks_body: bytes | None = None
        self.introspect_calls = 0
        self.introspect_error: str | None = None
        self.introspect_status = 200
        self.introspect_body: bytes | None = None
        self.active: Any = True
        self.omits: set[str] = set()
        self.overrides: dict[str, Any] = {}
        self.last_headers: dict[str, str] = {}
        self.last_form: dict[str, str] = {}
        self.last_token = ""

    @staticmethod
    def _failure(request: httpx.Request, mode: str | None) -> httpx.Response | None:
        if mode == "timeout":
            raise httpx.ReadTimeout("provider timeout", request=request)
        if mode == "connect":
            raise httpx.ConnectError("provider unreachable", request=request)
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" or request.method == "GET"
        if request.url.path == "/.well-known/jwks.json":
            assert request.method == "GET"
            self.jwks_calls += 1
            failure = self._failure(request, self.jwks_error)
            if failure is not None:
                return failure
            if self.jwks_body is not None:
                return httpx.Response(self.jwks_status, content=self.jwks_body)
            return httpx.Response(self.jwks_status, json=self.jwks_payload)

        if request.url.path == "/oauth/introspect":
            assert request.method == "POST"
            self.introspect_calls += 1
            self.last_headers = {key.lower(): value for key, value in request.headers.items()}
            form_values = parse_qs(request.content.decode("utf-8"))
            self.last_form = {key: values[0] for key, values in form_values.items()}
            self.last_token = self.last_form.get("token", "")
            failure = self._failure(request, self.introspect_error)
            if failure is not None:
                return failure
            if self.introspect_body is not None:
                return httpx.Response(self.introspect_status, content=self.introspect_body)
            claims = _payload_of(self.last_token)
            if not self.active:
                return httpx.Response(self.introspect_status, json={"active": False})
            info: dict[str, Any] = {
                "active": True,
                "token_type": "Bearer",
                "iss": claims.get("iss"),
                "sub": claims.get("sub"),
                "aud": claims.get("aud"),
                "client_id": claims.get("client_id", claims.get("azp")),
                "scope": claims.get("scope"),
                "exp": claims.get("exp"),
                "iat": claims.get("iat"),
                "nbf": claims.get("nbf"),
                "jti": claims.get("jti"),
            }
            for name in EPOCH_NAMES:
                if name in claims:
                    info[name] = claims[name]
            for missing in self.omits:
                info.pop(missing, None)
            info = {key: value for key, value in info.items() if value is not None}
            info.update(self.overrides)
            info = {key: value for key, value in info.items() if value is not OMIT}
            return httpx.Response(self.introspect_status, json=info)

        raise AssertionError(f"unexpected provider request: {request.url}")


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def clock() -> dict[str, float]:
    return {"now": float(NOW)}


def _make_verifier(provider: Provider, clock: dict[str, float], **overrides: Any) -> ServiceTokenVerifier:
    params: dict[str, Any] = {
        "issuer": ISSUER,
        "jwks_url": JWKS_URL,
        "introspect_url": INTROSPECT_URL,
        "client_id": RP_CLIENT_ID,
        "client_secret": RP_CLIENT_SECRET,
        "clock": lambda: clock["now"],
        "transport": httpx.MockTransport(provider.handler),
    }
    params.update(overrides)
    return ServiceTokenVerifier(**params)


@pytest.fixture
def verifier(provider: Provider, clock: dict[str, float]) -> ServiceTokenVerifier:
    return _make_verifier(provider, clock)


def _verify(verifier: ServiceTokenVerifier, token: str, **kwargs: Any) -> ServicePrincipal:
    return verifier.verify(
        token,
        expected_audience=kwargs.pop("expected_audience", TARGET_AUDIENCE),
        required_scope=kwargs.pop("required_scope", "itsm:read"),
        **kwargs,
    )


def _clear_service_config(monkeypatch: pytest.MonkeyPatch) -> None:
    env_names = (
        "OPS_AAM_ISSUER",
        "OPS_AAM_JWKS_URL",
        "OPS_AAM_CLIENT_ID",
        "OPS_AAM_CLIENT_SECRET",
        "OPS_AAM_INTROSPECT_URL",
        "OPS_AAM_TOKEN_AUTH_METHOD",
        "OPS_AAM_HTTP_TIMEOUT",
        "OPS_AAM_SERVICE_ALLOWED_ISSUER",
        "OPS_AAM_SERVICE_INTROSPECT_URL",
        "OPS_AAM_SERVICE_CLIENT_ID",
        "OPS_AAM_SERVICE_CLIENT_SECRET",
        "OPS_AAM_SERVICE_INTROSPECT_AUTH_METHOD",
        "OPS_AAM_SERVICE_TOKEN_LEEWAY",
        "OPS_AAM_SERVICE_JWKS_TTL",
        "OPS_AAM_SERVICE_TOKEN_TIMEOUT",
    )
    for name in env_names:
        monkeypatch.delenv(name, raising=False)
    for attr in (
        "AAM_ISSUER",
        "AAM_JWKS_URL",
        "AAM_CLIENT_ID",
        "AAM_CLIENT_SECRET",
        "AAM_INTROSPECT_URL",
        "AAM_TOKEN_AUTH_METHOD",
        "AAM_HTTP_TIMEOUT",
        "AAM_SERVICE_ALLOWED_ISSUER",
        "AAM_SERVICE_INTROSPECT_URL",
        "AAM_SERVICE_CLIENT_ID",
        "AAM_SERVICE_CLIENT_SECRET",
        "AAM_SERVICE_INTROSPECT_AUTH_METHOD",
        "AAM_SERVICE_TOKEN_LEEWAY",
        "AAM_SERVICE_JWKS_TTL",
        "AAM_SERVICE_TOKEN_TIMEOUT",
    ):
        monkeypatch.setattr(settings, attr, "", raising=False)


# ---------------------------------------------------------------------------
# Happy path / principal / per-request introspection
# ---------------------------------------------------------------------------


def test_valid_token_returns_principal_and_introspects_every_request(
    provider: Provider, verifier: ServiceTokenVerifier
):
    raw = _token()
    principal = _verify(verifier, raw)

    assert isinstance(principal, ServicePrincipal)
    assert principal.client_id == CALLER_CLIENT_ID
    assert principal.service_account_id == SUBJECT
    assert principal.subject == SUBJECT
    assert principal.audience == (TARGET_AUDIENCE,)
    assert principal.scopes == frozenset({"itsm:read", "itsm:write"})
    assert principal.exp == NOW + 120
    assert principal.iss == ISSUER
    assert principal.token_version == 3
    assert principal.jti == "jti-001"
    assert principal.raw_claims["sub"] == SUBJECT

    assert provider.jwks_calls == 1
    assert provider.introspect_calls == 1
    assert provider.last_form["token"] == raw
    assert provider.last_form["token_type_hint"] == "access_token"
    basic = provider.last_headers["authorization"]
    assert basic.startswith("Basic ")
    decoded = base64.b64decode(basic.split(" ", 1)[1]).decode()
    assert decoded == f"{RP_CLIENT_ID}:{RP_CLIENT_SECRET}"
    assert "client_secret" not in provider.last_form

    # JWKS cache hit, but introspection is authoritative and called again on request #2.
    second = _verify(verifier, raw)
    assert second == principal
    assert provider.jwks_calls == 1
    assert provider.introspect_calls == 2


def test_scope_list_and_audience_list_forms_accepted(
    provider: Provider, verifier: ServiceTokenVerifier
):
    raw = _sign(
        KEY1,
        _claims(aud=[CALLER_CLIENT_ID, TARGET_AUDIENCE], scope=["itsm:read", "itsm:write", "itsm:read"]),
    )
    principal = _verify(verifier, raw, required_scope="itsm:write")
    assert principal.audience == (CALLER_CLIENT_ID, TARGET_AUDIENCE)
    assert principal.scopes == frozenset({"itsm:read", "itsm:write"})

    provider.overrides = {"aud": [TARGET_AUDIENCE, CALLER_CLIENT_ID], "scope": ["itsm:write", "itsm:read"]}
    principal2 = _verify(verifier, raw, required_scope="itsm:write")
    assert principal2.scopes == frozenset({"itsm:read", "itsm:write"})


def test_introspection_available_fields_only(provider: Provider, verifier: ServiceTokenVerifier):
    provider.omits = {"iss", "aud", "scope", "exp", "iat", "jti", "client_id", "nbf", "token_type"}
    principal = _verify(verifier, _token())
    assert principal.subject == SUBJECT


def test_client_secret_post_introspection_auth(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock, introspection_auth_method="client_secret_post")
    _verify(verifier, _token())
    assert provider.last_form["client_id"] == RP_CLIENT_ID
    assert provider.last_form["client_secret"] == RP_CLIENT_SECRET
    assert "authorization" not in provider.last_headers


def test_azp_alias_and_explicit_service_account_id(provider: Provider, verifier: ServiceTokenVerifier):
    raw = _token(client_id=OMIT, azp=CALLER_CLIENT_ID, service_account_id="sa-explicit-42")
    principal = _verify(verifier, raw)
    assert principal.client_id == CALLER_CLIENT_ID
    assert principal.service_account_id == "sa-explicit-42"
    assert principal.subject == SUBJECT

    conflict = _token(azp="some-other-client")
    with pytest.raises(AuthenticationError):
        _verify(verifier, conflict)


def test_bearer_header_parsing(verifier: ServiceTokenVerifier):
    raw = _token()
    assert verifier.verify_authorization_header(
        f"bearer {raw}", expected_audience=TARGET_AUDIENCE, required_scope="itsm:read"
    ).subject == SUBJECT
    for bad in (None, "", "   ", "Basic abc", "Bearer", "Bearer ", f"Bearer {raw} extra", "Token xyz"):
        with pytest.raises(AuthenticationError) as excinfo:
            verifier.verify_authorization_header(
                bad, expected_audience=TARGET_AUDIENCE, required_scope="itsm:read"
            )
        assert excinfo.value.status_code == 401
        if bad and raw in bad and bad != f"bearer {raw}":
            assert raw not in str(excinfo.value)


# ---------------------------------------------------------------------------
# Audience / scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "audience",
    [
        "bank-other-service-hub",
        CALLER_CLIENT_ID,  # caller's own client_id must never satisfy the target audience
        [CALLER_CLIENT_ID],
        [CALLER_CLIENT_ID, "bank-other-service-hub"],
        [],
        ["", TARGET_AUDIENCE],
        [TARGET_AUDIENCE, 7],
        {"aud": TARGET_AUDIENCE},
        None,
        OMIT,
    ],
)
def test_audience_must_explicitly_name_target_host(
    provider: Provider, verifier: ServiceTokenVerifier, audience: Any
):
    raw = _token(aud=audience)
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, raw)
    assert excinfo.value.status_code == 401
    # Local audience rejection happens before spending an introspection call.
    assert provider.introspect_calls == 0


def test_expected_audience_is_exact_not_substring(provider: Provider, verifier: ServiceTokenVerifier):
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(aud=[f"{TARGET_AUDIENCE}-staging"]))
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(aud=TARGET_AUDIENCE), expected_audience="bank-itsm")


def test_missing_required_scope_is_403_after_introspection(provider: Provider, verifier: ServiceTokenVerifier):
    with pytest.raises(ScopeDenied) as excinfo:
        _verify(verifier, _token(scope="itsm:write"), required_scope="itsm:read")
    assert excinfo.value.status_code == 403
    # A scope downgrade is still checked against live introspection first.
    assert provider.introspect_calls == 1
    assert "itsm:read" not in str(excinfo.value)


@pytest.mark.parametrize(
    "scope,expected",
    [
        ("", ScopeDenied),
        ("itsm", ScopeDenied),
        ("itsm:readx", ScopeDenied),
        ("itsm:read.write", ScopeDenied),
        (["itsm:read", "x y"], AuthenticationError),
        ([1], AuthenticationError),
        ({"read": True}, AuthenticationError),
        (7, AuthenticationError),
        (True, AuthenticationError),
        (None, AuthenticationError),
    ],
)
def test_scope_shape_and_membership(
    provider: Provider, verifier: ServiceTokenVerifier, scope: Any, expected: type[ServiceTokenError]
):
    raw = _token(scope=scope)
    with pytest.raises(expected):
        _verify(verifier, raw, required_scope="itsm:read")


def test_required_scope_is_exact(provider: Provider, verifier: ServiceTokenVerifier):
    with pytest.raises(ScopeDenied):
        _verify(verifier, _token(scope="itsm:read:*"), required_scope="itsm:read")
    with pytest.raises(ScopeDenied):
        _verify(verifier, _token(scope="itsm:admin"), required_scope="itsm:write")


# ---------------------------------------------------------------------------
# Time / issuer / numeric claim validation
# ---------------------------------------------------------------------------


def test_exp_boundary_and_configurable_leeway(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock)
    for exp in (NOW, NOW - 1, NOW - 5):
        with pytest.raises(AuthenticationError):
            _verify(verifier, _token(exp=exp))
    # Token still valid right before exp.
    assert _verify(verifier, _token(exp=NOW + 1)).subject == SUBJECT

    leeway_verifier = _make_verifier(provider, clock, leeway=30)
    assert _verify(leeway_verifier, _token(exp=NOW - 20, iat=NOW - 100, nbf=NOW - 100)).subject == SUBJECT
    for exp in (NOW - 30, NOW - 31):
        with pytest.raises(AuthenticationError):
            _verify(leeway_verifier, _token(exp=exp, iat=NOW - 100, nbf=NOW - 100))


def test_clock_advance_expires_token(provider: Provider, clock: dict[str, float], verifier: ServiceTokenVerifier):
    raw = _token(exp=NOW + 60)
    assert _verify(verifier, raw).subject == SUBJECT
    clock["now"] = float(NOW + 60)
    with pytest.raises(AuthenticationError):
        _verify(verifier, raw)


def test_nbf_and_iat_window(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock)
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(nbf=NOW + 1))
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(iat=NOW + 1))
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(exp=NOW - 20, iat=NOW - 10))

    leeway_verifier = _make_verifier(provider, clock, leeway=60)
    assert _verify(leeway_verifier, _token(nbf=NOW + 30, exp=NOW + 200)).subject == SUBJECT
    assert _verify(leeway_verifier, _token(iat=NOW + 30, exp=NOW + 200)).subject == SUBJECT


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": str(NOW + 120)},
        {"exp": float(NOW + 120)},
        {"exp": True},
        {"exp": OMIT},
        {"iat": OMIT},
        {"iat": str(NOW - 10)},
        {"nbf": str(NOW - 10)},
        {"nbf": True},
        {"exp": NOW - 1_000_000, "iat": NOW - 10},  # exp <= iat
        {"nbf": NOW + 500, "exp": NOW + 120},  # nbf > exp
        {"exp": -5, "iat": -10},
        {"iat": -10},
        {"sub": 123},
        {"sub": ""},
        {"sub": "has space"},
        {"iss": ["https://aam.test"]},
        {"iss": OMIT},
        {"jti": OMIT},
        {"jti": 42},
        {"client_id": 42},
        {"client_id": OMIT},  # neither client_id nor azp
        {"service_account_id": 99},
        {"aud": 123},
        {"aud": ["ok", 123]},
        {"jti": "x" * 600},
        {"scope": {"itsm:read": 1}},
        {"cnf": {"jkt": "thumb"}},
        {"act": {"sub": "delegated"}},
    ],
)
def test_malformed_or_unsupported_claims_rejected(
    provider: Provider, verifier: ServiceTokenVerifier, overrides: dict[str, Any]
):
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token(**overrides), required_scope="itsm:read")
    assert excinfo.value.status_code == 401


def test_issuer_must_match_configured_value(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock)
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(iss="https://evil.example"))
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(iss=f"{ISSUER}/extra"))
    # Trailing slash normalization mirrors settings.AAM_ISSUER.
    assert _verify(verifier, _token(iss=f"{ISSUER}/")).iss == f"{ISSUER}/"
    # Wrong scheme/port is a different issuer.
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(iss="http://aam.test"))

    alt = "https://aam-v37.test"
    alt_verifier = _make_verifier(
        provider,
        clock,
        issuer=ISSUER,
        allowed_issuer=alt,
        jwks_url=f"{alt}/.well-known/jwks.json",
        introspect_url=f"{alt}/oauth/introspect",
    )
    assert _verify(alt_verifier, _token(iss=alt)).iss == alt
    with pytest.raises(AuthenticationError):
        _verify(alt_verifier, _token(iss=ISSUER))


# ---------------------------------------------------------------------------
# Algorithm confusion / signature tampering / malformed JWT
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header_kwargs",
    [
        {"alg": "none"},
        {"alg": "None"},
        {"alg": ""},
        {"alg": "RS256", "typ": None},
        {"alg": "RS256", "typ": "id_token"},
        {"alg": "RS256", "typ": "JWT", "kid": ""},
        {"alg": "RS256", "typ": "JWT", "kid": "bad kid"},
        {"alg": "RS256", "typ": "JWT", "extra_header": {"jku": "https://evil.test/jwks"}},
        {"alg": "RS256", "typ": "JWT", "extra_header": {"x5u": "https://evil.test/cert"}},
        {"alg": "RS256", "typ": "JWT", "extra_header": {"jwk": JWK1}},
        {"alg": "RS256", "typ": "JWT", "extra_header": {"crit": ["exp"]}},
        {"alg": "RS256", "typ": "JWT", "extra_header": {"cty": "JWT"}},
        {"alg": "rs256", "typ": "JWT"},
    ],
)
def test_rejected_headers(provider: Provider, verifier: ServiceTokenVerifier, header_kwargs: dict[str, Any]):
    kwargs = dict(header_kwargs)
    alg = kwargs.pop("alg", "RS256")
    raw = _sign(KEY1, _claims(), alg=alg, **kwargs)
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, raw)
    assert excinfo.value.status_code == 401
    assert provider.jwks_calls == 0  # rejected before any key lookup


def test_hs256_none_and_hmac_with_public_key_confusion(provider: Provider, verifier: ServiceTokenVerifier):
    claims = _claims()
    for token in (
        _sign(KEY1, claims, alg="HS256"),
        _sign(KEY1, claims, alg="none"),
        _sign(KEY1, claims, alg="HS384"),
        _sign(KEY1, claims, alg="RS512"),
    ):
        with pytest.raises(AuthenticationError) as excinfo:
            _verify(verifier, token)
        assert excinfo.value.status_code == 401
    # "none" token with a non-empty signature segment is also rejected.
    stripped = _sign(KEY1, claims, alg="none")
    with pytest.raises(AuthenticationError):
        _verify(verifier, stripped + "AAAA")
    assert provider.jwks_calls == 0


def test_tampered_payload_signature_and_wrong_key(provider: Provider, verifier: ServiceTokenVerifier):
    good = _token()
    h_b64, p_b64, s_b64 = good.split(".")
    replacement = _claims(scope="itsm:read itsm:write itsm:admin")
    forged_payload = _b64url(json.dumps(replacement, separators=(",", ":")).encode())
    with pytest.raises(AuthenticationError):
        _verify(verifier, f"{h_b64}.{forged_payload}.{s_b64}")

    flipped = s_b64[:-2] + ("AA" if not s_b64.endswith("AA") else "BB")
    with pytest.raises(AuthenticationError):
        _verify(verifier, f"{h_b64}.{p_b64}.{flipped}")

    with pytest.raises(AuthenticationError):
        _verify(verifier, good[:-4] + "AAAA")

    # Signed by KEY2 but claiming kid of KEY1 -> unknown kid triggers refresh, signature fails.
    wrong_key = _sign(KEY2, _claims(), kid=KID1)
    with pytest.raises(AuthenticationError):
        _verify(verifier, wrong_key)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "abc",
        "a.b",
        "a.b.c.d",
        "..",
        "a..c",
        "!!!.abc.def",
        "a.b.c",
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0",  # missing signature part
        "A" * 20_000 + ".b.c",
    ],
)
def test_malformed_compact_jwt_rejected(provider: Provider, verifier: ServiceTokenVerifier, raw: str):
    with pytest.raises(AuthenticationError):
        _verify(verifier, raw)


def test_malformed_json_header_payload_and_duplicate_keys(provider: Provider, verifier: ServiceTokenVerifier):
    # Valid signature over a payload containing duplicate JSON keys.
    dup_payload = '{"iss":"https://aam.test","iss":"https://aam.test","sub":"sa-itsm-agent"}'
    with pytest.raises(AuthenticationError):
        _verify(verifier, _sign(KEY1, _claims(), raw_payload=dup_payload))

    dup_header = '{"alg":"RS256","typ":"JWT","kid":"a1","kid":"a2"}'
    with pytest.raises(AuthenticationError):
        _verify(verifier, _sign(KEY1, _claims(), raw_header=dup_header))

    non_object_payload = _b64url(json.dumps(["not", "an", "object"]).encode())
    with pytest.raises(AuthenticationError):
        _verify(verifier, _sign(KEY1, _claims(), raw_payload=non_object_payload))

    with pytest.raises(AuthenticationError):
        _verify(verifier, _sign(KEY1, _claims(), raw_header=_b64url(b"not-json")))


# ---------------------------------------------------------------------------
# JWKS caching / unknown kid forced refresh / rotation
# ---------------------------------------------------------------------------


def test_unknown_kid_forces_one_refresh_and_then_accepts_rotated_key(
    provider: Provider, clock: dict[str, float]
):
    verifier = _make_verifier(provider, clock)
    assert _verify(verifier, _token()).subject == SUBJECT
    assert provider.jwks_calls == 1

    provider.jwks_payload = {"keys": [JWK1, JWK2]}
    new_token = _sign(KEY2, _claims(jti="jti-002"), kid=KID2)
    assert _verify(verifier, new_token).jti == "jti-002"
    assert provider.jwks_calls == 2  # exactly one forced refresh for the unknown kid
    assert provider.introspect_calls == 2

    assert _verify(verifier, new_token).jti == "jti-002"
    assert provider.jwks_calls == 2  # refreshed cache now contains KID2
    assert provider.introspect_calls == 3


def test_unknown_kid_still_unknown_is_401_after_one_forced_refresh(
    provider: Provider, clock: dict[str, float]
):
    verifier = _make_verifier(provider, clock)
    provider.jwks_payload = {"keys": [JWK1, JWK2]}
    unknown = _sign(KEY1, _claims(), kid="aam-rsa-not-present")
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, unknown)
    assert excinfo.value.status_code == 401
    # Initial fetch + exactly one force refresh within the same request.
    assert provider.jwks_calls == 2
    assert provider.introspect_calls == 0

    with pytest.raises(AuthenticationError):
        _verify(verifier, unknown)
    assert provider.jwks_calls == 3  # one more forced refresh for the next request


def test_force_refresh_failure_is_503_fail_closed(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock)
    assert _verify(verifier, _token()).subject == SUBJECT
    provider.jwks_error = "timeout"
    unknown = _sign(KEY1, _claims(), kid="aam-rsa-not-present")
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, unknown)
    assert excinfo.value.status_code == 503
    assert provider.jwks_calls == 2


def test_jwks_cache_ttl_uses_injected_clock(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock, jwks_cache_ttl=100)
    assert _verify(verifier, _token()).subject == SUBJECT
    assert provider.jwks_calls == 1

    clock["now"] = NOW + 99.0
    assert _verify(verifier, _token()).subject == SUBJECT
    assert provider.jwks_calls == 1

    clock["now"] = NOW + 101.0
    assert _verify(verifier, _token()).subject == SUBJECT
    assert provider.jwks_calls == 2


def test_jwks_ttl_zero_disables_cache(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock, jwks_cache_ttl=0)
    _verify(verifier, _token())
    _verify(verifier, _token())
    assert provider.jwks_calls == 2
    assert provider.introspect_calls == 2


def test_expired_jwks_cache_not_served_when_refresh_fails(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock, jwks_cache_ttl=10)
    _verify(verifier, _token())
    clock["now"] = NOW + 11.0
    provider.jwks_error = "connect"
    with pytest.raises(DependencyUnavailable):
        _verify(verifier, _token(iat=NOW + 20 - 10, exp=NOW + 200))
    assert provider.jwks_calls == 2
    assert provider.introspect_calls == 1


def test_jwks_rotation_accepts_old_and_new_keys(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(provider, clock)
    old_token = _token()
    provider.jwks_payload = {"keys": [JWK1, JWK2]}
    new_token = _sign(KEY2, _claims(jti="jti-002"), kid=KID2)
    assert _verify(verifier, new_token).jti == "jti-002"
    assert _verify(verifier, old_token).jti == "jti-001"
    assert _verify(verifier, new_token).jti == "jti-002"


# ---------------------------------------------------------------------------
# Introspection: revocation, contradictions, fail-closed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("active", [False, None])
def test_introspection_inactive_is_401(provider: Provider, verifier: ServiceTokenVerifier, active: Any):
    provider.active = active
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 401
    assert provider.introspect_calls == 1


def test_introspection_missing_active_is_401(provider: Provider, verifier: ServiceTokenVerifier):
    provider.omits = {"active"}
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 401


@pytest.mark.parametrize("active", ["true", "yes", 1, 0, [], {}])
def test_introspection_non_bool_active_is_503(provider: Provider, verifier: ServiceTokenVerifier, active: Any):
    provider.overrides = {"active": active}
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 503


def test_revocation_is_seen_on_the_very_next_request(provider: Provider, verifier: ServiceTokenVerifier):
    raw = _token()
    assert _verify(verifier, raw).subject == SUBJECT
    assert provider.introspect_calls == 1
    provider.active = False
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, raw)
    assert excinfo.value.status_code == 401
    assert provider.introspect_calls == 2
    # Revocation is sticky while the provider says inactive.
    with pytest.raises(AuthenticationError):
        _verify(verifier, raw)
    assert provider.introspect_calls == 3


@pytest.mark.parametrize(
    "override",
    [
        {"sub": "sa-other"},
        {"iss": "https://evil.test"},
        {"client_id": TARGET_AUDIENCE},  # legacy AAM behaviour: client_id mirrors aud
        {"client_id": "other-rp"},
        {"aud": [TARGET_AUDIENCE, "bank-other-service-hub"]},
        {"aud": CALLER_CLIENT_ID},
        {"aud": f"{TARGET_AUDIENCE}/other"},
        {"exp": NOW + 121},
        {"exp": NOW - 1},
        {"iat": NOW - 11},
        {"jti": "jti-other"},
        {"token_type": "MAC"},
        {"scope": "itsm:read"},
        {"scope": "itsm:write"},
        {"scope": []},
    ],
)
def test_introspection_echo_contradictions_are_401(
    provider: Provider, verifier: ServiceTokenVerifier, override: dict[str, Any]
):
    provider.overrides = override
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token(), required_scope="itsm:read")
    assert excinfo.value.status_code == 401


@pytest.mark.parametrize(
    "override",
    [
        {"sub": 123},
        {"iss": 123},
        {"client_id": ["x"]},
        {"aud": 123},
        {"aud": []},
        {"aud": [TARGET_AUDIENCE, 5]},
        {"scope": 123},
        {"scope": ["itsm:read", 3]},
        {"scope": "itsm:read  itsm:write"},
        {"exp": str(NOW + 120)},
        {"exp": True},
        {"iat": "x"},
        {"nbf": "x"},
        {"jti": 5},
        {"token_type": 1},
    ],
)
def test_introspection_malformed_echo_is_503(
    provider: Provider, verifier: ServiceTokenVerifier, override: dict[str, Any]
):
    provider.overrides = override
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 503


def test_introspection_scope_may_be_list_or_missing(provider: Provider, verifier: ServiceTokenVerifier):
    provider.overrides = {"scope": ["itsm:read", "itsm:write", "itsm:extra"]}
    assert _verify(verifier, _token()).scopes == frozenset({"itsm:read", "itsm:write"})
    provider.omits = {"scope"}
    assert _verify(verifier, _token()).subject == SUBJECT


# ---------------------------------------------------------------------------
# Epoch / version semantics
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "epoch_claims",
    [
        {"tv": 3},
        {"sepoch": 3},
        {"token_version": 3},
        {"version": 3},
        {"epoch": 3},
        {"service_account_epoch": 3},
        {"tv": 3, "sepoch": 3, "version": 3},
        {"tv": 0},
    ],
)
def test_epoch_alias_echoed_matching_accepted(
    provider: Provider, verifier: ServiceTokenVerifier, epoch_claims: dict[str, Any]
):
    merged: dict[str, Any] = {"tv": OMIT}
    merged.update(epoch_claims)
    claims = _claims(**merged)
    principal = _verify(verifier, _sign(KEY1, claims))
    assert principal.token_version == list(epoch_claims.values())[0]


@pytest.mark.parametrize(
    "token_overrides,provider_overrides,expected",
    [
        ({}, {"tv": 2}, AuthenticationError),
        ({}, {"tv": "3"}, DependencyUnavailable),
        ({}, {"tv": True}, DependencyUnavailable),
        ({}, {"tv": -1}, DependencyUnavailable),
        ({}, {"tv": 3.0}, DependencyUnavailable),
        ({}, {"sepoch": 4}, DependencyUnavailable),
        ({"sepoch": 7, "tv": OMIT}, {"sepoch": 6}, AuthenticationError),
        ({}, {"unknown_epoch": 3}, DependencyUnavailable),
        ({"tv": OMIT}, {"tv": 3}, AuthenticationError),
        ({"tv": OMIT}, {"sepoch": 0}, AuthenticationError),
    ],
)
def test_epoch_mismatch_or_unknown_format_rejected(
    provider: Provider,
    verifier: ServiceTokenVerifier,
    token_overrides: dict[str, Any],
    provider_overrides: dict[str, Any],
    expected: type[ServiceTokenError],
):
    provider.overrides = provider_overrides
    with pytest.raises(expected) as excinfo:
        _verify(verifier, _token(**token_overrides))
    assert excinfo.value.status_code == expected.status_code


def test_token_epoch_not_echoed_by_introspection_is_401(provider: Provider, verifier: ServiceTokenVerifier):
    provider.omits = {"tv"}
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token(tv=3))
    assert excinfo.value.status_code == 401
    # Legacy AAM introspection does not echo tv: this is exactly the fail-closed gap for v37.
    assert provider.introspect_calls == 1


def test_token_without_epoch_claim_and_introspection_without_epoch_passes(
    provider: Provider, verifier: ServiceTokenVerifier
):
    raw = _token(tv=OMIT)
    principal = _verify(verifier, raw)
    assert principal.token_version is None


@pytest.mark.parametrize(
    "token_overrides",
    [
        {"tv": "3"},
        {"tv": True},
        {"tv": -1},
        {"tv": 3.5},
        {"tv": [3]},
        {"tv": 3, "sepoch": 4},
        {"tv": 3, "version": 4},
        {"custom_epoch": 3},
        {"token_ver": 3},
        {"auth_version": 3},
    ],
)
def test_malformed_or_ambiguous_token_epoch_rejected(
    provider: Provider, verifier: ServiceTokenVerifier, token_overrides: dict[str, Any]
):
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, _token(**token_overrides))
    assert excinfo.value.status_code == 401
    assert provider.introspect_calls == 0


# ---------------------------------------------------------------------------
# Provider outages / malformed responses -> 503 fail-closed
# ---------------------------------------------------------------------------


def test_custom_jwks_and_introspect_urls_are_used(provider: Provider, clock: dict[str, float]):
    verifier = _make_verifier(
        provider, clock, jwks_url=f"{ISSUER}/custom/keys", introspect_url=f"{ISSUER}/custom/introspect"
    )
    with pytest.raises(DependencyUnavailable):
        _verify(verifier, _token())
    assert provider.jwks_calls == 0  # unknown path is not silently served by the defaults


JWKS_BAD_MODES = (
    "timeout",
    "connect",
    "status500",
    "status404",
    "status302",
    "invalid_json",
    "json_list",
    "json_string",
    "empty_object",
    "keys_empty",
    "keys_not_list",
    "entry_not_dict",
    "rsa_without_kid",
    "rsa_malformed_n",
    "rsa_bad_e",
    "rsa_weak_1024",
    "duplicate_kid",
    "only_enc_key",
    "only_ec_key",
)


def _configure_bad_jwks(provider: Provider, mode: str) -> None:
    if mode in {"timeout", "connect"}:
        provider.jwks_error = mode
    elif mode.startswith("status"):
        provider.jwks_status = int(mode.removeprefix("status"))
    elif mode == "invalid_json":
        provider.jwks_body = b"{not valid json"
    elif mode == "json_list":
        provider.jwks_payload = [JWK1]
    elif mode == "json_string":
        provider.jwks_payload = "hello"
    elif mode == "empty_object":
        provider.jwks_payload = {}
    elif mode == "keys_empty":
        provider.jwks_payload = {"keys": []}
    elif mode == "keys_not_list":
        provider.jwks_payload = {"keys": {"kid": KID1}}
    elif mode == "entry_not_dict":
        provider.jwks_payload = {"keys": [JWK1, "not-a-jwk"]}
    elif mode == "rsa_without_kid":
        provider.jwks_payload = {"keys": [{k: v for k, v in JWK1.items() if k != "kid"}]}
    elif mode == "rsa_malformed_n":
        provider.jwks_payload = {"keys": [{**JWK1, "n": "!!!not-base64!!!"}]}
    elif mode == "rsa_bad_e":
        provider.jwks_payload = {"keys": [{**JWK1, "e": _int_b64url(2)}]}
    elif mode == "rsa_weak_1024":
        weak = _new_key_weak()
        provider.jwks_payload = {"keys": [_public_jwk(weak, KID1)]}
    elif mode == "duplicate_kid":
        provider.jwks_payload = {"keys": [JWK1, JWK2 | {"kid": KID1}]}
    elif mode == "only_enc_key":
        provider.jwks_payload = {"keys": [{**JWK1, "use": "enc"}]}
    elif mode == "only_ec_key":
        provider.jwks_payload = {"keys": [{"kty": "EC", "crv": "P-256", "kid": KID1, "x": "abc", "y": "def"}]}
    else:
        raise AssertionError(mode)


def _new_key_weak() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=1024)


@pytest.mark.parametrize("mode", JWKS_BAD_MODES)
def test_jwks_failures_are_503_and_not_cached(
    provider: Provider, clock: dict[str, float], mode: str
):
    _configure_bad_jwks(provider, mode)
    verifier = _make_verifier(provider, clock)
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail in {
        "service_token_dependency_unavailable",
        "service_token_jwks_invalid",
    }
    assert provider.introspect_calls == 0
    # Recovery: the failure was not cached and a later request succeeds.
    provider.jwks_error = None
    provider.jwks_status = 200
    provider.jwks_body = None
    provider.jwks_payload = {"keys": [JWK1]}
    assert _verify(verifier, _token()).subject == SUBJECT


INTROSPECT_BAD_MODES = (
    "timeout",
    "connect",
    "status500",
    "status401",
    "status400",
    "status204",
    "status302",
    "invalid_json",
    "json_list",
    "json_string",
)


@pytest.mark.parametrize("mode", INTROSPECT_BAD_MODES)
def test_introspection_failures_are_503_and_not_cached(
    provider: Provider, verifier: ServiceTokenVerifier, mode: str
):
    if mode in {"timeout", "connect"}:
        provider.introspect_error = mode
    elif mode.startswith("status"):
        provider.introspect_status = int(mode.removeprefix("status"))
    elif mode == "invalid_json":
        provider.introspect_body = b"<html>gateway error</html>"
    elif mode == "json_list":
        provider.introspect_body = json.dumps([{"active": True}]).encode()
    elif mode == "json_string":
        provider.introspect_body = b'"active"'
    else:
        raise AssertionError(mode)
    raw = _token()
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, raw)
    assert excinfo.value.status_code == 503
    assert raw not in str(excinfo.value)
    assert RP_CLIENT_SECRET not in str(excinfo.value)
    assert provider.introspect_calls == 1
    # Recovery on the next request; introspection result was never cached.
    provider.introspect_error = None
    provider.introspect_status = 200
    provider.introspect_body = None
    assert _verify(verifier, raw).subject == SUBJECT
    assert provider.introspect_calls == 2


# ---------------------------------------------------------------------------
# Configuration: dynamic env/settings, unconfigured -> 503
# ---------------------------------------------------------------------------


def test_verifier_reads_env_dynamically_per_request(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch
):
    _clear_service_config(monkeypatch)
    verifier = ServiceTokenVerifier(
        clock=lambda: clock["now"], transport=httpx.MockTransport(provider.handler)
    )
    raw = _token()
    # Unconfigured -> 503.
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, raw)
    assert excinfo.value.detail == "service_token_unconfigured"
    assert provider.jwks_calls == 0

    monkeypatch.setenv("OPS_AAM_ISSUER", ISSUER)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_SECRET", RP_CLIENT_SECRET)
    # JWKS/introspect URLs derive from issuer when not set explicitly.
    assert _verify(verifier, raw).subject == SUBJECT
    assert provider.jwks_calls == 1
    assert provider.introspect_calls == 1
    decoded = base64.b64decode(provider.last_headers["authorization"].split(" ", 1)[1]).decode()
    assert decoded == f"{RP_CLIENT_ID}:{RP_CLIENT_SECRET}"

    # Service-specific credentials take precedence over generic AAM client credentials.
    monkeypatch.setenv("OPS_AAM_CLIENT_ID", "generic-client")
    monkeypatch.setenv("OPS_AAM_CLIENT_SECRET", "generic-secret")
    assert _verify(verifier, raw).subject == SUBJECT
    decoded = base64.b64decode(provider.last_headers["authorization"].split(" ", 1)[1]).decode()
    assert decoded == f"{RP_CLIENT_ID}:{RP_CLIENT_SECRET}"


def test_verifier_falls_back_to_generic_aam_client_and_settings(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch
):
    _clear_service_config(monkeypatch)
    verifier = ServiceTokenVerifier(
        clock=lambda: clock["now"], transport=httpx.MockTransport(provider.handler)
    )
    monkeypatch.setenv("OPS_AAM_ISSUER", ISSUER)
    monkeypatch.setenv("OPS_AAM_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setenv("OPS_AAM_CLIENT_SECRET", RP_CLIENT_SECRET)
    assert _verify(verifier, _token()).subject == SUBJECT

    # settings fallback (no env): AAM_ISSUER + AAM_JWKS_URL + generic AAM client credentials.
    for name in ("OPS_AAM_ISSUER", "OPS_AAM_CLIENT_ID", "OPS_AAM_CLIENT_SECRET"):
        monkeypatch.delenv(name)
    monkeypatch.setattr(settings, "AAM_ISSUER", ISSUER)
    monkeypatch.setattr(settings, "AAM_JWKS_URL", JWKS_URL)
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", RP_CLIENT_SECRET)
    monkeypatch.setattr(settings, "AAM_TOKEN_AUTH_METHOD", "client_secret_basic")
    assert _verify(verifier, _token()).subject == SUBJECT


def test_env_overrides_take_effect_for_urls_and_leeway(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch
):
    _clear_service_config(monkeypatch)
    monkeypatch.setenv("OPS_AAM_ISSUER", ISSUER)
    monkeypatch.setenv("OPS_AAM_JWKS_URL", JWKS_URL)
    monkeypatch.setenv("OPS_AAM_SERVICE_INTROSPECT_URL", INTROSPECT_URL)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_SECRET", RP_CLIENT_SECRET)
    monkeypatch.setenv("OPS_AAM_SERVICE_INTROSPECT_AUTH_METHOD", "client_secret_post")
    monkeypatch.setenv("OPS_AAM_SERVICE_TOKEN_LEEWAY", "30")
    verifier = ServiceTokenVerifier(
        clock=lambda: clock["now"], transport=httpx.MockTransport(provider.handler)
    )
    assert _verify(verifier, _token(exp=NOW - 20, iat=NOW - 100, nbf=NOW - 100)).subject == SUBJECT
    assert provider.last_form["client_id"] == RP_CLIENT_ID
    assert "authorization" not in provider.last_headers


def test_allowed_issuer_from_constructor_and_env(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch
):
    _clear_service_config(monkeypatch)
    alt = "https://aam-v37.test"
    monkeypatch.setenv("OPS_AAM_SERVICE_ALLOWED_ISSUER", alt)
    monkeypatch.setenv("OPS_AAM_ISSUER", ISSUER)
    monkeypatch.setenv("OPS_AAM_JWKS_URL", f"{alt}/.well-known/jwks.json")
    monkeypatch.setenv("OPS_AAM_SERVICE_INTROSPECT_URL", f"{alt}/oauth/introspect")
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_SECRET", RP_CLIENT_SECRET)
    verifier = ServiceTokenVerifier(
        clock=lambda: clock["now"], transport=httpx.MockTransport(provider.handler)
    )
    assert _verify(verifier, _token(iss=alt)).iss == alt
    with pytest.raises(AuthenticationError):
        _verify(verifier, _token(iss=ISSUER))


@pytest.mark.parametrize(
    "env_overrides",
    [
        {"OPS_AAM_ISSUER": "not-a-url"},
        {"OPS_AAM_ISSUER": "ftp://aam.test"},
        {"OPS_AAM_ISSUER": f"{ISSUER}/?x=1"},
        {"OPS_AAM_SERVICE_INTROSPECT_AUTH_METHOD": "private_key_jwt"},
        {"OPS_AAM_SERVICE_TOKEN_LEEWAY": "not-a-number"},
        {"OPS_AAM_SERVICE_TOKEN_LEEWAY": "-1"},
        {"OPS_AAM_SERVICE_TOKEN_LEEWAY": "301"},
        {"OPS_AAM_SERVICE_TOKEN_TIMEOUT": "0"},
        {"OPS_AAM_SERVICE_TOKEN_TIMEOUT": "nan"},
        {"OPS_AAM_SERVICE_JWKS_TTL": "-5"},
        {"OPS_AAM_SERVICE_JWKS_TTL": "inf"},
        {"OPS_AAM_JWKS_URL": "file:///etc/passwd"},
        {"OPS_AAM_SERVICE_INTROSPECT_URL": "not-a-url"},
    ],
)
def test_invalid_or_partial_configuration_is_503_unconfigured(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch, env_overrides: dict[str, str]
):
    _clear_service_config(monkeypatch)
    monkeypatch.setenv("OPS_AAM_ISSUER", ISSUER)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_ID", RP_CLIENT_ID)
    monkeypatch.setenv("OPS_AAM_SERVICE_CLIENT_SECRET", RP_CLIENT_SECRET)
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)
    verifier = ServiceTokenVerifier(
        clock=lambda: clock["now"], transport=httpx.MockTransport(provider.handler)
    )
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == "service_token_unconfigured"
    assert provider.jwks_calls == 0


@pytest.mark.parametrize("missing", ["issuer", "client_id", "client_secret"])
def test_missing_required_configuration_is_503_unconfigured(
    clock: dict[str, float], monkeypatch: pytest.MonkeyPatch, missing: str
):
    _clear_service_config(monkeypatch)
    kwargs: dict[str, Any] = {
        "issuer": ISSUER,
        "client_id": RP_CLIENT_ID,
        "client_secret": RP_CLIENT_SECRET,
        "clock": lambda: clock["now"],
    }
    if missing == "issuer":
        kwargs["issuer"] = ""
    elif missing == "client_id":
        kwargs["client_id"] = ""
    else:
        kwargs["client_secret"] = ""
    verifier = ServiceTokenVerifier(**kwargs)
    with pytest.raises(DependencyUnavailable) as excinfo:
        _verify(verifier, _token())
    assert excinfo.value.status_code == 503
    assert excinfo.value.detail == "service_token_unconfigured"


def test_invalid_programmer_requirements_raise_value_error(verifier: ServiceTokenVerifier):
    for audience, scope in (("", "itsm:read"), ("has space", "itsm:read"), ("ok", ""), ("ok", "two scopes")):
        with pytest.raises(ValueError):
            require_service_token(audience, scope)
        with pytest.raises(ValueError):
            _verify(verifier, _token(), expected_audience=audience, required_scope=scope)


def test_http_client_and_transport_are_mutually_exclusive(clock: dict[str, float]):
    with pytest.raises(ValueError):
        ServiceTokenVerifier(
            issuer=ISSUER,
            client_id="c",
            client_secret="s",
            http_client=httpx.Client(),
            transport=httpx.MockTransport(lambda request: httpx.Response(500)),
        )


# ---------------------------------------------------------------------------
# FastAPI dependency integration
# ---------------------------------------------------------------------------


def _build_app(verifier: ServiceTokenVerifier | None = None) -> FastAPI:
    app = FastAPI()
    verifier_dependency = (
        require_service_token(TARGET_AUDIENCE, "itsm:read", verifier=verifier)
        if verifier is not None
        else require_service_token(TARGET_AUDIENCE, "itsm:read")
    )

    @app.get("/resource")
    def resource(principal: ServicePrincipal = Depends(verifier_dependency)) -> dict[str, Any]:
        return {
            "client_id": principal.client_id,
            "service_account_id": principal.service_account_id,
            "subject": principal.subject,
            "audience": list(principal.audience),
            "scopes": sorted(principal.scopes),
            "exp": principal.exp,
            "iss": principal.iss,
            "token_version": principal.token_version,
            "jti": principal.jti,
        }

    @app.get("/write")
    def write_resource(
        principal: ServicePrincipal = Depends(
            require_service_token(TARGET_AUDIENCE, "itsm:write", verifier=verifier)
            if verifier is not None
            else require_service_token(TARGET_AUDIENCE, "itsm:write")
        ),
    ) -> dict[str, str]:
        return {"service_account_id": principal.service_account_id}

    return app


def test_fastapi_dependency_status_mapping(
    provider: Provider, verifier: ServiceTokenVerifier
):
    client = TestClient(_build_app(verifier))
    raw = _token()

    response = client.get("/resource")
    assert response.status_code == 401
    assert response.json()["detail"] == "service_token_missing"
    assert response.headers["www-authenticate"].startswith("Bearer")

    assert client.get("/resource", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/resource", headers={"Authorization": f"Bearer {raw[:-4]}AAAA"}).status_code == 401
    assert client.get("/resource", headers={"Authorization": f"HS256 {raw}"}).status_code == 401

    # Valid token, insufficient scope -> 403, token not leaked.
    read_only = _token(scope="itsm:write", jti="jti-002")
    forbidden = client.get("/resource", headers={"Authorization": f"Bearer {read_only}"})
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "service_scope_insufficient"
    assert read_only not in forbidden.text
    assert "insufficient_scope" in forbidden.headers["www-authenticate"]
    # /write accepts the write scope; /resource also needs read, so make a both-scoped token.
    assert client.get("/write", headers={"Authorization": f"Bearer {raw}"}).status_code == 200

    ok = client.get("/resource", headers={"Authorization": f"Bearer {raw}"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["client_id"] == CALLER_CLIENT_ID
    assert body["service_account_id"] == SUBJECT
    assert body["subject"] == SUBJECT
    assert body["audience"] == [TARGET_AUDIENCE]
    assert body["scopes"] == ["itsm:read", "itsm:write"]
    assert body["exp"] == NOW + 120
    assert body["iss"] == ISSUER
    assert body["token_version"] == 3
    assert body["jti"] == "jti-001"
    assert raw not in ok.text

    # Wrong audience -> 401.
    wrong_aud = _token(aud=CALLER_CLIENT_ID, jti="jti-003")
    wrong = client.get("/resource", headers={"Authorization": f"Bearer {wrong_aud}"})
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "service_token_invalid_audience"
    assert wrong_aud not in wrong.text

    # Provider outage -> 503 fail closed; recovery -> 200.
    provider.introspect_error = "timeout"
    unavailable = client.get("/resource", headers={"Authorization": f"Bearer {raw}"})
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"] == "service_token_dependency_unavailable"
    assert raw not in unavailable.text
    assert RP_CLIENT_SECRET not in unavailable.text
    provider.introspect_error = None

    # Revoked token -> 401 immediately on the next HTTP request.
    provider.active = False
    revoked = client.get("/resource", headers={"Authorization": f"Bearer {raw}"})
    assert revoked.status_code == 401
    assert revoked.json()["detail"] == "service_token_inactive"
    provider.active = True
    assert client.get("/resource", headers={"Authorization": f"Bearer {raw}"}).status_code == 200

    # JWKS outage unknown kid -> 503.
    provider.jwks_error = "connect"
    rotated = _sign(KEY2, _claims(jti="jti-004"), kid=KID2)
    outage = client.get("/resource", headers={"Authorization": f"Bearer {rotated}"})
    assert outage.status_code == 503
    assert rotated not in outage.text


def test_fastapi_duplicate_authorization_header_rejected(provider: Provider, verifier: ServiceTokenVerifier):
    client = TestClient(_build_app(verifier))
    raw = _token()
    # httpx joins duplicate headers; verify the request adapter guards the raw ASGI scope too.
    request = httpx.Request(
        "GET",
        "http://test/resource",
        headers=[("Authorization", f"Bearer {raw}"), ("Authorization", f"Bearer {raw}")],
    )

    class _FakeRequest:
        headers = request.headers

    with pytest.raises(AuthenticationError):
        verifier.verify_request(
            _FakeRequest(), expected_audience=TARGET_AUDIENCE, required_scope="itsm:read"  # type: ignore[arg-type]
        )
    assert client.get("/resource", headers={"Authorization": f"Bearer {raw}"}).status_code == 200


def test_fastapi_default_dependency_unconfigured_returns_503(monkeypatch: pytest.MonkeyPatch):
    _clear_service_config(monkeypatch)
    default_verifier.clear_jwks_cache()
    client = TestClient(_build_app(None))
    raw = _token()
    response = client.get("/resource", headers={"Authorization": f"Bearer {raw}"})
    assert response.status_code == 503
    assert response.json()["detail"] == "service_token_unconfigured"
    assert raw not in response.text


def test_fastapi_dependency_uses_default_verifier_when_patched(
    provider: Provider, clock: dict[str, float], monkeypatch: pytest.MonkeyPatch
):
    # The closure resolves default_verifier at request time.
    import backend.core.service_tokens as service_tokens

    replacement = _make_verifier(provider, clock)
    monkeypatch.setattr(service_tokens, "default_verifier", replacement)
    client = TestClient(_build_app(None))
    raw = _token()
    assert client.get("/resource", headers={"Authorization": f"Bearer {raw}"}).status_code == 200
    assert clock["now"] == float(NOW)


def test_error_text_never_contains_raw_token_or_client_secret(
    provider: Provider, clock: dict[str, float]
):
    verifier = _make_verifier(provider, clock)
    bad = _token(exp=NOW - 5)
    with pytest.raises(ServiceTokenError) as excinfo:
        _verify(verifier, bad)
    text = f"{excinfo.value!s} {excinfo.value!r}"
    assert bad not in text and RP_CLIENT_SECRET not in text

    raw = _token()
    provider.active = False
    with pytest.raises(AuthenticationError) as excinfo2:
        _verify(verifier, raw)
    text2 = f"{excinfo2.value!s} {excinfo2.value!r}"
    assert raw not in text2 and RP_CLIENT_SECRET not in text2
