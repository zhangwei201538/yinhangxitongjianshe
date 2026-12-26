"""Standalone FastAPI entrypoint for Application & R&D Delivery Hub (bank-dev-release-hub)."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import (
    apps,
    auth,
    cmdb,
    collaborations,
    metrics,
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
from backend.core.correlation import install_correlation_middleware
from backend.core.crypto import encrypt_legacy_credentials
from backend.core.database import SessionLocal, init_db
from backend.core.readonly_router import readonly_router
from backend.core.spa_static import api_docs_kwargs, install_frontend_hosting
from backend.itsm_hub.router import router as itsm_router
from backend.qa_gate.router import router as qa_gate_router
from backend.services.seed_service import seed_initial_data
from backend.services.subsystem_hosting import install_subsystem_metrics
from backend.services.visual_pipeline_service import (
    mark_interrupted_runs,
    shutdown_pipeline_executor,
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
        seed_initial_data(db)
        encrypt_legacy_credentials(db)
        interrupted = mark_interrupted_runs(db)
        if interrupted:
            logger.warning("[PIPELINE] 服务启动时发现 %s 个运行仍处于 running，已标记为 failed", interrupted)
    finally:
        db.close()
    try:
        yield
    finally:
        await asyncio.to_thread(shutdown_pipeline_executor, wait=True)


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
install_correlation_middleware(app)

for router in (
    auth.router,
    apps.router,
    permissions.router,
    variables.router,
    pipelines.router,
    paas.router,
    registries.router,
    packages.router,
    system.router,
    itsm_router,
    qa_gate_router,
    metrics.router,
):
    app.include_router(router, prefix=settings.API_PREFIX)

app.include_router(readonly_router(cmdb.router), prefix=settings.API_PREFIX)

# Cross-domain views are read-only mirrors. The authoritative writers remain in
# release-audit (approvals) and obs (wiki/collaborations).
for source_router in (release_audit.router, wiki.router, collaborations.router):
    app.include_router(readonly_router(source_router), prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"status": "ok", "service": "bank-dev-release-hub", "version": settings.APP_VERSION}


# Prometheus scrape target (deploy/prometheus.yml): same token-gated endpoint as infra/obs.
install_subsystem_metrics(app)
install_frontend_hosting(app, "dev-release", service_name="bank-dev-release-hub")
