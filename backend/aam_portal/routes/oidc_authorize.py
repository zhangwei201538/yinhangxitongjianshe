"""OIDC authorize and forced password change endpoints."""
from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from backend.aam_portal import sso
from backend.aam_portal.governance import (
    HIGH_RISK_LOGIN_ROLES,
    get_governance_policy,
    get_user_identity_claims,
)
from backend.aam_portal.routes.common import ensure_seeded
from backend.aam_portal.routes.oidc_helpers import (
    code_redirect,
    issue_auth_code,
    issue_code_for_user,
    load_client,
    login_page_fields,
)
from backend.aam_portal.service import (
    change_user_password,
    check_password_change_required,
    get_default_policy,
    has_confirmed_totp,
    record_aam_audit,
    verify_user_totp,
)
from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import login_ip_limiter, login_limiter
from backend.models.models import User

router = APIRouter()

DEV_AUTO_APPROVE_CLIENT_ID = "aam-dev-test-client"


def _is_loopback_ip(raw: str) -> bool:
    candidate = (raw or "").strip()
    if not candidate:
        return False
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    return bool(mapped.is_loopback) if mapped is not None else bool(addr.is_loopback)


def _is_loopback_request(request: Request) -> bool:
    """Return True only for direct loopback peers without non-loopback proxy headers."""
    peer = request.client.host if request.client else ""
    if not _is_loopback_ip(peer):
        return False
    if request.headers.get("forwarded"):
        return False
    for header in ("x-forwarded-for", "x-real-ip"):
        raw = request.headers.get(header)
        if not raw:
            continue
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if not parts or any(not _is_loopback_ip(p) for p in parts):
            return False
    return True


@dataclass(frozen=True)
class LoginMfaDecision:
    """Result of evaluating MFA requirements for a user login (authorize and console)."""

    require_mfa: bool
    user_has_totp: bool
    must_verify_mfa: bool
    high_risk_unenrolled: bool


def evaluate_login_mfa_policy(db: Session, user: User) -> LoginMfaDecision:
    """Single source of truth for whether a login must complete TOTP MFA."""
    policy = get_default_policy(db)
    require_mfa = bool(policy.mfa_required) if policy else False
    user_has_totp = has_confirmed_totp(db, user.username)
    gov_policy = get_governance_policy(db)
    user_claims = get_user_identity_claims(db, user.username, user.role)
    is_high_risk_user = (
        (user.role or "").strip().lower() in HIGH_RISK_LOGIN_ROLES
        or user_claims["triad_role"] in HIGH_RISK_LOGIN_ROLES
    )
    must_verify_mfa = (require_mfa and user_has_totp) or (
        bool(gov_policy.mfa_enforce_high_risk_login) and is_high_risk_user
    )
    return LoginMfaDecision(
        require_mfa=require_mfa,
        user_has_totp=user_has_totp,
        must_verify_mfa=must_verify_mfa,
        high_risk_unenrolled=must_verify_mfa and not user_has_totp,
    )


@router.get(sso.LOGIN_CSS_PATH, include_in_schema=False)
def login_stylesheet() -> Response:
    """Same-origin stylesheet for the server-rendered login / forced-change pages.

    ``style-src 'self'`` (OPS_CSP_STRICT_STYLE) refuses an inline ``<style>`` block, so those
    pages must not embed their CSS.
    """
    return Response(
        sso.LOGIN_CSS,
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/oauth/authorize")
def authorize_get(
    request: Request,
    response_type: str = Query(...),
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    scope: str = Query("openid profile email"),
    state: Optional[str] = Query(None),
    nonce: Optional[str] = Query(None),
    code_challenge: Optional[str] = Query(None),
    code_challenge_method: Optional[str] = Query(None),
    prompt: Optional[str] = Query(None),
    username: Optional[str] = Query(None),
    role: str = Query("operator"),
    auto_approve: bool = Query(False),
    db: Session = Depends(get_db),
):
    ensure_seeded(db)
    if response_type != "code":
        raise HTTPException(status_code=400, detail="unsupported_response_type")
    client, require_pkce = load_client(
        db,
        client_id,
        redirect_uri,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )
    ip = request.client.host if request.client else "127.0.0.1"

    # Smoke-script / test shortcut; disabled unless OPS_AAM_DEV_AUTO_APPROVE=true (never in production)
    # and strictly restricted to direct loopback requests using the dedicated test client.
    if auto_approve and settings.AAM_DEV_AUTO_APPROVE:
        if (
            settings.is_production()
            or not _is_loopback_request(request)
            or client.client_id != DEV_AUTO_APPROVE_CLIENT_ID
        ):
            record_aam_audit(
                db,
                event_type="OIDC_AUTO_APPROVE_BLOCKED",
                actor=(username or "unknown").strip() or "unknown",
                client_id=client.client_id,
                ip_address=ip,
                status="blocked",
                detail="DEV_AUTO_APPROVE 仅允许本机 loopback 请求且仅限专用测试客户端",
            )
            db.commit()
            raise HTTPException(status_code=403, detail="dev_auto_approve_forbidden")
        actor = (username or "chenyu.cs").strip()
        code = issue_auth_code(
            db,
            client=client,
            redirect_uri=redirect_uri,
            username=actor,
            display_name=actor,
            email=f"{actor}@bank.internal",
            role=role,
            scope=scope,
            nonce=nonce,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            ip_address=ip,
        )
        return code_redirect(redirect_uri, code, state)

    # Already signed in to AAM (`aam_sso` cookie): hand out a code without asking again.
    fields = login_page_fields(
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        response_type=response_type,
        scope=scope,
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        prompt=prompt,
    )
    if (prompt or "").strip().lower() != "login":
        sso_sess = sso.current_sso_session(db, request)
        if sso_sess is not None:
            sso_user = db.query(User).filter(User.username == sso_sess.username).first()
            if sso_user is not None and sso_user.is_active:
                mfa_decision = evaluate_login_mfa_policy(db, sso_user)
                if mfa_decision.high_risk_unenrolled:
                    sub_id = f"aam-{hashlib.sha256(sso_user.username.encode('utf-8')).hexdigest()[:12]}"
                    record_aam_audit(
                        db,
                        event_type="SSO_MFA_REQUIRED_BLOCKED",
                        actor=sso_user.username,
                        subject=sub_id,
                        client_id=client.client_id,
                        ip_address=ip,
                        status="blocked",
                        detail="高危登录策略强制要求 TOTP MFA，既有 SSO 会话用户尚未完成绑定",
                    )
                    db.commit()
                    if sso.wants_html(request):
                        page = sso.render_login_page(
                            fields,
                            client_name=client.client_name,
                            error="高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
                            username=sso_user.username,
                            show_otp=True,
                        )
                        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})
                    return JSONResponse(
                        status_code=403,
                        content={
                            "status": "mfa_enrollment_required",
                            "detail": "高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
                            "username": sso_user.username,
                        },
                    )
                if mfa_decision.must_verify_mfa and not sso_sess.mfa_verified:
                    if sso.wants_html(request):
                        page = sso.render_login_page(
                            fields,
                            client_name=client.client_name,
                            error="当前登录策略要求完成 6 位动态口令 (TOTP) 校验",
                            username=sso_user.username,
                            show_otp=True,
                        )
                        return HTMLResponse(page, headers={"Cache-Control": "no-store"})
                    return {
                        "status": "login_required",
                        "mfa_required": True,
                        "client_id": client.client_id,
                        "client_name": client.client_name,
                        "redirect_uri": redirect_uri,
                        "scope": scope,
                        "state": state,
                        "pkce_required": require_pkce,
                    }
                pwd_required, pwd_reason = check_password_change_required(db, sso_user)
                if pwd_required:
                    if sso.wants_html(request):
                        page = sso.render_password_change_page(
                            fields,
                            client_name=client.client_name,
                            username=sso_user.username,
                            reason=pwd_reason or "",
                            show_otp=mfa_decision.must_verify_mfa and mfa_decision.user_has_totp,
                        )
                        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})
                    return JSONResponse(
                        status_code=403,
                        content={
                            "status": "password_change_required",
                            "reason": pwd_reason,
                            "username": sso_user.username,
                        },
                    )
                code = issue_code_for_user(
                    db,
                    client=client,
                    redirect_uri=redirect_uri,
                    user=sso_user,
                    scope=scope,
                    nonce=nonce,
                    code_challenge=code_challenge,
                    code_challenge_method=code_challenge_method,
                    ip=ip,
                    mfa_verified=bool(sso_sess.mfa_verified),
                )
                return code_redirect(redirect_uri, code, state)

    if sso.wants_html(request):
        page = sso.render_login_page(
            fields,
            client_name=client.client_name,
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    return {
        "status": "login_required",
        "client_id": client.client_id,
        "client_name": client.client_name,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "state": state,
        "pkce_required": require_pkce,
    }


@router.post("/oauth/authorize")
def authorize_post(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    username: str = Form(...),
    password: str = Form(""),
    response_type: str = Form("code"),
    scope: str = Form("openid profile email"),
    state: Optional[str] = Form(None),
    nonce: Optional[str] = Form(None),
    code_challenge: Optional[str] = Form(None),
    code_challenge_method: Optional[str] = Form(None),
    prompt: Optional[str] = Form(None),
    otp: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    ensure_seeded(db)
    try:
        client, _ = load_client(
            db,
            client_id,
            redirect_uri,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
        )
    except HTTPException as exc:
        if exc.status_code == 400 and exc.detail in {"invalid_client", "invalid_redirect_uri"}:
            raise HTTPException(status_code=400, detail="invalid_client_or_redirect_uri") from exc
        raise

    ip = request.client.host if request.client else "127.0.0.1"
    actor = username.strip()
    limiter_key = f"{ip}|aam|{actor}"
    blocked = login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip)
    user = None if blocked else sso.authenticate_local_user(db, actor, password)
    fields = login_page_fields(
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        response_type=response_type,
        scope=scope,
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        prompt=prompt,
    )
    if user is None:
        if not blocked:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="SSO_LOGIN_FAILED",
            actor=actor or "unknown",
            client_id=client.client_id,
            ip_address=ip,
            status="failed",
            detail="登录被锁定（失败次数过多）" if blocked else "用户名或密码验证失败",
        )
        db.commit()
        page = sso.render_login_page(
            fields,
            client_name=client.client_name,
            error="登录失败次数过多，请稍后再试" if blocked else "用户名或密码错误",
            username=actor,
        )
        return HTMLResponse(page, status_code=401, headers={"Cache-Control": "no-store"})

    mfa_decision = evaluate_login_mfa_policy(db, user)
    sub_id = f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}"

    # Block unenrolled high-risk users BEFORE entering forced password change.
    if mfa_decision.high_risk_unenrolled:
        login_limiter.record_failure(limiter_key)
        record_aam_audit(
            db,
            event_type="SSO_MFA_REQUIRED_BLOCKED",
            actor=user.username,
            subject=sub_id,
            client_id=client.client_id,
            ip_address=ip,
            status="blocked",
            detail="高危登录策略强制要求 TOTP MFA，用户尚未完成绑定",
        )
        db.commit()
        page = sso.render_login_page(
            fields,
            client_name=client.client_name,
            error="高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
            username=actor,
            show_otp=True,
        )
        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})

    # Forced password change runs before OTP verification so enrolled users perform one TOTP step total.
    pwd_required, pwd_reason = check_password_change_required(db, user)
    if pwd_required:
        record_aam_audit(
            db,
            event_type="PASSWORD_CHANGE_REQUIRED",
            actor=user.username,
            subject=user.username,
            client_id=client.client_id,
            ip_address=ip,
            status="blocked",
            detail=pwd_reason or "需要强制修改口令",
        )
        db.commit()
        page = sso.render_password_change_page(
            fields,
            client_name=client.client_name,
            username=user.username,
            reason=pwd_reason or "",
            show_otp=mfa_decision.must_verify_mfa and mfa_decision.user_has_totp,
        )
        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})

    mfa_verified = False
    if mfa_decision.must_verify_mfa:
        if not otp or verify_user_totp(db, user.username, otp) is None:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="SSO_MFA_FAILED",
                actor=user.username,
                subject=sub_id,
                client_id=client.client_id,
                ip_address=ip,
                status="failed",
                detail="缺少动态口令" if not otp else "TOTP 动态口令校验失败或已过期",
            )
            db.commit()
            page = sso.render_login_page(
                fields,
                client_name=client.client_name,
                error="请输入 6 位动态口令 (TOTP)" if not otp else "动态口令错误或已过期",
                username=actor,
                show_otp=True,
            )
            return HTMLResponse(page, status_code=401, headers={"Cache-Control": "no-store"})
        mfa_verified = True

    login_limiter.reset(limiter_key)
    cookie_value, max_age = sso.create_sso_session(db, user, request, mfa_verified=mfa_verified)
    record_aam_audit(
        db,
        event_type="SSO_LOGIN",
        actor=user.username,
        subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
        client_id=client.client_id,
        ip_address=ip,
        status="success",
        detail=f"AAM 统一身份登录成功（role={user.role}, mfa={mfa_verified}）",
    )
    code = issue_code_for_user(
        db,
        client=client,
        redirect_uri=redirect_uri,
        user=user,
        scope=scope,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        ip=ip,
        mfa_verified=mfa_verified,
    )
    response = code_redirect(redirect_uri, code, state)
    sso.set_sso_cookie(response, request, cookie_value, max_age)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/oauth/change-password")
def oauth_change_password(
    request: Request,
    client_id: str = Form(...),
    redirect_uri: str = Form(...),
    username: str = Form(...),
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    response_type: str = Form("code"),
    scope: str = Form("openid profile email"),
    state: Optional[str] = Form(None),
    nonce: Optional[str] = Form(None),
    code_challenge: Optional[str] = Form(None),
    code_challenge_method: Optional[str] = Form(None),
    prompt: Optional[str] = Form(None),
    otp: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    """Complete a forced password change and resume the OIDC login."""
    ensure_seeded(db)
    client, _ = load_client(
        db,
        client_id,
        redirect_uri,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )
    ip = request.client.host if request.client else "127.0.0.1"
    actor = username.strip()
    limiter_key = f"{ip}|aam|{actor}"
    fields = login_page_fields(
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        response_type=response_type,
        scope=scope,
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        prompt=prompt,
    )

    def change_page(
        error: str, *, show_otp: bool = False, reason: str = "", status_code: int = 400
    ) -> HTMLResponse:
        page = sso.render_password_change_page(
            fields,
            client_name=client.client_name,
            username=actor,
            reason=reason,
            error=error,
            show_otp=show_otp,
        )
        return HTMLResponse(page, status_code=status_code, headers={"Cache-Control": "no-store"})

    blocked = login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip)
    user = None if blocked else sso.authenticate_local_user(db, actor, current_password)
    if user is None:
        if not blocked:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="SSO_LOGIN_FAILED",
            actor=actor or "unknown",
            client_id=client.client_id,
            ip_address=ip,
            status="failed",
            detail="登录被锁定（失败次数过多）" if blocked else "改密前当前口令验证失败",
        )
        db.commit()
        return change_page("登录失败次数过多，请稍后再试" if blocked else "当前口令错误", status_code=401)

    mfa_decision = evaluate_login_mfa_policy(db, user)
    sub_id = f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}"
    if mfa_decision.high_risk_unenrolled:
        login_limiter.record_failure(limiter_key)
        record_aam_audit(
            db,
            event_type="SSO_MFA_REQUIRED_BLOCKED",
            actor=user.username,
            subject=sub_id,
            client_id=client.client_id,
            ip_address=ip,
            status="blocked",
            detail="高危登录策略强制要求 TOTP MFA，拒绝未绑定用户经改密端点登录",
        )
        db.commit()
        page = sso.render_login_page(
            fields,
            client_name=client.client_name,
            error="高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
            username=actor,
            show_otp=True,
        )
        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})

    show_otp = mfa_decision.must_verify_mfa and mfa_decision.user_has_totp
    mfa_verified = False
    if mfa_decision.must_verify_mfa:
        if not otp or verify_user_totp(db, user.username, otp) is None:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="SSO_MFA_FAILED",
                actor=user.username,
                subject=sub_id,
                client_id=client.client_id,
                ip_address=ip,
                status="failed",
                detail="缺少动态口令" if not otp else "改密前 TOTP 动态口令校验失败或已过期",
            )
            db.commit()
            return change_page(
                "请输入 6 位动态口令 (TOTP)" if not otp else "动态口令错误或已过期",
                show_otp=True,
                status_code=401,
            )
        mfa_verified = True

    pwd_required, pwd_reason = check_password_change_required(db, user)
    if not pwd_required:
        record_aam_audit(
            db,
            event_type="PASSWORD_CHANGE_REJECTED",
            actor=user.username,
            subject=user.username,
            client_id=client.client_id,
            ip_address=ip,
            status="blocked",
            detail="账号无需强制改密，拒绝经改密端点继续登录",
        )
        db.commit()
        return change_page("当前账号无需修改口令，请返回登录页继续", show_otp=show_otp)

    if new_password != confirm_password:
        return change_page("两次输入的新口令不一致", show_otp=show_otp, reason=pwd_reason or "")
    ok, err = change_user_password(db, user, new_password, actor=user.username, ip_address=ip)
    if not ok:
        return change_page(err or "口令不符合策略要求", show_otp=show_otp, reason=pwd_reason or "")

    login_limiter.reset(limiter_key)
    record_aam_audit(
        db,
        event_type="SSO_LOGIN",
        actor=user.username,
        subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
        client_id=client.client_id,
        ip_address=ip,
        status="success",
        detail=f"AAM 统一身份登录成功（role={user.role}, mfa={mfa_verified}, 改密后继续登录）",
    )
    cookie_value, max_age = sso.create_sso_session(db, user, request, mfa_verified=mfa_verified)
    code = issue_code_for_user(
        db,
        client=client,
        redirect_uri=redirect_uri,
        user=user,
        scope=scope,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        ip=ip,
        mfa_verified=mfa_verified,
    )
    response = code_redirect(redirect_uri, code, state)
    sso.set_sso_cookie(response, request, cookie_value, max_age)
    response.headers["Cache-Control"] = "no-store"
    return response
