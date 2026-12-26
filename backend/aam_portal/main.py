"""Standalone FastAPI entrypoint for AAM Unified Identity & Authentication Center (bank-aam-portal)."""
from __future__ import annotations

import hashlib
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import Field
from sqlalchemy.orm import Session

from backend.aam_portal import sso
from backend.aam_portal.router import aam_api_router, iga_router, oidc_router
from backend.aam_portal.routes.oidc_authorize import evaluate_login_mfa_policy
from backend.aam_portal.service import record_aam_audit, seed_aam_defaults, verify_user_totp
from backend.api import apps, permissions, system, users
from backend.api import auth as auth_api
from backend.core.config import settings
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, get_db, init_db
from backend.core.security import login_ip_limiter, login_limiter
from backend.core.spa_static import api_docs_kwargs, install_frontend_hosting
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import User
from backend.schemas.schemas import LoginRequest, TokenResponse
from backend.secrets_center.router import router as secrets_router
from backend.services.seed_service import seed_initial_data
from backend.services.subsystem_hosting import install_subsystem_metrics

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    fatal_security_error = settings.fatal_security_error()
    if fatal_security_error:
        raise RuntimeError(fatal_security_error)
    init_db()
    for w in settings.insecure_defaults():
        logger.warning("[SECURITY] %s", w)
    if settings.is_production() and not settings.AAM_ISSUER:
        logger.warning(
            "[SECURITY] 生产模式未配置 OPS_AAM_ISSUER，OIDC Discovery 将回退至请求 Host，存在 Host 头投毒风险"
        )
    db = SessionLocal()
    try:
        seed_initial_data(db)
        encrypt_legacy_credentials(db)
        seed_aam_defaults(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="AAM 统一身份与认证中心 (bank-aam-portal)",
    version=settings.APP_VERSION,
    description="银行独立 OIDC/PKCE 认证中心、RBAC 权限矩阵、MFA 与会话策略、密钥轮换与登录审计服务",
    lifespan=lifespan,
    **api_docs_kwargs(),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials="*" not in settings.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(oidc_router)
app.include_router(aam_api_router)
# Secrets & certificate governance ledger (round 5 D-52/A-45): the AAM console's
# 秘钥与证书 tab consumes /api/v1/secrets/*, so the AAM standalone host owns the mount.
app.include_router(secrets_router, prefix=settings.API_PREFIX)
# Stage A A-77: AAM IGA / machine identities are AAM-host-only. The legacy
# monolith mounts aam_api_router, so IGA must not join that shared aggregate.
app.include_router(iga_router)


class ConsoleLoginRequest(LoginRequest):
    otp: Optional[str] = Field(None, max_length=16)


# AAM console login: enforces the same MFA and password lifecycle policy as `/oauth/authorize`
# before minting the console token and `aam_sso` cookie.
# Registered before the shared auth router so it takes precedence for this exact path.
@app.post(f"{settings.API_PREFIX}/auth/login", response_model=TokenResponse, tags=["认证与权限"])
def console_login(req: ConsoleLoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    if settings.AAM_REQUIRED:
        raise HTTPException(
            status_code=403,
            detail="当前已启用 AAM 强制登录，请使用 AAM 统一身份验证",
        )
    ip = request.client.host if request.client else "127.0.0.1"
    actor = req.username.strip()
    console_limiter_key = f"{ip}|{actor}"
    sso_limiter_key = f"{ip}|aam|{actor}"
    if (
        login_limiter.is_blocked(console_limiter_key)
        or login_limiter.is_blocked(sso_limiter_key)
        or login_ip_limiter.is_blocked(ip)
    ):
        raise HTTPException(
            status_code=429,
            detail="登录失败次数过多，账号已被临时锁定，请稍后再试",
        )

    base_req = LoginRequest(username=req.username, password=req.password)
    verified_user = sso.authenticate_local_user(db, actor, req.password)
    if verified_user is None:
        # Delegate failed credential handling (limiter, audit, 401) to shared auth_api.login.
        return auth_api.login(base_req, request, response, db)

    mfa_decision = evaluate_login_mfa_policy(db, verified_user)
    mfa_verified = False
    if mfa_decision.must_verify_mfa:
        sub_id = f"aam-{hashlib.sha256(verified_user.username.encode('utf-8')).hexdigest()[:12]}"
        if mfa_decision.high_risk_unenrolled:
            login_limiter.record_failure(sso_limiter_key)
            record_aam_audit(
                db,
                event_type="SSO_MFA_REQUIRED_BLOCKED",
                actor=verified_user.username,
                subject=sub_id,
                client_id=sso.SSO_CLIENT_ID,
                ip_address=ip,
                status="blocked",
                detail="高危登录策略强制要求 TOTP MFA，用户尚未完成绑定",
            )
            db.commit()
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "mfa_enrollment_required",
                    "message": "高危角色登录策略已开启，请先完成 TOTP MFA 绑定后再登录",
                    "mfa_required": True,
                    "mfa_enrollment_required": True,
                },
            )
        otp = (req.otp or "").strip()
        if not otp or verify_user_totp(db, verified_user.username, otp) is None:
            login_limiter.record_failure(sso_limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="SSO_MFA_FAILED",
                actor=verified_user.username,
                subject=sub_id,
                client_id=sso.SSO_CLIENT_ID,
                ip_address=ip,
                status="failed",
                detail="缺少动态口令" if not otp else "TOTP 动态口令校验失败或已过期",
            )
            db.commit()
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "mfa_required" if not otp else "mfa_invalid",
                    "message": "请输入 6 位动态口令 (TOTP)" if not otp else "动态口令错误或已过期",
                    "mfa_required": True,
                },
            )
        mfa_verified = True

    login_limiter.reset(sso_limiter_key)
    token_response = auth_api.login(base_req, request, response, db)
    user = db.query(User).filter(User.username == verified_user.username).first()
    if user is not None:
        if token_response.password_change_required:
            # Withhold the cross-subsystem `aam_sso` cookie until the forced password change completes.
            record_aam_audit(
                db,
                event_type="PASSWORD_CHANGE_REQUIRED",
                actor=user.username,
                subject=user.username,
                client_id=sso.SSO_CLIENT_ID,
                ip_address=ip,
                status="blocked",
                detail=token_response.password_change_reason or "需要强制修改口令",
            )
            db.commit()
        else:
            cookie_value, max_age = sso.create_sso_session(db, user, request, mfa_verified=mfa_verified)
            db.commit()
            sso.set_sso_cookie(response, request, cookie_value, max_age)
    return token_response


app.include_router(auth_api.router, prefix=settings.API_PREFIX)
# Pages that moved into AAM: user management, permission approval / "my grants", app picker, capabilities.
for _router in (users.router, permissions.router, apps.router, system.router, itsm_router):
    app.include_router(_router, prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"status": "ok", "service": "bank-aam-portal", "version": settings.APP_VERSION}


# AAM is a Prometheus scrape target (deploy/prometheus.yml): same token-gated endpoint as infra/obs.
install_subsystem_metrics(app)
install_frontend_hosting(app, "aam", service_name="bank-aam-portal")
