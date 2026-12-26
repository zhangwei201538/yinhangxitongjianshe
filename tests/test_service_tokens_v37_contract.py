"""Consumer-side contract for the future v37 service-account issuance shape.

The issuer implemented here is a local fixture (real RSA keys, RS256) that models what a
v37 AAM service-account token is expected to look like:

* ``typ`` is ``at+jwt`` (plain ``JWT`` is also accepted by the verifier);
* ``aud`` explicitly names the target host (e.g. ``bank-itsm-service-hub``), never only the
  calling service account's own ``client_id``;
* short-lived ``exp`` (minutes), ``iat``/``nbf`` and a unique ``jti``;
* ``scope`` plus ``client_id``/``sub``/``service_account_id``;
* a service-account epoch claim (``sepoch``) that introspection echoes as the live value;
* revocation is visible as ``active: false`` from ``/oauth/introspect``.

Nothing in backend/aam_portal is imported or modified: this file pins the consumer's
expectations so the cross-line issuer can be implemented against it.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from backend.core.service_tokens import (
    AuthenticationError,
    ScopeDenied,
    ServiceTokenVerifier,
)

ISSUER = "https://aam-v37.test"
TARGET = "bank-itsm-service-hub"
CALLER = "svc-itsm-bot"
ACCOUNT = "sa-itsm-bot"
NOW = 1_800_000_000
TTL = 300

# Pure in-process contract tests: no database is touched.
pytestmark = pytest.mark.shared_database


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_b64url(value: int) -> str:
    return _b64url(value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big"))


def _new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(private_key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    numbers = private_key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _int_b64url(numbers.n),
        "e": _int_b64url(numbers.e),
    }


@dataclass
class ServiceAccountState:
    epoch: int = 7
    active: bool = True
    revoked_jti: set[str] = field(default_factory=set)

    def bump_epoch(self) -> int:
        self.epoch += 1
        return self.epoch


class V37ServiceAccountIssuer:
    """Deterministic local fixture of the v37 issuance + introspection contract."""

    def __init__(self, state: ServiceAccountState, clock: dict[str, float]) -> None:
        self.state = state
        self.clock = clock
        self.key = _new_key()
        self.kid = "aam-rsa-v37-0001"
        self.published_keys: list[tuple[rsa.RSAPrivateKey, str]] = [(self.key, self.kid)]
        self.jwks_calls = 0
        self.introspect_calls = 0
        self.last_token = ""
        self.override_introspection: dict[str, Any] = {}
        self.omit_introspection_fields: set[str] = set()

    # -- issuer operations --------------------------------------------------

    def issue(
        self,
        *,
        audience: str | list[str] = TARGET,
        scopes: str | list[str] | None = None,
        ttl: int = TTL,
        epoch: int | None = None,
        jti: str = "jti-v37-0001",
        typ: str = "at+jwt",
        client_id: str = CALLER,
        sub: str = ACCOUNT,
    ) -> str:
        now = int(self.clock["now"])
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "aud": audience,
            "client_id": client_id,
            "sub": sub,
            "service_account_id": sub,
            "scope": ["itsm:read", "itsm:write"] if scopes is None else scopes,
            "iat": now,
            "nbf": now,
            "exp": now + ttl,
            "jti": jti,
            "sepoch": self.state.epoch if epoch is None else epoch,
        }
        header = {"alg": "RS256", "typ": typ, "kid": self.kid}
        h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode())
        p_b64 = _b64url(json.dumps(claims, separators=(",", ":")).encode())
        signature = self.key.sign(f"{h_b64}.{p_b64}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
        return f"{h_b64}.{p_b64}.{_b64url(signature)}"

    def rotate_key(self, new_kid: str) -> None:
        self.key = _new_key()
        self.kid = new_kid
        self.published_keys.append((self.key, new_kid))

    def claims_of(self, token: str) -> dict[str, Any]:
        segment = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))

    # -- mock AAM endpoints ------------------------------------------------

    def introspect_response(self, token: str) -> dict[str, Any]:
        claims = self.claims_of(token)
        if not self.state.active or claims["jti"] in self.state.revoked_jti:
            return {"active": False}
        info: dict[str, Any] = {
            "active": True,
            "token_type": "Bearer",
            "iss": claims["iss"],
            "sub": claims["sub"],
            "aud": claims["aud"],
            "client_id": claims["client_id"],
            "scope": claims["scope"],
            "exp": claims["exp"],
            "iat": claims["iat"],
            "jti": claims["jti"],
            # The v37 issuer MUST echo the live account epoch, not merely repeat the token.
            "sepoch": self.state.epoch,
        }
        for name in self.omit_introspection_fields:
            info.pop(name, None)
        info.update(self.override_introspection)
        return info

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/jwks.json" and request.method == "GET":
            self.jwks_calls += 1
            return httpx.Response(200, json={"keys": [_jwk(key, kid) for key, kid in self.published_keys]})
        if request.url.path == "/oauth/introspect" and request.method == "POST":
            self.introspect_calls += 1
            form = parse_qs(request.content.decode("utf-8"))
            self.last_token = form["token"][0]
            assert "Authorization" in request.headers and request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json=self.introspect_response(self.last_token))
        raise AssertionError(f"unexpected request {request.method} {request.url}")


@pytest.fixture
def clock() -> dict[str, float]:
    return {"now": float(NOW)}


@pytest.fixture
def issuer(clock: dict[str, float]) -> V37ServiceAccountIssuer:
    return V37ServiceAccountIssuer(ServiceAccountState(), clock)


@pytest.fixture
def verifier(issuer: V37ServiceAccountIssuer, clock: dict[str, float]) -> ServiceTokenVerifier:
    return ServiceTokenVerifier(
        issuer=ISSUER,
        allowed_issuer=None,
        jwks_url=f"{ISSUER}/.well-known/jwks.json",
        introspect_url=f"{ISSUER}/oauth/introspect",
        client_id="bank-itsm-service-hub",
        client_secret="itsm-rp-secret",
        clock=lambda: clock["now"],
        transport=httpx.MockTransport(issuer.handler),
    )


def _verify(verifier: ServiceTokenVerifier, token: str, scope: str = "itsm:read"):
    return verifier.verify(token, expected_audience=TARGET, required_scope=scope)


def test_v37_short_lived_target_audience_token_is_accepted(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    token = issuer.issue()
    principal = _verify(verifier, token)
    assert principal.client_id == CALLER
    assert principal.service_account_id == ACCOUNT
    assert principal.subject == ACCOUNT
    assert principal.audience == (TARGET,)
    assert principal.scopes == frozenset({"itsm:read", "itsm:write"})
    assert principal.exp == NOW + TTL
    assert principal.iss == ISSUER
    assert principal.token_version == 7
    assert principal.jti == "jti-v37-0001"
    assert issuer.jwks_calls == 1
    assert issuer.introspect_calls == 1

    # A second successful call reuses the JWKS but introspects again.
    _verify(verifier, token, scope="itsm:write")
    assert issuer.jwks_calls == 1
    assert issuer.introspect_calls == 2


def test_v37_string_audience_and_plain_jwt_typ_also_accepted(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    token = issuer.issue(audience=TARGET, typ="JWT")
    assert _verify(verifier, token).audience == (TARGET,)


def test_v37_legacy_aud_equals_caller_client_id_is_rejected(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    legacy_shape = issuer.issue(audience=CALLER)
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, legacy_shape)
    assert excinfo.value.status_code == 401
    assert issuer.introspect_calls == 0

    # Even in a list, the caller's own client_id does not substitute for the target host.
    with pytest.raises(AuthenticationError):
        _verify(verifier, issuer.issue(audience=[CALLER]))


def test_v37_short_exp_is_enforced(
    issuer: V37ServiceAccountIssuer, clock: dict[str, float], verifier: ServiceTokenVerifier
):
    token = issuer.issue(ttl=300)
    assert _verify(verifier, token).exp == NOW + 300
    clock["now"] = float(NOW + 299)
    assert _verify(verifier, token).subject == ACCOUNT
    clock["now"] = float(NOW + 300)
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, token)
    assert excinfo.value.status_code == 401


def test_v37_scope_grant_is_checked(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    read_only = issuer.issue(scopes=["itsm:read"])
    assert _verify(verifier, read_only, scope="itsm:read").scopes == frozenset({"itsm:read"})
    with pytest.raises(ScopeDenied) as excinfo:
        _verify(verifier, read_only, scope="itsm:write")
    assert excinfo.value.status_code == 403


def test_v37_revocation_active_false_rejects_next_request(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    token = issuer.issue(jti="jti-v37-revoke")
    assert _verify(verifier, token).jti == "jti-v37-revoke"
    issuer.state.revoked_jti.add("jti-v37-revoke")
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, token)
    assert excinfo.value.status_code == 401
    assert issuer.introspect_calls == 2

    # Flipping the account's active flag is equally authoritative.
    other = issuer.issue(jti="jti-v37-other")
    assert _verify(verifier, other).jti == "jti-v37-other"
    issuer.state.active = False
    with pytest.raises(AuthenticationError):
        _verify(verifier, other)
    assert issuer.introspect_calls == 4


def test_v37_epoch_bump_rejects_stale_token_even_if_provider_still_active(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    stale = issuer.issue(jti="jti-v37-epoch-7", epoch=7)
    assert _verify(verifier, stale).token_version == 7
    issuer.state.bump_epoch()  # live epoch is now 8; introspection echoes sepoch=8
    assert issuer.state.active is True
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, stale)
    assert excinfo.value.status_code == 401
    assert issuer.introspect_calls == 2

    fresh = issuer.issue(jti="jti-v37-epoch-8")
    assert _verify(verifier, fresh).token_version == 8


def test_v37_legacy_introspection_without_epoch_echo_fails_closed(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    # Documents the required cross-line change: old AAM introspection does not echo tv/sepoch.
    issuer.omit_introspection_fields = {"sepoch"}
    token = issuer.issue(jti="jti-v37-no-echo", epoch=issuer.state.epoch)
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, token)
    assert excinfo.value.status_code == 401
    assert issuer.introspect_calls == 1


def test_v37_introspection_client_id_must_echo_caller_not_aud(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    # Legacy AAM introspect returns client_id == aud; that contradicts a v37 token whose client_id
    # is the calling service and whose aud is the target host.
    issuer.override_introspection = {"client_id": TARGET}
    with pytest.raises(AuthenticationError) as excinfo:
        _verify(verifier, issuer.issue(jti="jti-v37-legacy-echo"))
    assert excinfo.value.status_code == 401


def test_v37_key_rotation_accepts_new_kid_and_existing_tokens(
    issuer: V37ServiceAccountIssuer, verifier: ServiceTokenVerifier
):
    old_token = issuer.issue(jti="jti-v37-old-key")
    assert _verify(verifier, old_token).jti == "jti-v37-old-key"
    assert issuer.jwks_calls == 1

    issuer.rotate_key("aam-rsa-v37-0002")
    new_token = issuer.issue(jti="jti-v37-new-key")
    assert _verify(verifier, new_token).jti == "jti-v37-new-key"
    assert issuer.jwks_calls == 2  # unknown kid triggered exactly one forced refresh
    assert _verify(verifier, old_token).jti == "jti-v37-old-key"
    assert issuer.jwks_calls == 2
    assert issuer.introspect_calls == 3
