"""Standalone FastAPI entrypoint for Release Audit & Compliance Center (bank-release-audit)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.aam_portal.router import aam_shared_router
from backend.api import (
    apps,
    audit,
    auth,
    cmdb,
    compliance,
    metrics,
    pam,
    permissions,
    pipelines,
    registries,
    release_audit,
    system,
    users,
    variables,
)
from backend.bank_governance.router import router as bank_governance_router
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
install_correlation_middleware(app)

for router in (
    auth.router,
    apps.router,
    permissions.router,
    release_audit.router,
    pipelines.router,
    variables.router,
    audit.router,
    registries.router,
    system.router,
    itsm_router,
    qa_gate_router,
    metrics.router,
    compliance.router,
    pam.router,
    bank_governance_router,
):
    app.include_router(router, prefix=settings.API_PREFIX)

# ITSM authoritative writes moved to the sixth standalone host (bank-itsm-service-hub).
# Release-audit keeps only the shared GET deep links and personal inbox receipts;
# its release/approval/QA/WORM compliance domain remains authoritative here.
app.include_router(readonly_router(cmdb.router), prefix=settings.API_PREFIX)

# 跨子系统共享的 AAM 端点（审计员工作台核验哈希链、变更审批双人复核 challenge/approve）。
app.include_router(aam_shared_router)

# The AAM portal is the sole authority for user mutations. Release-audit only
# receives GET mappings needed to resolve reviewer names/identities.
app.include_router(readonly_router(users.router), prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"status": "ok", "service": "bank-release-audit", "version": settings.APP_VERSION}


# Prometheus scrape target (deploy/prometheus.yml): same token-gated endpoint as infra/obs.
install_subsystem_metrics(app)
install_frontend_hosting(app, "release-audit", service_name="bank-release-audit")
