"""Standalone FastAPI entrypoint for Release Audit & Compliance Center (bank-release-audit)."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import apps, audit, auth, permissions, pipelines, registries, release_audit, system, users, variables
from backend.core.config import settings
from backend.core.database import SessionLocal, init_db
from backend.core.spa_static import api_docs_kwargs, install_frontend_hosting
from backend.models.models import User
from backend.services.seed_service import seed_initial_data


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="发布审核与合规中心 (bank-release-audit)",
    version=settings.APP_VERSION,
    description="投产变更单审批、AI 变量差异比对与阻断、SoD 三权分立门禁、冻结发布包 SHA256 校验与不可篡改审计服务",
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

for router in (
    auth.router,
    apps.router,
    permissions.router,
    release_audit.router,
    pipelines.router,
    variables.router,
    audit.router,
    registries.router,
    users.router,
    system.router,
):
    app.include_router(router, prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"status": "ok", "service": "bank-release-audit", "version": settings.APP_VERSION}


install_frontend_hosting(app, "release-audit", service_name="bank-release-audit")
