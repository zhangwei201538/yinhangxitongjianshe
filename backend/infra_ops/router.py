"""REST API for 基础设施与运维中心 (bank-infra-ops).

``backend.infra_ops.router`` remains the public entrypoint. It owns the prefixed
router and composes the responsibility-sliced routers from ``backend.infra_ops.routes``
while re-exporting every constant, schema, helper and endpoint that existed before
the split, so existing imports keep working unchanged.
"""

from __future__ import annotations

import json
import secrets
import socket
from datetime import (
    datetime,
)
from typing import (
    Any,
    Optional,
)

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from pydantic import (
    BaseModel,
    Field,
)
from sqlalchemy import (
    func,
)
from sqlalchemy.orm import (
    Session,
)

from backend.core.database import (
    get_db,
)
from backend.core.security import (
    get_current_user,
    require_admin,
    require_operator,
)
from backend.core.time_utils import (
    utc_iso_z,
    utc_now,
)
from backend.infra_ops.change_control import (
    ChangeControlError,
    create_change_ticket,
    create_change_window,
    disable_change_window,
    enforce_change_control,
    list_change_tickets,
    list_change_windows,
    revoke_change_ticket,
    ticket_to_dict,
    window_to_dict,
)
from backend.infra_ops.routes import (
    change_control as _change_control_routes,
)
from backend.infra_ops.routes import (
    clusters as _clusters_routes,
)
from backend.infra_ops.routes import (
    dr_drills as _dr_drills_routes,
)
from backend.infra_ops.routes import (
    hosts as _hosts_routes,
)
from backend.infra_ops.routes import (
    middleware_params as _middleware_params_routes,
)
from backend.infra_ops.routes import (
    policies as _policies_routes,
)
from backend.infra_ops.routes.change_control import (
    create_change_ticket_row,
    create_change_window_row,
    disable_change_window_row,
    list_change_ticket_rows,
    list_change_window_rows,
    revoke_change_ticket_row,
)
from backend.infra_ops.routes.clusters import (
    create_cluster,
    infra_overview,
    list_clusters,
)
from backend.infra_ops.routes.common import (
    DEFAULT_DRILL_STEPS,
    ENVIRONMENTS,
    HOST_STATUSES,
    KEY_STATES,
    NUMERIC_PARAM_RANGES,
    POLICY_ACTIONS,
    POLICY_KINDS,
    POLICY_PROTOCOLS,
    RISK_LEVELS,
    TOFU_AUTO_FORBIDDEN_DETAIL,
    TOFU_POLICIES,
    _audit,
    _client_ip,
    _get_cluster,
    _infra_data_source,
    _loads,
    _model_data,
    _require_change_control,
)
from backend.infra_ops.routes.dr_drills import (
    create_drill,
    execute_drill,
    list_drills,
    rollback_drill,
)
from backend.infra_ops.routes.hosts import (
    _run_inspection,
    create_host,
    delete_host,
    inspect_host,
    inspect_hosts_batch,
    list_hosts,
    list_inspections,
    update_host,
)
from backend.infra_ops.routes.middleware_params import (
    _validate_param_value,
    create_param,
    delete_param,
    list_params,
    update_param,
)
from backend.infra_ops.routes.policies import (
    _validate_policy_fields,
    create_policy,
    delete_policy,
    list_policies,
    update_policy,
)
from backend.infra_ops.routes.schemas import (
    ChangeControlled,
    ChangeTicketCreate,
    ChangeWindowCreate,
    ClusterCreate,
    DrillCreate,
    HostCreate,
    HostUpdate,
    InspectBatchRequest,
    InspectRequest,
    MiddlewareParamCreate,
    MiddlewareParamUpdate,
    NetworkPolicyCreate,
    NetworkPolicyUpdate,
)
from backend.infra_ops.routes.serializers import (
    _serialize_cluster,
    _serialize_drill,
    _serialize_host,
    _serialize_inspection,
    _serialize_param,
    _serialize_policy,
)
from backend.models.infra_ops import (
    DrDrill,
    HostInspection,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)
from backend.models.models import (
    User,
)
from backend.services.audit_service import (
    record_audit,
)

_INFRA_TAG = "基础设施与运维中心 (bank-infra-ops)"

router = APIRouter(prefix="/infra", tags=[_INFRA_TAG])
for _part_router in (
    _clusters_routes.router,
    _hosts_routes.router,
    _dr_drills_routes.router,
    _middleware_params_routes.router,
    _policies_routes.router,
    _change_control_routes.router,
):
    router.include_router(_part_router)
del _part_router

__all__ = [
    "APIRouter",
    "Any",
    "BaseModel",
    "ChangeControlError",
    "ChangeControlled",
    "ChangeTicketCreate",
    "ChangeWindowCreate",
    "ClusterCreate",
    "DEFAULT_DRILL_STEPS",
    "Depends",
    "DrDrill",
    "DrillCreate",
    "ENVIRONMENTS",
    "Field",
    "HOST_STATUSES",
    "HTTPException",
    "HostCreate",
    "HostInspection",
    "HostUpdate",
    "InfraCluster",
    "InfraHost",
    "InspectBatchRequest",
    "InspectRequest",
    "KEY_STATES",
    "MiddlewareParam",
    "MiddlewareParamCreate",
    "MiddlewareParamUpdate",
    "NUMERIC_PARAM_RANGES",
    "NetworkPolicy",
    "NetworkPolicyCreate",
    "NetworkPolicyUpdate",
    "Optional",
    "POLICY_ACTIONS",
    "POLICY_KINDS",
    "POLICY_PROTOCOLS",
    "Query",
    "RISK_LEVELS",
    "Request",
    "Session",
    "TOFU_AUTO_FORBIDDEN_DETAIL",
    "TOFU_POLICIES",
    "User",
    "_audit",
    "_client_ip",
    "_get_cluster",
    "_infra_data_source",
    "_loads",
    "_model_data",
    "_require_change_control",
    "_run_inspection",
    "_serialize_cluster",
    "_serialize_drill",
    "_serialize_host",
    "_serialize_inspection",
    "_serialize_param",
    "_serialize_policy",
    "_validate_param_value",
    "_validate_policy_fields",
    "create_change_ticket",
    "create_change_ticket_row",
    "create_change_window",
    "create_change_window_row",
    "create_cluster",
    "create_drill",
    "create_host",
    "create_param",
    "create_policy",
    "datetime",
    "delete_host",
    "delete_param",
    "delete_policy",
    "disable_change_window",
    "disable_change_window_row",
    "enforce_change_control",
    "execute_drill",
    "func",
    "get_current_user",
    "get_db",
    "infra_overview",
    "inspect_host",
    "inspect_hosts_batch",
    "json",
    "list_change_ticket_rows",
    "list_change_tickets",
    "list_change_window_rows",
    "list_change_windows",
    "list_clusters",
    "list_drills",
    "list_hosts",
    "list_inspections",
    "list_params",
    "list_policies",
    "record_audit",
    "require_admin",
    "require_operator",
    "revoke_change_ticket",
    "revoke_change_ticket_row",
    "rollback_drill",
    "router",
    "secrets",
    "socket",
    "status",
    "ticket_to_dict",
    "update_host",
    "update_param",
    "update_policy",
    "utc_iso_z",
    "utc_now",
    "window_to_dict",
]
