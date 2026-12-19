"""Clone only safe GET routes from an existing APIRouter for cross-subsystem read views."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.routing import APIRoute


def readonly_router(source: APIRouter) -> APIRouter:
    """Expose GET-only mirrors; POST/PUT/PATCH/DELETE handlers are not registered."""
    mirror = APIRouter()
    for route in source.routes:
        if not isinstance(route, APIRoute) or not route.methods or "GET" not in route.methods:
            continue
        mirror.add_api_route(
            route.path,
            route.endpoint,
            methods=["GET"],
            response_model=route.response_model,
            status_code=route.status_code,
            tags=list(route.tags or []),
            dependencies=list(route.dependencies or []),
            summary=route.summary,
            description=route.description,
            responses=dict(route.responses or {}),
            deprecated=route.deprecated,
            operation_id=route.operation_id,
            response_model_include=route.response_model_include,
            response_model_exclude=route.response_model_exclude,
            response_model_by_alias=route.response_model_by_alias,
            response_model_exclude_unset=route.response_model_exclude_unset,
            response_model_exclude_defaults=route.response_model_exclude_defaults,
            response_model_exclude_none=route.response_model_exclude_none,
            include_in_schema=route.include_in_schema,
            response_class=route.response_class,
            name=route.name,
        )
    return mirror
