"""Build concrete read/write ITSM mounts without lazy router wrappers."""

from __future__ import annotations

from typing import Iterable

from fastapi import APIRouter
from fastapi.routing import APIRoute

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _copy_methods(
    sources: Iterable[APIRouter],
    *,
    prefix: str,
    tags: list[str],
    readonly: bool,
) -> APIRouter:
    # add_api_route is eager on every supported FastAPI version.  In particular,
    # do not build an intermediate include_router facade: recent FastAPI releases
    # represent that facade as lazy _IncludedRouter objects with no route.path.
    mounted = APIRouter(prefix=prefix, tags=tags)
    for source in sources:
        for route in source.routes:
            if not isinstance(route, APIRoute) or not route.methods:
                continue
            if readonly:
                # Read receipts are personal user state, not authoritative ITSM writes.
                # Every host with the shared inbox must retain this single POST.
                allowed = {"POST"} if route.path == "/inbox/{item_id}/read" else {"GET"}
                methods = route.methods & allowed
            else:
                methods = route.methods - _SAFE_METHODS
            if not methods:
                continue
            operation_id = route.operation_id
            if readonly and route.path == "/inbox/{item_id}/read":
                operation_id = f"{route.operation_id or route.name}_shared"
            mounted.add_api_route(
                route.path,
                route.endpoint,
                methods=sorted(methods),
                response_model=route.response_model,
                status_code=route.status_code,
                tags=list(route.tags or []),
                dependencies=list(route.dependencies or []),
                summary=route.summary,
                description=route.description,
                responses=dict(route.responses or {}),
                deprecated=route.deprecated,
                operation_id=operation_id,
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
    return mounted


def readonly_mount(sources: Iterable[APIRouter], *, prefix: str, tags: list[str]) -> APIRouter:
    """Preserve legacy GET deep links while exposing no authoritative writes."""

    return _copy_methods(sources, prefix=prefix, tags=tags, readonly=True)


def authoritative_write_mount(
    sources: Iterable[APIRouter], *, prefix: str, tags: list[str]
) -> APIRouter:
    """Expose only mutating routes for the single authoritative ITSM host."""

    return _copy_methods(sources, prefix=prefix, tags=tags, readonly=False)
