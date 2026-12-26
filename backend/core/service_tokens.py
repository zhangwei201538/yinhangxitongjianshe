"""RS256 relying-party verification for AAM machine (service) access tokens.

This module is the consumer half of the v37 service-account issuance contract.  It never
signs or mints tokens.  A token is accepted only when **all** of the following hold on the
same request:

* the ``Authorization`` header carries exactly one Bearer JWT;
* the JWS header is ``alg=RS256``, has a sane ``typ`` and ``kid`` and no unknown/critical
  parameters (so ``none``/HMAC/algorithm-confusion tokens never reach a key);
* the RSA signature verifies against the cached AAM JWKS (an unknown ``kid`` forces one
  refresh, failures are never served from a stale cache);
* the verified claims are well typed, unexpired, not before ``nbf``/``iat`` and issued by
  the configured issuer;
* the explicit target-host audience is present in ``aud`` (a token whose audience is only
  the calling client's own ``client_id`` is rejected);
* the configured AAM ``/oauth/introspect`` endpoint is called with the relying party's
  client credentials **on every request** and answers HTTP 200 JSON with ``active: true``;
  echoed ``sub/aud/exp/scope/iss/client_id/jti/iat/token_type`` values must agree with the
  signed token, and any epoch/version claim (``tv``, ``sepoch`` ...) must be well formed,
  unambiguous and echoed with the same current value;
* the requested scope is present.

Every transport error, timeout, non-200 or malformed provider response raises
``DependencyUnavailable`` (HTTP 503).  Invalid or revoked tokens raise
``AuthenticationError`` (HTTP 401); a valid token missing the required scope raises
``ScopeDenied`` (HTTP 403).  Raw tokens and client secrets are never placed in exception
text, logs or responses.

Configuration is resolved dynamically on every verification so tests and operators can use
either process environment variables or the existing settings object without editing
``backend/core/config.py``::

    OPS_AAM_ISSUER / settings.AAM_ISSUER                         trusted issuer
    OPS_AAM_SERVICE_ALLOWED_ISSUER / AAM_SERVICE_ALLOWED_ISSUER  optional explicit override
    OPS_AAM_JWKS_URL / settings.AAM_JWKS_URL                     default: <issuer>/.well-known/jwks.json
    OPS_AAM_SERVICE_INTROSPECT_URL / AAM_SERVICE_INTROSPECT_URL  default: <issuer>/oauth/introspect
    OPS_AAM_SERVICE_CLIENT_ID / AAM_SERVICE_CLIENT_ID           fallback: OPS_AAM_CLIENT_ID / AAM_CLIENT_ID
    OPS_AAM_SERVICE_CLIENT_SECRET / AAM_SERVICE_CLIENT_SECRET   fallback: OPS_AAM_CLIENT_SECRET / AAM_CLIENT_SECRET
    OPS_AAM_SERVICE_INTROSPECT_AUTH_METHOD                       client_secret_basic (default) | client_secret_post
    OPS_AAM_SERVICE_TOKEN_LEEWAY / AAM_SERVICE_TOKEN_LEEWAY      seconds, default 0
    OPS_AAM_SERVICE_JWKS_TTL / AAM_SERVICE_JWKS_TTL              seconds, default 300
    OPS_AAM_SERVICE_TOKEN_TIMEOUT / AAM_SERVICE_TOKEN_TIMEOUT    seconds, fallback AAM_HTTP_TIMEOUT / 10

The issuer, JWKS URL and introspection URL must all be configured; otherwise verification
fails closed with ``DependencyUnavailable("service_token_unconfigured")``.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import HTTPException, Request

from backend.core.config import settings

__all__ = [
    "AuthenticationError",
    "DependencyUnavailable",
    "ScopeDenied",
    "ServicePrincipal",
    "ServiceTokenError",
    "ServiceTokenVerifier",
    "default_verifier",
    "require_service_token",
]

# ---------------------------------------------------------------------------
# Bounds and accepted shapes
# ---------------------------------------------------------------------------

_MAX_TOKEN_LENGTH = 16_384
_MAX_PROVIDER_RESPONSE_BYTES = 1_048_576
_MAX_KID_LENGTH = 256
_MAX_IDENTIFIER_LENGTH = 512
_MIN_RSA_KEY_BITS = 2048

_KID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")
_B64URL_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")
# RFC 6749 scope-token: printable ASCII except space, double-quote and backslash.
_SCOPE_TOKEN_RE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]{1,256}$")

_ACCEPTED_TYP = frozenset({"jwt", "at+jwt"})
_ACCEPTED_HEADER_FIELDS = frozenset({"alg", "typ", "kid"})

# Known service-account/user epoch claim aliases.  All present aliases must carry the same
# non-negative integer and the introspection response must echo that current value.
_EPOCH_CLAIM_ALIASES = frozenset(
    {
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
    }
)
_REJECTED_UNVALIDATED_CLAIMS = frozenset({"cnf", "act"})

_DEFAULT_TIMEOUT_SECONDS = 10.0
_MAX_TIMEOUT_SECONDS = 60.0
_MAX_LEEWAY_SECONDS = 300.0
_DEFAULT_JWKS_TTL_SECONDS = 300.0
_MAX_JWKS_TTL_SECONDS = 86_400.0


# ---------------------------------------------------------------------------
# Errors (stable status codes; details are non-sensitive machine codes)
# ---------------------------------------------------------------------------


class ServiceTokenError(Exception):
    """Base error carrying the HTTP status the FastAPI dependency must return."""

    status_code = 401

    def __init__(self, detail: str = "service_token_invalid") -> None:
        self.detail = detail
        self.code = detail
        super().__init__(detail)


class AuthenticationError(ServiceTokenError):
    """The bearer token is missing, malformed, forged, expired or revoked (HTTP 401)."""

    status_code = 401

    def __init__(self, detail: str = "service_token_invalid") -> None:
        super().__init__(detail)


class ScopeDenied(ServiceTokenError):
    """The token is valid but does not grant the required scope (HTTP 403)."""

    status_code = 403

    def __init__(self, detail: str = "service_scope_insufficient") -> None:
        super().__init__(detail)


class DependencyUnavailable(ServiceTokenError):
    """Verification cannot be completed reliably; fail closed (HTTP 503)."""

    status_code = 503

    def __init__(self, detail: str = "service_token_dependency_unavailable") -> None:
        super().__init__(detail)


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ServicePrincipal:
    """Authenticated machine principal derived ONLY from verified token claims."""

    client_id: str
    service_account_id: str
    subject: str
    audience: tuple[str, ...]
    scopes: frozenset[str]
    exp: int
    iss: str
    token_version: int | None
    jti: str
    raw_claims: dict[str, Any]


@dataclass(frozen=True)
class _VerifiedClaims:
    client_id: str
    sub: str
    service_account_id: str
    audience: tuple[str, ...]
    scopes: frozenset[str]
    exp: int
    iat: int
    nbf: int | None
    iss: str
    jti: str
    token_version: int | None
    raw_claims: dict[str, Any]


@dataclass(frozen=True)
class _ResolvedConfig:
    issuer: str
    jwks_url: str
    introspect_url: str
    client_id: str
    client_secret: str
    auth_method: str
    timeout: float
    leeway: float
    jwks_cache_ttl: float


# ---------------------------------------------------------------------------
# Strict parsing helpers
# ---------------------------------------------------------------------------


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate json key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid json constant: {value}")


def _strict_json_loads(text: str) -> Any:
    return json.loads(
        text,
        object_pairs_hook=_strict_object_pairs,
        parse_constant=_reject_json_constant,
    )


def _b64url_decode_strict(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment or len(segment) % 4 == 1:
        raise ValueError("invalid base64url segment")
    if _B64URL_SEGMENT_RE.fullmatch(segment) is None:
        raise ValueError("invalid base64url alphabet")
    padding_needed = (-len(segment)) % 4
    return base64.b64decode(segment + "=" * padding_needed, altchars=b"-_", validate=True)


def _is_identifier(value: Any, *, max_length: int = _MAX_IDENTIFIER_LENGTH) -> TypeGuard[str]:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return False
    return all(ch.isprintable() and not ch.isspace() for ch in value)


def _parse_scope_value(value: Any) -> frozenset[str]:
    """Parse an OAuth scope claim: a space-delimited string or a list of scope tokens."""
    if isinstance(value, str):
        if value == "":
            return frozenset()
        raw_tokens = value.split(" ")
        if any(token == "" for token in raw_tokens):
            raise ValueError("empty scope token")
    elif isinstance(value, list):
        raw_tokens = value
    else:
        raise ValueError("scope must be a string or list")
    scopes: set[str] = set()
    for token in raw_tokens:
        if not isinstance(token, str) or _SCOPE_TOKEN_RE.fullmatch(token) is None:
            raise ValueError("invalid scope token")
        scopes.add(token)
    return frozenset(scopes)


def _parse_audience(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        raise ValueError("aud must be a string or list")
    if not items:
        raise ValueError("aud must not be empty")
    audiences: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item or len(item) > _MAX_IDENTIFIER_LENGTH:
            raise ValueError("invalid aud entry")
        if any(ch.isspace() or not ch.isprintable() for ch in item):
            raise ValueError("invalid aud entry")
        if item not in audiences:
            audiences.append(item)
    return tuple(audiences)


def _strict_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("not an integer")
    return value


def _is_epoch_like(key: str) -> bool:
    lowered = key.lower()
    return (
        lowered in _EPOCH_CLAIM_ALIASES
        or "epoch" in lowered
        or lowered.endswith("_version")
        or lowered in {"ver", "token_ver"}
    )


def _parse_epochs(claims: Mapping[str, Any]) -> dict[str, int]:
    """Extract epoch/version claims. Unknown epoch-like names or shapes are rejected."""
    parsed: dict[str, int] = {}
    for key, value in claims.items():
        if not _is_epoch_like(key):
            continue
        if key not in _EPOCH_CLAIM_ALIASES:
            raise ValueError("unknown epoch claim name")
        number = _strict_int(value)
        if number < 0:
            raise ValueError("negative epoch")
        parsed[key] = number
    return parsed


def _validate_issuer_url(raw: str) -> str:
    text = raw.strip().rstrip("/")
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("invalid issuer url")
    return text


def _validate_http_url(raw: str) -> str:
    text = raw.strip()
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("invalid provider url")
    return text


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------


class ServiceTokenVerifier:
    """Stateful (JWKS cache) but stateless-per-request relying-party verifier."""

    def __init__(
        self,
        *,
        issuer: str | None = None,
        allowed_issuer: str | None = None,
        jwks_url: str | None = None,
        introspect_url: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        introspection_auth_method: str | None = None,
        timeout: float | None = None,
        leeway: float | None = None,
        jwks_cache_ttl: float | None = None,
        clock: Callable[[], float] | None = None,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if http_client is not None and transport is not None:
            raise ValueError("pass either http_client or transport, not both")
        self._issuer = issuer
        self._allowed_issuer = allowed_issuer
        self._jwks_url = jwks_url
        self._introspect_url = introspect_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._auth_method = introspection_auth_method
        self._timeout = timeout
        self._leeway = leeway
        self._jwks_cache_ttl = jwks_cache_ttl
        self._clock: Callable[[], float] = clock or time.time
        self._http_client = http_client
        self._transport = transport
        self._jwks_lock = threading.RLock()
        self._jwks_cache: dict[str, tuple[float, dict[str, rsa.RSAPublicKey]]] = {}

    # -- configuration -----------------------------------------------------

    @staticmethod
    def _setting_text(attr: str, env_name: str) -> str:
        raw_env = os.getenv(env_name)
        if raw_env is not None and raw_env.strip():
            return raw_env.strip()
        raw_setting = getattr(settings, attr, None)
        if isinstance(raw_setting, str) and raw_setting.strip():
            return raw_setting.strip()
        if isinstance(raw_setting, (int, float)) and not isinstance(raw_setting, bool):
            return str(raw_setting)
        return ""

    @classmethod
    def _config_text(cls, attr: str, env_names: tuple[str, ...]) -> str:
        for env_name in env_names:
            value = cls._setting_text(attr, env_name)
            if value:
                return value
        return ""

    @staticmethod
    def _config_number(explicit: float | None, raw_fallback: str, default: float) -> float:
        if explicit is not None:
            value = explicit
        elif raw_fallback:
            try:
                value = float(raw_fallback)
            except ValueError:
                raise DependencyUnavailable("service_token_unconfigured") from None
        else:
            value = default
        if value != value or value in (float("inf"), float("-inf")):
            raise DependencyUnavailable("service_token_unconfigured")
        return float(value)

    def _resolve_config(self) -> _ResolvedConfig:
        allowed = self._allowed_issuer if self._allowed_issuer is not None else self._config_text(
            "AAM_SERVICE_ALLOWED_ISSUER", ("OPS_AAM_SERVICE_ALLOWED_ISSUER",)
        )
        if allowed:
            raw_issuer = allowed
        elif self._issuer is not None:
            raw_issuer = self._issuer
        else:
            raw_issuer = self._config_text("AAM_ISSUER", ("OPS_AAM_ISSUER",))
        if not raw_issuer.strip():
            raise DependencyUnavailable("service_token_unconfigured")
        try:
            issuer = _validate_issuer_url(raw_issuer)
        except ValueError:
            raise DependencyUnavailable("service_token_unconfigured") from None

        raw_jwks = self._jwks_url if self._jwks_url is not None else self._config_text(
            "AAM_JWKS_URL", ("OPS_AAM_JWKS_URL",)
        )
        try:
            jwks_url = _validate_http_url(raw_jwks or f"{issuer}/.well-known/jwks.json")
        except ValueError:
            raise DependencyUnavailable("service_token_unconfigured") from None

        raw_introspect = (
            self._introspect_url
            if self._introspect_url is not None
            else self._config_text(
                "AAM_SERVICE_INTROSPECT_URL", ("OPS_AAM_SERVICE_INTROSPECT_URL", "OPS_AAM_INTROSPECT_URL")
            )
            or self._config_text("AAM_INTROSPECT_URL", ("OPS_AAM_INTROSPECT_URL",))
        )
        try:
            introspect_url = _validate_http_url(raw_introspect or f"{issuer}/oauth/introspect")
        except ValueError:
            raise DependencyUnavailable("service_token_unconfigured") from None

        client_id = (
            self._client_id
            if self._client_id is not None
            else self._config_text("AAM_SERVICE_CLIENT_ID", ("OPS_AAM_SERVICE_CLIENT_ID",))
            or self._config_text("AAM_CLIENT_ID", ("OPS_AAM_CLIENT_ID",))
        )
        if not client_id:
            raise DependencyUnavailable("service_token_unconfigured")
        client_secret = (
            self._client_secret
            if self._client_secret is not None
            else self._config_text("AAM_SERVICE_CLIENT_SECRET", ("OPS_AAM_SERVICE_CLIENT_SECRET",))
            or self._config_text("AAM_CLIENT_SECRET", ("OPS_AAM_CLIENT_SECRET",))
        )
        if not client_secret:
            raise DependencyUnavailable("service_token_unconfigured")

        auth_method = (
            self._auth_method
            if self._auth_method is not None
            else self._config_text(
                "AAM_SERVICE_INTROSPECT_AUTH_METHOD", ("OPS_AAM_SERVICE_INTROSPECT_AUTH_METHOD",)
            )
            or self._config_text("AAM_TOKEN_AUTH_METHOD", ("OPS_AAM_TOKEN_AUTH_METHOD",))
            or "client_secret_basic"
        ).lower()
        if auth_method not in {"client_secret_basic", "client_secret_post"}:
            raise DependencyUnavailable("service_token_unconfigured")

        raw_timeout = self._config_text(
            "AAM_SERVICE_TOKEN_TIMEOUT", ("OPS_AAM_SERVICE_TOKEN_TIMEOUT",)
        ) or self._config_text("AAM_HTTP_TIMEOUT", ("OPS_AAM_HTTP_TIMEOUT",))
        timeout = self._config_number(self._timeout, raw_timeout, _DEFAULT_TIMEOUT_SECONDS)
        raw_leeway = self._config_text("AAM_SERVICE_TOKEN_LEEWAY", ("OPS_AAM_SERVICE_TOKEN_LEEWAY",))
        leeway = self._config_number(self._leeway, raw_leeway, 0.0)
        raw_ttl = self._config_text("AAM_SERVICE_JWKS_TTL", ("OPS_AAM_SERVICE_JWKS_TTL",))
        cache_ttl = self._config_number(self._jwks_cache_ttl, raw_ttl, _DEFAULT_JWKS_TTL_SECONDS)
        if not 0 <= leeway <= _MAX_LEEWAY_SECONDS:
            raise DependencyUnavailable("service_token_unconfigured")
        if not 0 < timeout <= _MAX_TIMEOUT_SECONDS:
            raise DependencyUnavailable("service_token_unconfigured")
        if not 0 <= cache_ttl <= _MAX_JWKS_TTL_SECONDS:
            raise DependencyUnavailable("service_token_unconfigured")

        return _ResolvedConfig(
            issuer=issuer,
            jwks_url=jwks_url,
            introspect_url=introspect_url,
            client_id=client_id,
            client_secret=client_secret,
            auth_method=auth_method,
            timeout=timeout,
            leeway=leeway,
            jwks_cache_ttl=cache_ttl,
        )

    # -- provider transport ------------------------------------------------

    def _request_json(
        self,
        cfg: _ResolvedConfig,
        *,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
    ) -> Any:
        owned = self._http_client is None
        client = self._http_client
        if client is None:
            kwargs: dict[str, Any] = {
                "timeout": cfg.timeout,
                "follow_redirects": False,
                "trust_env": False,
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = httpx.Client(**kwargs)
        try:
            response = client.request(
                method,
                url,
                headers=headers,
                data=data,
                timeout=cfg.timeout,
                follow_redirects=False,
            )
        except Exception:
            # Transport failures (timeout, DNS, TLS, refused connection, injected errors).
            raise DependencyUnavailable("service_token_dependency_unavailable") from None
        finally:
            if owned:
                client.close()
        if response.status_code != 200:
            raise DependencyUnavailable("service_token_dependency_unavailable")
        content = response.content
        if len(content) > _MAX_PROVIDER_RESPONSE_BYTES:
            raise DependencyUnavailable("service_token_dependency_unavailable")
        try:
            return _strict_json_loads(content.decode("utf-8"))
        except Exception:
            raise DependencyUnavailable("service_token_dependency_unavailable") from None

    # -- JWKS ---------------------------------------------------------------

    def _http_json(self, cfg: _ResolvedConfig, url: str, headers: dict[str, str]) -> Any:
        return self._request_json(cfg, method="GET", url=url, headers=headers)

    @staticmethod
    def _rsa_key_from_jwk(jwk: Mapping[str, Any]) -> tuple[str, rsa.RSAPublicKey] | None:
        """Return (kid, key) for an RS256 signature key, None for unrelated JWKS entries.

        Malformed RSA signing candidates raise ValueError so the whole response fails closed.
        """
        if jwk.get("kty") != "RSA":
            return None
        use = jwk.get("use")
        if use is not None and use != "sig":
            return None
        alg = jwk.get("alg")
        if alg is not None and alg != "RS256":
            return None
        key_ops = jwk.get("key_ops")
        if key_ops is not None:
            if not isinstance(key_ops, list) or any(not isinstance(op, str) for op in key_ops):
                raise ValueError("malformed key_ops")
            if "verify" not in key_ops:
                return None
        kid = jwk.get("kid")
        if not isinstance(kid, str) or _KID_RE.fullmatch(kid) is None:
            raise ValueError("malformed kid")
        n_raw = jwk.get("n")
        e_raw = jwk.get("e")
        if not isinstance(n_raw, str) or not isinstance(e_raw, str):
            raise ValueError("malformed rsa jwk")
        n = int.from_bytes(_b64url_decode_strict(n_raw), "big")
        e = int.from_bytes(_b64url_decode_strict(e_raw), "big")
        if n.bit_length() < _MIN_RSA_KEY_BITS or n.bit_length() > 16_384:
            raise ValueError("weak or oversized rsa key")
        if e < 3 or e % 2 == 0 or e.bit_length() > 64:
            raise ValueError("invalid rsa exponent")
        public_key = rsa.RSAPublicNumbers(e, n).public_key()
        return kid, public_key

    @classmethod
    def _parse_jwks(cls, payload: Any) -> dict[str, rsa.RSAPublicKey]:
        if not isinstance(payload, dict):
            raise DependencyUnavailable("service_token_jwks_invalid")
        keys = payload.get("keys")
        if not isinstance(keys, list) or not keys:
            raise DependencyUnavailable("service_token_jwks_invalid")
        parsed: dict[str, rsa.RSAPublicKey] = {}
        for entry in keys:
            if not isinstance(entry, dict):
                raise DependencyUnavailable("service_token_jwks_invalid")
            try:
                candidate = cls._rsa_key_from_jwk(entry)
            except DependencyUnavailable:
                raise
            except Exception:
                raise DependencyUnavailable("service_token_jwks_invalid") from None
            if candidate is None:
                continue
            kid, public_key = candidate
            if kid in parsed:
                raise DependencyUnavailable("service_token_jwks_invalid")
            parsed[kid] = public_key
        if not parsed:
            raise DependencyUnavailable("service_token_jwks_invalid")
        return parsed

    def _fetch_jwks(self, cfg: _ResolvedConfig) -> dict[str, rsa.RSAPublicKey]:
        payload = self._http_json(cfg, cfg.jwks_url, {"Accept": "application/json"})
        return self._parse_jwks(payload)

    def _get_jwks(self, cfg: _ResolvedConfig, *, force_refresh: bool) -> dict[str, rsa.RSAPublicKey]:
        now = float(self._clock())
        with self._jwks_lock:
            cached = self._jwks_cache.get(cfg.jwks_url)
            if cached is not None and not force_refresh and cached[0] > now:
                return cached[1]
            keys = self._fetch_jwks(cfg)
            self._jwks_cache[cfg.jwks_url] = (now + cfg.jwks_cache_ttl, keys)
            return keys

    def clear_jwks_cache(self) -> None:
        with self._jwks_lock:
            self._jwks_cache.clear()

    # -- JWT header / signature --------------------------------------------

    @staticmethod
    def _validate_header(header: Mapping[str, Any]) -> tuple[str, str]:
        if header.get("alg") != "RS256":
            raise AuthenticationError("service_token_invalid_alg")
        unknown_fields = set(header) - _ACCEPTED_HEADER_FIELDS
        if unknown_fields:
            raise AuthenticationError("service_token_invalid_header")
        typ = header.get("typ")
        if not isinstance(typ, str) or typ.lower() not in _ACCEPTED_TYP:
            raise AuthenticationError("service_token_invalid_typ")
        kid = header.get("kid")
        if not isinstance(kid, str) or _KID_RE.fullmatch(kid) is None:
            raise AuthenticationError("service_token_invalid_kid")
        return typ, kid

    @staticmethod
    def _verify_signature(public_key: rsa.RSAPublicKey, signature: bytes, signing_input: bytes) -> None:
        try:
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        except (InvalidSignature, ValueError, TypeError):
            raise AuthenticationError("service_token_invalid_signature") from None

    # -- JWT claims ---------------------------------------------------------

    def _validate_claims(self, payload: Mapping[str, Any], cfg: _ResolvedConfig, now: float) -> _VerifiedClaims:
        # Reject claims whose semantics we would otherwise silently ignore.
        for name in _REJECTED_UNVALIDATED_CLAIMS:
            if name in payload:
                raise AuthenticationError("service_token_invalid_claims")

        issuer = payload.get("iss")
        if not isinstance(issuer, str) or not issuer:
            raise AuthenticationError("service_token_invalid_claims")
        try:
            if _validate_issuer_url(issuer) != cfg.issuer:
                raise AuthenticationError("service_token_invalid_issuer")
        except ValueError:
            raise AuthenticationError("service_token_invalid_issuer") from None

        sub = payload.get("sub")
        if not _is_identifier(sub):
            raise AuthenticationError("service_token_invalid_claims")
        service_account_id = payload.get("service_account_id", sub)
        if not _is_identifier(service_account_id):
            raise AuthenticationError("service_token_invalid_claims")

        try:
            audience = _parse_audience(payload.get("aud"))
        except ValueError:
            raise AuthenticationError("service_token_invalid_claims") from None

        try:
            scopes = _parse_scope_value(payload.get("scope", ""))
        except ValueError:
            raise AuthenticationError("service_token_invalid_claims") from None

        jti = payload.get("jti")
        if not _is_identifier(jti):
            raise AuthenticationError("service_token_invalid_claims")

        # client_id: RFC 9068 style claim; azp is accepted as an alias when consistent.
        client_id_raw = payload.get("client_id")
        azp_raw = payload.get("azp")
        for candidate in (client_id_raw, azp_raw):
            if candidate is not None and not _is_identifier(candidate):
                raise AuthenticationError("service_token_invalid_claims")
        if client_id_raw is not None and azp_raw is not None and client_id_raw != azp_raw:
            raise AuthenticationError("service_token_invalid_claims")
        client_id = client_id_raw if client_id_raw is not None else azp_raw
        if not isinstance(client_id, str):
            raise AuthenticationError("service_token_invalid_claims")

        exp_raw = payload.get("exp")
        iat_raw = payload.get("iat")
        try:
            exp = _strict_int(exp_raw)
            iat = _strict_int(iat_raw)
            nbf_raw = payload.get("nbf")
            nbf = None if nbf_raw is None else _strict_int(nbf_raw)
        except ValueError:
            raise AuthenticationError("service_token_invalid_claims") from None
        if iat < 0 or exp < 0 or (nbf is not None and nbf < 0):
            raise AuthenticationError("service_token_invalid_claims")
        if exp <= iat or (nbf is not None and nbf > exp):
            raise AuthenticationError("service_token_invalid_claims")
        if exp <= now - cfg.leeway:
            raise AuthenticationError("service_token_expired")
        if nbf is not None and nbf > now + cfg.leeway:
            raise AuthenticationError("service_token_not_yet_valid")
        if iat > now + cfg.leeway:
            raise AuthenticationError("service_token_issued_in_future")

        try:
            epochs = _parse_epochs(payload)
        except ValueError:
            raise AuthenticationError("service_token_invalid_epoch") from None
        if len(set(epochs.values())) > 1:
            raise AuthenticationError("service_token_invalid_epoch")
        token_version = next(iter(epochs.values())) if epochs else None

        return _VerifiedClaims(
            client_id=client_id,
            sub=sub,
            service_account_id=service_account_id,
            audience=audience,
            scopes=scopes,
            exp=exp,
            iat=iat,
            nbf=nbf,
            iss=issuer,
            jti=jti,
            token_version=token_version,
            raw_claims=dict(payload),
        )

    # -- Introspection -------------------------------------------------------

    def _call_introspection(self, cfg: _ResolvedConfig, token: str) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        form: dict[str, str] = {"token": token, "token_type_hint": "access_token"}
        if cfg.auth_method == "client_secret_basic":
            credentials = f"{cfg.client_id}:{cfg.client_secret}".encode()
            basic = base64.b64encode(credentials).decode("ascii")
            headers["Authorization"] = f"Basic {basic}"
        else:
            form["client_id"] = cfg.client_id
            form["client_secret"] = cfg.client_secret
        payload = self._request_json(
            cfg, method="POST", url=cfg.introspect_url, headers=headers, data=form
        )
        if not isinstance(payload, dict):
            raise DependencyUnavailable("service_token_introspection_invalid")
        return payload

    @staticmethod
    def _invalid_introspection() -> DependencyUnavailable:
        return DependencyUnavailable("service_token_introspection_invalid")

    def _validate_introspection(
        self, info: Mapping[str, Any], claims: _VerifiedClaims, cfg: _ResolvedConfig, now: float
    ) -> None:
        # RFC 7662: inactive/unknown -> active:false (or omitted by broken providers) = 401.
        if "active" not in info:
            raise AuthenticationError("service_token_inactive")
        active = info.get("active")
        if active is False or active is None:
            raise AuthenticationError("service_token_inactive")
        if active is not True:
            raise self._invalid_introspection()

        # Optional echoes: only checked when present ("按可用字段").  Wrong types mean the
        # provider response is malformed (503); a well-typed disagreement means the token
        # or its current grant is invalid/revoked (401).
        echo_sub = info.get("sub")
        if echo_sub is not None:
            if not isinstance(echo_sub, str):
                raise self._invalid_introspection()
            if echo_sub != claims.sub:
                raise AuthenticationError("service_token_introspection_mismatch")

        echo_iss = info.get("iss")
        if echo_iss is not None:
            if not isinstance(echo_iss, str):
                raise self._invalid_introspection()
            try:
                normalized_echo_iss = _validate_issuer_url(echo_iss)
            except ValueError:
                raise AuthenticationError("service_token_introspection_mismatch") from None
            if normalized_echo_iss != cfg.issuer:
                raise AuthenticationError("service_token_introspection_mismatch")

        echo_client_id = info.get("client_id")
        if echo_client_id is not None:
            if not isinstance(echo_client_id, str):
                raise self._invalid_introspection()
            if echo_client_id != claims.client_id:
                raise AuthenticationError("service_token_introspection_mismatch")

        echo_jti = info.get("jti")
        if echo_jti is not None:
            if not isinstance(echo_jti, str):
                raise self._invalid_introspection()
            if echo_jti != claims.jti:
                raise AuthenticationError("service_token_introspection_mismatch")

        echo_token_type = info.get("token_type")
        if echo_token_type is not None:
            if not isinstance(echo_token_type, str):
                raise self._invalid_introspection()
            if echo_token_type.lower() != "bearer":
                raise AuthenticationError("service_token_introspection_mismatch")

        if "aud" in info and info.get("aud") is not None:
            try:
                intro_audience = _parse_audience(info.get("aud"))
            except ValueError:
                raise self._invalid_introspection() from None
            if set(intro_audience) != set(claims.audience):
                raise AuthenticationError("service_token_introspection_mismatch")

        if "scope" in info and info.get("scope") is not None:
            try:
                intro_scopes = _parse_scope_value(info.get("scope"))
            except ValueError:
                raise self._invalid_introspection() from None
            if not claims.scopes.issubset(intro_scopes):
                raise AuthenticationError("service_token_introspection_mismatch")

        if "exp" in info and info.get("exp") is not None:
            try:
                intro_exp = _strict_int(info.get("exp"))
            except ValueError:
                raise self._invalid_introspection() from None
            if intro_exp != claims.exp or intro_exp <= now - cfg.leeway:
                raise AuthenticationError("service_token_introspection_mismatch")

        if "iat" in info and info.get("iat") is not None:
            try:
                intro_iat = _strict_int(info.get("iat"))
            except ValueError:
                raise self._invalid_introspection() from None
            if intro_iat != claims.iat:
                raise AuthenticationError("service_token_introspection_mismatch")

        if "nbf" in info and info.get("nbf") is not None:
            try:
                intro_nbf = _strict_int(info.get("nbf"))
            except ValueError:
                raise self._invalid_introspection() from None
            if claims.nbf is not None:
                if intro_nbf != claims.nbf:
                    raise AuthenticationError("service_token_introspection_mismatch")
            elif intro_nbf > now + cfg.leeway:
                raise AuthenticationError("service_token_not_yet_valid")

        # Epoch / version (v35 semantics): tokens carrying one must have it affirmed by the
        # authoritative introspection response; unknown names or shapes are rejected.
        try:
            intro_epochs = _parse_epochs(info)
        except ValueError:
            raise self._invalid_introspection() from None
        intro_values = set(intro_epochs.values())
        if len(intro_values) > 1:
            raise self._invalid_introspection()
        token_version = claims.token_version
        if token_version is None:
            if intro_epochs:
                raise AuthenticationError("service_token_epoch_mismatch")
        else:
            if not intro_epochs:
                raise AuthenticationError("service_token_epoch_unverified")
            if intro_values != {token_version}:
                raise AuthenticationError("service_token_epoch_mismatch")

    # -- public verification API ---------------------------------------------

    @staticmethod
    def _validate_requirement(expected_audience: str, required_scope: str) -> None:
        if not isinstance(expected_audience, str) or not expected_audience.strip() or any(
            ch.isspace() for ch in expected_audience
        ):
            raise ValueError("expected_audience must be a non-empty identifier without whitespace")
        if not isinstance(required_scope, str) or _SCOPE_TOKEN_RE.fullmatch(required_scope) is None:
            raise ValueError("required_scope must be a single valid OAuth scope token")

    def verify(self, token: str, *, expected_audience: str, required_scope: str) -> ServicePrincipal:
        """Verify a raw Bearer token for the given explicit target audience and scope."""
        self._validate_requirement(expected_audience, required_scope)
        cfg = self._resolve_config()

        if not isinstance(token, str) or not token or len(token) > _MAX_TOKEN_LENGTH:
            raise AuthenticationError("service_token_malformed")
        parts = token.split(".")
        if len(parts) != 3 or not all(parts):
            raise AuthenticationError("service_token_malformed")
        h_b64, p_b64, s_b64 = parts
        for segment in parts:
            if _B64URL_SEGMENT_RE.fullmatch(segment) is None:
                raise AuthenticationError("service_token_malformed")

        try:
            header = _strict_json_loads(_b64url_decode_strict(h_b64).decode("utf-8"))
        except Exception:
            raise AuthenticationError("service_token_malformed") from None
        if not isinstance(header, dict):
            raise AuthenticationError("service_token_malformed")
        _typ, kid = self._validate_header(header)

        try:
            signature = _b64url_decode_strict(s_b64)
        except ValueError:
            raise AuthenticationError("service_token_malformed") from None

        keys = self._get_jwks(cfg, force_refresh=False)
        public_key = keys.get(kid)
        if public_key is None:
            # Unknown kid: refresh exactly once, bypassing TTL. Failure to refresh is 503.
            keys = self._get_jwks(cfg, force_refresh=True)
            public_key = keys.get(kid)
        if public_key is None:
            raise AuthenticationError("service_token_unknown_key")

        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        self._verify_signature(public_key, signature, signing_input)

        # Only decode/trust claims AFTER the RSA signature has been verified.
        try:
            payload = _strict_json_loads(_b64url_decode_strict(p_b64).decode("utf-8"))
        except Exception:
            raise AuthenticationError("service_token_claims_invalid") from None
        if not isinstance(payload, dict):
            raise AuthenticationError("service_token_claims_invalid")

        now = float(self._clock())
        claims = self._validate_claims(payload, cfg, now)

        if expected_audience not in claims.audience:
            raise AuthenticationError("service_token_invalid_audience")

        # Authoritative revocation check on EVERY request; never cached.
        info = self._call_introspection(cfg, token)
        self._validate_introspection(info, claims, cfg, now)

        if required_scope not in claims.scopes:
            raise ScopeDenied()

        return ServicePrincipal(
            client_id=claims.client_id,
            service_account_id=claims.service_account_id,
            subject=claims.sub,
            audience=claims.audience,
            scopes=claims.scopes,
            exp=claims.exp,
            iss=claims.iss,
            token_version=claims.token_version,
            jti=claims.jti,
            raw_claims=dict(claims.raw_claims),
        )

    def verify_authorization_header(
        self, authorization: str | None, *, expected_audience: str, required_scope: str
    ) -> ServicePrincipal:
        """Parse an ``Authorization`` header value and verify the contained Bearer token."""
        if not isinstance(authorization, str) or not authorization.strip():
            raise AuthenticationError("service_token_missing")
        pieces = authorization.strip().split()
        if len(pieces) != 2 or pieces[0].lower() != "bearer":
            raise AuthenticationError("service_token_missing")
        return self.verify(pieces[1], expected_audience=expected_audience, required_scope=required_scope)

    def verify_request(self, request: Request, *, expected_audience: str, required_scope: str) -> ServicePrincipal:
        """FastAPI/Starlette request adapter: requires exactly one Authorization header."""
        headers = request.headers
        values = headers.getlist("authorization") if hasattr(headers, "getlist") else None
        if values is not None and len(values) > 1:
            raise AuthenticationError("service_token_missing")
        return self.verify_authorization_header(
            headers.get("authorization"), expected_audience=expected_audience, required_scope=required_scope
        )


def _to_http_exception(exc: ServiceTokenError) -> HTTPException:
    headers: dict[str, str] | None = None
    if exc.status_code == 401:
        headers = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
    elif exc.status_code == 403:
        headers = {"WWW-Authenticate": 'Bearer error="insufficient_scope"'}
    return HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers)


# Default dependency verifier: stateless aside from a process-local JWKS cache.  Config is
# resolved on every call, so settings/environment changes take effect without rebuilding the
# dependency.
default_verifier = ServiceTokenVerifier()


def require_service_token(
    expected_audience: str,
    required_scope: str,
    *,
    verifier: ServiceTokenVerifier | None = None,
) -> Callable[[Request], ServicePrincipal]:
    """FastAPI dependency factory for a target-host audience and one required scope.

    Maps verifier failures to HTTP 401/403/503.  Successful calls return ``ServicePrincipal``
    via dependency injection.  Raw tokens never appear in HTTP error details.
    """
    ServiceTokenVerifier._validate_requirement(expected_audience, required_scope)

    def _dependency(request: Request) -> ServicePrincipal:
        active = verifier if verifier is not None else default_verifier
        try:
            return active.verify_request(
                request, expected_audience=expected_audience, required_scope=required_scope
            )
        except ServiceTokenError as exc:
            raise _to_http_exception(exc) from None

    return _dependency
