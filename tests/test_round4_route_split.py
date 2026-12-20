"""D-45: compatibility guards for split DR/BCM and observability routers."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

import backend.dr_bcm.router as dr_entry
import backend.obs_collab.router as obs_entry
from backend.dr_bcm.routes import targets as dr_targets
from backend.obs_collab.routes import overview as obs_overview_routes

DR_TAG = "业务连续性与混沌灾备中心 (DR/BCM)"
OBS_TAG = "可观测性与协同中心 (bank-observability-collab)"

DR_PUBLIC_NAMES = (
    "router",
    "MODULE",
    "TIER_ALIASES",
    "RUNBOOK_MODE_ALIASES",
    "EXECUTION_MODE_ALIASES",
    "TargetCreate",
    "TargetUpdate",
    "RunbookStepIn",
    "RunbookCreate",
    "RunbookUpdate",
    "FaultInjectionIn",
    "ExecutionCreate",
    "ActionNote",
    "StepAdvanceIn",
    "FaultRecoverIn",
    "SwitchIn",
    "VerifyIn",
    "RollbackIn",
    "AbortIn",
    "ArchiveIn",
    "list_targets",
    "create_target",
    "get_target",
    "update_target",
    "delete_target",
    "list_runbooks",
    "create_runbook",
    "get_runbook",
    "update_runbook",
    "delete_runbook",
    "list_executions",
    "create_execution",
    "get_execution",
    "get_execution_report",
    "start_execution",
    "advance_step",
    "check_step",
    "inject_fault",
    "recover_fault",
    "switch_execution",
    "verify_execution",
    "rollback_execution",
    "abort_execution",
    "archive_execution",
    "compliance_evidence",
)

OBS_PUBLIC_NAMES = (
    "router",
    "SEVERITIES",
    "OPERATORS",
    "CHANNELS",
    "LOG_LEVELS",
    "INCIDENT_STATUSES",
    "WIKI_CATEGORIES",
    "TIMELINE_KINDS",
    "WEEKDAY_LABELS",
    "RuleCreate",
    "RuleUpdate",
    "RuleEvaluate",
    "RoutingCreate",
    "RoutingUpdate",
    "LogIngest",
    "SpanIngest",
    "OncallUpdate",
    "IncidentCreate",
    "IncidentStatusUpdate",
    "TimelineCreate",
    "ResponderCreate",
    "PromoteWikiBody",
    "WikiCreate",
    "WikiUpdate",
    "EscalationPolicyCreate",
    "EscalationPolicyUpdate",
    "obs_overview",
    "list_rules",
    "create_rule",
    "update_rule",
    "delete_rule",
    "evaluate_rule",
    "list_routing_rules",
    "create_routing_rule",
    "update_routing_rule",
    "delete_routing_rule",
    "search_logs",
    "ingest_log",
    "ingest_span",
    "list_traces",
    "get_trace",
    "list_oncall",
    "upsert_oncall",
    "list_incidents",
    "create_incident",
    "get_incident",
    "update_incident_status",
    "add_incident_timeline",
    "add_incident_responder",
    "ack_incident_responder",
    "promote_incident_to_wiki",
    "list_wiki",
    "get_wiki",
    "create_wiki",
    "update_wiki",
    "delete_wiki",
    "unified_alert_rules_view",
    "unified_incidents_view",
    "sync_unified_alert_rules",
    "sync_unified_incidents",
    "list_escalation_policies",
    "create_escalation_policy",
    "update_escalation_policy",
    "delete_escalation_policy",
    "list_escalation_events",
    "trigger_alert_escalation",
)

EXPECTED_OBS_PATHS = {
    ("/api/v1/obs/escalation-policies", "GET"),
    ("/api/v1/obs/escalation-policies", "POST"),
    ("/api/v1/obs/escalation-policies/{policy_id}", "DELETE"),
    ("/api/v1/obs/escalation-policies/{policy_id}", "PUT"),
    ("/api/v1/obs/escalations", "GET"),
    ("/api/v1/obs/escalations/evaluate", "POST"),
    ("/api/v1/obs/incidents", "GET"),
    ("/api/v1/obs/incidents", "POST"),
    ("/api/v1/obs/incidents/{incident_id}", "GET"),
    ("/api/v1/obs/incidents/{incident_id}/promote-to-wiki", "POST"),
    ("/api/v1/obs/incidents/{incident_id}/responders", "POST"),
    ("/api/v1/obs/incidents/{incident_id}/responders/{responder_id}/ack", "POST"),
    ("/api/v1/obs/incidents/{incident_id}/status", "POST"),
    ("/api/v1/obs/incidents/{incident_id}/timeline", "POST"),
    ("/api/v1/obs/logs", "GET"),
    ("/api/v1/obs/logs", "POST"),
    ("/api/v1/obs/oncall", "GET"),
    ("/api/v1/obs/oncall/{shift_date}", "PUT"),
    ("/api/v1/obs/overview", "GET"),
    ("/api/v1/obs/routing-rules", "GET"),
    ("/api/v1/obs/routing-rules", "POST"),
    ("/api/v1/obs/routing-rules/{route_id}", "DELETE"),
    ("/api/v1/obs/routing-rules/{route_id}", "PUT"),
    ("/api/v1/obs/rules", "GET"),
    ("/api/v1/obs/rules", "POST"),
    ("/api/v1/obs/rules/{rule_id}", "DELETE"),
    ("/api/v1/obs/rules/{rule_id}", "PUT"),
    ("/api/v1/obs/rules/{rule_id}/evaluate", "POST"),
    ("/api/v1/obs/traces", "GET"),
    ("/api/v1/obs/traces/spans", "POST"),
    ("/api/v1/obs/traces/{trace_id}", "GET"),
    ("/api/v1/obs/unified/alert-rules", "GET"),
    ("/api/v1/obs/unified/incidents", "GET"),
    ("/api/v1/obs/unified/sync/alert-rules", "POST"),
    ("/api/v1/obs/unified/sync/incidents", "POST"),
    ("/api/v1/obs/wiki", "GET"),
    ("/api/v1/obs/wiki", "POST"),
    ("/api/v1/obs/wiki/{doc_id}", "DELETE"),
    ("/api/v1/obs/wiki/{doc_id}", "GET"),
    ("/api/v1/obs/wiki/{doc_id}", "PUT"),
}

EXPECTED_DR_PATHS = {
    ("/api/v1/dr-bcm/compliance", "GET"),
    ("/api/v1/dr-bcm/executions", "GET"),
    ("/api/v1/dr-bcm/executions", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}", "GET"),
    ("/api/v1/dr-bcm/executions/{execution_id}/abort", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/archive", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/faults", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/faults/{fault_id}/recover", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/report", "GET"),
    ("/api/v1/dr-bcm/executions/{execution_id}/rollback", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/start", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/steps/{step_index}/advance", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/steps/{step_index}/check", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/switch", "POST"),
    ("/api/v1/dr-bcm/executions/{execution_id}/verify", "POST"),
    ("/api/v1/dr-bcm/runbooks", "GET"),
    ("/api/v1/dr-bcm/runbooks", "POST"),
    ("/api/v1/dr-bcm/runbooks/{runbook_id}", "DELETE"),
    ("/api/v1/dr-bcm/runbooks/{runbook_id}", "GET"),
    ("/api/v1/dr-bcm/runbooks/{runbook_id}", "PUT"),
    ("/api/v1/dr-bcm/targets", "GET"),
    ("/api/v1/dr-bcm/targets", "POST"),
    ("/api/v1/dr-bcm/targets/{target_id}", "DELETE"),
    ("/api/v1/dr-bcm/targets/{target_id}", "GET"),
    ("/api/v1/dr-bcm/targets/{target_id}", "PUT"),
}


def test_router_entries_keep_imports_and_reexports():
    for name in DR_PUBLIC_NAMES:
        assert hasattr(dr_entry, name), name
    for name in OBS_PUBLIC_NAMES:
        assert hasattr(obs_entry, name), name

    assert dr_entry.router.prefix == "/dr-bcm"
    assert [str(tag) for tag in dr_entry.router.tags] == [DR_TAG]
    assert obs_entry.router.prefix == "/obs"
    assert [str(tag) for tag in obs_entry.router.tags] == [OBS_TAG]

    assert dr_entry.list_targets is dr_targets.list_targets
    assert obs_entry.obs_overview is obs_overview_routes.obs_overview
    assert dr_entry.RollbackIn.__module__ == "backend.dr_bcm.router"
    assert obs_entry.IncidentCreate.__module__ == "backend.obs_collab.router"
    assert dr_entry.RollbackIn.__pydantic_core_schema__["ref"].startswith(
        "backend.dr_bcm.router.RollbackIn:"
    )
    assert obs_entry.IncidentCreate.__pydantic_core_schema__["ref"].startswith(
        "backend.obs_collab.router.IncidentCreate:"
    )


def test_split_route_modules_stay_below_size_limit():
    for entry in (dr_entry, obs_entry):
        entry_file = Path(entry.__file__).resolve()
        assert len(entry_file.read_text(encoding="utf-8").splitlines()) < 600
        route_files = sorted((entry_file.parent / "routes").glob("*.py"))
        assert route_files
        for route_file in route_files:
            assert len(route_file.read_text(encoding="utf-8").splitlines()) <= 600, route_file.name


def test_split_routers_keep_openapi_path_and_method_inventory():
    app = FastAPI()
    app.include_router(dr_entry.router, prefix="/api/v1")
    app.include_router(obs_entry.router, prefix="/api/v1")
    spec = app.openapi()
    pairs = {
        (path, method.upper())
        for path, path_item in spec["paths"].items()
        for method in path_item
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }
    assert pairs == EXPECTED_DR_PATHS | EXPECTED_OBS_PATHS

    for path, method in EXPECTED_DR_PATHS:
        operation = spec["paths"][path][method.lower()]
        assert operation["tags"] == [DR_TAG]
        assert operation.get("responses")
    for path, method in EXPECTED_OBS_PATHS:
        operation = spec["paths"][path][method.lower()]
        assert operation["tags"] == [OBS_TAG]
        assert operation.get("responses")

    # /drills remains a hidden alias of /executions and must not leak into OpenAPI.
    assert not any("/dr-bcm/drills" in path for path in spec["paths"])
    assert dr_entry.list_executions.__name__ == "list_executions"
