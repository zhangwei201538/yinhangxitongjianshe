"""OIDC/PKCE Provider endpoints and AAM Portal management APIs aggregator.

All routes are split by subdomain under ``backend.aam_portal.routes``.
This module exports ``oidc_router``, ``aam_api_router``, and ``aam_shared_router``
with 100% backward-compatible paths, methods, and response contracts.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.routing import APIRoute

from backend.aam_portal.routes import (
    audit_users,
    dual_control,
    governance,
    iga,
    oidc_authorize,
    oidc_tokens,
    sessions,
)

oidc_router = APIRouter(tags=["AAM OIDC Provider"])
oidc_router.include_router(oidc_tokens.router)
oidc_router.include_router(oidc_authorize.router)

# Stage A: the IGA router is mounted ONLY on the AAM host (aam_portal.main),
# not on the shared aam_api_router, so the legacy monolith (backend.main) keeps
# its pinned route surface and IGA stays AAM-owned.
iga_router = APIRouter(prefix="/api/v1/aam", tags=["AAM IGA"])
iga_router.include_router(iga.router)

aam_api_router = APIRouter(prefix="/api/v1/aam", tags=["AAM Portal Management"])
aam_api_router.include_router(sessions.router)
aam_api_router.include_router(dual_control.router)
aam_api_router.include_router(governance.router)
aam_api_router.include_router(audit_users.router)

# Endpoints other standalone hosts mount so their browsers call same-origin:
# dual-control review (SSH/ITSM) and AAM audit-chain verification (audit workbench).
# Management/governance routes stay AAM-only.
_AAM_SHARED_ROUTES = {
    ("POST", "/api/v1/aam/dual-control/challenge"),
    ("POST", "/api/v1/aam/dual-control/approve"),
    ("POST", "/api/v1/aam/dual-control/verify"),
    ("GET", "/api/v1/aam/audit/verify"),
}
_AAM_API_PREFIX = "/api/v1/aam"

# Leaf routers that own the shared endpoints. FastAPI >= 0.165 stores include_router()
# entries as lazy `_IncludedRouter` wrappers instead of APIRoute objects, so iterating
# the aggregate `aam_api_router.routes` yields no APIRoute and silently builds an empty
# shared router; the leaf routers expose their APIRoute instances directly on `.routes`
# across FastAPI versions.
_AAM_SHARED_SOURCE_ROUTERS = (dual_control.router, audit_users.router)


def _build_aam_shared_router() -> APIRouter:
    shared = APIRouter(tags=["AAM 跨子系统共享接口"])
    for source_router in _AAM_SHARED_SOURCE_ROUTERS:
        for route in source_router.routes:
            if not isinstance(route, APIRoute) or not route.methods:
                continue
            full_path = f"{_AAM_API_PREFIX}{route.path}"
            methods = sorted(method for method in route.methods if (method, full_path) in _AAM_SHARED_ROUTES)
            if not methods:
                continue
            shared.add_api_route(
                full_path,
                route.endpoint,
            methods=methods,
            response_model=route.response_model,
            status_code=route.status_code,
            dependencies=list(route.dependencies or []),
            summary=route.summary,
            description=route.description,
            responses=dict(route.responses or {}),
            name=route.name,
            response_model_by_alias=route.response_model_by_alias,
            response_model_exclude_unset=route.response_model_exclude_unset,
            response_model_exclude_defaults=route.response_model_exclude_defaults,
            response_model_exclude_none=route.response_model_exclude_none,
            include_in_schema=route.include_in_schema,
            response_class=route.response_class,
        )
    return shared


aam_shared_router = _build_aam_shared_router()
