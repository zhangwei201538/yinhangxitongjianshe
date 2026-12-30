import hmac
import logging
import secrets
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.service import check_password_change_required
from backend.core.config import settings
from backend.core.database import get_db
from backend.core.time_utils import utc_now
from backend.core.security import (
    decode_access_token,
    get_current_user,
    hash_password,
    issue_download_ticket,
    issue_user_token,
    issue_ws_ticket,
    login_ip_limiter,
    login_limiter,
    password_needs_rehash,
    revoke_access_token,
    role_at_least,
    verify_password,
)
from backend.core.token_service import (
    AAMSessionEndedError,
    consume_refresh_token,
    create_refresh_token,
    new_session_id,
    peek_refresh_aam_binding,
    peek_refresh_session,
    revoke_refresh_token,
)
from backend.models.models import ServerAsset, User
from backend.schemas.schemas import LoginRequest, PasswordChange, TokenResponse, UserOut
from backend.services.account_password import self_change_password
from backend.services.audit_service import record_audit
from backend.services.aam_service import (
    AAMError,
    _verify_id_token,
    build_authorization_url,
    consume_state,
    exchange_code,
    get_aam_metadata,
    resolve_aam_user,
    safe_next_path,
)
from backend.services.session_control import invalidate_session

router = APIRouter(prefix="/auth", tags=["认证与权限"])
logger = logging.getLogger("uvicorn.error")

REFRESH_COOKIE_NAME = "aether_ops_refresh"
REFRESH_COOKIE_PATH = "/"
AAM_STATE_COOKIE_NAME = "aether_ops_aam_state"
AAM_COOKIE_PATH = "/api/v1/auth/aam"

# Constant-cost dummy hash: unknown usernames still run one PBKDF2 verification
# so response timing cannot be used to enumerate accounts.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(32))


class WsTicketRequest(BaseModel):
    purpose: str = Field(..., pattern=r"^(ssh|logs)$")
    asset_id: Optional[int] = Field(None, ge=1)
    # Optional two-person review token; when supplied it is sealed in server-side ticket state.
    dual_control_token: Optional[str] = Field(None, max_length=512)
    # Optional ITSM change number checked by the production hard gate at WS authorization time.
    change_ticket: Optional[str] = Field(None, max_length=64)


class DownloadTicketRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=1024)


def _is_https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


def _same_origin(request: Request) -> bool:
    """CSRF defense for the only cookie-authenticated endpoints.

    Access tokens are sent via Authorization headers (never cookies), so state-changing
    API calls are immune to CSRF. Refresh/logout rely on the HttpOnly SameSite=Lax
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
        samesite="lax",
    )


def _clear_refresh_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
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


def _wants_html(request: Request) -> bool:
    """Browser navigation sends Accept: text/html; API/CLI clients do not."""
    return "text/html" in (request.headers.get("accept") or "").lower()


_AAM_UNAVAILABLE_CSS = """*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
     background:#f4f5f7;color:#111214;font-family:"Microsoft YaHei","PingFang SC",sans-serif}
.card{width:min(520px,calc(100vw - 32px));background:#fff;border:1px solid #8e1b1d;
      border-top:6px solid #dc4446;padding:28px 30px}
.eyebrow{margin:0 0 8px;color:#8e1b1d;font-size:12px;letter-spacing:.08em;font-weight:700}
h1{margin:0 0 12px;font-family:"Songti SC","SimSun",serif;font-size:24px}
p{margin:0 0 10px;font-size:14px;line-height:1.8;color:#3c4146}
code{font-family:Consolas,monospace;font-size:12.5px;background:#f4f5f7;border:1px solid #e2e5e9;padding:1px 5px}
.actions{margin-top:20px;display:flex;gap:10px;flex-wrap:wrap}
a{display:inline-block;padding:8px 16px;border:1px solid #8d9298;color:#111214;text-decoration:none;font-size:13px}
a.primary{background:#111214;border-color:#111214;color:#fff}
a:hover{opacity:.86}
"""


def _aam_unavailable_page() -> HTMLResponse:
    """503 page shown when a browser opens AAM login on an unconfigured app.

    The CSS is a same-origin file (``/api/v1/auth/aam/unconfigured.css``) instead of an inline
    ``<style>``, which ``style-src 'self'`` (OPS_CSP_STRICT_STYLE) would refuse.
    """
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AAM 统一身份未配置</title>
<link rel="stylesheet" href="{settings.API_PREFIX}/auth/aam/unconfigured.css">
</head>
<body>
<main class="card" role="main">
  <p class="eyebrow">统一身份认证 · AAM OIDC / PKCE</p>
  <h1>AAM 统一身份未配置</h1>
  <p>当前子系统未启用或未完整配置 AAM 单点登录（缺少客户端凭据、回调地址或授权端点）。</p>
  <p>请管理员检查 <code>OPS_AAM_ENABLED</code>、<code>OPS_AAM_REQUIRED</code>
  与 AAM 端点配置后重试；本页面不会显示任何令牌或配置密钥。</p>
  <div class="actions">
    <a class="primary" href="/api/v1/auth/aam/login">重试统一认证</a>
    <a href="/">返回系统首页</a>
  </div>
</main>
</body>
</html>"""
    return HTMLResponse(content=html, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)


def _aam_frontend_redirect(next_path: str, request: Request, *, error: Optional[str] = None) -> Response:
    """Redirect back to the relying app path; failures carry aam_error for the UI.

    Successful logins go straight back to the same-origin ``next`` path (default ``/``).
    No token or authorization code is placed in the redirect URL.
    """
    target = safe_next_path(next_path)
    if error and _wants_html(request):
        # The business SPA automatically starts SSO on every anonymous visit.
        # Stop here until the user explicitly chooses to try again.
        retry = urlencode({"next": target})
        page = HTMLResponse(
            f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>未能完成统一登录</title>
<link rel="stylesheet" href="{settings.API_PREFIX}/auth/aam/unconfigured.css">
<main class="card"><p class="eyebrow">统一身份认证 · AAM</p>
<h1>未能完成统一登录</h1>
<p>本次登录已中止。请重新登录，若仍无法进入，请联系管理员核对账号和应用授权。</p>
<div class="actions"><a class="primary" href="{settings.API_PREFIX}/auth/aam/login?{retry}">重新登录</a></div>
</main></html>""",
            status_code=401,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        _clear_aam_state_cookie(page, request)
        return page
    if error:
        parts = urlsplit(target)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in {"aam_error", "aam"}]
        query.append(("aam_error", error))
        target = urlunsplit(("", "", parts.path or "/", urlencode(query), ""))
    response = RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
    _clear_aam_state_cookie(response, request)
    return response


@router.get("/config")
def auth_config():
    """Public, unauthenticated UI bootstrap flags (no secrets, no account data)."""
    return {
        "demo_mode": settings.SEED_DEMO,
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
    password_ok = verify_password(req.password, user.password_hash if user else _DUMMY_PASSWORD_HASH)
    if not user or not password_ok or not user.is_active:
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

    user.last_login_at = utc_now()
    if password_needs_rehash(user.password_hash):
        # Transparent upgrade from the legacy 100k PBKDF2 format after a successful login.
        user.password_hash = hash_password(req.password)
    login_limiter.reset(limiter_key)
    # Deliberately NOT resetting login_ip_limiter here: otherwise an attacker
    # could clear the aggregate per-IP password-spray budget by logging into
    # any low-privilege account once between attempts.
    password_change_required, password_change_reason = check_password_change_required(db, user)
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
    return TokenResponse(
        access_token=token,
        user=UserOut.model_validate(user),
        password_change_required=password_change_required,
        password_change_reason=password_change_reason,
    )


@router.get("/aam/login")
def aam_login(request: Request, next: str = "/"):
    """Start AAM/OIDC Authorization Code + PKCE login."""
    if not settings.aam_ready():
        if _wants_html(request):
            return _aam_unavailable_page()
        raise HTTPException(status_code=404, detail="AAM 登录未启用")
    try:
        authorization_url, state = build_authorization_url(next)
    except AAMError as exc:
        raise HTTPException(status_code=400, detail=f"AAM 登录初始化失败：{exc.code}") from exc
    response = RedirectResponse(authorization_url, status_code=status.HTTP_302_FOUND)
    _set_aam_state_cookie(response, request, state)
    return response


@router.get("/aam/unconfigured.css", include_in_schema=False)
def aam_unconfigured_stylesheet() -> Response:
    """Stylesheet of the AAM-unconfigured 503 page, linked as a same-origin file."""
    return Response(
        _AAM_UNAVAILABLE_CSS,
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )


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
    next_path = "/"
    cookie_state = request.cookies.get(AAM_STATE_COOKIE_NAME)
    if not state or not cookie_state or not hmac.compare_digest(state, cookie_state):
        return _aam_frontend_redirect(next_path, request, error="aam_state_invalid")
    client_ip = request.client.host if request.client else "127.0.0.1"
    try:
        record = consume_state(state)
        next_path = record["next"]
        if error:
            raise AAMError("aam_denied", f"AAM 授权未完成: {error[:64]}")
        token_result = exchange_code(code or "", record)
        claims = token_result.get("claims", token_result) if isinstance(token_result, dict) else {}
        aam_sid: Optional[str] = None
        aam_sid_exp: Optional[int] = None
        if settings.AAM_SESSION_BINDING:
            verified = _verify_id_token(token_result, record, get_aam_metadata())
            aam_sid = str(verified["sid"])
            aam_sid_exp = int(verified.get("exp", 0)) or None
        user, created = resolve_aam_user(claims, db)
        if not user.is_active:
            raise AAMError("aam_user_disabled", "该 AAM 账号在本地已被禁用")
        user.last_login_at = utc_now()
        db.commit()
        db.refresh(user)
        sid = new_session_id()
        refresh_raw, refresh_ttl = create_refresh_token(user, sid, aam_sid=aam_sid, aam_sid_exp=aam_sid_exp)
        response = _aam_frontend_redirect(next_path, request)
        _set_refresh_cookie(response, request, refresh_raw, refresh_ttl)
        record_audit(
            db,
            username=user.username,
            module="AUTH",
            action="AAM_LOGIN",
            target=user.username,
            detail=(f"AAM 登录验证成功（{'新开通' if created else '已有账号'}），角色={user.role}"),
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
    aam_sid, aam_sid_exp = peek_refresh_aam_binding(raw)
    try:
        consumed = consume_refresh_token(raw, db)
    except AAMSessionEndedError:
        raise HTTPException(status_code=401, detail="统一身份会话已结束，请重新登录") from None
    if not consumed:
        # Do NOT clear the cookie here: with concurrent tabs this may be a stale/replayed
        # token while another tab has already rotated the cookie. Clearing would delete
        # the winner's fresh cookie and log the whole browser out. Logout clears explicitly.
        raise HTTPException(status_code=401, detail="刷新凭据无效或已被使用，请重新登录")

    user, sid = consumed
    access = issue_user_token(user, sid)
    new_raw, new_ttl = create_refresh_token(user, sid, aam_sid=aam_sid, aam_sid_exp=aam_sid_exp)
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


@router.post("/change-password")
def change_password(
    req: PasswordChange,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Self-service password change available on every host that mounts auth.router."""
    self_change_password(
        db,
        current_user,
        old_password=req.old_password,
        new_password=req.new_password,
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"status": "ok"}


@router.post("/ws-ticket")
def create_ws_ticket(
    payload: WsTicketRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Issue a short-lived single-use ticket bound to the current login session."""
    sid = getattr(current_user, "auth_sid", None)
    if not sid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录会话标识缺失，请重新登录")
    if payload.purpose == "ssh":
        if not role_at_least(current_user.role, "operator"):
            record_audit(
                db,
                username=current_user.username,
                module="SSH",
                action="SSH_SESSION_DENIED",
                target=f"asset#{payload.asset_id}",
                detail="角色不足：Web SSH 需要 operator 及以上角色",
                client_ip=request.client.host if request.client else "127.0.0.1",
                status="failed",
            )
            raise HTTPException(status_code=403, detail="权限不足：Web SSH 需要 operator 及以上角色")
        if payload.asset_id is None:
            raise HTTPException(status_code=422, detail="purpose=ssh 时必须提供 asset_id")
        asset = db.query(ServerAsset).filter(ServerAsset.id == payload.asset_id).first()
        if not asset:
            raise HTTPException(status_code=404, detail="目标服务器资产不存在")
        if asset.auth_type == "local":
            if not settings.ALLOW_LOCAL_EXEC:
                record_audit(
                    db,
                    username=current_user.username,
                    module="SSH",
                    action="SSH_SESSION_DENIED",
                    target=f"{asset.hostname} ({asset.ip}:{asset.port})",
                    detail="本机 PTY 执行已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)",
                    client_ip=request.client.host if request.client else "127.0.0.1",
                    status="failed",
                )
                raise HTTPException(status_code=403, detail="管控节点本机执行已被全局禁用")
            if not role_at_least(current_user.role, "admin"):
                record_audit(
                    db,
                    username=current_user.username,
                    module="SSH",
                    action="SSH_SESSION_DENIED",
                    target=f"{asset.hostname} ({asset.ip}:{asset.port})",
                    detail="本机 PTY 仅 admin 可用（当前角色不足）",
                    client_ip=request.client.host if request.client else "127.0.0.1",
                    status="failed",
                )
                raise HTTPException(status_code=403, detail="权限不足：本机 Web SSH 需要 admin 角色")
        dual_token = (payload.dual_control_token or "").strip() or None
        change_ticket = (payload.change_ticket or "").strip() or None
        ticket = issue_ws_ticket(
            current_user,
            str(sid),
            purpose="ssh",
            asset_id=int(asset.id),
            dual_control_token=dual_token,
            change_ticket=change_ticket,
        )
        return {
            "ticket": ticket,
            "expires_in": settings.WS_TICKET_SECONDS,
            "purpose": "ssh",
            "asset_id": int(asset.id),
            "dual_control_bound": bool(dual_token),
        }
    if payload.asset_id is not None:
        raise HTTPException(status_code=422, detail="purpose=logs 时不要提供 asset_id")
    ticket = issue_ws_ticket(current_user, str(sid), purpose="logs")
    return {
        "ticket": ticket,
        "expires_in": settings.WS_TICKET_SECONDS,
        "purpose": "logs",
        "asset_id": None,
    }


@router.post("/download-ticket")
def create_download_ticket(
    payload: DownloadTicketRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mint a 60s one-time ticket for a native browser download of one exact API path."""
    path = payload.path.strip()
    if not path.startswith("/api/v1/") or any(ch in path for ch in "\r\n\x00?"):
        raise HTTPException(status_code=400, detail="下载路径必须为站内 /api/v1/ 绝对路径且不含查询串")
    sid = getattr(current_user, "auth_sid", None)
    try:
        ticket, ttl = issue_download_ticket(current_user, path, sid=str(sid or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit(
        db,
        username=current_user.username,
        module="AUTH",
        action="DOWNLOAD_TICKET_ISSUED",
        target=path,
        detail=f"签发一次性原生下载票据 ttl={ttl}s",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"ticket": ticket, "expires_in": ttl, "path": path}
