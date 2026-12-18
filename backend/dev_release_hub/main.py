"""Standalone FastAPI entrypoint for Application & R&D Delivery Hub (bank-dev-release-hub)."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import (
    apps,
    auth,
    collaborations,
    paas,
    packages,
    permissions,
    pipelines,
    registries,
    release_audit,
    system,
    variables,
    wiki,
)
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
    title="应用与研发交付中心 (bank-dev-release-hub)",
    version=settings.APP_VERSION,
    description="应用档案、三维变量库、可视化流水线、镜像仓库晋级、软件制品库与 Gitea/Coolify GitOps 联动服务",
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
    variables.router,
    pipelines.router,
    paas.router,
    registries.router,
    packages.router,
    release_audit.router,
    wiki.router,
    collaborations.router,
    system.router,
):
    app.include_router(router, prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"status": "ok", "service": "bank-dev-release-hub", "version": settings.APP_VERSION}


install_frontend_hosting(app, "dev-release", service_name="bank-dev-release-hub")
