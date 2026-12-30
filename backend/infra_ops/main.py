"""Standalone FastAPI entrypoint for 基础设施与运维中心 (bank-infra-ops)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI

from backend.aam_portal.router import aam_shared_router
from backend.api import apps, auth, batch, cmdb, collaborations, metrics, pam, release_audit, ssh, system
from backend.bank_governance.router import router as bank_governance_router
from backend.core.config import settings
from backend.core.correlation import install_correlation_middleware
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, init_db
from backend.core.spa_static import readiness_response
from backend.dr_bcm.router import router as dr_bcm_router
from backend.finops.router import router as finops_router
from backend.infra_ops.router import router as infra_router
from backend.infra_ops.seed import seed_infra_demo
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import User
from backend.qa_gate.router import router as qa_gate_router
from backend.service_portal.router import router as service_portal_router
from backend.services.batch_service import shutdown_batch_executors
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
    try:
        encrypt_legacy_credentials(db)
        if db.query(User).count() == 0:
            seed_initial_data(db)
        if settings.SEED_DEMO:
            seed_infra_demo(db)
    finally:
        db.close()
    try:
        yield
    finally:
        await asyncio.to_thread(shutdown_batch_executors, wait=True)


def create_infra_app(frontend_dist: Optional[Path] = None) -> FastAPI:
    """Build the standalone infra-ops app (testable with an explicit dist directory)."""
    instance = FastAPI(
        title="基础设施与运维中心 (bank-infra-ops)",
        version=settings.APP_VERSION,
        description=(
            "CMDB 主机巡检、灾备切换演练、中间件参数配置、网络/网关策略管理，"
            "以及并入的旧 CMDB / 批量运维 / Web SSH 终端；通过 AAM OIDC/PKCE 登录并执行 RBAC 鉴权。"
        ),
        lifespan=lifespan,
        **api_docs_kwargs(),
    )
    install_subsystem_http(instance)
    install_subsystem_metrics(instance)
    install_correlation_middleware(instance)
    instance.include_router(auth.router, prefix=settings.API_PREFIX)
    instance.include_router(infra_router, prefix=settings.API_PREFIX)
    instance.include_router(itsm_router, prefix=settings.API_PREFIX)
    instance.include_router(pam.router, prefix=settings.API_PREFIX)
    instance.include_router(qa_gate_router, prefix=settings.API_PREFIX)
    instance.include_router(metrics.router, prefix=settings.API_PREFIX)
    instance.include_router(dr_bcm_router, prefix=settings.API_PREFIX)
    instance.include_router(service_portal_router, prefix=settings.API_PREFIX)
    instance.include_router(finops_router, prefix=settings.API_PREFIX)
    instance.include_router(bank_governance_router, prefix=settings.API_PREFIX)
    # 跨子系统共享的 AAM 端点（SSH 双人复核 challenge/approve/verify、审计链核验）。
    instance.include_router(aam_shared_router)
    # 旧基础设施页面（CMDB / 批量运维 / Web SSH / 环境资产纳管）所需路由。
    for router in (
        cmdb.router,
        batch.router,
        release_audit.router,
        apps.router,
        collaborations.notifications_router,
        system.router,
    ):
        instance.include_router(router, prefix=settings.API_PREFIX)
    # WebSocket 路由不带 /api/v1 前缀：/ws/ssh/{asset_id}（以及同源 /api/v1 版 ws-ticket 由 auth 提供）。
    instance.include_router(ssh.router)

    @instance.get("/health", tags=["系统状态"])
    def health():
        return {"status": "healthy", "service": "bank-infra-ops", "version": settings.APP_VERSION}

    @instance.get("/health/ready", tags=["系统状态"])
    def readiness():
        return readiness_response("bank-infra-ops")

    install_subsystem_frontend(instance, "infra", frontend_dist)
    return instance


app = create_infra_app()
