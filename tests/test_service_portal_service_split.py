"""D-45: structural regression tests for the service portal service split."""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
from pathlib import Path

import backend.service_portal.service as service
from backend.service_portal.services import (
    common,
    discovery,
    impact_nodes,
    maintenance,
    requests,
    status_page,
    topology,
)

ROOT = Path(__file__).resolve().parents[1]

# Every non-underscore name the pre-split ``backend.service_portal.service`` module exposed.
HISTORICAL_PUBLIC_NAMES = {
    "AlertEvent",
    "Any",
    "AppServer",
    "Application",
    "CmdbDependency",
    "DiscoveredAsset",
    "DiscoveryFetchError",
    "DiscoveryProvider",
    "GENESIS_HASH",
    "HEALTH_LABELS",
    "HTTPException",
    "IMPACT_LEVELS",
    "IN_PROGRESS_CHANGE_STATUSES",
    "KubernetesDiscoveryProvider",
    "MAINTENANCE_TYPES",
    "MaintenanceWindow",
    "NODE_ACTIONS",
    "NODE_STATUSES",
    "OPEN_ALERT_STATUSES",
    "OPEN_INCIDENT_STATUSES",
    "ObsIncident",
    "Optional",
    "PROGRESS_PLANS",
    "PrometheusDiscoveryProvider",
    "REQUEST_NO_PREFIXES",
    "REQUEST_PRIORITIES",
    "REQUEST_STATUSES",
    "REQUEST_TYPES",
    "REQUEST_TYPE_LABELS",
    "SLA_UNCONFIGURED_REASON",
    "SLA_WINDOW_DAYS",
    "ServerAsset",
    "ServiceCatalogAuditEvent",
    "ServiceCatalogProgressNode",
    "ServiceCatalogRequest",
    "Session",
    "TIER_LABELS",
    "TIER_ORDER",
    "TIER_SLA_TARGETS",
    "User",
    "annotations",
    "append_request_audit",
    "application_class",
    "build_status_page",
    "build_topology_impact_graph",
    "canonical_tier",
    "create_service_request",
    "dataclass",
    "datetime",
    "deque",
    "field",
    "find_maintenance_conflict",
    "hashlib",
    "ipaddress",
    "json",
    "list_discovery_providers",
    "logger",
    "logging",
    "maintenance_effective_status",
    "normalize_node_type",
    "os",
    "query_topology_impact",
    "record_audit",
    "redact_sensitive_text",
    "register_discovery_provider",
    "resolve_catalog_application",
    "serialize_maintenance",
    "serialize_progress_node",
    "serialize_request_audit_event",
    "serialize_service_request",
    "ssl",
    "sync_discovered_assets",
    "timedelta",
    "transition_service_node",
    "urllib",
    "utc_iso_z",
    "utc_now",
    "verify_request_audit_chain",
}

# Defined names map to the submodule that now owns the implementation.
IMPLEMENTATION_ORIGINS = {
    "build_status_page": status_page,
    "_sla_block": status_page,
    "maintenance_effective_status": maintenance,
    "serialize_maintenance": maintenance,
    "find_maintenance_conflict": maintenance,
    "MAINTENANCE_TYPES": maintenance,
    "IMPACT_LEVELS": maintenance,
    "_request_audit_digest": requests,
    "append_request_audit": requests,
    "serialize_request_audit_event": requests,
    "verify_request_audit_chain": requests,
    "serialize_progress_node": requests,
    "serialize_service_request": requests,
    "resolve_catalog_application": requests,
    "create_service_request": requests,
    "transition_service_node": requests,
    "PROGRESS_PLANS": requests,
    "NODE_ACTIONS": requests,
    "_GraphEdge": impact_nodes,
    "_ImpactNode": impact_nodes,
    "_safe_node_type": impact_nodes,
    "_extended_aliases": impact_nodes,
    "_resolve_asset_node": impact_nodes,
    "_resolve_app_node": impact_nodes,
    "_resolve_graph_source": impact_nodes,
    "_resolve_impact_start": impact_nodes,
    "_application_owner_fields": impact_nodes,
    "_load_impact_graph_data": topology,
    "_graph_node_id": topology,
    "_impact_node_graph_id": topology,
    "_resolve_graph_endpoint_id": topology,
    "build_topology_impact_graph": topology,
    "_query_topology_impact_core": topology,
    "query_topology_impact": topology,
    "DiscoveryFetchError": discovery,
    "DiscoveredAsset": discovery,
    "DiscoveryProvider": discovery,
    "_http_get_json": discovery,
    "KubernetesDiscoveryProvider": discovery,
    "PrometheusDiscoveryProvider": discovery,
    "_is_ip": discovery,
    "register_discovery_provider": discovery,
    "list_discovery_providers": discovery,
    "sync_discovered_assets": discovery,
    "_DISCOVERY_ALIASES": discovery,
    "_DISCOVERY_HTTP_TIMEOUT_SECONDS": discovery,
    "_DISCOVERY_MAX_RESPONSE_BYTES": discovery,
    "_DISCOVERY_REGISTRY": discovery,
    "_as_dict": discovery,
    "_as_list": discovery,
    "_normalize_provider_name": discovery,
    "TIER_ORDER": common,
    "TIER_LABELS": common,
    "TIER_SLA_TARGETS": common,
    "HEALTH_LABELS": common,
    "SLA_WINDOW_DAYS": common,
    "SLA_UNCONFIGURED_REASON": common,
    "_naive_utc": common,
    "_loads_json": common,
    "_dumps_json": common,
    "_clean_text": common,
    "_client_ip": common,
    "_health_label": common,
}

SUBMODULES = (
    "backend.service_portal.services",
    "backend.service_portal.services.common",
    "backend.service_portal.services.discovery",
    "backend.service_portal.services.impact_nodes",
    "backend.service_portal.services.maintenance",
    "backend.service_portal.services.requests",
    "backend.service_portal.services.status_page",
    "backend.service_portal.services.topology",
    "backend.service_portal.service",
)


def test_facade_reexports_historical_namespace():
    missing_public = sorted(name for name in HISTORICAL_PUBLIC_NAMES if name not in vars(service))
    private_names = {name for name in IMPLEMENTATION_ORIGINS if name.startswith("_")}
    missing_private = sorted(name for name in private_names if name not in vars(service))
    assert missing_public == []
    assert missing_private == []
    assert set(service.__all__) == HISTORICAL_PUBLIC_NAMES


def test_facade_functions_and_constants_resolve_to_submodule_objects():
    for name, origin in IMPLEMENTATION_ORIGINS.items():
        assert getattr(service, name) is getattr(origin, name), name


def test_discovery_registry_is_shared_between_facade_and_implementation(monkeypatch):
    class _Provider(discovery.DiscoveryProvider):
        name = "split-test-provider"
        required_env = ("OPS_SPLIT_TEST_URL",)

        def fetch(self):
            return []

    provider = _Provider()
    monkeypatch.setitem(service._DISCOVERY_REGISTRY, "split-test-provider", provider)
    assert service._DISCOVERY_REGISTRY is discovery._DISCOVERY_REGISTRY
    listed = {item["provider"]: item for item in service.list_discovery_providers()}
    assert listed["split-test-provider"]["configured"] is False
    assert listed["split-test-provider"]["missing_config"] == ["OPS_SPLIT_TEST_URL"]


def test_discovery_provider_honours_fetch_patch_applied_to_facade(monkeypatch):
    calls: list[str] = []

    def fake_http_get_json(url, *, headers=None, ssl_context=None):
        calls.append(url)
        return {
            "items": [
                {
                    "metadata": {"name": "patched-node"},
                    "status": {"conditions": [{"type": "Ready", "status": "True"}], "addresses": []},
                }
            ]
        }

    monkeypatch.setenv("OPS_K8S_DISCOVERY_URL", "https://k8s.split-test.invalid")
    monkeypatch.setattr(service, "_http_get_json", fake_http_get_json)
    assets = discovery.KubernetesDiscoveryProvider().fetch()
    assert [asset.hostname for asset in assets] == ["patched-node"]
    assert assets[0].status == "online"
    assert calls == ["https://k8s.split-test.invalid/api/v1/nodes"]


def test_facade_is_logic_free_and_submodules_stay_small():
    facade_path = ROOT / "backend" / "service_portal" / "service.py"
    assert len(facade_path.read_text(encoding="utf-8").splitlines()) <= 300
    defined_in_facade = [
        name
        for name, obj in vars(service).items()
        if (inspect.isfunction(obj) or inspect.isclass(obj)) and getattr(obj, "__module__", "") == service.__name__
    ]
    assert defined_in_facade == []
    for path in sorted((ROOT / "backend" / "service_portal" / "services").glob("*.py")):
        if path.name == "__init__.py":
            continue
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 600, f"{path.name} has {line_count} lines"


def test_modules_import_cleanly_in_isolation():
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    for module in SUBMODULES:
        result = subprocess.run(
            [sys.executable, "-c", f"import {module}"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, f"{module} failed to import: {result.stderr[-2000:]}"
