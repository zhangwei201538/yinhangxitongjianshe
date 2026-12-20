"""D-45 guardrails for the apps / infra_ops router split.

The original ``backend.api.apps`` and ``backend.infra_ops.router`` entrypoints must stay
thin public aggregators: identical effective route order, methods, names, status codes and
tags, plus re-exported symbols that are the very same objects as in the split modules.
"""

from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.routing import _iter_routes_with_context

from backend.api import apps
from backend.api.apps_parts import (
    announcements,
    architecture,
    bindings,
    crud,
)
from backend.api.apps_parts import common as apps_common
from backend.api.apps_parts import schemas as apps_schemas
from backend.infra_ops import router as infra
from backend.infra_ops.routes import change_control, clusters, dr_drills, hosts, middleware_params, policies
from backend.infra_ops.routes import common as infra_common
from backend.infra_ops.routes import schemas as infra_schemas
from backend.infra_ops.routes import serializers as infra_serializers

ROOT = Path(__file__).resolve().parents[1]
APPS_TAG = "应用档案与 CMDB 纳管 (Applications)"
INFRA_TAG = "基础设施与运维中心 (bank-infra-ops)"
MAX_PART_LINES = 600
MAX_ENTRY_LINES = 320

# (method, path relative to the probe mount, endpoint name, status_code) in original order.
APPS_ROUTES = [
    ("GET", "/apps", "list_applications", None),
    ("GET", "/apps/my", "list_my_applications", None),
    ("POST", "/apps", "create_application", 201),
    ("GET", "/apps/{app_id}", "get_application_detail", None),
    ("PUT", "/apps/{app_id}", "update_application", None),
    ("GET", "/apps/{app_id}/servers", "list_application_servers", None),
    ("GET", "/apps/{app_id}/members", "list_application_members", None),
    ("POST", "/apps/{app_id}/servers", "bind_application_servers", None),
    ("PUT", "/apps/{app_id}/architecture", "update_application_architecture", None),
    ("POST", "/apps/{app_id}/architecture/upload", "upload_application_architecture_image", None),
    ("GET", "/apps/{app_id}/architecture/image", "get_application_architecture_image", None),
    ("GET", "/apps/{app_id}/announcements", "list_application_announcements", None),
    ("POST", "/apps/{app_id}/announcements", "create_application_announcement", 201),
    ("PUT", "/apps/{app_id}/announcements/{ann_id}", "update_application_announcement", None),
    ("DELETE", "/apps/{app_id}/announcements/{ann_id}", "delete_application_announcement", None),
]

INFRA_ROUTES = [
    ("GET", "/infra/overview", "infra_overview", None),
    ("GET", "/infra/clusters", "list_clusters", None),
    ("POST", "/infra/clusters", "create_cluster", 201),
    ("GET", "/infra/hosts", "list_hosts", None),
    ("POST", "/infra/hosts", "create_host", 201),
    ("PUT", "/infra/hosts/{host_id}", "update_host", None),
    ("DELETE", "/infra/hosts/{host_id}", "delete_host", None),
    ("POST", "/infra/hosts/inspect-batch", "inspect_hosts_batch", None),
    ("POST", "/infra/hosts/{host_id}/inspect", "inspect_host", None),
    ("GET", "/infra/inspections", "list_inspections", None),
    ("GET", "/infra/dr-drills", "list_drills", None),
    ("POST", "/infra/dr-drills", "create_drill", 201),
    ("POST", "/infra/dr-drills/{drill_id}/execute", "execute_drill", None),
    ("POST", "/infra/dr-drills/{drill_id}/rollback", "rollback_drill", None),
    ("GET", "/infra/middleware-params", "list_params", None),
    ("POST", "/infra/middleware-params", "create_param", 201),
    ("PUT", "/infra/middleware-params/{param_id}", "update_param", None),
    ("DELETE", "/infra/middleware-params/{param_id}", "delete_param", None),
    ("GET", "/infra/network-policies", "list_policies", None),
    ("POST", "/infra/network-policies", "create_policy", 201),
    ("PUT", "/infra/network-policies/{policy_id}", "update_policy", None),
    ("DELETE", "/infra/network-policies/{policy_id}", "delete_policy", None),
    ("GET", "/infra/change-windows", "list_change_window_rows", None),
    ("POST", "/infra/change-windows", "create_change_window_row", 201),
    ("POST", "/infra/change-windows/{window_id}/disable", "disable_change_window_row", None),
    ("GET", "/infra/change-tickets", "list_change_ticket_rows", None),
    ("POST", "/infra/change-tickets", "create_change_ticket_row", 201),
    ("POST", "/infra/change-tickets/{ticket_id}/revoke", "revoke_change_ticket_row", None),
]


def _probe(router: APIRouter):
    """Mount a router on a throwaway app and return its effective routes with tags."""
    probe = FastAPI()
    probe.include_router(router, prefix="/probe")
    rows = []
    for route, context in _iter_routes_with_context(probe.routes):
        if context is None:
            continue
        rows.append(
            (
                sorted(route.methods or []),
                context.path.removeprefix("/probe"),
                route.name,
                context.status_code,
                list(context.tags or []),
            )
        )
    return rows


def test_apps_router_keeps_effective_route_contract():
    rows = _probe(apps.router)
    assert [(methods[0], path, name, status) for methods, path, name, status, _tags in rows] == APPS_ROUTES
    assert all(row[0] == [expected[0]] for row, expected in zip(rows, APPS_ROUTES, strict=True))
    assert {tuple(tags) for *_, tags in rows} == {(APPS_TAG,)}


def test_infra_router_keeps_effective_route_contract():
    rows = _probe(infra.router)
    assert [(methods[0], path, name, status) for methods, path, name, status, _tags in rows] == INFRA_ROUTES
    assert all(row[0] == [expected[0]] for row, expected in zip(rows, INFRA_ROUTES, strict=True))
    assert {tuple(tags) for *_, tags in rows} == {(INFRA_TAG,)}


def test_apps_entrypoint_reexports_split_objects_and_schemas():
    assert isinstance(apps.router, APIRouter)
    identity_pairs = [
        (apps.list_applications, crud.list_applications),
        (apps.list_my_applications, crud.list_my_applications),
        (apps.create_application, crud.create_application),
        (apps.get_application_detail, crud.get_application_detail),
        (apps.update_application, crud.update_application),
        (apps.list_application_servers, bindings.list_application_servers),
        (apps.list_application_members, bindings.list_application_members),
        (apps.bind_application_servers, bindings.bind_application_servers),
        (apps.update_application_architecture, architecture.update_application_architecture),
        (apps.upload_application_architecture_image, architecture.upload_application_architecture_image),
        (apps.get_application_architecture_image, architecture.get_application_architecture_image),
        (apps.list_application_announcements, announcements.list_application_announcements),
        (apps.create_application_announcement, announcements.create_application_announcement),
        (apps.update_application_announcement, announcements.update_application_announcement),
        (apps.delete_application_announcement, announcements.delete_application_announcement),
        (apps._validate_app_code, apps_common._validate_app_code),
        (apps._serialize_app_detail, apps_common._serialize_app_detail),
        (apps._get_app_or_404, apps_common._get_app_or_404),
        (apps._arch_upload_dir, architecture._arch_upload_dir),
        (apps._detect_arch_image_type, architecture._detect_arch_image_type),
        (apps.ALLOWED_ARCH_EXTENSIONS, architecture.ALLOWED_ARCH_EXTENSIONS),
        (apps._LEGACY_ARCH_UPLOAD_DIR, architecture._LEGACY_ARCH_UPLOAD_DIR),
        (apps.ApplicationCreate, apps_schemas.ApplicationCreate),
        (apps.ApplicationUpdate, apps_schemas.ApplicationUpdate),
        (apps.BindServersBody, apps_schemas.BindServersBody),
        (apps.ArchitectureUpdate, apps_schemas.ArchitectureUpdate),
        (apps.AnnouncementCreate, apps_schemas.AnnouncementCreate),
        (apps.AnnouncementUpdate, apps_schemas.AnnouncementUpdate),
    ]
    mismatched = [index for index, (left, right) in enumerate(identity_pairs) if left is not right]
    assert mismatched == []


def test_infra_entrypoint_reexports_split_objects_and_schemas():
    assert isinstance(infra.router, APIRouter)
    assert infra.router.prefix == "/infra"
    identity_pairs = [
        (infra.infra_overview, clusters.infra_overview),
        (infra.list_clusters, clusters.list_clusters),
        (infra.create_cluster, clusters.create_cluster),
        (infra.list_hosts, hosts.list_hosts),
        (infra.create_host, hosts.create_host),
        (infra.update_host, hosts.update_host),
        (infra.delete_host, hosts.delete_host),
        (infra.inspect_hosts_batch, hosts.inspect_hosts_batch),
        (infra.inspect_host, hosts.inspect_host),
        (infra.list_inspections, hosts.list_inspections),
        (infra._run_inspection, hosts._run_inspection),
        (infra.list_drills, dr_drills.list_drills),
        (infra.create_drill, dr_drills.create_drill),
        (infra.execute_drill, dr_drills.execute_drill),
        (infra.rollback_drill, dr_drills.rollback_drill),
        (infra.list_params, middleware_params.list_params),
        (infra.create_param, middleware_params.create_param),
        (infra.update_param, middleware_params.update_param),
        (infra.delete_param, middleware_params.delete_param),
        (infra._validate_param_value, middleware_params._validate_param_value),
        (infra.list_policies, policies.list_policies),
        (infra.create_policy, policies.create_policy),
        (infra.update_policy, policies.update_policy),
        (infra.delete_policy, policies.delete_policy),
        (infra._validate_policy_fields, policies._validate_policy_fields),
        (infra.list_change_window_rows, change_control.list_change_window_rows),
        (infra.create_change_window_row, change_control.create_change_window_row),
        (infra.disable_change_window_row, change_control.disable_change_window_row),
        (infra.list_change_ticket_rows, change_control.list_change_ticket_rows),
        (infra.create_change_ticket_row, change_control.create_change_ticket_row),
        (infra.revoke_change_ticket_row, change_control.revoke_change_ticket_row),
        (infra._audit, infra_common._audit),
        (infra._client_ip, infra_common._client_ip),
        (infra._get_cluster, infra_common._get_cluster),
        (infra._infra_data_source, infra_common._infra_data_source),
        (infra._loads, infra_common._loads),
        (infra._model_data, infra_common._model_data),
        (infra._require_change_control, infra_common._require_change_control),
        (infra.HostUpdate, infra_schemas.HostUpdate),
        (infra.HostCreate, infra_schemas.HostCreate),
        (infra.ClusterCreate, infra_schemas.ClusterCreate),
        (infra.DrillCreate, infra_schemas.DrillCreate),
        (infra.MiddlewareParamCreate, infra_schemas.MiddlewareParamCreate),
        (infra.NetworkPolicyUpdate, infra_schemas.NetworkPolicyUpdate),
        (infra.ChangeWindowCreate, infra_schemas.ChangeWindowCreate),
        (infra.ChangeTicketCreate, infra_schemas.ChangeTicketCreate),
        (infra._serialize_cluster, infra_serializers._serialize_cluster),
        (infra._serialize_host, infra_serializers._serialize_host),
        (infra._serialize_inspection, infra_serializers._serialize_inspection),
        (infra._serialize_drill, infra_serializers._serialize_drill),
        (infra._serialize_param, infra_serializers._serialize_param),
        (infra._serialize_policy, infra_serializers._serialize_policy),
    ]
    mismatched = [index for index, (left, right) in enumerate(identity_pairs) if left is not right]
    assert mismatched == []
    assert infra.TOFU_POLICIES == {"record", "reject"}
    assert infra.TOFU_POLICIES is infra_common.TOFU_POLICIES
    assert infra.TOFU_AUTO_FORBIDDEN_DETAIL is infra_common.TOFU_AUTO_FORBIDDEN_DETAIL
    assert infra.HOST_STATUSES is infra_common.HOST_STATUSES
    assert infra.NUMERIC_PARAM_RANGES is infra_common.NUMERIC_PARAM_RANGES


def test_split_modules_respect_line_budgets_and_do_not_import_entrypoints():
    apps_parts = sorted((ROOT / "backend" / "api" / "apps_parts").glob("*.py"))
    infra_routes = sorted((ROOT / "backend" / "infra_ops" / "routes").glob("*.py"))
    assert len(apps_parts) >= 5
    assert len(infra_routes) >= 6
    line_counts = {}
    entrypoints = [ROOT / "backend" / "api" / "apps.py", ROOT / "backend" / "infra_ops" / "router.py"]
    for path in [*entrypoints, *apps_parts, *infra_routes]:
        line_counts[path.name] = len(path.read_text(encoding="utf-8").splitlines())
    for path in [*apps_parts, *infra_routes]:
        assert line_counts[path.name] <= MAX_PART_LINES, (path.name, line_counts[path.name])
        source = path.read_text(encoding="utf-8")
        assert "from backend.api.apps import" not in source
        assert "from backend.infra_ops.router import" not in source
    assert line_counts["apps.py"] <= MAX_ENTRY_LINES
    assert line_counts["router.py"] <= MAX_ENTRY_LINES
