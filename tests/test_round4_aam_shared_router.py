"""Regression: AAM cross-host shared router survives the A-38 router split.

FastAPI >= 0.165 wraps ``include_router`` entries in lazy ``_IncludedRouter`` objects, so
iterating ``aam_api_router.routes`` no longer yields ``APIRoute`` instances. The shared
router must be built from the leaf route modules and stay mounted on audit/infra hosts.
"""
from __future__ import annotations

from fastapi.routing import APIRoute

from backend.aam_portal.router import aam_shared_router
from backend.infra_ops.main import app as infra_app
from backend.release_audit_hub.main import app as audit_app

EXPECTED_SHARED = {
    ("POST", "/api/v1/aam/dual-control/challenge"),
    ("POST", "/api/v1/aam/dual-control/approve"),
    ("POST", "/api/v1/aam/dual-control/verify"),
    ("GET", "/api/v1/aam/audit/verify"),
}


def _route_pairs(router) -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in router.routes
        if isinstance(route, APIRoute) and route.methods
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }


def test_aam_shared_router_exposes_only_cross_host_routes():
    assert _route_pairs(aam_shared_router) == EXPECTED_SHARED


def test_cross_host_shared_routes_are_mounted_on_audit_and_infra_hosts():
    for app in (audit_app, infra_app):
        spec = app.openapi()
        paths = spec["paths"]
        for method, path in EXPECTED_SHARED:
            assert path in paths, f"{app.title}: {path} missing"
            assert method.lower() in paths[path], f"{app.title}: {method} {path} missing"
        # AAM management routes must stay AAM-only.
        assert "/api/v1/aam/clients" not in paths
        assert "/api/v1/aam/triad-roles" not in paths
