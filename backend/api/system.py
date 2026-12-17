"""System capability endpoint shared by the monolith and the standalone subsystem apps."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends

from backend.core.config import settings
from backend.core.security import get_current_user
from backend.models.models import User
from backend.release_audit.db import ReleaseAuditDatabase
from backend.services.executors import executor_label
from backend.services.visual_pipeline_service import STEP_CATALOG_MAP, pipeline_live_enabled

router = APIRouter(prefix="/system", tags=["系统状态"])


def _registry_mode() -> str:
    configured = getattr(settings, "REGISTRY_MODE", None) or os.getenv("OPS_REGISTRY_MODE", "simulation")
    return "harbor" if str(configured).strip().lower() == "harbor" else "simulation"


def _ai_audit_capability() -> dict:
    """What the AI assistant can do right now: a real model only when one is configured."""
    try:
        settings_map = ReleaseAuditDatabase(actor="capabilities").get_settings()
        llm_ready = settings_map.get("llm_mode") == "openai_compatible" and bool(settings_map.get("llm_api_key"))
    except Exception:  # noqa: BLE001 - capabilities must still answer if the audit store is unavailable
        llm_ready = False
    return {"llm_mode": "remote" if llm_ready else "mock", "block_on_fail": True}


@router.get("/capabilities")
def system_capabilities(_current_user: User = Depends(get_current_user)):
    """What this deployment can really do; the frontend reads this instead of hard-coded flags."""
    registry_mode = _registry_mode()
    executors = {step_type: executor_label(step_type, "live") for step_type in STEP_CATALOG_MAP}
    executors["promote_image"] = "live" if registry_mode == "harbor" else "simulation"
    executors["paas_or_batch_deploy"] = {"paas_rolling": "not_configured", "batch_ssh": "live"}
    return {
        "app_version": settings.APP_VERSION,
        "registry_mode": registry_mode,
        "pipeline_live_enabled": pipeline_live_enabled(),
        "ai_audit": _ai_audit_capability(),
        "executors": executors,
    }
