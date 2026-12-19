"""Standalone FastAPI entrypoint for AAM Unified Identity & Authentication Center (bank-aam-portal)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from backend.aam_portal import sso
from backend.aam_portal.router import aam_api_router, oidc_router
from backend.aam_portal.service import seed_aam_defaults
from backend.api import apps, permissions, system, users
from backend.api import auth as auth_api
from backend.core.config import settings
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, get_db, init_db
from backend.core.spa_static import api_docs_kwargs, install_frontend_hosting
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import User
from backend.schemas.schemas import LoginRequest, TokenResponse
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


# AAM console login: the regular username/password login, plus the `aam_sso` cookie so that
# signing in to AAM once lets the other subsystems skip their own password prompt.
# Registered before the shared auth router so it takes precedence for this exact path.
@app.post(f"{settings.API_PREFIX}/auth/login", response_model=TokenResponse, tags=["认证与权限"])
def console_login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    token_response = auth_api.login(req, request, response, db)
    user = db.query(User).filter(User.username == req.username).first()
    if user is not None:
        cookie_value, max_age = sso.create_sso_session(db, user, request, mfa_verified=False)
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
