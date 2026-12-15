import hmac
import logging
import secrets
from typing import Optional
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.time_utils import utc_now
from backend.core.security import (
    decode_access_token,
    get_current_user,
    hash_password,
    issue_user_token,
    issue_ws_ticket,
    login_ip_limiter,
    login_limiter,
    revoke_access_token,
    verify_password,
)
from backend.core.token_service import (
    consume_refresh_token,
    create_refresh_token,
    new_session_id,
    peek_refresh_session,
    revoke_refresh_token,
)
from backend.models.models import User
from backend.schemas.schemas import LoginRequest, TokenResponse, UserOut
from backend.services.audit_service import record_audit
from backend.services.aam_service import (
    AAMError,
    build_authorization_url,
    consume_state,
    exchange_code,
    resolve_aam_user,
    safe_next_path,
)
from backend.services.session_control import invalidate_session

router = APIRouter(prefix="/auth", tags=["认证与权限"])
logger = logging.getLogger("uvicorn.error")

REFRESH_COOKIE_NAME = "aether_ops_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"
AAM_STATE_COOKIE_NAME = "aether_ops_aam_state"
AAM_COOKIE_PATH = "/api/v1/auth/aam"

# Constant-cost dummy hash: unknown usernames still run one PBKDF2 verification
# so response timing cannot be used to enumerate accounts.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(32))


def _is_https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


def _same_origin(request: Request) -> bool:
    """CSRF defense for the only cookie-authenticated endpoints.

    Access tokens are sent via Authorization headers (never cookies), so state-changing
    API calls are immune to CSRF. Refresh/logout rely on the HttpOnly SameSite=Strict
    cookie; an explicit Origin check rejects cross-site form/fetch attempts as defense in depth.
    """
    origin = request.headers.get("origin")
    if not origin:
        return True  # non-browser clients (CLI/tests); no cookie-driven CSRF surface
    # Preserve the public host when deployed behind a reverse proxy that rewrites Host.
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip() or request.headers.get("host", "")
    return bool(host) and urlsplit(origin).netloc == host


def _set_refresh_cookie(response: Response, request: Request, raw_token: str, ttl_seconds: int) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        max_age=ttl_seconds,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="strict",
    )


def _clear_refresh_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="strict",
    )


def _set_aam_state_cookie(response: Response, request: Request, state: str) -> None:
    response.set_cookie(
        key=AAM_STATE_COOKIE_NAME,
        value=state,
        max_age=300,
        path=AAM_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
    )


def _clear_aam_state_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=AAM_STATE_COOKIE_NAME,
        path=AAM_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
    )


def _start_session(user: User, request: Request, response: Response):
    token = _start_session(user, request, response)
    return token


def _aam_frontend_redirect(
    next_path: str, request: Request, *, error: Optional[str] = None
) -> RedirectResponse:
    query = {"next": safe_next_path(next_path)}
    if error:
        query["aam_error"] = error
    else:
        query["aam"] = "success"
    response = RedirectResponse(f"/login?{urlencode(query)}", status_code=status.HTTP_303_SEE_OTHER)
    _clear_aam_state_cookie(response, request)
    return response


@router.get("/config")
def auth_config():
    """Public, unauthenticated UI bootstrap flags (no secrets, no account data)."""
    return {
        "demo_mode": settings.DEMO_MODE,
        "aam_enabled": settings.aam_ready(),
        "aam_required": bool(settings.AAM_REQUIRED),
        "aam_provider_name": settings.AAM_PROVIDER_NAME if settings.aam_ready() else "AAM",
        "local_login_enabled": not settings.AAM_REQUIRED,
    }


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    if settings.AAM_REQUIRED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="当前已启用 AAM 强制登录，请使用 AAM 统一身份验证",
        )
    client_ip = request.client.host if request.client else "127.0.0.1"
    limiter_key = f"{client_ip}|{req.username}"
    if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="登录失败次数过多，账号已被临时锁定，请稍后再试",
        )
    user = db.query(User).filter(User.username == req.username).first()
    # Always pay one password-hash verification, even for unknown usernames.
    password_ok = verify_password(
        req.password, user.password_hash if user else _DUMMY_PASSWORD_HASH
    )
    if not user or not password_ok:
        login_limiter.record_failure(limiter_key)
        login_ip_limiter.record_failure(client_ip)
        record_audit(
            db,
            username=req.username,
            module="AUTH",
            action="USER_LOGIN_FAILED",
            target=req.username,
            detail="用户名或密码验证失败",
            client_ip=client_ip,
            status="failed",
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="该账号已被禁用")

    user.last_login_at = utc_now()
    login_limiter.reset(limiter_key)
    # Deliberately NOT resetting login_ip_limiter here: otherwise an attacker
    # could clear the aggregate per-IP password-spray budget by logging into
    # any low-privilege account once between attempts.
    db.commit()
    db.refresh(user)

    sid = new_session_id()
    token = issue_user_token(user, sid)
    refresh_raw, refresh_ttl = create_refresh_token(user, sid)
    _set_refresh_cookie(response, request, refresh_raw, refresh_ttl)
    record_audit(
        db,
        username=user.username,
        module="AUTH",
        action="USER_LOGIN",
        target=user.username,
        detail=f"用户 {user.full_name} ({user.role}) 成功登录管控中心",
        client_ip=client_ip,
        status="success",
    )
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.get("/aam/login")
def aam_login(request: Request, next: str = "/dashboard"):
    """Start AAM/OIDC Authorization Code + PKCE login."""
    if not settings.aam_ready():
        raise HTTPException(status_code=404, detail="AAM 登录未启用")
    try:
        authorization_url, state = build_authorization_url(next)
    except AAMError as exc:
        raise HTTPException(status_code=400, detail=f"AAM 登录初始化失败：{exc.code}") from exc
    response = RedirectResponse(authorization_url, status_code=status.HTTP_302_FOUND)
    _set_aam_state_cookie(response, request, state)
    return response


@router.get("/aam/callback")
def aam_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Consume the AAM callback and create the same refresh-cookie session as local login."""
    if not settings.aam_ready():
        raise HTTPException(status_code=404, detail="AAM 登录未启用")
    next_path = "/dashboard"
    cookie_state = request.cookies.get(AAM_STATE_COOKIE_NAME)
    if not state or not cookie_state or not hmac.compare_digest(state, cookie_state):
        return _aam_frontend_redirect(next_path, request, error="aam_state_invalid")
    client_ip = request.client.host if request.client else "127.0.0.1"
    try:
        record = consume_state(state)
        next_path = record["next"]
        if error:
            raise AAMError("aam_denied", f"AAM 授权未完成: {error[:64]}")
        claims = exchange_code(code or "", record)
        user, created = resolve_aam_user(claims, db)
        if not user.is_active:
            raise AAMError("aam_user_disabled", "该 AAM 账号在本地已被禁用")
        user.last_login_at = utc_now()
        db.commit()
        db.refresh(user)
        sid = new_session_id()
        refresh_raw, refresh_ttl = create_refresh_token(user, sid)
        response = _aam_frontend_redirect(next_path, request)
        _set_refresh_cookie(response, request, refresh_raw, refresh_ttl)
        record_audit(
            db,
            username=user.username,
            module="AUTH",
            action="AAM_LOGIN",
            target=user.username,
            detail=(
                f"AAM 登录验证成功（{'新开通' if created else '已有账号'}），角色={user.role}"
            ),
            client_ip=client_ip,
            status="success",
        )
        return response
    except AAMError as exc:
        db.rollback()
        try:
            record_audit(
                db,
                username="aam",
                module="AUTH",
                action="AAM_LOGIN_FAILED",
                target="aam",
                detail=f"AAM 登录失败：{exc.code}",
                client_ip=client_ip,
                status="failed",
            )
        except Exception:  # noqa: BLE001
            db.rollback()
        return _aam_frontend_redirect(next_path, request, error=exc.code)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("[AAM] callback processing failed")
        return _aam_frontend_redirect(next_path, request, error="aam_internal_error")


@router.post("/refresh", response_model=TokenResponse)
def refresh_session(request: Request, response: Response, db: Session = Depends(get_db)):
    """Rotate the refresh cookie and mint a short-lived access token.

    The refresh token is never returned in the JSON body or placed in a URL; it is only
    read from the HttpOnly cookie and atomically consumed (single-use rotation).
    """
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站刷新请求被拒绝")
    raw = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw:
        raise HTTPException(status_code=401, detail="缺少刷新凭据，请重新登录")
    consumed = consume_refresh_token(raw, db)
    if not consumed:
        # Do NOT clear the cookie here: with concurrent tabs this may be a stale/replayed
        # token while another tab has already rotated the cookie. Clearing would delete
        # the winner's fresh cookie and log the whole browser out. Logout clears explicitly.
        raise HTTPException(status_code=401, detail="刷新凭据无效或已被使用，请重新登录")

    user, sid = consumed
    access = issue_user_token(user, sid)
    new_raw, new_ttl = create_refresh_token(user, sid)
    _set_refresh_cookie(response, request, new_raw, new_ttl)
    return TokenResponse(access_token=access, user=UserOut.model_validate(user))


@router.post("/logout")
def logout(request: Request, response: Response):
    """Idempotent logout: revoke the refresh token and denylist the access-token jti."""
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="跨站登出请求被拒绝")
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    # Revoke the whole login session so every tab sharing this refresh cookie is logged out
    # on its next request, and close its live WebSocket connections in this process.
    cookie_sid = peek_refresh_session(raw_refresh)
    if cookie_sid:
        invalidate_session(cookie_sid, "用户登出，会话已吊销")
    revoke_refresh_token(raw_refresh)

    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        payload = decode_access_token(authorization.split(" ", 1)[1].strip())
        revoke_access_token(payload)
        payload_sid = str(payload.get("sid") or "") if payload else ""
        if payload_sid and payload_sid != cookie_sid:
            invalidate_session(payload_sid, "用户登出，会话已吊销")

    _clear_refresh_cookie(response, request)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)):
    return UserOut.model_validate(current_user)


@router.post("/ws-ticket")
def create_ws_ticket(current_user: User = Depends(get_current_user)):
    """Issue a short-lived single-use ticket bound to the current login session."""
    from backend.core.config import settings

    sid = getattr(current_user, "auth_sid", None)
    if not sid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录会话标识缺失，请重新登录")
    return {"ticket": issue_ws_ticket(current_user, str(sid)), "expires_in": settings.WS_TICKET_SECONDS}
