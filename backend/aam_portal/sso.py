"""AAM identity-provider SSO: HTML login page, `aam_sso` session cookie and logout helpers."""
from __future__ import annotations

import html
import secrets
from datetime import timedelta
from typing import Dict, Optional
from urllib.parse import urlsplit

from fastapi import Request, Response
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamPolicyConfig, AamSession
from backend.aam_portal.service import (
    enforce_max_concurrent_sessions,
    get_default_policy,
    is_session_idle_expired,
    record_aam_audit,
)
from backend.core.config import settings
from backend.core.security import hash_password, verify_password
from backend.core.time_utils import utc_now
from backend.models.models import User

SSO_COOKIE_NAME = "aam_sso"
SSO_CLIENT_ID = "aam-sso"
SSO_SESSION_PREFIX = "sso-"

# Constant-cost dummy hash so unknown usernames cost one PBKDF2 verification as well.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_hex(32))

# Fields carried through the login form so the authorize request can be resumed.
FORM_FIELDS = (
    "client_id",
    "redirect_uri",
    "response_type",
    "scope",
    "state",
    "nonce",
    "code_challenge",
    "code_challenge_method",
    "prompt",
)


def is_https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


def sso_timeout_minutes(db: Session) -> int:
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    minutes = int(policy.session_timeout_minutes) if policy and policy.session_timeout_minutes else 30
    return max(1, minutes)


def wants_html(request: Request) -> bool:
    return "text/html" in request.headers.get("accept", "").lower()


def authenticate_local_user(db: Session, username: str, password: str) -> Optional[User]:
    """Check `users` table credentials; always pays one password verification."""
    user = db.query(User).filter(User.username == username.strip()).first()
    ok = verify_password(password or "", user.password_hash if user else _DUMMY_PASSWORD_HASH)
    if user is None or not ok or not user.is_active:
        return None
    return user


def create_sso_session(
    db: Session,
    user: User,
    request: Request,
    *,
    mfa_verified: bool = False,
) -> tuple[str, int]:
    """Persist an active AAM SSO session; returns (cookie value, max-age seconds)."""
    ip = request.client.host if request.client else "127.0.0.1"
    enforce_max_concurrent_sessions(
        db,
        user.username,
        client_id=SSO_CLIENT_ID,
        actor=user.username,
        ip_address=ip,
    )
    minutes = sso_timeout_minutes(db)
    now = utc_now()
    session_id = f"{SSO_SESSION_PREFIX}{secrets.token_urlsafe(32)}"
    db.add(
        AamSession(
            session_id=session_id,
            subject=f"aam-{user.username}"[:128],
            username=user.username,
            display_name=user.full_name or user.username,
            role=user.role,
            client_id=SSO_CLIENT_ID,
            ip_address=ip,
            user_agent=request.headers.get("user-agent", "Browser")[:250],
            mfa_verified=mfa_verified,
            status="active",
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(minutes=minutes),
            seeded_demo=False,
        )
    )
    return session_id, minutes * 60


def set_sso_cookie(response: Response, request: Request, value: str, max_age: int) -> None:
    response.set_cookie(
        key=SSO_COOKIE_NAME,
        value=value,
        max_age=max_age,
        path="/",
        httponly=True,
        secure=is_https(request),
        samesite="lax",
    )


def clear_sso_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=SSO_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=is_https(request),
        samesite="lax",
    )


def current_sso_session(db: Session, request: Request) -> Optional[AamSession]:
    """Return the active, non-expired, non-idle-locked `aam_sso` session, else None."""
    raw = request.cookies.get(SSO_COOKIE_NAME)
    if not raw or not raw.startswith(SSO_SESSION_PREFIX):
        return None
    sess = db.query(AamSession).filter(AamSession.session_id == raw).first()
    if sess is None or sess.client_id != SSO_CLIENT_ID or sess.status != "active":
        return None
    now = utc_now()
    if sess.expires_at < now:
        return None
    policy = get_default_policy(db)
    if is_session_idle_expired(sess, policy, now=now):
        sess.status = "revoked"
        sess.revoked_at = now
        sess.revoked_by = "policy:idle_lock"
        db.commit()
        return None
    sess.last_seen_at = now
    db.commit()
    return sess


def current_sso_user(db: Session, request: Request) -> Optional[User]:
    """The local user behind a valid `aam_sso` cookie, else None."""
    sess = current_sso_session(db, request)
    if sess is None:
        return None
    user = db.query(User).filter(User.username == sess.username).first()
    if user is None or not user.is_active:
        return None
    return user


def end_sso_session(db: Session, request: Request, *, actor_ip: str) -> None:
    raw = request.cookies.get(SSO_COOKIE_NAME)
    if not raw:
        return
    sess = db.query(AamSession).filter(AamSession.session_id == raw).first()
    if sess is None or sess.status != "active":
        return
    sess.status = "ended"
    sess.revoked_at = utc_now()
    sess.revoked_by = sess.username
    record_aam_audit(
        db,
        event_type="SSO_LOGOUT",
        actor=sess.username,
        subject=sess.subject,
        client_id=SSO_CLIENT_ID,
        ip_address=actor_ip,
        status="success",
        detail="AAM SSO \u4f1a\u8bdd\u9000\u51fa",
    )
    db.commit()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}".lower()


def is_allowed_post_logout_redirect(url: Optional[str]) -> bool:
    if not url:
        return False
    origin = _origin(url)
    if not origin:
        return False
    allowed = {_origin(item) for item in settings.AAM_POST_LOGOUT_REDIRECTS}
    allowed.discard("")
    return origin in allowed


_LOGIN_CSS = """
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
background:radial-gradient(circle at 20% 10%,#3a0d12 0,#120708 55%,#050202 100%);
font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;color:#f4eaea}
.card{width:100%;max-width:400px;margin:24px;padding:34px 32px 28px;background:#1b0d0f;
border:1px solid #4a1a20;border-top:4px solid #c8102e;border-radius:6px;box-shadow:0 20px 50px rgba(0,0,0,.6)}
h1{margin:0 0 4px;font-size:20px;letter-spacing:.5px}.sub{margin:0 0 22px;color:#b99a9d;font-size:13px}
label{display:block;margin:14px 0 6px;font-size:13px;color:#d9c3c5}
input[type=text],input[type=password]{width:100%;padding:10px 12px;border:1px solid #5a2a30;border-radius:4px;
background:#0d0506;color:#fff;font-size:14px;outline:none}
input:focus{border-color:#c8102e;box-shadow:0 0 0 2px rgba(200,16,46,.25)}
button{width:100%;margin-top:22px;padding:11px;border:0;border-radius:4px;background:#c8102e;color:#fff;
font-size:15px;font-weight:600;cursor:pointer}button:hover{background:#a50d26}
.err{margin:0 0 6px;padding:9px 12px;border:1px solid #8a1f2c;border-radius:4px;background:#3a0d12;
color:#ff9aa5;font-size:13px}.foot{margin-top:18px;color:#8d7376;font-size:12px;text-align:center}
"""

# The login / forced-change pages link this same-origin file instead of embedding the CSS:
# under `style-src 'self'` (OPS_CSP_STRICT_STYLE) the browser refuses an inline <style>.
LOGIN_CSS_PATH = "/oauth/login.css"
LOGIN_CSS = _LOGIN_CSS.strip()
_LOGIN_CSS_LINK = f'<link rel="stylesheet" href="{LOGIN_CSS_PATH}">'


def render_login_page(
    fields: Dict[str, Optional[str]],
    *,
    client_name: str,
    error: str = "",
    username: str = "",
    show_otp: bool = False,
) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{name}" value="{html.escape(fields.get(name) or "", quote=True)}">'
        for name in FORM_FIELDS
    )
    error_html = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    otp_html = (
        "<label for=\"otp\">\u52a8\u6001\u53e3\u4ee4 (TOTP)</label>"
        "<input id=\"otp\" name=\"otp\" type=\"text\" inputmode=\"numeric\" "
        "autocomplete=\"one-time-code\" maxlength=\"6\" placeholder=\"6\u4f4d\u6570\u5b57\" required>"
        if show_otp
        else ""
    )
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>AAM \u7edf\u4e00\u8eab\u4efd\u8ba4\u8bc1</title>"
        f"{_LOGIN_CSS_LINK}</head><body><main class=\"card\">"
        "<h1>AAM \u7edf\u4e00\u8eab\u4efd\u4e0e\u8ba4\u8bc1\u4e2d\u5fc3</h1>"
        f"<p class=\"sub\">\u767b\u5f55\u540e\u7ee7\u7eed\u8bbf\u95ee\uff1a{html.escape(client_name)}</p>"
        f"{error_html}"
        "<form method=\"post\" action=\"/oauth/authorize\" autocomplete=\"on\">"
        f"{hidden}"
        "<label for=\"username\">\u7528\u6237\u540d</label>"
        f"<input id=\"username\" name=\"username\" type=\"text\" autocomplete=\"username\" required autofocus value=\"{html.escape(username, quote=True)}\">"
        "<label for=\"password\">\u5bc6\u7801</label>"
        "<input id=\"password\" name=\"password\" type=\"password\" autocomplete=\"current-password\" required>"
        f"{otp_html}"
        "<button type=\"submit\">\u767b\u5f55</button></form>"
        "<p class=\"foot\">\u5728\u6b64\u767b\u5f55\u4e00\u6b21\uff0c\u5373\u53ef\u514d\u5bc6\u8fdb\u5165\u5176\u5b83\u5b50\u7cfb\u7edf</p>"
        "</main></body></html>"
    )


def render_password_change_page(
    fields: Dict[str, Optional[str]],
    *,
    client_name: str,
    username: str,
    reason: str = "",
    error: str = "",
    show_otp: bool = False,
) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{name}" value="{html.escape(fields.get(name) or "", quote=True)}">'
        for name in FORM_FIELDS
    )
    reason_html = (
        f'<p class="sub">{html.escape(reason)}</p>'
        if reason
        else f'<p class="sub">访问 {html.escape(client_name)} 前需要更新口令</p>'
    )
    error_html = f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""
    otp_html = (
        "<label for=\"otp\">动态口令 (TOTP)</label>"
        "<input id=\"otp\" name=\"otp\" type=\"text\" inputmode=\"numeric\" "
        "autocomplete=\"one-time-code\" maxlength=\"6\" placeholder=\"6位数字\" required>"
        if show_otp
        else ""
    )
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>AAM 强制修改口令</title>"
        f"{_LOGIN_CSS_LINK}</head><body><main class=\"card\">"
        "<h1>AAM 安全口令更新</h1>"
        f"{reason_html}"
        f"{error_html}"
        "<form method=\"post\" action=\"/oauth/change-password\" autocomplete=\"off\">"
        f"{hidden}"
        f"<input type=\"hidden\" name=\"username\" value=\"{html.escape(username, quote=True)}\">"
        "<label for=\"current_password\">当前口令</label>"
        "<input id=\"current_password\" name=\"current_password\" type=\"password\" autocomplete=\"current-password\" required>"
        f"{otp_html}"
        "<label for=\"new_password\">新口令（至少12位，含大小写字母、数字与特殊字符）</label>"
        "<input id=\"new_password\" name=\"new_password\" type=\"password\" autocomplete=\"new-password\" required>"
        "<label for=\"confirm_password\">确认新口令</label>"
        "<input id=\"confirm_password\" name=\"confirm_password\" type=\"password\" autocomplete=\"new-password\" required>"
        "<button type=\"submit\">更新口令并继续登录</button></form>"
        "<p class=\"foot\">禁止与当前及最近 5 次历史口令重复</p>"
        "</main></body></html>"
    )
