"""D-45: ITSM routes and FinOps analyzers keep their compatibility facades and contracts."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

from backend.finops import service as finops_service
from backend.finops.analyzers import capacity, cost, zombies
from backend.itsm_hub import router as itsm_router_module
from backend.itsm_hub.routes import changes, inbox, incidents

ROOT = Path(__file__).resolve().parents[1]

ITSM_PATH_ORDER = [
    "/api/v1/itsm/changes",
    "/api/v1/itsm/changes/metrics",
    "/api/v1/itsm/changes/{change_id}",
    "/api/v1/itsm/changes/{change_id}/submit",
    "/api/v1/itsm/changes/{change_id}/approve",
    "/api/v1/itsm/changes/{change_id}/reject",
    "/api/v1/itsm/changes/{change_id}/execute",
    "/api/v1/itsm/changes/{change_id}/start-pvt",
    "/api/v1/itsm/changes/{change_id}/pvt",
    "/api/v1/itsm/changes/{change_id}/rollback",
    "/api/v1/itsm/incidents",
    "/api/v1/itsm/incidents/{incident_id}",
    "/api/v1/itsm/incidents/{incident_id}/actions/{action_index}/close",
    "/api/v1/itsm/incidents/{incident_id}/close",
    "/api/v1/itsm/inbox",
    "/api/v1/itsm/inbox/unread-count",
    "/api/v1/itsm/inbox/{item_id}/read",
    "/api/v1/itsm/changes/{change_id}/approvals",
    "/api/v1/itsm/changes/{change_id}/approvals/{stage}/decide",
    "/api/v1/itsm/calendar",
    "/api/v1/itsm/changes/{change_id}/executions",
    "/api/v1/itsm/changes/{change_id}/post-review",
    "/api/v1/itsm/emergency-exemptions",
]

ITSM_EXPECTED_METHODS = {
    "/api/v1/itsm/changes": {"get", "post"},
    "/api/v1/itsm/changes/metrics": {"get"},
    "/api/v1/itsm/changes/{change_id}": {"delete", "get", "put"},
    "/api/v1/itsm/changes/{change_id}/submit": {"post"},
    "/api/v1/itsm/changes/{change_id}/approve": {"post"},
    "/api/v1/itsm/changes/{change_id}/reject": {"post"},
    "/api/v1/itsm/changes/{change_id}/execute": {"post"},
    "/api/v1/itsm/changes/{change_id}/start-pvt": {"post"},
    "/api/v1/itsm/changes/{change_id}/pvt": {"post"},
    "/api/v1/itsm/changes/{change_id}/rollback": {"post"},
    "/api/v1/itsm/incidents": {"get", "post"},
    "/api/v1/itsm/incidents/{incident_id}": {"get", "put"},
    "/api/v1/itsm/incidents/{incident_id}/actions/{action_index}/close": {"post"},
    "/api/v1/itsm/incidents/{incident_id}/close": {"post"},
    "/api/v1/itsm/inbox": {"get"},
    "/api/v1/itsm/inbox/unread-count": {"get"},
    "/api/v1/itsm/inbox/{item_id}/read": {"post"},
    "/api/v1/itsm/changes/{change_id}/approvals": {"post"},
    "/api/v1/itsm/changes/{change_id}/approvals/{stage}/decide": {"post"},
    "/api/v1/itsm/calendar": {"get"},
    "/api/v1/itsm/changes/{change_id}/executions": {"post"},
    "/api/v1/itsm/changes/{change_id}/post-review": {"post"},
    "/api/v1/itsm/emergency-exemptions": {"post"},
}

ITSM_CREATED_OPERATIONS = {
    "/api/v1/itsm/changes:post",
    "/api/v1/itsm/incidents:post",
    "/api/v1/itsm/changes/{change_id}/executions:post",
    "/api/v1/itsm/changes/{change_id}/post-review:post",
    "/api/v1/itsm/emergency-exemptions:post",
}

FINOPS_PUBLIC_SYMBOLS = [
    "CAPACITY_FIELDS",
    "DEFAULT_CRITICAL_THRESHOLD",
    "DEFAULT_HORIZON_HOURS",
    "DEFAULT_LOOKBACK_HOURS",
    "DEFAULT_WARNING_THRESHOLD",
    "MIN_FORECAST_SAMPLES",
    "MIN_FORECAST_SPAN_HOURS",
    "RESOURCE_FIELDS",
    "RESOURCE_LABELS",
    "SCENARIO_LABELS",
    "allocate_resource_costs",
    "assess_peak_scenario",
    "forecast_capacity",
    "identify_zombie_assets",
]


def test_itsm_facade_reexports_models_and_endpoints_from_responsible_modules() -> None:
    facade = itsm_router_module
    assert facade.router.prefix == "/itsm"
    assert facade.router.tags == ["ITSM 变更与重大故障"]
    assert facade.changes is changes
    assert facade.incidents is incidents
    assert facade.inbox is inbox
    assert facade.create_change is changes.create_change
    assert facade.approve_change is changes.approve_change
    assert facade.rollback_change is changes.rollback_change
    assert facade.create_incident_report is incidents.create_incident_report
    assert facade.close_incident_report is incidents.close_incident_report
    assert facade.unified_inbox is inbox.unified_inbox
    assert facade.mark_inbox_item_read is inbox.mark_inbox_item_read
    assert facade.verify_dual_control is changes.verify_dual_control
    assert facade.RollbackIn is changes.RollbackIn
    assert facade.IncidentCreate is incidents.IncidentCreate
    assert all(hasattr(facade, name) for name in facade.__all__)


def test_itsm_routes_keep_paths_order_methods_status_codes_and_tags() -> None:
    app = FastAPI()
    app.include_router(itsm_router_module.router, prefix="/api/v1")
    app.include_router(itsm_router_module.authoritative_write_router, prefix="/api/v1")
    spec = app.openapi()
    paths = spec["paths"]

    assert set(paths) == set(ITSM_PATH_ORDER)
    assert {path: set(item) for path, item in paths.items()} == ITSM_EXPECTED_METHODS
    operation_count = 0
    for path, methods in paths.items():
        for method, operation in methods.items():
            operation_count += 1
            assert operation["tags"] == ["ITSM 变更与重大故障"]
            assert operation.get("operationId", "").endswith(f"_{method}")
            expected_status = (
                "201" if f"{path}:{method}" in ITSM_CREATED_OPERATIONS else "200"
            )
            assert expected_status in operation["responses"]
    assert operation_count == 28


def test_finops_facade_reexports_all_public_symbols_and_keeps_implementations() -> None:
    for name in FINOPS_PUBLIC_SYMBOLS:
        assert hasattr(finops_service, name), name
    assert finops_service.forecast_capacity is capacity.forecast_capacity
    assert finops_service.assess_peak_scenario is capacity.assess_peak_scenario
    assert finops_service.identify_zombie_assets is zombies.identify_zombie_assets
    assert finops_service.allocate_resource_costs is cost.allocate_resource_costs
    assert finops_service.RESOURCE_FIELDS == {"cpu": "cpu_usage", "memory": "mem_usage", "disk": "disk_usage"}
    assert finops_service.CAPACITY_FIELDS == {"cpu": "cpu_cores", "memory": "memory_gb", "disk": "disk_gb"}


def test_split_modules_stay_within_size_budget() -> None:
    split_files = [
        ROOT / "backend/finops/analyzers/capacity.py",
        ROOT / "backend/finops/analyzers/zombies.py",
        ROOT / "backend/finops/analyzers/cost.py",
        ROOT / "backend/finops/analyzers/common.py",
        ROOT / "backend/itsm_hub/routes/changes.py",
        ROOT / "backend/itsm_hub/routes/incidents.py",
        ROOT / "backend/itsm_hub/routes/inbox.py",
        ROOT / "backend/itsm_hub/routes/common.py",
    ]
    for path in split_files:
        assert len(path.read_text(encoding="utf-8").splitlines()) <= 600, path
    assert len((ROOT / "backend/itsm_hub/router.py").read_text(encoding="utf-8").splitlines()) <= 200
    assert len((ROOT / "backend/finops/service.py").read_text(encoding="utf-8").splitlines()) <= 100
