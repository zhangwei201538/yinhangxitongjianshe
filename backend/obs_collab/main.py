"""Standalone FastAPI entrypoint for 可观测性与协同中心 (bank-observability-collab)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.api import (
    alerts,
    apps,
    auth,
    cmdb,
    collaborations,
    dashboard,
    observability,
    permissions,
    pipelines,
    system,
    wiki,
)
from backend.core.config import settings
from backend.core.database import SessionLocal, get_db, init_db
from backend.models.models import User
from backend.obs_collab.router import router as obs_router
from backend.obs_collab.seed import seed_obs_demo
from backend.services.seed_service import seed_initial_data
from backend.services.subsystem_hosting import api_docs_kwargs, install_subsystem_frontend, install_subsystem_http


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            seed_initial_data(db)
        if settings.SEED_DEMO:
            seed_obs_demo(db)
    finally:
        db.close()
    yield


def create_obs_collab_app(frontend_dist: Optional[Path] = None) -> FastAPI:
    """Build the standalone observability & collaboration app."""
    instance = FastAPI(
        title="可观测性与协同中心 (bank-observability-collab)",
        version=settings.APP_VERSION,
        description=(
            "告警阈值与路由规则、链路追踪与日志检索、值班排班、应急协同工单与复盘 Wiki 沉淀，"
            "以及并入的旧总览 / 监控协同 / 业务 Wiki / 告警与可观测页面；通过 AAM OIDC/PKCE 登录并执行 RBAC 鉴权。"
        ),
        lifespan=lifespan,
        **api_docs_kwargs(),
    )
    install_subsystem_http(instance)
    instance.include_router(auth.router, prefix=settings.API_PREFIX)
    instance.include_router(obs_router, prefix=settings.API_PREFIX)
    # 旧总览 / 监控协同 / 业务 Wiki / 告警与可观测页面所需路由（含 logs WebSocket）。
    for router in (
        dashboard.router,
        alerts.router,
        observability.router,
        collaborations.router,
        collaborations.notifications_router,
        wiki.router,
        apps.router,
        permissions.router,
        pipelines.router,
        cmdb.router,
        system.router,
    ):
        instance.include_router(router, prefix=settings.API_PREFIX)

    @instance.get("/health", tags=["系统状态"])
    def health():
        return {"status": "healthy", "service": "bank-observability-collab", "version": settings.APP_VERSION}

    @instance.get("/health/ready", tags=["系统状态"])
    def readiness(db: Session = Depends(get_db)):
        db.execute(text("SELECT 1"))
        return {"status": "ready", "service": "bank-observability-collab", "database": "ok"}

    install_subsystem_frontend(instance, "obs", frontend_dist)
    return instance


app = create_obs_collab_app()
