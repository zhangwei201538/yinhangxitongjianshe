"""Opaque refresh tokens: creation, single-use rotation and revocation.

Refresh tokens never touch URL query strings or JavaScript-visible storage. The raw token
lives only in an HttpOnly SameSite=Strict cookie; the server stores a SHA-256 hash in the
shared state store (Redis or memory) together with the username, password fingerprint and
expiry. Rotation is enforced by atomically deleting the old hash before issuing a new one.
"""

import hashlib
import json
import secrets
import time
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.security import is_session_revoked, password_fingerprint
from backend.core.state_store import get_state_store
from backend.core.time_utils import utc_now

REFRESH_PREFIX = "auth:refresh:"


class AAMSessionEndedError(RuntimeError):
    """The backing AAM SSO session was ended/revoked/expired."""


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _key(raw_token: str) -> str:
    return f"{REFRESH_PREFIX}{_token_hash(raw_token)}"


def new_session_id() -> str:
    return secrets.token_urlsafe(18)


def create_refresh_token(
    user, sid: str, aam_sid: Optional[str] = None, aam_sid_exp: Optional[int] = None
) -> Tuple[str, int]:
    """Return (raw_token, ttl_seconds). Only the hash is persisted server-side."""
    ttl = max(60, int(settings.REFRESH_TOKEN_DAYS * 86400))
    raw = secrets.token_urlsafe(48)
    payload = {
        "sub": user.username,
        "pv": password_fingerprint(user.password_hash),
        "tv": int(getattr(user, "token_version", 0) or 0),
        "exp": int(time.time()) + ttl,
        "sid": sid,
    }
    if aam_sid:
        payload["aam_sid"] = str(aam_sid)
        if aam_sid_exp is not None:
            payload["aam_sid_exp"] = int(aam_sid_exp)
    record = json.dumps(payload, separators=(",", ":"))
    get_state_store().set(_key(raw), record, ttl)
    return raw, ttl


def consume_refresh_token(raw_token: Optional[str], db: Session):
    """Validate and burn a refresh token. Returns (active User, session id) or None.

    Deletion is atomic: a replayed (already rotated) token cannot be used twice.
    """
    from backend.models.models import User

    if not raw_token:
        return None
    key = _key(raw_token)
    record = get_state_store().get(key)
    if not record:
        return None
    # Atomic single-use: the second concurrent caller sees False and fails.
    if not get_state_store().delete(key):
        return None
    try:
        payload = json.loads(record)
    except Exception:  # noqa: BLE001
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    aam_sid = payload.get("aam_sid")
    if aam_sid:
        aam_sid_exp = payload.get("aam_sid_exp")
        if aam_sid_exp is not None and int(aam_sid_exp) < int(time.time()):
            raise AAMSessionEndedError("aam session expired")
        # Function-level import avoids a module import cycle (AAM models import core database).
        from backend.aam_portal.models import AamSession

        session_row = db.query(AamSession).filter(AamSession.session_id == str(aam_sid)).first()
        if (
            session_row is None
            or session_row.status != "active"
            or session_row.expires_at is None
            or session_row.expires_at < utc_now()
        ):
            raise AAMSessionEndedError("aam session ended")
        # AAM issues per-token AamSession rows while the browser login lives in an
        # ``aam-sso`` session row. /oauth/logout ends that SSO row without mutating
        # per-token rows (backend/aam_portal is owned by antigravity), so if SSO rows
        # exist for this user require at least one still-active SSO session.
        sso_row = (
            db.query(AamSession)
            .filter(AamSession.client_id == "aam-sso", AamSession.username == session_row.username)
            .order_by(AamSession.id.desc())
            .first()
        )
        if sso_row is not None and not (
            sso_row.status == "active" and sso_row.expires_at is not None and sso_row.expires_at >= utc_now()
        ):
            raise AAMSessionEndedError("aam sso session ended")
    sid = payload.get("sid")
    if not sid or is_session_revoked(sid):
        return None
    username = payload.get("sub")
    if not username:
        return None
    user = db.query(User).filter(User.username == username, User.is_active == True).first()  # noqa: E712
    if not user:
        return None
    if payload.get("pv") != password_fingerprint(user.password_hash):
        return None
    try:
        if int(payload.get("tv", -1)) != int(getattr(user, "token_version", 0) or 0):
            return None
    except (TypeError, ValueError):
        return None
    return user, str(sid)


def peek_refresh_session(raw_token: Optional[str]) -> Optional[str]:
    """Read a refresh token's session id without consuming it (used by logout)."""
    if not raw_token:
        return None
    try:
        payload = json.loads(get_state_store().get(_key(raw_token)) or "{}")
    except Exception:  # noqa: BLE001
        return None
    sid = payload.get("sid")
    return str(sid) if sid else None


def peek_refresh_aam_binding(raw_token: Optional[str]) -> tuple[Optional[str], Optional[int]]:
    """Read (aam_sid, aam_sid_exp) before consuming, so rotation preserves the binding."""
    if not raw_token:
        return None, None
    try:
        payload = json.loads(get_state_store().get(_key(raw_token)) or "{}")
    except Exception:  # noqa: BLE001
        return None, None
    aam_sid = payload.get("aam_sid")
    aam_sid_exp = payload.get("aam_sid_exp")
    try:
        exp_int = int(aam_sid_exp) if aam_sid_exp is not None else None
    except (TypeError, ValueError):
        exp_int = None
    return (str(aam_sid), exp_int) if aam_sid else (None, None)


def revoke_refresh_token(raw_token: Optional[str]) -> None:
    if raw_token:
        get_state_store().delete(_key(raw_token))
