"""Standalone FastAPI entrypoint for the ITSM Service Management Center.

This is the sixth independent host (``bank-itsm-service-hub``) and the sole
authority for ITSM change/incident writes.  It also hosts the Stage A shared
backend surfaces: versioned workflow orchestration, durable domain events,
notification center and master-data registries.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI

from backend.api import auth, metrics
from backend.core.config import settings
from backend.core.correlation import install_correlation_middleware
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, init_db
from backend.core.spa_static import readiness_response
from backend.domain_events.router import router as domain_events_router
from backend.itsm_hub.mvp_router import mvp_router
from backend.itsm_hub.router import authoritative_write_router as itsm_write_router
from backend.itsm_hub.router import router as itsm_router
from backend.master_data.router import router as master_data_router
from backend.notification_center.router import router as notification_router
from backend.services.seed_service import seed_initial_data
from backend.services.subsystem_hosting import (
    api_docs_kwargs,
    install_subsystem_frontend,
    install_subsystem_http,
    install_subsystem_metrics,
)
from backend.workflow.router import router as workflow_router

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    fatal_security_error = settings.fatal_security_error()
    if fatal_security_error:
        raise RuntimeError(fatal_security_error)
    init_db()
    for warning in settings.insecure_defaults():
        logger.warning("[SECURITY] %s", warning)
    db = SessionLocal()
    try:
        seed_initial_data(db)
        encrypt_legacy_credentials(db)
    finally:
        db.close()
    yield


def create_itsm_app(frontend_dist: Optional[Path] = None) -> FastAPI:
    """Build the standalone ITSM host (explicit dist is used by contract tests)."""
    instance = FastAPI(
        title="ITSM 服务管理中心 (bank-itsm-service-hub)",
        version=settings.APP_VERSION,
        description=(
            "ITSM 问题/已知错误/SLA/知识/改进行动权威域，以及阶段 A 共享工作流、"
            "领域事件、通知中心与主数据登记表；通过 AAM OIDC/PKCE 登录并执行 RBAC 鉴权。"
        ),
        lifespan=lifespan,
        **api_docs_kwargs(),
    )
    install_subsystem_http(instance)
    install_subsystem_metrics(instance)
    install_correlation_middleware(instance)
    instance.include_router(auth.router, prefix=settings.API_PREFIX)
    instance.include_router(metrics.router, prefix=settings.API_PREFIX)
    # Legacy shared ITSM deep links and personal read receipts stay available;
    # authoritative writes moved here from release-audit.
    instance.include_router(itsm_router, prefix=settings.API_PREFIX)
    instance.include_router(itsm_write_router, prefix=settings.API_PREFIX)
    instance.include_router(mvp_router, prefix=settings.API_PREFIX)
    instance.include_router(workflow_router, prefix=settings.API_PREFIX)
    instance.include_router(domain_events_router, prefix=settings.API_PREFIX)
    instance.include_router(notification_router, prefix=settings.API_PREFIX)
    instance.include_router(master_data_router, prefix=settings.API_PREFIX)

    @instance.get("/health", tags=["系统状态"])
    def health():
        return {"status": "healthy", "service": "bank-itsm-service-hub", "version": settings.APP_VERSION}

    @instance.get("/health/ready", tags=["系统状态"])
    def readiness():
        return readiness_response("bank-itsm-service-hub")

    install_subsystem_frontend(instance, "itsm", frontend_dist)
    return instance


app = create_itsm_app()
