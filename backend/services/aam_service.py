"""AAM/OIDC login verification.

The exact AAM deployment is environment-specific, so this integration uses the
standard OAuth2 Authorization Code flow with PKCE and reads identity claims from
the provider's userinfo endpoint. Endpoints may be configured explicitly or
discovered from ``<issuer>/.well-known/openid-configuration``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import time
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.security import hash_password
from backend.core.state_store import get_state_store
from backend.models.models import User

logger = logging.getLogger("uvicorn.error")

_STATE_PREFIX = "aam:state:"
_STATE_TTL_SECONDS = 300
_ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
_SAFE_CLAIMS_MAX = 512


class AAMError(RuntimeError):
    """AAM verification failure with a stable, non-sensitive error code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _is_loopback(host: str) -> bool:
    normalized = (host or "").strip().lower().strip("[]")
    # RFC 6761: *.localhost is a loopback name (used by the local five-process runner).
    return normalized in {"localhost", "127.0.0.1", "::1"} or normalized.endswith(".localhost")


def _is_internal_host(host: str) -> bool:
    normalized = (host or "").strip().lower().strip("[]")
    # Loopback names and single-label container/service names (e.g. ``aam-portal`` in compose)
    # never resolve on the public Internet, so plain HTTP between containers is acceptable.
    return _is_loopback(normalized) or ("." not in normalized and bool(normalized))


def _validate_url(raw: str, field: str) -> str:
    value = (raw or "").strip()
    parsed = urlsplit(value)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        raise AAMError("aam_config_invalid", f"{field} 不是合法的 http(s) URL")
    if parsed.username or parsed.password or parsed.fragment:
        raise AAMError("aam_config_invalid", f"{field} 不能包含凭据或片段")
    try:
        parsed.port
    except ValueError as exc:
        raise AAMError("aam_config_invalid", f"{field} 端口不合法") from exc
    if parsed.scheme == "http" and not _is_internal_host(parsed.hostname):
        raise AAMError("aam_config_invalid", f"{field} 对外地址必须使用 HTTPS")
    return value


def safe_next_path(raw: Any, default: str = "/") -> str:
    """Only allow same-origin absolute paths; reject scheme-relative/backslash tricks."""
    if not isinstance(raw, str):
        return default
    value = raw.strip()
    if not value or len(value) > 512 or not value.startswith("/") or value.startswith("//"):
        return default
    if "\\" in value or "\r" in value or "\n" in value:
        return default
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return default
    return value


def _http_client() -> httpx.Client:
    return httpx.Client(
        timeout=settings.AAM_HTTP_TIMEOUT,
        verify=settings.AAM_VERIFY_TLS,
        follow_redirects=False,
    )


def get_aam_metadata() -> dict[str, str]:
    """Resolve and validate authorization/token/userinfo endpoints."""
    explicit = {
        "authorization_endpoint": settings.AAM_AUTHORIZATION_URL,
        "token_endpoint": settings.AAM_TOKEN_URL,
        "userinfo_endpoint": settings.AAM_USERINFO_URL,
    }
    if all(explicit.values()):
        return {key: _validate_url(value, key) for key, value in explicit.items()}
    if not settings.AAM_ISSUER:
        raise AAMError("aam_config_invalid", "缺少 AAM 授权端点或 issuer")
    issuer = _validate_url(settings.AAM_ISSUER, "issuer").rstrip("/")
    discovery_url = f"{issuer}/.well-known/openid-configuration"
    try:
        with _http_client() as client:
            response = client.get(discovery_url, headers={"Accept": "application/json"})
            if response.status_code != 200:
                raise AAMError("aam_discovery_failed", "AAM discovery 请求失败")
            payload = response.json()
    except AAMError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AAM] discovery failed: %s", type(exc).__name__)
        raise AAMError("aam_discovery_failed", "AAM discovery 请求失败") from exc
    if not isinstance(payload, dict):
        raise AAMError("aam_discovery_failed", "AAM discovery 响应格式不合法")
    discovered_issuer = str(payload.get("issuer") or "").strip().rstrip("/")
    if discovered_issuer and discovered_issuer != issuer:
        raise AAMError("aam_discovery_failed", "AAM discovery issuer 与配置不一致")
    metadata = {
        "authorization_endpoint": str(payload.get("authorization_endpoint") or ""),
        "token_endpoint": str(payload.get("token_endpoint") or ""),
        "userinfo_endpoint": str(payload.get("userinfo_endpoint") or ""),
    }
    if not all(metadata.values()):
        raise AAMError("aam_discovery_failed", "AAM discovery 缺少必要端点")
    return {key: _validate_url(value, key) for key, value in metadata.items()}


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(next_path: str) -> tuple[str, str]:
    if not settings.aam_ready():
        raise AAMError("aam_disabled", "AAM 登录未启用")
    metadata = get_aam_metadata()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = _pkce_pair()
    record = {
        "next": safe_next_path(next_path),
        "verifier": verifier if settings.AAM_PKCE else "",
        "nonce": nonce,
        "created": int(time.time()),
    }
    get_state_store().set(_STATE_PREFIX + state, json.dumps(record), _STATE_TTL_SECONDS)
    params = {
        "response_type": "code",
        "client_id": settings.AAM_CLIENT_ID,
        "redirect_uri": settings.AAM_REDIRECT_URI,
        "scope": settings.AAM_SCOPES,
        "state": state,
        "nonce": nonce,
    }
    if settings.AAM_PKCE:
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
    separator = "&" if "?" in metadata["authorization_endpoint"] else "?"
    return metadata["authorization_endpoint"] + separator + urlencode(params), state


def consume_state(state: Optional[str]) -> dict[str, Any]:
    if not isinstance(state, str) or not 16 <= len(state) <= 256:
        raise AAMError("aam_state_invalid", "AAM state 无效")
    store = get_state_store()
    key = _STATE_PREFIX + state
    raw = store.get(key)
    if not raw:
        raise AAMError("aam_state_invalid", "AAM 登录状态无效或已过期")
    # Delete before validation so the same state cannot be used twice.
    if not store.delete(key):
        raise AAMError("aam_state_invalid", "AAM 登录状态已使用")
    try:
        record = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise AAMError("aam_state_invalid", "AAM 登录状态损坏") from exc
    if not isinstance(record, dict):
        raise AAMError("aam_state_invalid", "AAM 登录状态损坏")
    record["next"] = safe_next_path(record.get("next"))
    return record


def exchange_code(code: str, state_record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise AAMError("aam_code_invalid", "AAM 授权码无效")
    metadata = get_aam_metadata()
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.AAM_REDIRECT_URI,
        "client_id": settings.AAM_CLIENT_ID,
    }
    verifier = state_record.get("verifier")
    if verifier:
        form["code_verifier"] = verifier
    auth = None
    method = settings.AAM_TOKEN_AUTH_METHOD
    if settings.AAM_CLIENT_SECRET:
        if method == "client_secret_post":
            form["client_secret"] = settings.AAM_CLIENT_SECRET
        else:
            auth = (settings.AAM_CLIENT_ID, settings.AAM_CLIENT_SECRET)
    try:
        with _http_client() as client:
            token_response = client.post(
                metadata["token_endpoint"],
                data=form,
                auth=auth,
                headers={"Accept": "application/json"},
            )
            if token_response.status_code != 200:
                logger.warning("[AAM] token endpoint returned HTTP %s", token_response.status_code)
                raise AAMError("aam_token_failed", "AAM 令牌交换失败")
            token_payload = token_response.json()
            access_token = token_payload.get("access_token") if isinstance(token_payload, dict) else None
            if not isinstance(access_token, str) or not access_token:
                raise AAMError("aam_token_failed", "AAM 未返回 access_token")
            userinfo_response = client.get(
                metadata["userinfo_endpoint"],
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            if userinfo_response.status_code != 200:
                logger.warning("[AAM] userinfo endpoint returned HTTP %s", userinfo_response.status_code)
                raise AAMError("aam_userinfo_failed", "AAM 用户信息校验失败")
            claims = userinfo_response.json()
    except AAMError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AAM] token/userinfo request failed: %s", type(exc).__name__)
        raise AAMError("aam_provider_unreachable", "AAM 服务暂时不可用") from exc
    if not isinstance(claims, dict):
        raise AAMError("aam_userinfo_failed", "AAM 用户信息格式不合法")
    return claims


def _claim_text(claims: dict[str, Any], name: str, max_length: int = _SAFE_CLAIMS_MAX) -> str:
    if not name:
        return ""
    value = claims.get(name)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_length]


def _role_map() -> dict[str, str]:
    try:
        raw = json.loads(settings.AAM_ROLE_MAP or "{}")
    except (TypeError, ValueError):
        logger.warning("[AAM] OPS_AAM_ROLE_MAP 不是合法 JSON，已忽略")
        return {}
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for claim_value, role in raw.items():
        if isinstance(claim_value, str) and role in _ROLE_LEVEL:
            result[claim_value] = str(role)
    return result


def role_for_claims(claims: dict[str, Any]) -> str:
    default = settings.AAM_DEFAULT_ROLE if settings.AAM_DEFAULT_ROLE in _ROLE_LEVEL else "viewer"
    if not settings.AAM_ROLE_CLAIM:
        return default
    value = claims.get(settings.AAM_ROLE_CLAIM)
    values: list[str] = []
    if isinstance(value, str):
        values = [part.strip() for part in re.split(r"[, ]+", value) if part.strip()]
    elif isinstance(value, list):
        values = [str(item).strip() for item in value if isinstance(item, str) and item.strip()]
    mapping = _role_map()
    roles = [mapping[item] for item in values if item in mapping]
    if not roles:
        return default
    return max(roles, key=lambda role: _ROLE_LEVEL.get(role, 0))


def _username_candidate(claims: dict[str, Any], subject: str, db: Session) -> str:
    claim_name = _claim_text(claims, settings.AAM_USERNAME_CLAIM, 64)
    if _USERNAME_RE.fullmatch(claim_name):
        existing = db.query(User).filter(User.username == claim_name).first()
        if existing is None or existing.aam_subject == subject:
            return claim_name
    fallback = "aam_" + hashlib.sha256(subject.encode("utf-8")).hexdigest()[:16]
    existing = db.query(User).filter(User.username == fallback).first()
    if existing is not None and existing.aam_subject != subject:
        fallback = "aam_" + hashlib.sha256((subject + secrets.token_hex(8)).encode("utf-8")).hexdigest()[:20]
    return fallback


def resolve_aam_user(claims: dict[str, Any], db: Session) -> tuple[User, bool]:
    """Find/create the local user bound to the verified AAM subject.

    Existing local accounts are never auto-linked by username/email. A colliding
    AAM username receives an ``aam_<hash>`` local username instead. Roles are
    assigned only at provisioning time; subsequent RBAC changes are local and an
    AAM login never overwrites an administrator's role decision.
    """
    subject = _claim_text(claims, "sub", 255)
    if not subject:
        raise AAMError("aam_claims_invalid", "AAM 用户信息缺少 sub")
    email = _claim_text(claims, settings.AAM_EMAIL_CLAIM, 128)
    if settings.AAM_ALLOWED_EMAIL_DOMAINS:
        domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
        if domain not in settings.AAM_ALLOWED_EMAIL_DOMAINS:
            raise AAMError("aam_email_not_allowed", "AAM 账号邮箱域不在允许列表中")

    user = db.query(User).filter(User.aam_subject == subject).first()
    created = False
    if user is None:
        if not settings.AAM_AUTO_CREATE_USERS:
            raise AAMError("aam_user_not_provisioned", "AAM 账号尚未在本地开通")
        username = _username_candidate(claims, subject, db)
        full_name = _claim_text(claims, settings.AAM_DISPLAY_NAME_CLAIM, 128) or username
        role = role_for_claims(claims)
        user = User(
            username=username,
            password_hash=hash_password(secrets.token_urlsafe(48)),
            full_name=full_name,
            role=role,
            email=email or f"{username}@aam.local",
            is_active=True,
            aam_subject=subject,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        created = True
        logger.info("[AAM] provisioned user %s with role %s", user.username, user.role)
    else:
        if not user.is_active:
            raise AAMError("aam_user_disabled", "该 AAM 账号在本地已被禁用")
        changed = False
        full_name = _claim_text(claims, settings.AAM_DISPLAY_NAME_CLAIM, 128)
        if full_name and full_name != user.full_name:
            user.full_name = full_name
            changed = True
        if email and email != user.email:
            user.email = email
            changed = True
        if changed:
            db.commit()
            db.refresh(user)
    return user, created
