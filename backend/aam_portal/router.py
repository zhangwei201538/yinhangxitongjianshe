"""OIDC/PKCE Provider endpoints and AAM Portal management APIs."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal import sso
from backend.aam_portal.governance import (
    HIGH_RISK_LOGIN_ROLES,
    TRIAD_EXCLUSIVE_ROLES,
    TRIAD_ROLE_LABELS,
    assign_triad_role,
    create_delegation,
    get_governance_policy,
    get_user_identity_claims,
    list_delegations,
    map_legacy_to_triad_role,
    revoke_delegation,
    update_governance_policy,
)
from backend.aam_portal.models import (
    AamAuditLog,
    AamAuthCode,
    AamDualControlChallenge,
    AamMfaCredential,
    AamOidcClient,
    AamPolicyConfig,
    AamRbacMatrix,
    AamSession,
    AamSigningKey,
    AamUserProfile,
)
from backend.aam_portal.service import (
    change_user_password,
    check_password_change_required,
    check_sod_conflicts,
    create_dual_control_challenge,
    enforce_max_concurrent_sessions,
    ensure_aam_essentials,
    generate_rsa_signing_key,
    generate_totp_secret,
    get_active_signing_key,
    get_default_policy,
    get_or_create_password_state,
    has_confirmed_totp,
    is_session_idle_expired,
    issue_dual_control_approval_token,
    list_sod_rules,
    record_aam_audit,
    sign_rs256_jwt,
    verify_aam_audit_chain,
    verify_and_consume_dual_control_token,
    verify_client_credentials,
    verify_pkce_s256,
    verify_rs256_jwt,
    verify_user_totp,
)
from backend.core.config import settings
from backend.core.crypto import encrypt_text
from backend.core.database import get_db
from backend.core.security import (
    get_current_user,
    hash_password,
    login_ip_limiter,
    login_limiter,
    require_role,
    verify_password,
)
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User

oidc_router = APIRouter(tags=["AAM OIDC Provider"])
aam_api_router = APIRouter(prefix="/api/v1/aam", tags=["AAM Portal Management"])


def _issuer_base(request: Request) -> str:
    configured = (settings.AAM_ISSUER or "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


def _ensure_seeded(db: Session) -> None:
    if db.query(AamPolicyConfig).first() is None:
        ensure_aam_essentials(db)


# ---------------------------------------------------------------------------
# Standard OIDC Discovery / JWKS / Authorize / Token / UserInfo
# ---------------------------------------------------------------------------


@oidc_router.get("/.well-known/openid-configuration")
def openid_configuration(request: Request, db: Session = Depends(get_db)):
    _ensure_seeded(db)
    base = _issuer_base(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "userinfo_endpoint": f"{base}/oauth/userinfo",
        "end_session_endpoint": f"{base}/oauth/logout",
        "jwks_uri": f"{base}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email", "roles"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "code_challenge_methods_supported": ["S256"],
        "claims_supported": [
            "sub",
            "preferred_username",
            "name",
            "email",
            "groups",
            "role",
            "triad_role",
            "department",
            "business_line",
            "mfa_verified",
            "sid",
        ],
    }


@oidc_router.get("/.well-known/jwks.json")
def jwks_endpoint(db: Session = Depends(get_db)):
    _ensure_seeded(db)
    get_active_signing_key(db)
    keys = (
        db.query(AamSigningKey)
        .filter(AamSigningKey.status.in_(["active", "retired"]))
        .order_by(AamSigningKey.id.desc())
        .all()
    )
    return {"keys": [k.public_jwk for k in keys if isinstance(k.public_jwk, dict)]}


def _issue_auth_code(
    db: Session,
    *,
    client: AamOidcClient,
    redirect_uri: str,
    username: str,
    display_name: str,
    email: str,
    role: str,
    scope: str,
    nonce: Optional[str],
    code_challenge: Optional[str],
    code_challenge_method: Optional[str],
    ip_address: str,
    mfa_verified: bool = False,
) -> str:
    code = f"aam_code_{secrets.token_urlsafe(24)}"
    subject = f"aam-{hashlib.sha256(username.encode('utf-8')).hexdigest()[:12]}"
    auth_code = AamAuthCode(
        code=code,
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        subject=subject,
        username=username,
        display_name=display_name,
        email=email,
        role=role,
        groups=[f"bank-{role}"],
        scope=scope or "openid profile email",
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        consumed=False,
        mfa_verified=mfa_verified,
        expires_at=utc_now() + timedelta(minutes=5),
    )
    db.add(auth_code)
    record_aam_audit(
        db,
        event_type="OIDC_AUTHORIZE",
        actor=username,
        subject=subject,
        client_id=client.client_id,
        ip_address=ip_address,
        status="success",
        detail=f"签发一次性授权码（PKCE={code_challenge_method or 'none'}）",
    )
    db.commit()
    return code


def _load_client(db: Session, client_id: str, redirect_uri: str, *, code_challenge: Optional[str], code_challenge_method: Optional[str]):
    """Validate client / redirect_uri / PKCE; returns (client, require_pkce)."""
    client = (
        db.query(AamOidcClient)
        .filter(AamOidcClient.client_id == client_id, AamOidcClient.status == "active")
        .first()
    )
    if client is None:
        raise HTTPException(status_code=400, detail="invalid_client")
    if redirect_uri not in (client.redirect_uris or []):
        raise HTTPException(status_code=400, detail="invalid_redirect_uri")
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    require_pkce = bool(client.require_pkce or (policy and policy.pkce_s256_required))
    if require_pkce and (not code_challenge or code_challenge_method != "S256"):
        raise HTTPException(status_code=400, detail="pkce_s256_required")
    return client, require_pkce


def _code_redirect(redirect_uri: str, code: str, state: Optional[str]) -> RedirectResponse:
    qs = {"code": code}
    if state:
        qs["state"] = state
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(url=f"{redirect_uri}{sep}{urlencode(qs)}", status_code=302)


def _issue_code_for_user(
    db: Session,
    *,
    client: AamOidcClient,
    redirect_uri: str,
    user: User,
    scope: str,
    nonce: Optional[str],
    code_challenge: Optional[str],
    code_challenge_method: Optional[str],
    ip: str,
    mfa_verified: bool = False,
) -> str:
    return _issue_auth_code(
        db,
        client=client,
        redirect_uri=redirect_uri,
        username=user.username,
        display_name=user.full_name or user.username,
        email=user.email or f"{user.username}@bank.internal",
        role=user.role,
        scope=scope,
        nonce=nonce,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        ip_address=ip,
        mfa_verified=mfa_verified,
    )


def _login_page_fields(**values: Optional[str]) -> Dict[str, Optional[str]]:
    return dict(values)


@oidc_router.get(sso.LOGIN_CSS_PATH, include_in_schema=False)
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


@oidc_router.get("/oauth/authorize")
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
    _ensure_seeded(db)
    if response_type != "code":
        raise HTTPException(status_code=400, detail="unsupported_response_type")
    client, require_pkce = _load_client(
        db, client_id, redirect_uri, code_challenge=code_challenge, code_challenge_method=code_challenge_method
    )
    ip = request.client.host if request.client else "127.0.0.1"

    # Smoke-script / test shortcut; disabled unless OPS_AAM_DEV_AUTO_APPROVE=true (never in production).
    if auto_approve and settings.AAM_DEV_AUTO_APPROVE:
        actor = (username or "chenyu.cs").strip()
        code = _issue_auth_code(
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
        return _code_redirect(redirect_uri, code, state)

    # Already signed in to AAM (`aam_sso` cookie): hand out a code without asking again.
    if (prompt or "").strip().lower() != "login":
        sso_sess = sso.current_sso_session(db, request)
        if sso_sess is not None:
            sso_user = db.query(User).filter(User.username == sso_sess.username).first()
            sso_policy = get_default_policy(db)
            mfa_pending = bool(
                sso_policy
                and sso_policy.mfa_required
                and has_confirmed_totp(db, sso_sess.username)
                and not sso_sess.mfa_verified
            )
            if sso_user is not None and sso_user.is_active and not mfa_pending:
                pwd_required, pwd_reason = check_password_change_required(db, sso_user)
                if pwd_required:
                    if sso.wants_html(request):
                        page = sso.render_password_change_page(
                            _login_page_fields(
                                client_id=client.client_id,
                                redirect_uri=redirect_uri,
                                response_type=response_type,
                                scope=scope,
                                state=state,
                                nonce=nonce,
                                code_challenge=code_challenge,
                                code_challenge_method=code_challenge_method,
                                prompt=prompt,
                            ),
                            client_name=client.client_name,
                            username=sso_user.username,
                            reason=pwd_reason or "",
                            show_otp=bool(sso_policy and sso_policy.mfa_required)
                            and has_confirmed_totp(db, sso_user.username),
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
                code = _issue_code_for_user(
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
                return _code_redirect(redirect_uri, code, state)

    if sso.wants_html(request):
        page = sso.render_login_page(
            _login_page_fields(
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                scope=scope,
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                prompt=prompt,
            ),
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


@oidc_router.post("/oauth/authorize")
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
    _ensure_seeded(db)
    try:
        client, _ = _load_client(
            db, client_id, redirect_uri, code_challenge=code_challenge, code_challenge_method=code_challenge_method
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
            _login_page_fields(
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                scope=scope,
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                prompt=prompt,
            ),
            client_name=client.client_name,
            error="登录失败次数过多，请稍后再试" if blocked else "用户名或密码错误",
            username=actor,
        )
        return HTMLResponse(page, status_code=401, headers={"Cache-Control": "no-store"})

    policy = get_default_policy(db)
    require_mfa = bool(policy.mfa_required) if policy else False
    user_has_totp = has_confirmed_totp(db, user.username)

    # A forced password change is decided right after the password check, before the OTP:
    # the change form re-authenticates and carries its own OTP field, so the user pays
    # one TOTP step for the whole flow instead of two (the second would be a replay).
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
            _login_page_fields(
                client_id=client.client_id,
                redirect_uri=redirect_uri,
                response_type=response_type,
                scope=scope,
                state=state,
                nonce=nonce,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                prompt=prompt,
            ),
            client_name=client.client_name,
            username=user.username,
            reason=pwd_reason or "",
            show_otp=require_mfa and user_has_totp,
        )
        return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})

    mfa_verified = False
    gov_policy = get_governance_policy(db)
    user_claims = get_user_identity_claims(db, user.username, user.role)
    is_high_risk_user = (
        (user.role or "").strip().lower() in HIGH_RISK_LOGIN_ROLES
        or user_claims["triad_role"] in HIGH_RISK_LOGIN_ROLES
    )
    must_verify_mfa = (require_mfa and user_has_totp) or (
        bool(gov_policy.mfa_enforce_high_risk_login) and is_high_risk_user
    )
    if must_verify_mfa:
        if not user_has_totp:
            login_limiter.record_failure(limiter_key)
            record_aam_audit(
                db,
                event_type="SSO_MFA_REQUIRED_BLOCKED",
                actor=user.username,
                subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
                client_id=client.client_id,
                ip_address=ip,
                status="blocked",
                detail="高危登录策略强制要求 TOTP MFA，用户尚未完成绑定",
            )
            db.commit()
            page = sso.render_login_page(
                _login_page_fields(
                    client_id=client.client_id,
                    redirect_uri=redirect_uri,
                    response_type=response_type,
                    scope=scope,
                    state=state,
                    nonce=nonce,
                    code_challenge=code_challenge,
                    code_challenge_method=code_challenge_method,
                    prompt=prompt,
                ),
                client_name=client.client_name,
                error="高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
                username=actor,
                show_otp=True,
            )
            return HTMLResponse(page, status_code=403, headers={"Cache-Control": "no-store"})
        if not otp or verify_user_totp(db, user.username, otp) is None:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="SSO_MFA_FAILED",
                actor=user.username,
                subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
                client_id=client.client_id,
                ip_address=ip,
                status="failed",
                detail="缺少动态口令" if not otp else "TOTP 动态口令校验失败或已过期",
            )
            db.commit()
            page = sso.render_login_page(
                _login_page_fields(
                    client_id=client.client_id,
                    redirect_uri=redirect_uri,
                    response_type=response_type,
                    scope=scope,
                    state=state,
                    nonce=nonce,
                    code_challenge=code_challenge,
                    code_challenge_method=code_challenge_method,
                    prompt=prompt,
                ),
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
    code = _issue_code_for_user(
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
    response = _code_redirect(redirect_uri, code, state)
    sso.set_sso_cookie(response, request, cookie_value, max_age)
    response.headers["Cache-Control"] = "no-store"
    return response


@oidc_router.post("/oauth/change-password")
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
    """Complete a *forced* password change and resume the OIDC login.

    This endpoint re-authenticates the account and then signs an SSO session plus an
    authorization code, so it carries exactly the gates of ``POST /oauth/authorize``:
    the login rate limit, TOTP when the policy requires MFA and the user enrolled it, and
    a failure audit. It is not a second (weaker) login door: an account that is not
    required to change its password is refused here.
    """
    _ensure_seeded(db)
    client, _ = _load_client(
        db, client_id, redirect_uri, code_challenge=code_challenge, code_challenge_method=code_challenge_method
    )
    ip = request.client.host if request.client else "127.0.0.1"
    actor = username.strip()
    limiter_key = f"{ip}|aam|{actor}"
    fields = _login_page_fields(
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

    policy = get_default_policy(db)
    require_mfa = bool(policy.mfa_required) if policy else False
    show_otp = require_mfa and has_confirmed_totp(db, user.username)
    mfa_verified = False
    if show_otp:
        if not otp or verify_user_totp(db, user.username, otp) is None:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="SSO_MFA_FAILED",
                actor=user.username,
                subject=f"aam-{hashlib.sha256(user.username.encode('utf-8')).hexdigest()[:12]}",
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
    code = _issue_code_for_user(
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
    response = _code_redirect(redirect_uri, code, state)
    sso.set_sso_cookie(response, request, cookie_value, max_age)
    response.headers["Cache-Control"] = "no-store"
    return response


@oidc_router.get("/oauth/logout")
def logout_endpoint(
    request: Request,
    post_logout_redirect_uri: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    ip = request.client.host if request.client else "127.0.0.1"
    sso.end_sso_session(db, request, actor_ip=ip)
    if sso.is_allowed_post_logout_redirect(post_logout_redirect_uri):
        target = post_logout_redirect_uri
    else:
        target = "/login"
    response = RedirectResponse(url=target, status_code=302)
    sso.clear_sso_cookie(response, request)
    response.headers["Cache-Control"] = "no-store"
    return response


def _extract_basic_client(authorization: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not authorization or not authorization.lower().startswith("basic "):
        return None, None
    raw = authorization.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(raw).decode("utf-8")
        cid, csec = decoded.split(":", 1)
        return cid, csec
    except Exception:
        return None, None


@oidc_router.post("/oauth/token")
def token_endpoint(
    request: Request,
    grant_type: str = Form(...),
    code: Optional[str] = Form(None),
    redirect_uri: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    client_secret: Optional[str] = Form(None),
    code_verifier: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    _ensure_seeded(db)
    if grant_type != "authorization_code":
        raise HTTPException(status_code=400, detail="unsupported_grant_type")

    basic_id, basic_secret = _extract_basic_client(authorization)
    eff_client_id = client_id or basic_id
    eff_secret = client_secret or basic_secret
    ip = request.client.host if request.client else "127.0.0.1"

    if not eff_client_id:
        raise HTTPException(status_code=401, detail="invalid_client")
    client = (
        db.query(AamOidcClient)
        .filter(AamOidcClient.client_id == eff_client_id, AamOidcClient.status == "active")
        .first()
    )
    if client is None or not verify_client_credentials(client, eff_secret):
        record_aam_audit(
            db,
            event_type="OIDC_TOKEN_FAILED",
            actor=eff_client_id or "unknown",
            client_id=eff_client_id or "",
            ip_address=ip,
            status="failed",
            detail="客户端凭据校验失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="invalid_client_credentials")

    if not code:
        raise HTTPException(status_code=400, detail="missing_code")
    auth_code = db.query(AamAuthCode).filter(AamAuthCode.code == code).first()
    if auth_code is None or auth_code.consumed or auth_code.client_id != client.client_id:
        raise HTTPException(status_code=400, detail="invalid_grant")
    if auth_code.expires_at < utc_now():
        raise HTTPException(status_code=400, detail="expired_code")
    if redirect_uri and auth_code.redirect_uri != redirect_uri:
        raise HTTPException(status_code=400, detail="redirect_uri_mismatch")

    if auth_code.code_challenge:
        if auth_code.code_challenge_method != "S256" or not verify_pkce_s256(
            code_verifier or "", auth_code.code_challenge
        ):
            record_aam_audit(
                db,
                event_type="OIDC_PKCE_FAILED",
                actor=auth_code.username,
                subject=auth_code.subject,
                client_id=client.client_id,
                ip_address=ip,
                status="blocked",
                detail="PKCE S256 code_verifier 校验失败",
            )
            db.commit()
            raise HTTPException(status_code=400, detail="invalid_pkce_verifier")

    auth_code.consumed = True
    enforce_max_concurrent_sessions(
        db,
        auth_code.username,
        client_id=client.client_id,
        actor=auth_code.username,
        ip_address=ip,
    )
    policy = get_default_policy(db)
    client_ttl = max(5, int(client.token_ttl_minutes or 30))
    policy_ttl = max(5, int(policy.session_timeout_minutes)) if policy and policy.session_timeout_minutes else client_ttl
    ttl_minutes = min(client_ttl, policy_ttl)
    mfa_verified = bool(auth_code.mfa_verified)
    now = utc_now()
    session_id = f"sess-{secrets.token_hex(8)}"
    session_row = AamSession(
        session_id=session_id,
        subject=auth_code.subject,
        username=auth_code.username,
        display_name=auth_code.display_name,
        role=auth_code.role,
        client_id=client.client_id,
        ip_address=ip,
        user_agent=request.headers.get("user-agent", "OIDCClient")[:250],
        mfa_verified=mfa_verified,
        status="active",
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(minutes=ttl_minutes),
        seeded_demo=False,
    )
    db.add(session_row)

    issuer = _issuer_base(request)
    identity_claims = get_user_identity_claims(db, auth_code.username, auth_code.role)
    claims = {
        "iss": issuer,
        "sub": auth_code.subject,
        "aud": client.client_id,
        "sid": session_id,
        "preferred_username": auth_code.username,
        "name": auth_code.display_name,
        "email": auth_code.email,
        "role": auth_code.role,
        "triad_role": identity_claims["triad_role"],
        "department": identity_claims["department"],
        "business_line": identity_claims["business_line"],
        "groups": auth_code.groups or [f"bank-{auth_code.role}"],
        "mfa_verified": mfa_verified,
    }
    if auth_code.nonce:
        claims["nonce"] = auth_code.nonce

    ttl_seconds = ttl_minutes * 60
    access_token = sign_rs256_jwt(db, claims, ttl_seconds=ttl_seconds)
    id_token = sign_rs256_jwt(db, claims, ttl_seconds=ttl_seconds)

    record_aam_audit(
        db,
        event_type="OIDC_TOKEN_ISSUED",
        actor=auth_code.username,
        subject=auth_code.subject,
        client_id=client.client_id,
        ip_address=ip,
        status="success",
        detail=f"签发 RS256 Access/ID Token (sid={session_id})",
    )
    db.commit()

    return {
        "access_token": access_token,
        "id_token": id_token,
        "token_type": "Bearer",
        "expires_in": ttl_seconds,
        "scope": auth_code.scope,
    }


@oidc_router.get("/oauth/userinfo")
def userinfo_endpoint(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)):
    _ensure_seeded(db)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing_bearer_token")
    token = authorization.split(" ", 1)[1].strip()
    claims = verify_rs256_jwt(db, token)
    if claims is None:
        raise HTTPException(status_code=401, detail="invalid_or_expired_token")

    sid = claims.get("sid")
    if sid:
        sess = db.query(AamSession).filter(AamSession.session_id == sid).first()
        if sess is not None:
            if sess.status != "active":
                raise HTTPException(status_code=401, detail="session_revoked")
            policy = get_default_policy(db)
            now = utc_now()
            if is_session_idle_expired(sess, policy, now=now):
                sess.status = "revoked"
                sess.revoked_at = now
                sess.revoked_by = "policy:idle_lock"
                db.commit()
                raise HTTPException(status_code=401, detail="session_revoked")
            sess.last_seen_at = now
            db.commit()

    return {
        "sub": claims.get("sub"),
        "preferred_username": claims.get("preferred_username"),
        "name": claims.get("name"),
        "email": claims.get("email"),
        "role": claims.get("role"),
        "triad_role": claims.get("triad_role") or map_legacy_to_triad_role(claims.get("role")),
        "department": claims.get("department", ""),
        "business_line": claims.get("business_line", ""),
        "groups": claims.get("groups", []),
        "mfa_verified": bool(claims.get("mfa_verified", False)),
    }


# ---------------------------------------------------------------------------
# AAM Management Portal APIs (/api/v1/aam/*)
# ---------------------------------------------------------------------------


class OidcClientCreate(BaseModel):
    client_id: str = Field(..., min_length=3, max_length=96)
    client_name: str = Field(..., min_length=2, max_length=128)
    app_code: str = Field("", max_length=64)
    client_secret: Optional[str] = Field(None, min_length=8)
    redirect_uris: List[str] = Field(default_factory=list)
    scopes: str = "openid profile email roles"
    require_pkce: bool = True
    token_ttl_minutes: int = Field(30, ge=5, le=1440)
    owner: str = "安全运营部"


class OidcClientUpdate(BaseModel):
    client_name: Optional[str] = None
    app_code: Optional[str] = None
    redirect_uris: Optional[List[str]] = None
    scopes: Optional[str] = None
    require_pkce: Optional[bool] = None
    token_ttl_minutes: Optional[int] = Field(None, ge=5, le=1440)
    owner: Optional[str] = None
    status: Optional[str] = None
    rotate_secret: bool = False


class SodCheckIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    action_or_role: str = Field(..., min_length=1, max_length=64)
    target_resource: Optional[str] = Field(None, max_length=128)
    held_roles: Optional[List[str]] = None
    applicant: Optional[str] = Field(None, max_length=64)
    approver: Optional[str] = Field(None, max_length=64)
    executor: Optional[str] = Field(None, max_length=64)


class DualControlChallengeIn(BaseModel):
    action: str = Field(..., min_length=2, max_length=96)
    resource_id: str = Field(..., min_length=1, max_length=192)
    requester: Optional[str] = Field(None, max_length=64)
    change_request_id: str = Field("", max_length=64)
    reason: str = Field("", max_length=500)
    ttl_seconds: int = Field(300, ge=30, le=3600)


class DualControlApproveIn(BaseModel):
    challenge_id: str = Field(..., min_length=4, max_length=64)
    approver_username: Optional[str] = Field(None, max_length=64)
    approver_password: str = Field(..., min_length=1, max_length=256)
    otp: Optional[str] = Field(None, max_length=12)
    comment: str = Field("", max_length=500)
    action_or_role: Optional[str] = Field(None, max_length=64)
    held_roles: Optional[List[str]] = None
    token_ttl_seconds: int = Field(300, ge=30, le=600)


class DualControlVerifyIn(BaseModel):
    approval_token: str = Field(..., min_length=8, max_length=256)
    action: Optional[str] = Field(None, max_length=96)
    resource_id: Optional[str] = Field(None, max_length=192)
    requester: Optional[str] = Field(None, max_length=64)
    executor: Optional[str] = Field(None, max_length=64)
    # Aliases used by the cross-subsystem hard-gate verifier (backend.services.dual_control).
    operation: Optional[str] = Field(None, max_length=96)
    target: Optional[str] = Field(None, max_length=192)
    username: Optional[str] = Field(None, max_length=64)


class RbacMatrixItemIn(BaseModel):
    role_code: str
    role_name: str
    app_code: str = "global"
    permissions: List[str] = Field(default_factory=list)
    sod_conflicts: List[str] = Field(default_factory=list)
    description: str = ""


class RbacMatrixSaveIn(BaseModel):
    items: List[RbacMatrixItemIn]


class PolicyUpdateIn(BaseModel):
    mfa_required: bool = True
    mfa_methods: List[str] = Field(default_factory=lambda: ["totp"])
    pkce_s256_required: bool = True
    session_timeout_minutes: int = Field(30, ge=5, le=1440)
    idle_lock_minutes: int = Field(15, ge=1, le=240)
    max_concurrent_sessions: int = Field(3, ge=1, le=20)
    password_rotation_days: int = Field(90, ge=15, le=365)
    mfa_enforce_dual_control: Optional[bool] = None
    mfa_enforce_high_risk_login: Optional[bool] = None


class TriadRoleAssignIn(BaseModel):
    triad_role: str = Field(..., min_length=2, max_length=32)
    department: str = Field("", max_length=128)
    business_line: str = Field("", max_length=128)
    held_roles: Optional[List[str]] = None


class DelegationCreateIn(BaseModel):
    delegator: Optional[str] = Field(None, max_length=64)
    delegatee: str = Field(..., min_length=1, max_length=64)
    scopes: List[str] = Field(default_factory=lambda: ["change_approval"])
    starts_at: datetime
    ends_at: datetime
    reason: str = Field("", max_length=500)


class MfaVerifyIn(BaseModel):
    code: str = Field(..., min_length=6, max_length=12)


class MfaDeleteIn(BaseModel):
    current_password: Optional[str] = None
    username: Optional[str] = None


class PurgeDemoIn(BaseModel):
    confirm: bool = False


class TestTokenIssueIn(BaseModel):
    client_id: str = "bank-dev-release-hub"
    username: str = "chenyu.cs"
    role: str = "operator"
    ttl_minutes: int = Field(15, ge=1, le=120)


def _serialize_client(c: AamOidcClient) -> Dict[str, Any]:
    return {
        "id": c.id,
        "client_id": c.client_id,
        "client_name": c.client_name,
        "app_code": c.app_code,
        "redirect_uris": c.redirect_uris or [],
        "grant_types": c.grant_types or [],
        "scopes": c.scopes,
        "require_pkce": c.require_pkce,
        "token_auth_method": c.token_auth_method,
        "token_ttl_minutes": c.token_ttl_minutes,
        "owner": c.owner,
        "status": c.status,
        "created_at": utc_iso_z(c.created_at),
        "updated_at": utc_iso_z(c.updated_at),
    }


@aam_api_router.get("/overview")
def aam_overview(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    active_clients = db.query(AamOidcClient).filter(AamOidcClient.status == "active").count()
    active_sessions = db.query(AamSession).filter(AamSession.status == "active").count()
    blocked_events = db.query(AamAuditLog).filter(AamAuditLog.status.in_(["blocked", "failed"])).count()
    active_key = get_active_signing_key(db)
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    recent_audits = db.query(AamAuditLog).order_by(AamAuditLog.id.desc()).limit(8).all()

    seeded_sessions = db.query(AamSession).filter(AamSession.seeded_demo.is_(True)).count()
    live_sessions = db.query(AamSession).filter(AamSession.seeded_demo.is_(False)).count()
    seeded_audits = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(True)).count()
    live_audits = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(False)).count()
    demo_seeded = (seeded_sessions + seeded_audits) > 0
    has_live = (live_sessions + live_audits) > 0
    if demo_seeded and has_live:
        data_source = "mixed"
    elif demo_seeded:
        data_source = "seeded_demo"
    else:
        data_source = "live"

    total_users = db.query(User).count()
    mfa_enrolled_users = (
        db.query(AamMfaCredential).filter(AamMfaCredential.confirmed_at.isnot(None)).count()
    )
    mfa_unenrolled_users = max(0, total_users - mfa_enrolled_users)

    return {
        "kpis": {
            "active_clients": active_clients,
            "active_sessions": active_sessions,
            "blocked_events": blocked_events,
            "active_kid": active_key.kid,
            "mfa_required": bool(policy.mfa_required) if policy else True,
            "pkce_s256_required": bool(policy.pkce_s256_required) if policy else True,
        },
        "demo_seeded": demo_seeded,
        "data_source": data_source,
        "mfa_enrolled_users": mfa_enrolled_users,
        "mfa_unenrolled_users": mfa_unenrolled_users,
        "recent_audits": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "actor": a.actor,
                "client_id": a.client_id,
                "status": a.status,
                "detail": a.detail,
                "created_at": utc_iso_z(a.created_at),
            }
            for a in recent_audits
        ],
    }


@aam_api_router.get("/clients")
def list_clients(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamOidcClient).order_by(AamOidcClient.id.asc()).all()
    return {"items": [_serialize_client(r) for r in rows]}


@aam_api_router.post("/clients", status_code=status.HTTP_201_CREATED)
def create_client(
    body: OidcClientCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    if db.query(AamOidcClient).filter(AamOidcClient.client_id == body.client_id).first():
        raise HTTPException(status_code=409, detail="client_id 已存在")
    plain_secret = body.client_secret or secrets.token_urlsafe(24)
    row = AamOidcClient(
        client_id=body.client_id,
        client_name=body.client_name,
        app_code=body.app_code,
        client_secret_hash=hash_password(plain_secret),
        redirect_uris=body.redirect_uris,
        grant_types=["authorization_code", "refresh_token"],
        scopes=body.scopes,
        require_pkce=body.require_pkce,
        token_ttl_minutes=body.token_ttl_minutes,
        owner=body.owner,
        status="active",
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_CREATED",
        actor=current_user.username,
        client_id=body.client_id,
        detail=f"注册 OIDC 客户端 {body.client_name}",
    )
    db.commit()
    db.refresh(row)
    data = _serialize_client(row)
    data["client_secret"] = plain_secret
    return data


@aam_api_router.put("/clients/{client_id}")
def update_client(
    client_id: str,
    body: OidcClientUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    row = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="OIDC 客户端不存在")
    for field in ("client_name", "app_code", "redirect_uris", "scopes", "require_pkce", "token_ttl_minutes", "owner", "status"):
        val = getattr(body, field)
        if val is not None:
            setattr(row, field, val)
    new_secret = None
    if body.rotate_secret:
        new_secret = secrets.token_urlsafe(24)
        row.client_secret_hash = hash_password(new_secret)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_UPDATED",
        actor=current_user.username,
        client_id=client_id,
        detail=f"更新 OIDC 客户端配置（轮换密钥={body.rotate_secret}）",
    )
    db.commit()
    db.refresh(row)
    data = _serialize_client(row)
    if new_secret:
        data["client_secret"] = new_secret
    return data


@aam_api_router.delete("/clients/{client_id}")
def delete_client(
    client_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    row = db.query(AamOidcClient).filter(AamOidcClient.client_id == client_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="OIDC 客户端不存在")
    db.delete(row)
    record_aam_audit(
        db,
        event_type="OIDC_CLIENT_DELETED",
        actor=current_user.username,
        client_id=client_id,
        detail=f"注销 OIDC 客户端 {client_id}",
    )
    db.commit()
    return {"ok": True}


@aam_api_router.post("/sod/check")
def sod_check_endpoint(
    request: Request,
    body: SodCheckIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Runtime Segregation-of-Duties (SoD) check endpoint for subsystems and UI."""
    _ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    result = check_sod_conflicts(
        db,
        username=body.username,
        action_or_role=body.action_or_role,
        target_resource=body.target_resource,
        held_roles=body.held_roles,
        applicant=body.applicant,
        approver=body.approver,
        executor=body.executor,
        actor=current_user.username,
        ip_address=ip,
        record_audit=True,
    )
    if result["blocked"]:
        db.commit()
        conflict_types = {c["type"] for c in result["conflicts"]}
        http_status = (
            status.HTTP_403_FORBIDDEN
            if conflict_types & {"self_approval", "approver_executor", "self_execution"}
            else status.HTTP_409_CONFLICT
        )
        return JSONResponse(status_code=http_status, content=result)
    return result


@aam_api_router.get("/sod/conflicts")
def list_sod_conflicts_endpoint(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Return active SoD conflict rules and recent SOD_BLOCKED audit events."""
    _ensure_seeded(db)
    rules = list_sod_rules(db)
    events = (
        db.query(AamAuditLog)
        .filter(AamAuditLog.event_type == "SOD_BLOCKED")
        .order_by(AamAuditLog.id.desc())
        .limit(limit)
        .all()
    )
    return {
        # No runtime interception point calls the engine by itself (A-7 follow-up): the
        # rules are enforced only for callers that go through ``check_endpoint``.
        "enforced": False,
        "check_endpoint": "/api/v1/aam/sod/check",
        "rules": rules,
        "blocked_events": [
            {
                "id": e.id,
                "actor": e.actor,
                "subject": e.subject,
                "client_id": e.client_id,
                "ip_address": e.ip_address,
                "status": e.status,
                "detail": e.detail,
                "created_at": utc_iso_z(e.created_at),
            }
            for e in events
        ],
    }


def _serialize_dual_control_challenge(row: AamDualControlChallenge) -> Dict[str, Any]:
    return {
        "challenge_id": row.challenge_id,
        "action": row.action,
        "resource_id": row.resource_id,
        "requester": row.requester,
        "change_request_id": row.change_request_id,
        "reason": row.reason,
        "status": row.status,
        "approver": row.approver,
        "comment": row.comment,
        "mfa_verified": bool(row.mfa_verified),
        "approved_at": utc_iso_z(row.approved_at),
        "token_expires_at": utc_iso_z(row.token_expires_at),
        "consumed_at": utc_iso_z(row.consumed_at),
        "consumed_by": row.consumed_by,
        "expires_at": utc_iso_z(row.expires_at),
        "created_at": utc_iso_z(row.created_at),
    }


@aam_api_router.get("/dual-control/challenges")
def list_dual_control_challenges_endpoint(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List recent dual-control challenges (never exposes approval token or its hash)."""
    q = db.query(AamDualControlChallenge)
    if status_filter:
        q = q.filter(AamDualControlChallenge.status == status_filter)
    if current_user.role == "viewer":
        q = q.filter(AamDualControlChallenge.requester == current_user.username)
    rows = q.order_by(AamDualControlChallenge.id.desc()).limit(limit).all()
    return {"items": [_serialize_dual_control_challenge(r) for r in rows]}


@aam_api_router.post("/dual-control/challenge", status_code=status.HTTP_201_CREATED)
def create_dual_control_challenge_endpoint(
    request: Request,
    body: DualControlChallengeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    """Initiate a dual-control review challenge bound to action, resource_id, requester, and TTL."""
    _ensure_seeded(db)
    requester = (body.requester or current_user.username).strip()
    if requester != current_user.username and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可代他人发起双人复核请求")
    ip = request.client.host if request.client else "127.0.0.1"
    row = create_dual_control_challenge(
        db,
        action=body.action,
        resource_id=body.resource_id,
        requester=requester,
        actor=current_user.username,
        ttl_seconds=body.ttl_seconds,
        change_request_id=body.change_request_id,
        reason=body.reason,
        ip_address=ip,
    )
    db.commit()
    db.refresh(row)
    return _serialize_dual_control_challenge(row)


@aam_api_router.post("/dual-control/approve")
def approve_dual_control_endpoint(
    request: Request,
    body: DualControlApproveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Verify second-person credentials (+ TOTP if enrolled) & SoD, then issue a one-time approval_token."""
    _ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    challenge = (
        db.query(AamDualControlChallenge)
        .filter(AamDualControlChallenge.challenge_id == body.challenge_id.strip())
        .first()
    )
    if challenge is None:
        raise HTTPException(status_code=404, detail="双人复核请求不存在")

    now = utc_now()
    if challenge.status == "pending" and now > challenge.expires_at:
        challenge.status = "expired"
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_EXPIRED",
            actor=current_user.username,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail="双人复核请求已过期，无法批准",
        )
        db.commit()
        return JSONResponse(status_code=410, content={"error": "challenge_expired", "detail": "双人复核请求已过期"})
    if challenge.status != "pending":
        return JSONResponse(
            status_code=409,
            content={"error": f"challenge_{challenge.status}", "detail": f"该复核请求当前状态为 {challenge.status}，不可重复审批"},
        )

    approver_name = (body.approver_username or current_user.username).strip()
    limiter_key = f"{ip}|dc_approve|{approver_name}"
    if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip):
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_RATE_LIMITED",
            actor=approver_name,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail="复核人凭据验证失败次数过多，临时锁定",
        )
        db.commit()
        raise HTTPException(status_code=429, detail="复核验证失败次数过多，请稍后再试")

    approver_user = db.query(User).filter(User.username == approver_name).first()
    if (
        approver_user is None
        or not approver_user.is_active
        or not verify_password(body.approver_password, approver_user.password_hash)
    ):
        login_limiter.record_failure(limiter_key)
        login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_AUTH_FAILED",
            actor=approver_name,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="failed",
            detail="第二复核人账号或密码校验失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="复核人账号或密码校验失败")

    if approver_user.role not in {"operator", "admin"}:
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_DENIED",
            actor=approver_user.username,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail=f"角色 {approver_user.role} 无权执行双人复核审批",
        )
        db.commit()
        raise HTTPException(status_code=403, detail="当前复核人角色无权执行双人复核")

    mfa_verified = False
    gov_policy = get_governance_policy(db)
    approver_has_totp = has_confirmed_totp(db, approver_user.username)
    if approver_has_totp or bool(gov_policy.mfa_enforce_dual_control):
        if not approver_has_totp:
            record_aam_audit(
                db,
                event_type="DUAL_CONTROL_MFA_REQUIRED_BLOCKED",
                actor=approver_user.username,
                subject=challenge.requester,
                client_id=challenge.challenge_id,
                ip_address=ip,
                status="blocked",
                detail="策略强制要求双人复核校验 TOTP MFA，但复核人尚未绑定",
            )
            db.commit()
            raise HTTPException(
                status_code=403,
                detail="策略强制要求双人复核通过 TOTP MFA 二次校验，请复核人先完成 MFA 绑定",
            )
        if not body.otp or verify_user_totp(db, approver_user.username, body.otp) is None:
            login_limiter.record_failure(limiter_key)
            record_aam_audit(
                db,
                event_type="DUAL_CONTROL_MFA_FAILED",
                actor=approver_user.username,
                subject=challenge.requester,
                client_id=challenge.challenge_id,
                ip_address=ip,
                status="failed",
                detail="第二复核人 TOTP 动态口令校验失败",
            )
            db.commit()
            raise HTTPException(status_code=401, detail="复核人已绑定 MFA，请提供有效的 6 位 TOTP 验证码")
        mfa_verified = True

    # Map approval step to "approve" unless caller explicitly passes a role/action to check,
    # so approving a "deploy:prod" challenge is not misclassified as executing it (executor != approver
    # is enforced during /dual-control/verify).
    sod_action = body.action_or_role or (
        "approve"
        if challenge.action.strip().lower() in {"execute", "deploy:prod", "deploy"}
        else challenge.action
    )
    sod = check_sod_conflicts(
        db,
        username=approver_user.username,
        action_or_role=sod_action,
        target_resource=challenge.resource_id,
        held_roles=body.held_roles,
        applicant=challenge.requester,
        approver=approver_user.username,
        actor=approver_user.username,
        ip_address=ip,
        record_audit=True,
    )
    if sod["blocked"]:
        db.commit()
        return JSONResponse(status_code=403, content={"detail": sod["reason"], **sod})

    login_limiter.reset(limiter_key)
    try:
        raw_token, ttl = issue_dual_control_approval_token(
            db,
            challenge,
            approver_username=approver_user.username,
            comment=body.comment,
            mfa_verified=mfa_verified,
            token_ttl_seconds=body.token_ttl_seconds,
            submitted_via=current_user.username,
            ip_address=ip,
        )
    except ValueError:
        db.rollback()
        return JSONResponse(status_code=409, content={"error": "challenge_already_processed", "detail": "该复核请求已被处理"})

    db.commit()
    return {
        "challenge_id": challenge.challenge_id,
        "approval_token": raw_token,
        "action": challenge.action,
        "resource_id": challenge.resource_id,
        "requester": challenge.requester,
        "approver": approver_user.username,
        "change_request_id": challenge.change_request_id,
        "mfa_verified": mfa_verified,
        "ttl_seconds": ttl,
        "expires_at": utc_iso_z(challenge.token_expires_at),
    }


@aam_api_router.post("/dual-control/verify")
def verify_dual_control_endpoint(
    request: Request,
    body: DualControlVerifyIn,
    db: Session = Depends(get_db),
):
    """Verify and atomically consume a single-use dual-control approval token.

    Accepts either a logged-in user bearer token (console/browser callers) or the
    one-time ``aam_dc_`` approval token itself as bearer (server-to-server hard-gate
    verifiers such as SSH/batch, which hold no user session).
    """
    _ensure_seeded(db)
    authorization = request.headers.get("authorization", "")
    bearer = (
        authorization.split(" ", 1)[1].strip()
        if authorization.lower().startswith("bearer ") and " " in authorization
        else ""
    )
    action = body.action or body.operation
    resource_id = body.resource_id or body.target
    executor = body.executor or body.username
    if bearer and bearer == body.approval_token and bearer.startswith("aam_dc_"):
        consumer = (executor or body.requester or "service").strip() or "service"
    else:
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=bearer) if bearer else None
        current_user = get_current_user(request, credentials, db)
        consumer = current_user.username
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = verify_and_consume_dual_control_token(
        db,
        approval_token=body.approval_token,
        action=action,
        resource_id=resource_id,
        requester=body.requester,
        executor=executor,
        consumer=consumer,
        ip_address=ip,
    )
    if status_code == 200:
        payload["approved_at"] = utc_iso_z(payload.get("approved_at"))
        payload["consumed_at"] = utc_iso_z(payload.get("consumed_at"))
    return JSONResponse(status_code=status_code, content=payload)


@aam_api_router.get("/rbac")
def get_rbac_matrix(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamRbacMatrix).order_by(AamRbacMatrix.id.asc()).all()
    return {
        # The reference matrix still takes no part in runtime authorization, and nothing
        # calls the SoD engine automatically yet; report what is actually in effect.
        "enforced": False,
        "enforcement_note": (
            "参考模型，不参与运行时鉴权（运行时使用 users.role：viewer/operator/admin）；"
            "SoD 互斥与四眼规则可经 POST /api/v1/aam/sod/check 校验并写入审计链，目前尚无运行时拦截点自动调用"
        ),
        "sod_check_available": True,
        "items": [
            {
                "id": r.id,
                "role_code": r.role_code,
                "role_name": r.role_name,
                "app_code": r.app_code,
                "permissions": r.permissions or [],
                "sod_conflicts": r.sod_conflicts or [],
                "description": r.description,
                "updated_by": r.updated_by,
                "updated_at": utc_iso_z(r.updated_at),
            }
            for r in rows
        ]
    }


@aam_api_router.put("/rbac")
def save_rbac_matrix(
    body: RbacMatrixSaveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    for item in body.items:
        row = (
            db.query(AamRbacMatrix)
            .filter(AamRbacMatrix.role_code == item.role_code, AamRbacMatrix.app_code == item.app_code)
            .first()
        )
        if row is None:
            row = AamRbacMatrix(
                role_code=item.role_code,
                role_name=item.role_name,
                app_code=item.app_code,
                permissions=item.permissions,
                sod_conflicts=item.sod_conflicts,
                description=item.description,
                updated_by=current_user.username,
            )
            db.add(row)
        else:
            row.role_name = item.role_name
            row.permissions = item.permissions
            row.sod_conflicts = item.sod_conflicts
            row.description = item.description
            row.updated_by = current_user.username
    record_aam_audit(
        db,
        event_type="RBAC_MATRIX_SAVED",
        actor=current_user.username,
        detail=f"保存 RBAC 角色权限矩阵（{len(body.items)} 条角色规则）",
    )
    db.commit()
    return get_rbac_matrix(db=db, _user=current_user)


@aam_api_router.get("/policies")
def get_policies(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    gov = get_governance_policy(db)
    return {
        "mfa_required": p.mfa_required,
        "mfa_methods": p.mfa_methods or [],
        "supported_mfa_methods": ["totp"],
        "pkce_s256_required": p.pkce_s256_required,
        "session_timeout_minutes": p.session_timeout_minutes,
        "idle_lock_minutes": p.idle_lock_minutes,
        "max_concurrent_sessions": p.max_concurrent_sessions,
        "password_rotation_days": p.password_rotation_days,
        "password_rotation_enforced": True,
        "mfa_enforce_dual_control": bool(gov.mfa_enforce_dual_control),
        "mfa_enforce_high_risk_login": bool(gov.mfa_enforce_high_risk_login),
        "updated_by": p.updated_by,
        "updated_at": utc_iso_z(p.updated_at),
    }


@aam_api_router.put("/policies")
def update_policies(
    body: PolicyUpdateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    unsupported = [m for m in body.mfa_methods if m not in {"totp"}]
    if unsupported:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 MFA 方式: {', '.join(unsupported)}（当前仅支持 totp）",
        )
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    for field in (
        "mfa_required",
        "mfa_methods",
        "pkce_s256_required",
        "session_timeout_minutes",
        "idle_lock_minutes",
        "max_concurrent_sessions",
        "password_rotation_days",
    ):
        setattr(p, field, getattr(body, field))
    p.updated_by = current_user.username
    if body.mfa_enforce_dual_control is not None or body.mfa_enforce_high_risk_login is not None:
        update_governance_policy(
            db,
            mfa_enforce_dual_control=body.mfa_enforce_dual_control,
            mfa_enforce_high_risk_login=body.mfa_enforce_high_risk_login,
            actor=current_user.username,
        )
    record_aam_audit(
        db,
        event_type="POLICY_UPDATED",
        actor=current_user.username,
        detail=(
            f"更新 MFA 与会话策略（MFA={body.mfa_required}, 超时={body.session_timeout_minutes}m, "
            f"双人复核强制MFA={body.mfa_enforce_dual_control}, 高危登录强制MFA={body.mfa_enforce_high_risk_login}）"
        ),
    )
    db.commit()
    return get_policies(db=db, _user=current_user)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=1)


class RequirePasswordChangeIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    must_change: bool = True


@aam_api_router.post("/password/change")
def api_change_password(
    request: Request,
    body: PasswordChangeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ip = request.client.host if request.client else "127.0.0.1"
    # Re-authenticating with the current password is a password oracle: throttle it with
    # the same per-account / per-IP budget as the OIDC login form.
    limiter_key = f"{ip}|aam|{current_user.username}"
    if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip):
        raise HTTPException(status_code=429, detail="登录失败次数过多，请稍后再试")
    if not verify_password(body.current_password, current_user.password_hash):
        login_limiter.record_failure(limiter_key)
        login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="PASSWORD_CHANGE_FAILED",
            actor=current_user.username,
            subject=current_user.username,
            client_id="aam-portal",
            ip_address=ip,
            status="failed",
            detail="控制台改密前当前口令验证失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="当前口令错误")
    ok, err = change_user_password(db, current_user, body.new_password, actor=current_user.username, ip_address=ip)
    if not ok:
        raise HTTPException(status_code=400, detail=err or "新口令不符合安全策略")
    login_limiter.reset(limiter_key)
    db.commit()
    return {"ok": True, "username": current_user.username}


@aam_api_router.post("/password/require-change")
def api_require_password_change(
    body: RequirePasswordChangeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    target = db.query(User).filter(User.username == body.username.strip()).first()
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    state = get_or_create_password_state(db, target)
    state.must_change_password = bool(body.must_change)
    record_aam_audit(
        db,
        event_type="PASSWORD_FORCE_CHANGE_FLAGGED",
        actor=current_user.username,
        subject=target.username,
        client_id="aam-portal",
        status="success",
        detail=f"设置用户 {target.username} 下次登录强制修改口令={state.must_change_password}",
    )
    db.commit()
    return {"ok": True, "username": target.username, "must_change_password": state.must_change_password}


@aam_api_router.get("/keys")
def list_signing_keys(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamSigningKey).order_by(AamSigningKey.id.desc()).all()
    return {
        "items": [
            {
                "id": k.id,
                "kid": k.kid,
                "algorithm": k.algorithm,
                "fingerprint_sha256": k.fingerprint_sha256,
                "public_jwk": k.public_jwk,
                "status": k.status,
                "created_at": utc_iso_z(k.created_at),
                "rotated_at": utc_iso_z(k.rotated_at),
                "expires_at": utc_iso_z(k.expires_at),
            }
            for k in rows
        ]
    }


@aam_api_router.post("/keys/rotate")
def rotate_signing_key(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    new_key = generate_rsa_signing_key(db, mark_active=True)
    record_aam_audit(
        db,
        event_type="KEY_ROTATED",
        actor=current_user.username,
        detail=f"轮换 RS256 签名密钥：新 kid={new_key.kid}",
    )
    db.commit()
    return {
        "kid": new_key.kid,
        "algorithm": new_key.algorithm,
        "fingerprint_sha256": new_key.fingerprint_sha256,
        "status": new_key.status,
        "created_at": utc_iso_z(new_key.created_at),
    }


@aam_api_router.get("/sessions")
def list_sessions(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    _ensure_seeded(db)
    rows = db.query(AamSession).order_by(AamSession.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "session_id": s.session_id,
                "subject": s.subject,
                "username": s.username,
                "display_name": s.display_name,
                "role": s.role,
                "client_id": s.client_id,
                "ip_address": s.ip_address,
                "user_agent": s.user_agent,
                "mfa_verified": s.mfa_verified,
                "status": s.status,
                "created_at": utc_iso_z(s.created_at),
                "expires_at": utc_iso_z(s.expires_at),
                "revoked_at": utc_iso_z(s.revoked_at),
                "revoked_by": s.revoked_by,
            }
            for s in rows
        ]
    }


@aam_api_router.post("/sessions/{session_id}/revoke")
def revoke_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sess = db.query(AamSession).filter(AamSession.session_id == session_id).first()
    if sess is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    sess.status = "revoked"
    sess.revoked_at = utc_now()
    sess.revoked_by = current_user.username
    record_aam_audit(
        db,
        event_type="SESSION_FORCED_LOGOUT",
        actor=current_user.username,
        subject=sess.subject,
        client_id=sess.client_id,
        detail=f"强制下线会话 {session_id}（用户 {sess.username}）",
    )
    db.commit()
    return {"ok": True, "session_id": session_id, "status": "revoked"}


@aam_api_router.post("/tokens/test-issue")
def issue_test_token(
    request: Request,
    body: TestTokenIssueIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    session_id = f"test-sess-{secrets.token_hex(6)}"
    subject = f"aam-{hashlib.sha256(body.username.encode('utf-8')).hexdigest()[:12]}"
    sess = AamSession(
        session_id=session_id,
        subject=subject,
        username=body.username,
        display_name=body.username,
        role=body.role,
        client_id=body.client_id,
        ip_address=request.client.host if request.client else "127.0.0.1",
        user_agent="AAM-TestConsole/1.0",
        mfa_verified=False,
        status="active",
        created_at=utc_now(),
        last_seen_at=utc_now(),
        expires_at=utc_now() + timedelta(minutes=body.ttl_minutes),
        seeded_demo=False,
    )
    db.add(sess)
    token = sign_rs256_jwt(
        db,
        {
            "iss": _issuer_base(request),
            "sub": subject,
            "aud": body.client_id,
            "sid": session_id,
            "preferred_username": body.username,
            "name": body.username,
            "email": f"{body.username}@bank.internal",
            "role": body.role,
            "groups": [f"bank-{body.role}"],
            "mfa_verified": False,
        },
        ttl_seconds=body.ttl_minutes * 60,
    )
    record_aam_audit(
        db,
        event_type="TEST_TOKEN_ISSUED",
        actor=current_user.username,
        subject=subject,
        client_id=body.client_id,
        detail=f"签发测试令牌 sid={session_id} role={body.role}",
    )
    db.commit()
    return {"access_token": token, "session_id": session_id, "expires_in": body.ttl_minutes * 60}


@aam_api_router.post("/tokens/revoke")
def revoke_test_token(
    session_id: str = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    return revoke_session(session_id=session_id, db=db, current_user=current_user)


@aam_api_router.get("/audit")
def list_aam_audit(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    _ensure_seeded(db)
    q = db.query(AamAuditLog)
    if status_filter:
        q = q.filter(AamAuditLog.status == status_filter)
    rows = q.order_by(AamAuditLog.id.desc()).limit(limit).all()
    return {
        "items": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "actor": a.actor,
                "subject": a.subject,
                "client_id": a.client_id,
                "ip_address": a.ip_address,
                "status": a.status,
                "detail": a.detail,
                "prev_hash": a.prev_hash,
                "entry_hash": a.entry_hash,
                "seeded_demo": bool(a.seeded_demo),
                "created_at": utc_iso_z(a.created_at),
            }
            for a in rows
        ]
    }


@aam_api_router.get("/audit/verify")
def verify_audit_chain_endpoint(
    db: Session = Depends(get_db),
    _current_user: User = Depends(require_role("auditor")),
):
    return verify_aam_audit_chain(db)


@aam_api_router.get("/mfa/status")
def get_mfa_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == current_user.username)
        .first()
    )
    return {
        "username": current_user.username,
        "enrolled": cred is not None,
        "confirmed": bool(cred and cred.confirmed_at is not None),
        "created_at": utc_iso_z(cred.created_at) if cred else None,
        "confirmed_at": utc_iso_z(cred.confirmed_at) if cred and cred.confirmed_at else None,
    }


@aam_api_router.post("/mfa/enroll")
def enroll_mfa(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    secret = generate_totp_secret()
    encrypted = encrypt_text(secret)
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == current_user.username)
        .first()
    )
    if cred is None:
        cred = AamMfaCredential(
            username=current_user.username,
            secret_encrypted=encrypted,
            confirmed_at=None,
            last_used_step=-1,
        )
        db.add(cred)
    else:
        cred.secret_encrypted = encrypted
        cred.confirmed_at = None
        cred.last_used_step = -1
    db.commit()
    return {
        "username": current_user.username,
        "secret": secret,
        "otpauth_uri": f"otpauth://totp/AAM:{current_user.username}?secret={secret}&issuer=AAM",
    }


@aam_api_router.post("/mfa/verify")
def verify_mfa_enrollment(
    body: MfaVerifyIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cred = verify_user_totp(db, current_user.username, body.code, allow_unconfirmed=True)
    if cred is None:
        raise HTTPException(status_code=400, detail="TOTP 验证码无效或未发起绑定")
    if cred.confirmed_at is None:
        cred.confirmed_at = utc_now()
    record_aam_audit(
        db,
        event_type="MFA_ENROLLED",
        actor=current_user.username,
        subject=current_user.username,
        detail="用户完成 TOTP MFA 绑定并验证通过",
    )
    db.commit()
    return {"ok": True, "confirmed_at": utc_iso_z(cred.confirmed_at)}


@aam_api_router.delete("/mfa")
def reset_mfa(
    body: Optional[MfaDeleteIn] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_username = (body.username if body and body.username else current_user.username).strip()
    if target_username != current_user.username:
        if current_user.role != "admin":
            raise HTTPException(status_code=403, detail="仅管理员可重置他人 MFA")
    else:
        pwd = body.current_password if body else None
        if not pwd or not verify_password(pwd, current_user.password_hash):
            raise HTTPException(status_code=401, detail="当前密码错误，无法解除 MFA 绑定")

    cred = db.query(AamMfaCredential).filter(AamMfaCredential.username == target_username).first()
    if cred is None:
        raise HTTPException(status_code=404, detail="该用户尚未绑定 MFA")
    db.delete(cred)
    record_aam_audit(
        db,
        event_type="MFA_RESET",
        actor=current_user.username,
        subject=target_username,
        detail=f"重置用户 {target_username} 的 TOTP MFA 凭据",
    )
    db.commit()
    return {"ok": True, "username": target_username}


@aam_api_router.post("/maintenance/purge-demo")
def purge_demo_data(
    body: PurgeDemoIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sessions_q = db.query(AamSession).filter(AamSession.seeded_demo.is_(True))
    audits_q = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(True))
    sessions_count = sessions_q.count()
    audits_count = audits_q.count()
    if not body.confirm:
        return {
            "dry_run": True,
            "sessions_to_delete": sessions_count,
            "audits_to_delete": audits_count,
            "deleted_sessions": 0,
            "deleted_audits": 0,
        }

    deleted_sessions = sessions_q.delete(synchronize_session=False)
    deleted_audits = audits_q.delete(synchronize_session=False)
    record_aam_audit(
        db,
        event_type="AAM_DEMO_PURGED",
        actor=current_user.username,
        detail=f"清理演示种子数据：会话 {deleted_sessions} 条、审计 {deleted_audits} 条",
    )
    db.commit()
    return {
        "dry_run": False,
        "sessions_to_delete": sessions_count,
        "audits_to_delete": audits_count,
        "deleted_sessions": deleted_sessions,
        "deleted_audits": deleted_audits,
    }


# ---------------------------------------------------------------------------
# Triad Roles (Three-Powers Separation) & Approval Delegation (A-25)
# ---------------------------------------------------------------------------


@aam_api_router.get("/triad-roles")
def list_triad_roles(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    _ensure_seeded(db)
    users = db.query(User).order_by(User.id.asc()).all()
    profiles = {p.username: p for p in db.query(AamUserProfile).all()}
    items = []
    for u in users:
        prof = profiles.get(u.username)
        triad_role = prof.triad_role if prof else map_legacy_to_triad_role(u.role)
        items.append(
            {
                "username": u.username,
                "full_name": u.full_name,
                "legacy_role": u.role,
                "triad_role": triad_role,
                "triad_role_label": TRIAD_ROLE_LABELS.get(triad_role, triad_role),
                "department": prof.department if prof else "",
                "business_line": prof.business_line if prof else "",
                "is_active": bool(u.is_active),
                "assigned_by": prof.assigned_by if prof else "legacy-map",
                "updated_at": utc_iso_z(prof.updated_at) if prof else None,
            }
        )
    return {
        "exclusive_roles": sorted(TRIAD_EXCLUSIVE_ROLES),
        "role_labels": TRIAD_ROLE_LABELS,
        "items": items,
    }


@aam_api_router.put("/triad-roles/{username}")
def update_triad_role_endpoint(
    username: str,
    request: Request,
    body: TriadRoleAssignIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    _ensure_seeded(db)
    target = db.query(User).filter(User.username == username.strip()).first()
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = assign_triad_role(
        db,
        username=target.username,
        triad_role=body.triad_role,
        department=body.department,
        business_line=body.business_line,
        held_roles=body.held_roles,
        actor=current_user.username,
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)


@aam_api_router.get("/delegations")
def get_delegations_endpoint(
    username: Optional[str] = Query(None),
    include_inactive: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_seeded(db)
    filter_user = username.strip() if username else None
    if current_user.role != "admin" and filter_user and filter_user.lower() != current_user.username.lower():
        raise HTTPException(status_code=403, detail="仅管理员可查询他人的审批代理记录")
    effective_user = filter_user if current_user.role == "admin" else current_user.username
    return {
        "items": list_delegations(
            db,
            username=effective_user,
            include_inactive=include_inactive,
        )
    }


@aam_api_router.post("/delegations", status_code=status.HTTP_201_CREATED)
def create_delegation_endpoint(
    request: Request,
    body: DelegationCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    _ensure_seeded(db)
    delegator = (body.delegator or current_user.username).strip()
    if delegator.lower() != current_user.username.lower() and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可代他人设置审批代理")
    if db.query(User).filter(User.username == body.delegatee.strip()).first() is None:
        raise HTTPException(status_code=404, detail="指定的代理人账号不存在")
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = create_delegation(
        db,
        delegator=delegator,
        delegatee=body.delegatee,
        scopes=body.scopes,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        reason=body.reason,
        actor=current_user.username,
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)


@aam_api_router.delete("/delegations/{delegation_id}")
def delete_delegation_endpoint(
    delegation_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    _ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = revoke_delegation(
        db,
        delegation_id=delegation_id,
        actor=current_user.username,
        is_admin=current_user.role == "admin",
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)


# Endpoints other standalone hosts mount so their browsers call same-origin:
# dual-control review (SSH/ITSM) and AAM audit-chain verification (audit workbench).
# Management/governance routes stay AAM-only.
_AAM_SHARED_ROUTES = {
    ("POST", "/api/v1/aam/dual-control/challenge"),
    ("POST", "/api/v1/aam/dual-control/approve"),
    ("POST", "/api/v1/aam/dual-control/verify"),
    ("GET", "/api/v1/aam/audit/verify"),
}


def _build_aam_shared_router() -> APIRouter:
    shared = APIRouter(tags=["AAM 跨子系统共享接口"])
    for route in aam_api_router.routes:
        if not isinstance(route, APIRoute) or not route.methods:
            continue
        methods = sorted(method for method in route.methods if (method, route.path) in _AAM_SHARED_ROUTES)
        if not methods:
            continue
        shared.add_api_route(
            route.path,
            route.endpoint,
            methods=methods,
            response_model=route.response_model,
            status_code=route.status_code,
            dependencies=list(route.dependencies or []),
            summary=route.summary,
            description=route.description,
            responses=dict(route.responses or {}),
            name=route.name,
            response_model_by_alias=route.response_model_by_alias,
            response_model_exclude_unset=route.response_model_exclude_unset,
            response_model_exclude_defaults=route.response_model_exclude_defaults,
            response_model_exclude_none=route.response_model_exclude_none,
            include_in_schema=route.include_in_schema,
            response_class=route.response_class,
        )
    return shared


aam_shared_router = _build_aam_shared_router()
