"""Aggregate router for the D-89 ITSM MVP; only the authoritative ITSM host mounts it."""

from __future__ import annotations

from fastapi import APIRouter

from backend.itsm_hub.routes import improvements, knowledge, known_errors, problems, sla

mvp_router = APIRouter(prefix="/itsm", tags=["ITSM MVP"])
for _route_module in (problems, known_errors, knowledge, sla, improvements):
    mvp_router.include_router(_route_module.router)

__all__ = ["mvp_router"]
