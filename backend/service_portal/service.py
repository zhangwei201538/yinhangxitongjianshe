"""Compatibility facade for the D-36 service portal business logic.

The implementation now lives in responsibility-focused submodules under
``backend.service_portal.services``:

* ``common``       - shared constants and small helpers
* ``status_page``  - public status page aggregation
* ``maintenance``  - maintenance window lifecycle helpers
* ``requests``     - service catalog requests, progress nodes and audit hash chain
* ``impact_nodes`` - CMDB host/application/edge node resolution helpers
* ``topology``     - recursive impact analysis and topology graph projection
* ``discovery``    - pluggable CMDB asset discovery providers and idempotent sync

Every historical module-level name is re-exported below so that existing
``from backend.service_portal.service import ...`` imports keep working.
New code may import the submodules directly.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, AppServer
from backend.models.infra_ops import CmdbDependency
from backend.models.models import AlertEvent, ServerAsset, User
from backend.models.obs_collab import ObsIncident
from backend.qa_gate.gate import application_class
from backend.service_portal.models import (
    MaintenanceWindow,
    ServiceCatalogAuditEvent,
    ServiceCatalogProgressNode,
    ServiceCatalogRequest,
)
from backend.service_portal.services.common import (
    HEALTH_LABELS,
    IN_PROGRESS_CHANGE_STATUSES,
    OPEN_ALERT_STATUSES,
    OPEN_INCIDENT_STATUSES,
    SLA_UNCONFIGURED_REASON,
    SLA_WINDOW_DAYS,
    TIER_LABELS,
    TIER_ORDER,
    TIER_SLA_TARGETS,
)
from backend.service_portal.services.common import (
    _clean_text as _clean_text,
)
from backend.service_portal.services.common import _client_ip as _client_ip
from backend.service_portal.services.common import _dumps_json as _dumps_json
from backend.service_portal.services.common import _health_label as _health_label
from backend.service_portal.services.common import _loads_json as _loads_json
from backend.service_portal.services.common import _naive_utc as _naive_utc
from backend.service_portal.services.discovery import (
    _DISCOVERY_ALIASES as _DISCOVERY_ALIASES,
)
from backend.service_portal.services.discovery import (
    _DISCOVERY_HTTP_TIMEOUT_SECONDS as _DISCOVERY_HTTP_TIMEOUT_SECONDS,
)
from backend.service_portal.services.discovery import (
    _DISCOVERY_MAX_RESPONSE_BYTES as _DISCOVERY_MAX_RESPONSE_BYTES,
)
from backend.service_portal.services.discovery import (
    _DISCOVERY_REGISTRY as _DISCOVERY_REGISTRY,
)
from backend.service_portal.services.discovery import (
    DiscoveredAsset,
    DiscoveryFetchError,
    DiscoveryProvider,
    KubernetesDiscoveryProvider,
    PrometheusDiscoveryProvider,
    list_discovery_providers,
    register_discovery_provider,
    sync_discovered_assets,
)
from backend.service_portal.services.discovery import (
    _as_dict as _as_dict,
)
from backend.service_portal.services.discovery import (
    _as_list as _as_list,
)
from backend.service_portal.services.discovery import (
    _http_get_json as _http_get_json,
)
from backend.service_portal.services.discovery import (
    _is_ip as _is_ip,
)
from backend.service_portal.services.discovery import (
    _normalize_provider_name as _normalize_provider_name,
)
from backend.service_portal.services.impact_nodes import (
    _application_owner_fields as _application_owner_fields,
)
from backend.service_portal.services.impact_nodes import (
    _extended_aliases as _extended_aliases,
)
from backend.service_portal.services.impact_nodes import (
    _GraphEdge as _GraphEdge,
)
from backend.service_portal.services.impact_nodes import (
    _ImpactNode as _ImpactNode,
)
from backend.service_portal.services.impact_nodes import (
    _resolve_app_node as _resolve_app_node,
)
from backend.service_portal.services.impact_nodes import (
    _resolve_asset_node as _resolve_asset_node,
)
from backend.service_portal.services.impact_nodes import (
    _resolve_graph_source as _resolve_graph_source,
)
from backend.service_portal.services.impact_nodes import (
    _resolve_impact_start as _resolve_impact_start,
)
from backend.service_portal.services.impact_nodes import (
    _safe_node_type as _safe_node_type,
)
from backend.service_portal.services.maintenance import (
    IMPACT_LEVELS,
    MAINTENANCE_TYPES,
    find_maintenance_conflict,
    maintenance_effective_status,
    serialize_maintenance,
)
from backend.service_portal.services.requests import (
    NODE_ACTIONS,
    NODE_STATUSES,
    PROGRESS_PLANS,
    REQUEST_NO_PREFIXES,
    REQUEST_PRIORITIES,
    REQUEST_STATUSES,
    REQUEST_TYPE_LABELS,
    REQUEST_TYPES,
    append_request_audit,
    create_service_request,
    resolve_catalog_application,
    serialize_progress_node,
    serialize_request_audit_event,
    serialize_service_request,
    transition_service_node,
    verify_request_audit_chain,
)
from backend.service_portal.services.requests import _request_audit_digest as _request_audit_digest
from backend.service_portal.services.status_page import _sla_block as _sla_block
from backend.service_portal.services.status_page import build_status_page
from backend.service_portal.services.topology import (
    _graph_node_id as _graph_node_id,
)
from backend.service_portal.services.topology import (
    _impact_node_graph_id as _impact_node_graph_id,
)
from backend.service_portal.services.topology import (
    _load_impact_graph_data as _load_impact_graph_data,
)
from backend.service_portal.services.topology import (
    _query_topology_impact_core as _query_topology_impact_core,
)
from backend.service_portal.services.topology import (
    _resolve_graph_endpoint_id as _resolve_graph_endpoint_id,
)
from backend.service_portal.services.topology import (
    build_topology_impact_graph,
    query_topology_impact,
)
from backend.services.audit_service import GENESIS_HASH, record_audit
from backend.services.cmdb_topology import canonical_tier, normalize_node_type

logger = logging.getLogger(__name__)

__all__ = [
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
]
