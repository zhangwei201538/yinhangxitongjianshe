import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.state_store import get_state_store

security_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, digest = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(
    payload: Dict[str, Any], expires_minutes: Optional[int] = None, expires_seconds: Optional[int] = None
) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    ttl = expires_seconds if expires_seconds is not None else (expires_minutes or settings.TOKEN_EXPIRE_MINUTES) * 60
    exp = int(time.time()) + ttl
    body = {**payload, "exp": exp, "iat": int(time.time())}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    b_b64 = _b64url_encode(json.dumps(body, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        f"{h_b64}.{b_b64}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{h_b64}.{b_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        h_b64, b_b64, s_b64 = parts
        expected_sig = hmac.new(
            settings.SECRET_KEY.encode("utf-8"),
            f"{h_b64}.{b_b64}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(_b64url_encode(expected_sig), s_b64):
            return None
        payload = json.loads(_b64url_decode(b_b64).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def password_fingerprint(password_hash: str) -> str:
    """Short digest of the stored hash; embedded in tokens so a password change invalidates them."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def issue_user_token(user, sid: str) -> str:
    return create_access_token(
        {
            "sub": user.username,
            "role": user.role,
            "typ": "access",
            "pv": password_fingerprint(user.password_hash),
            "jti": secrets.token_urlsafe(16),
            "sid": sid,
        },
        expires_seconds=settings.ACCESS_TOKEN_SECONDS if settings.ACCESS_TOKEN_SECONDS > 0 else None,
        expires_minutes=settings.ACCESS_TOKEN_MINUTES,
    )


def revoke_access_token(payload: Optional[Dict[str, Any]]) -> None:
    """Put an access token's jti on the shared denylist until its natural expiry."""
    if not payload:
        return
    jti = payload.get("jti")
    if not jti:
        return
    ttl = int(payload.get("exp", 0)) - int(time.time())
    if ttl > 0:
        get_state_store().set(f"auth:revoked:{jti}", "1", ttl)


def is_access_token_revoked(jti: str) -> bool:
    return get_state_store().get(f"auth:revoked:{jti}") is not None


def _access_token_max_ttl_seconds() -> int:
    if settings.ACCESS_TOKEN_SECONDS > 0:
        return max(60, settings.ACCESS_TOKEN_SECONDS)
    return max(60, settings.ACCESS_TOKEN_MINUTES * 60)


def revoke_session(sid: Optional[str]) -> None:
    """Revoke an entire login session (all tabs sharing the refresh cookie)."""
    if sid:
        get_state_store().set(f"auth:revoked_sid:{sid}", "1", _access_token_max_ttl_seconds())


def is_session_revoked(sid: Optional[str]) -> bool:
    return bool(sid) and get_state_store().get(f"auth:revoked_sid:{sid}") is not None


def issue_ws_ticket(user, sid: str) -> str:
    """Short-lived, single-use ticket bound to the login session (sid)."""
    jti = secrets.token_urlsafe(16)
    return create_access_token(
        {
            "sub": user.username,
            "typ": "ws",
            "jti": jti,
            "pv": password_fingerprint(user.password_hash),
            "sid": sid,
        },
        expires_seconds=settings.WS_TICKET_SECONDS,
    )


def _user_epoch_key(username: str) -> str:
    return f"auth:user_epoch:{username}"


def current_user_security_epoch(username: str) -> int:
    try:
        return int(get_state_store().get(_user_epoch_key(username)) or 0)
    except (TypeError, ValueError):
        return 0


def bump_user_security_epoch(username: str) -> int:
    """Invalidate WS connections of this user across workers (checked per message/poll)."""
    return get_state_store().incr(_user_epoch_key(username))


@dataclass(frozen=True)
class WsIdentity:
    username: str
    role: str
    sid: str
    epoch: int
    pv: str


def consume_ws_ticket(ticket: Optional[str], db: Session) -> Optional[WsIdentity]:
    """Validate and burn a WS ticket. Returns the bound identity or None."""
    from backend.models.models import User

    payload = decode_access_token(ticket) if ticket else None
    if not payload or payload.get("typ") != "ws" or "sub" not in payload:
        return None
    jti = payload.get("jti")
    sid = payload.get("sid")
    if not jti or not sid:
        return None
    if is_session_revoked(str(sid)):
        return None
    # Atomic set-if-absent: safe across workers when Redis is configured.
    ttl = max(1, int(payload.get("exp", time.time()) - time.time()))
    if not get_state_store().set_if_absent(f"ws:ticket:{jti}", "1", ttl):
        return None
    user = db.query(User).filter(User.username == payload["sub"], User.is_active == True).first()  # noqa: E712
    if not user or payload.get("pv") != password_fingerprint(user.password_hash):
        return None
    return WsIdentity(
        username=user.username,
        role=user.role or "viewer",
        sid=str(sid),
        epoch=current_user_security_epoch(user.username),
        pv=password_fingerprint(user.password_hash),
    )


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    db: Session = Depends(get_db),
):
    from backend.models.models import User

    token = credentials.credentials if credentials and credentials.credentials else None

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供身份认证令牌，请先登录",
        )
    payload = decode_access_token(token)
    if not payload or "sub" not in payload or payload.get("typ") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌无效或已过期，请重新登录",
        )
    jti = payload.get("jti")
    sid = payload.get("sid")
    if not jti or not sid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="令牌缺少吊销标识，请重新登录",
        )
    if is_access_token_revoked(str(jti)) or is_session_revoked(str(sid)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="会话已被登出吊销，请重新登录",
        )
    user = db.query(User).filter(User.username == payload["sub"], User.is_active == True).first()  # noqa: E712
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户不存在或已被禁用",
        )
    if payload.get("pv") != password_fingerprint(user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="密码已变更，请重新登录",
        )
    # Used by /auth/ws-ticket to bind the WS session to this login session.
    user.auth_sid = str(sid)
    return user


ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}


def role_at_least(role: Optional[str], minimum: str) -> bool:
    return ROLE_LEVEL.get(role or "", 0) >= ROLE_LEVEL[minimum]


def require_role(minimum: str):
    """RBAC dependency factory: viewer < operator < admin (role read from DB, not the token)."""

    def _dep(user=Depends(get_current_user)):
        if not role_at_least(user.role, minimum):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"权限不足：该操作需要 {minimum} 及以上角色，当前角色为 {user.role}",
            )
        return user

    return _dep


require_operator = require_role("operator")
require_admin = require_role("admin")


class LoginRateLimiter:
    """Sliding-window login limiter backed by the shared state store (Redis or memory)."""

    namespace = "login:fails"

    def __init__(self, max_failures: int, window_seconds: int, store=None):
        self.max_failures = max_failures
        self.window = window_seconds
        # Explicit stores (tests) win; otherwise resolve lazily on every call so a
        # store rebuilt after startup (or a runtime Redis fallback) is picked up.
        self._store = store

    def _get_store(self):
        return self._store if self._store is not None else get_state_store()

    def _key(self, key: str) -> str:
        return f"{self.namespace}:{key}"

    def is_blocked(self, key: str) -> bool:
        return self._get_store().window_count(self._key(key), self.window) >= self.max_failures

    def record_failure(self, key: str) -> None:
        self._get_store().increment_window(self._key(key), self.window)

    def reset(self, key: str) -> None:
        self._get_store().reset_counter(self._key(key))


login_limiter = LoginRateLimiter(settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCK_SECONDS)
# Aggregate budget for one source IP across all usernames (password spraying).
login_ip_limiter = LoginRateLimiter(settings.LOGIN_IP_MAX_FAILURES, settings.LOGIN_LOCK_SECONDS)


def get_optional_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
    db: Session = Depends(get_db),
):
    try:
        return get_current_user(request, credentials, db)
    except HTTPException:
        return None
