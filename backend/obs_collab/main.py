"""Standalone FastAPI entrypoint for 可观测性与协同中心 (bank-observability-collab)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI

from backend.api import (
    alerts,
    apps,
    auth,
    cmdb,
    collaborations,
    dashboard,
    metrics,
    observability,
    permissions,
    pipelines,
    system,
    wiki,
)
from backend.core.config import settings
from backend.core.correlation import install_correlation_middleware
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, init_db
from backend.core.spa_static import readiness_response
from backend.core.state_store import state_backend_is_shared
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import User
from backend.obs_collab.aiops import router as aiops_router
from backend.obs_collab.handover import router as obs_handover_router
from backend.obs_collab.router import router as obs_router
from backend.obs_collab.seed import seed_obs_demo
from backend.service_portal.router import router as service_portal_router
from backend.services.log_service import log_relay_loop
from backend.services.seed_service import seed_initial_data
from backend.services.subsystem_hosting import (
    api_docs_kwargs,
    install_subsystem_frontend,
    install_subsystem_http,
    install_subsystem_metrics,
)

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    fatal_security_error = settings.fatal_security_error()
    if fatal_security_error:
        raise RuntimeError(fatal_security_error)
    init_db()
    for w in settings.insecure_defaults():
        logger.warning("[SECURITY] %s", w)
    db = SessionLocal()
    relay_task: Optional[asyncio.Task] = None
    _app.state.log_relay_task = None
    try:
        encrypt_legacy_credentials(db)
        if db.query(User).count() == 0:
            seed_initial_data(db)
        if settings.SEED_DEMO:
            seed_obs_demo(db)
    finally:
        db.close()
    if state_backend_is_shared():
        relay_task = asyncio.create_task(log_relay_loop())
        _app.state.log_relay_task = relay_task
        logger.info("[STATE] 共享 Redis 已启用：实时日志中继已启动")
    try:
        yield
    finally:
        if relay_task is not None:
            relay_task.cancel()
            try:
                await relay_task
            except asyncio.CancelledError:
                pass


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
    install_subsystem_metrics(instance)
    install_correlation_middleware(instance)
    instance.include_router(auth.router, prefix=settings.API_PREFIX)
    instance.include_router(obs_router, prefix=settings.API_PREFIX)
    instance.include_router(itsm_router, prefix=settings.API_PREFIX)
    instance.include_router(obs_handover_router, prefix=settings.API_PREFIX)
    instance.include_router(aiops_router, prefix=settings.API_PREFIX)
    instance.include_router(service_portal_router, prefix=settings.API_PREFIX)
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
        metrics.router,
    ):
        instance.include_router(router, prefix=settings.API_PREFIX)

    @instance.get("/health", tags=["系统状态"])
    def health():
        return {"status": "healthy", "service": "bank-observability-collab", "version": settings.APP_VERSION}

    @instance.get("/health/ready", tags=["系统状态"])
    def readiness():
        return readiness_response("bank-observability-collab")

    install_subsystem_frontend(instance, "obs", frontend_dist)
    return instance


app = create_obs_collab_app()
