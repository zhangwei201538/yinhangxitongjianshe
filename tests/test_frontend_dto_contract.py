"""Executable request/response fixtures for frontend adapters and forms.

The route scanner proves method+path+host.  This module proves the payload and
mapping layers as well: JSON request fixtures are validated against resolved
OpenAPI schemas, then the real TypeScript adapter runs with a mocked transport
and must return the expected DTO from a realistic backend response fixture.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_frontend_api_contract import ROOT, _load_host_openapi_documents, canonicalize_path, scan_repository

FRONTEND_DIR = ROOT / "frontend"
API_DIR = FRONTEND_DIR / "src" / "api"
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DOMAIN_MARKERS = (
    "/portal/",
    "/dr-bcm/",
    "/pam/sessions",
    "/obs-collab/handovers",
    "/cmdb/topology/impact",
    "/obs-collab/incidents/",
    "/finops/",
    "/compliance/bundles/",
)
STAGE_A_ADAPTER_MODULES = frozenset(
    {
        "itsmPortal.ts",
        "workflowCenter.ts",
        "notificationCenter.ts",
        "aamIga.ts",
    }
)


def _call(method: str, path: str, response: Any, body: Any = ..., **extra: Any) -> dict[str, Any]:
    call: dict[str, Any] = {"method": method, "path": path, "response": response, **extra}
    if body is not ...:
        call["body"] = body
    return call


def _fixture(
    function: str,
    args: list[Any],
    calls: list[dict[str, Any]],
    expected: Any,
    *,
    subset: bool = False,
) -> dict[str, Any]:
    return {
        "function": function,
        "args": args,
        "calls": calls,
        "expected": expected,
        "subset": subset,
    }


TIMESTAMP = "2026-12-24T08:00:00Z"
PORTAL_REQUEST_RAW = {
    "id": 31,
    "request_no": "SR-ENV-20261224-ABC123",
    "request_type": "environment",
    "request_type_label": "测试/预发环境申请",
    "title": "申请预发环境",
    "reason": "验证核心支付升级",
    "application_id": 8,
    "application_code": "PAY",
    "application_name": "核心支付",
    "environment": "preprod",
    "permission_name": "",
    "planned_start": None,
    "planned_end": None,
    "priority": "high",
    "status": "pending",
    "requester_username": "alice",
    "progress": [
        {
            "id": 91,
            "node_key": "submitted",
            "sequence": 1,
            "name": "提交申请",
            "status": "completed",
            "actor_username": "alice",
            "comment": "申请已提交",
        }
    ],
    "current_node_id": 92,
    "created_at": TIMESTAMP,
}
PORTAL_REQUEST_MAPPED = {
    "id": "31",
    "request_no": "SR-ENV-20261224-ABC123",
    "title": "申请预发环境",
    "reason": "验证核心支付升级",
    "request_type": "environment",
    "request_type_label": "测试/预发环境申请",
    "application_id": 8,
    "application_code": "PAY",
    "application_name": "核心支付",
    "environment": "preprod",
    "permission_name": "",
    "planned_start": None,
    "planned_end": None,
    "priority": "high",
    "status": "pending",
    "requester": "alice",
    "progress": [
        {
            "id": 91,
            "node_key": "submitted",
            "sequence": 1,
            "name": "提交申请",
            "status": "completed",
            "actor_username": "alice",
            "comment": "申请已提交",
        }
    ],
    "current_node_id": 92,
    "created_at": TIMESTAMP,
}
PORTAL_STATUS_RAW = {
    "generated_at": TIMESTAMP,
    "sla": {"target_sla_pct": 99.9, "actual_sla_pct": 99.95, "status": "met", "reason": "30 天样本充足"},
    "product_lines": [
        {
            "product_line": "零售金融",
            "health": "yellow",
            "system_tiers": [
                {
                    "tier": "A",
                    "tier_label": "核心系统",
                    "health": "yellow",
                    "sla": {
                        "target_sla_pct": 99.99,
                        "actual_sla_pct": 99.95,
                        "status": "breached",
                        "reason": "存在 P2 故障",
                    },
                    "applications": [
                        {
                            "id": 8,
                            "code": "PAY",
                            "name": "核心支付",
                            "product_line": "零售金融",
                            "health": "yellow",
                            "health_label": "关注",
                            "health_reasons": [
                                {"kind": "incident", "severity": "P2", "ref": "incident:4", "message": "支付延迟升高"}
                            ],
                        }
                    ],
                }
            ],
        }
    ],
}
PORTAL_STATUS_MAPPED = {
    "items": [
        {
            "id": "8",
            "code": "PAY",
            "product_line": "零售金融",
            "service_name": "核心支付",
            "tier": "A",
            "tier_label": "核心系统",
            "status": "yellow",
            "health_label": "关注",
            "sla_target_pct": 99.99,
            "sla_30d_pct": 99.95,
            "sla_status": "breached",
            "sla_reason": "存在 P2 故障",
            "summary": "支付延迟升高",
            "updated_at": TIMESTAMP,
        }
    ],
    "source": "live",
}
PORTAL_MAINTENANCE_RAW = {
    "items": [
        {
            "id": 5,
            "code": "MW-20261224-01",
            "title": "核心支付升级窗口",
            "starts_at": "2026-12-25T12:00:00Z",
            "ends_at": "2026-12-25T14:00:00Z",
            "affected_channels": ["手机银行", "网银"],
            "affected_applications": ["PAY"],
            "impact_level": "major",
            "status": "scheduled",
        }
    ],
    "total": 1,
}
PORTAL_MAINTENANCE_MAPPED = {
    "items": [
        {
            "id": "5",
            "code": "MW-20261224-01",
            "title": "核心支付升级窗口",
            "product_line": "手机银行 / 网银",
            "affected_channels": ["手机银行", "网银"],
            "affected_applications": ["PAY"],
            "starts_at": "2026-12-25T12:00:00Z",
            "ends_at": "2026-12-25T14:00:00Z",
            "impact_level": "major",
            "status": "scheduled",
        }
    ],
    "source": "live",
}

DR_STEP = {
    "step_no": 1,
    "name": "切换主节点",
    "action": "提升备用节点",
    "executor_role": "operator",
    "auto_check_hook": "",
    "estimated_seconds": 60,
    "status": "pending",
    "executed_by": "",
    "duration_seconds": None,
    "note": "",
}
DR_EXECUTION_RAW = {
    "id": 12,
    "code": "DRE-20261224-01",
    "name": "核心支付切换演练",
    "target_id": 3,
    "runbook_id": 4,
    "mode": "drill",
    "status": "running",
    "is_terminal": False,
    "target_code": "DR-PAY",
    "application": "PAY",
    "application_name": "核心支付",
    "system_tier": "A",
    "target_rto_seconds": 300,
    "target_rpo_seconds": 60,
    "actual_rto_seconds": None,
    "actual_rpo_seconds": None,
    "rto_met": None,
    "rpo_met": None,
    "overall_passed": None,
    "steps": [DR_STEP],
    "step_logs": [DR_STEP],
    "started_at": TIMESTAMP,
    "finished_at": None,
}
DR_EXECUTION_MAPPED = {
    "id": 12,
    "code": "DRE-20261224-01",
    "name": "核心支付切换演练",
    "target_id": 3,
    "runbook_id": 4,
    "mode": "drill",
    "status": "running",
    "is_terminal": False,
    "target_code": "DR-PAY",
    "application": "PAY",
    "application_name": "核心支付",
    "system_tier": "A",
    "target_rto_seconds": 300,
    "target_rpo_seconds": 60,
    "actual_rto_seconds": None,
    "actual_rpo_seconds": None,
    "rto_met": None,
    "rpo_met": None,
    "overall_passed": None,
    "steps": [DR_STEP],
    "started_at": TIMESTAMP,
    "finished_at": None,
}
DR_SYSTEMS_MAPPED = {
    "systems": [
        {
            "id": 3,
            "code": "DR-PAY",
            "application": "PAY",
            "application_name": "核心支付",
            "system_tier": "A",
            "system_tier_label": "核心系统",
            "rto_seconds": 300,
            "rpo_seconds": 60,
            "owner": "sre_ops",
            "last_drill_status": "completed",
            "last_drill_passed": True,
            "last_drill_at": TIMESTAMP,
            "last_drill_id": 11,
        }
    ],
    "runbooks": [
        {
            "id": 4,
            "code": "RB-PAY",
            "name": "核心支付切换手册",
            "target_id": 3,
            "mode": "switchover",
            "version": "1.0",
            "steps": [DR_STEP],
        }
    ],
    "executions": [DR_EXECUTION_MAPPED],
    "source": "live",
}

HANDOVER_RAW = {
    "id": 5,
    "handover_no": "HO-20261224-01",
    "shift_date": "2026-12-24",
    "outgoing_operator": "admin",
    "outgoing_role": "admin",
    "incoming_operator": "sre_ops",
    "incoming_role": "operator",
    "status": "pending_ack",
    "notes": "继续跟进支付延迟",
    "counts": {"unresolved_alerts": 1, "open_incidents": 1, "in_progress_changes": 1, "total": 3},
    "summary": {
        "generated_at": TIMESTAMP,
        "unresolved_alerts": {"count": 1, "items": [{"id": 2, "rule_name": "CPU 高水位", "severity": "P2"}]},
        "open_incidents": {"count": 1, "items": [{"id": 4, "code": "INC-4", "title": "支付延迟", "severity": "P2"}]},
        "in_progress_changes": {
            "count": 1,
            "items": [{"id": 7, "change_no": "CR-7", "title": "支付升级", "status": "executing"}],
        },
        "counts": {"unresolved_alerts": 1, "open_incidents": 1, "in_progress_changes": 1, "total": 3},
    },
    "ack_comment": "",
    "acknowledged_by": "",
    "acknowledged_at": None,
    "created_at": TIMESTAMP,
}
HANDOVER_MAPPED = {
    "id": 5,
    "handover_no": "HO-20261224-01",
    "shift_date": "2026-12-24",
    "outgoing_operator": "admin",
    "outgoing_role": "admin",
    "incoming_operator": "sre_ops",
    "incoming_role": "operator",
    "status": "pending_ack",
    "notes": "继续跟进支付延迟",
    "counts": {"unresolved_alerts": 1, "open_incidents": 1, "in_progress_changes": 1, "total": 3},
    "summary": {
        "generated_at": TIMESTAMP,
        "unresolved_alerts": {"count": 1, "items": [{"id": 2, "rule_name": "CPU 高水位", "severity": "P2"}]},
        "open_incidents": {"count": 1, "items": [{"id": 4, "code": "INC-4", "title": "支付延迟", "severity": "P2"}]},
        "in_progress_changes": {
            "count": 1,
            "items": [{"id": 7, "change_no": "CR-7", "title": "支付升级", "status": "executing"}],
        },
        "counts": {"unresolved_alerts": 1, "open_incidents": 1, "in_progress_changes": 1, "total": 3},
    },
    "ack_comment": "",
    "acknowledged_by": "",
    "acknowledged_at": None,
    "created_at": TIMESTAMP,
}
HANDOVER_ACK_RAW = {
    **HANDOVER_RAW,
    "status": "acknowledged",
    "ack_comment": "已接班",
    "acknowledged_by": "sre_ops",
    "acknowledged_at": "2026-12-24T09:00:00Z",
}
HANDOVER_ACK_MAPPED = {
    **HANDOVER_MAPPED,
    "status": "acknowledged",
    "ack_comment": "已接班",
    "acknowledged_by": "sre_ops",
    "acknowledged_at": "2026-12-24T09:00:00Z",
}

CHANGE_RAW = {
    "id": 7,
    "change_no": "CR-20261224-07",
    "title": "核心支付升级",
    "description": "升级支付路由",
    "change_type": "major",
    "application_id": 8,
    "application": "PAY",
    "system_tier": "A",
    "impact_scope": "支付流量短时切换",
    "rollback_plan": "恢复上一版本并切回流量",
    "planned_start": "2026-12-25T12:00:00Z",
    "planned_end": "2026-12-25T13:00:00Z",
    "status": "pending_cab",
    "applicant": "alice",
    "cab_approvers": ["bob", "carol"],
    "dual_approval_required": True,
    "required_approvals": 2,
    "emergency_exemption_no": "EX-7",
    "pvt_result": "passed",
    "pvt_summary": "验证通过",
    "pvt_verified_by": "qa_owner",
    "pvt_verified_at": "2026-12-25T13:30:00Z",
    "created_at": TIMESTAMP,
    "updated_at": TIMESTAMP,
    "approvals": [
        {
            "id": 71,
            "stage": "CAB 终审",
            "required_role": "admin",
            "level": 1,
            "approver": "bob",
            "decision": "approved",
            "comment": "同意",
            "aam_verified": True,
            "decided_at": "2026-12-24T10:00:00Z",
        }
    ],
}
CHANGE_RESPONSE = {"item": CHANGE_RAW}
CHANGE_MAPPED = {
    "id": 7,
    "cr_number": "CR-20261224-07",
    "title": "核心支付升级",
    "description": "升级支付路由",
    "app_code": "PAY",
    "app_tier": "A",
    "change_level": "major",
    "status": "pending_cab",
    "impact_summary": "支付流量短时切换",
    "rollback_plan": "恢复上一版本并切回流量",
    "planned_window_start": "2026-12-25T12:00:00Z",
    "planned_window_end": "2026-12-25T13:00:00Z",
    "freeze_exemption_ref": "EX-7",
    "requester": "alice",
    "cab_approvers": ["bob", "carol"],
    "dual_approval_required": True,
    "required_approvals": 2,
    "cab_approvals": [
        {
            "id": 71,
            "level": 1,
            "stage": "CAB 终审",
            "required_role": "admin",
            "approver": "bob",
            "reviewer": "bob",
            "decision": "approved",
            "comment": "同意",
            "aam_verified": True,
            "approval_token_ref": "已核验",
            "decided_at": "2026-12-24T10:00:00Z",
        }
    ],
    "pvt_result": "passed",
    "pvt_note": "验证通过",
    "pvt_verified_by": "qa_owner",
    "pvt_verified_at": "2026-12-25T13:30:00Z",
    "created_at": TIMESTAMP,
    "updated_at": TIMESTAMP,
}
INCIDENT_RAW = {
    "id": 4,
    "incident_no": "INC-20261224-04",
    "title": "支付延迟",
    "severity": "P1",
    "application": "PAY",
    "summary": "支付延迟升高",
    "impact_scope": "手机银行支付",
    "regulatory_report": "已上报",
    "root_cause": "连接池耗尽",
    "rca": "",
    "action_items": [
        {"id": 2, "title": "扩容连接池", "owner": "sre_ops", "due_date": "2026-12-25", "status": "closed"}
    ],
    "status": "investigating",
    "detected_at": TIMESTAMP,
    "created_by": "incident_commander",
}
INCIDENT_MAPPED = {
    "id": 4,
    "incident_code": "INC-20261224-04",
    "title": "支付延迟",
    "severity": "P1",
    "status": "investigating",
    "affected_systems": ["PAY"],
    "impact_scope": "手机银行支付",
    "commander": "incident_commander",
    "regulatory_report": "已上报",
    "regulatory_report_status": "reported",
    "regulatory_deadline": None,
    "started_at": TIMESTAMP,
    "rca_summary": "连接池耗尽",
    "action_items": [
        {"id": "2", "title": "扩容连接池", "owner": "sre_ops", "due_date": "2026-12-25", "status": "done"}
    ],
}
INBOX_RAW = {
    "id": "incident:4",
    "type": "major_incident",
    "source": "obs",
    "entity_id": 4,
    "title": "支付延迟",
    "description": "等待应急负责人认领",
    "priority": "P1",
    "created_at": TIMESTAMP,
    "link": "/obs?tab=incidents&incident=4",
}
INBOX_MAPPED = {
    "id": "incident:4",
    "category": "incident",
    "title": "支付延迟",
    "subtitle": "等待应急负责人认领",
    "priority": "P1",
    "subsystem": "obs",
    "target_path": "/?tab=incidents&incident=4",
    "resource_id": "4",
    "created_at": TIMESTAMP,
    "read": False,
}


def _change_fixture(function: str, args: list[Any], path: str, body: Any = ...) -> dict[str, Any]:
    if body is ...:
        body = {}
    return _fixture(function, args, [_call("POST", path, CHANGE_RESPONSE, body)], CHANGE_MAPPED)


ADAPTER_FIXTURES: list[dict[str, Any]] = [
    _fixture("fetchPortalStatus", [], [_call("GET", "/portal/status-page", PORTAL_STATUS_RAW)], PORTAL_STATUS_MAPPED),
    _fixture(
        "fetchPortalMaintenance",
        [],
        [_call("GET", "/portal/maintenance-windows", PORTAL_MAINTENANCE_RAW)],
        PORTAL_MAINTENANCE_MAPPED,
    ),
    _fixture(
        "listPortalRequests",
        [],
        [_call("GET", "/portal/service-requests", {"items": [PORTAL_REQUEST_RAW], "total": 1})],
        {"items": [PORTAL_REQUEST_MAPPED], "source": "live"},
    ),
    _fixture(
        "submitPortalRequest",
        [
            {
                "request_type": "environment",
                "title": " 申请预发环境 ",
                "reason": " 验证核心支付升级 ",
                "application_id": 8,
                "application_code": " PAY ",
                "environment": " preprod ",
                "priority": "high",
            }
        ],
        [
            _call(
                "POST",
                "/portal/service-requests",
                PORTAL_REQUEST_RAW,
                {
                    "request_type": "environment",
                    "title": "申请预发环境",
                    "reason": "验证核心支付升级",
                    "priority": "high",
                    "application_id": 8,
                    "application_code": "PAY",
                    "environment": "preprod",
                },
            )
        ],
        PORTAL_REQUEST_MAPPED,
    ),
    _fixture(
        "fetchDrBcmSystems",
        [],
        [
            _call(
                "GET",
                "/dr-bcm/targets",
                {
                    "items": [
                        {
                            "id": 3,
                            "code": "DR-PAY",
                            "application": "PAY",
                            "application_name": "核心支付",
                            "system_tier": "A",
                            "system_tier_label": "核心系统",
                            "rto_seconds": 300,
                            "rpo_seconds": 60,
                            "owner": "sre_ops",
                            "last_drill_status": "completed",
                            "last_drill_passed": True,
                            "last_drill_at": TIMESTAMP,
                            "last_drill_id": 11,
                        }
                    ]
                },
            ),
            _call(
                "GET",
                "/dr-bcm/runbooks",
                {
                    "items": [
                        {
                            "id": 4,
                            "code": "RB-PAY",
                            "name": "核心支付切换手册",
                            "target_id": 3,
                            "mode": "switchover",
                            "version": "1.0",
                            "steps": [DR_STEP],
                        }
                    ]
                },
            ),
            _call("GET", "/dr-bcm/executions", {"items": [DR_EXECUTION_RAW]}),
        ],
        DR_SYSTEMS_MAPPED,
    ),
    _fixture(
        "executeDrBcmStep",
        [12, 1],
        [_call("POST", "/dr-bcm/executions/12/steps/1/advance", {"item": DR_EXECUTION_RAW, "step": DR_STEP}, {})],
        {"item": DR_EXECUTION_RAW, "step": DR_STEP},
    ),
    _fixture(
        "triggerDrBcmFailback",
        [12, " 演练异常，执行回切 "],
        [
            _call(
                "POST", "/dr-bcm/executions/12/rollback", {"item": DR_EXECUTION_RAW}, {"reason": " 演练异常，执行回切 "}
            )
        ],
        {"item": DR_EXECUTION_RAW},
    ),
    _fixture(
        "downloadDrBcmReport",
        [12],
        [
            _call(
                "GET",
                "/dr-bcm/executions/12/report",
                {"item": {"evidence_type": "dr_bcm_drill_execution", "id": 12}},
                filename="dr-bcm-report-12.json",
            )
        ],
        None,
    ),
    _fixture(
        "listSshRecordings",
        ["alice"],
        [
            _call(
                "GET",
                "/pam/sessions?username=alice",
                {
                    "items": [
                        {
                            "session_id": "ssh-1",
                            "username": "alice",
                            "asset_id": 2,
                            "asset_name": "pay-db",
                            "client_ip": "10.0.0.8",
                            "started_at": TIMESTAMP,
                            "size_bytes": 128,
                            "filename": "ssh-1.cast",
                        }
                    ]
                },
            )
        ],
        {
            "items": [
                {
                    "session_id": "ssh-1",
                    "username": "alice",
                    "asset_id": 2,
                    "asset_name": "pay-db",
                    "client_ip": "10.0.0.8",
                    "started_at": TIMESTAMP,
                    "size_bytes": 128,
                    "filename": "ssh-1.cast",
                }
            ],
            "source": "live",
        },
    ),
    _fixture(
        "fetchRecordingCast",
        ["ssh 1"],
        [_call("GET", "/pam/sessions/ssh%201/replay", {"events": [[0.1, "o", "ok"]]})],
        {"events": [[0.1, "o", "ok"]]},
    ),
    _fixture(
        "listActiveSshSessions",
        [],
        [
            _call(
                "GET",
                "/pam/sessions/active",
                {
                    "items": [
                        {
                            "session_id": "ssh-1",
                            "username": "alice",
                            "role": "operator",
                            "asset_id": 2,
                            "asset_auth_type": "password",
                            "required_role": "operator",
                            "connected_at": TIMESTAMP,
                        }
                    ]
                },
            )
        ],
        {
            "items": [
                {
                    "session_id": "ssh-1",
                    "username": "alice",
                    "role": "operator",
                    "asset_id": 2,
                    "asset_auth_type": "password",
                    "required_role": "operator",
                    "connected_at": TIMESTAMP,
                }
            ],
            "source": "live",
        },
    ),
    _fixture(
        "killSshSession",
        ["ssh 1"],
        [_call("POST", "/pam/sessions/ssh%201/terminate", {"ok": True, "session_id": "ssh 1"}, {})],
        {"ok": True, "session_id": "ssh 1"},
    ),
    _fixture(
        "verifyWormArchive",
        ["bundle 1.zip"],
        [
            _call(
                "POST",
                "/compliance/bundles/bundle%201.zip/verify",
                {
                    "ok": True,
                    "archive_sha256": "a" * 64,
                    "manifest_sha256": "b" * 64,
                    "files_checked": 4,
                    "bundle_id": "bundle-1",
                },
                {},
            )
        ],
        {
            "ok": True,
            "error": "",
            "archive_sha256": "a" * 64,
            "manifest_sha256": "b" * 64,
            "files_checked": 4,
            "bundle_id": "bundle-1",
        },
    ),
    _fixture(
        "fetchRegulatoryPreview",
        [4],
        [
            _call(
                "GET",
                "/compliance/major-incidents/4/regulatory-report",
                {"content": "# 监管报告", "generated_at": TIMESTAMP},
            )
        ],
        {"content": "# 监管报告", "generated_at": TIMESTAMP, "source": "live"},
    ),
    _fixture(
        "listHandovers",
        [],
        [_call("GET", "/obs-collab/handovers", {"items": [HANDOVER_RAW], "total": 1})],
        {"items": [HANDOVER_MAPPED], "source": "live"},
    ),
    _fixture(
        "createHandover",
        [{"incoming_operator": " sre_ops ", "notes": " 继续跟进支付延迟 ", "shift_date": "2026-12-24"}],
        [
            _call(
                "POST",
                "/obs-collab/handovers",
                HANDOVER_RAW,
                {"incoming_operator": "sre_ops", "notes": "继续跟进支付延迟", "shift_date": "2026-12-24"},
            )
        ],
        HANDOVER_MAPPED,
    ),
    _fixture(
        "acknowledgeHandover",
        [5, " 已接班 "],
        [_call("POST", "/obs-collab/handovers/5/ack", HANDOVER_ACK_RAW, {"comment": "已接班"})],
        HANDOVER_ACK_MAPPED,
    ),
    _fixture(
        "fetchTopologyImpact",
        ["app:8"],
        [
            _call(
                "GET",
                "/cmdb/topology/impact?mode=graph&focus=app%3A8",
                {
                    "mode": "graph",
                    "nodes": [{"id": "app:8", "name": "核心支付", "category": "application"}],
                    "links": [{"source": "app:8", "target": "host:2", "relation_type": "runs_on"}],
                    "impacted_node_ids": ["app:8", "host:2"],
                    "impacted_business_lines": ["零售金融"],
                    "focus_node_id": "app:8",
                    "data_source": "cmdb",
                },
            )
        ],
        {
            "mode": "graph",
            "nodes": [{"id": "app:8", "name": "核心支付", "category": "application"}],
            "links": [{"source": "app:8", "target": "host:2", "relation_type": "runs_on"}],
            "impacted_node_ids": ["app:8", "host:2"],
            "impacted_business_lines": ["零售金融"],
            "focus_node_id": "app:8",
            "data_source": "cmdb",
            "source": "live",
        },
    ),
    _fixture(
        "fetchAiopsContext",
        [4],
        [
            _call(
                "GET",
                "/obs-collab/incidents/4/aiops-context",
                {
                    "related_changes": [
                        {
                            "id": "7",
                            "cr_number": "CR-7",
                            "title": "支付升级",
                            "status": "executing",
                            "executed_at": TIMESTAMP,
                        }
                    ],
                    "similar_wikis": [{"id": "9", "title": "支付延迟处置", "category": "runbook"}],
                    "recommended_runbooks": [{"id": "3", "title": "连接池扩容", "summary": "扩容并验证"}],
                },
            )
        ],
        {
            "related_changes": [
                {"id": "7", "cr_number": "CR-7", "title": "支付升级", "status": "executing", "executed_at": TIMESTAMP}
            ],
            "similar_wikis": [{"id": "9", "title": "支付延迟处置", "category": "runbook"}],
            "recommended_runbooks": [{"id": "3", "title": "连接池扩容", "summary": "扩容并验证"}],
            "source": "live",
        },
    ),
    _fixture(
        "fetchFinOpsOverview",
        [],
        [
            _call(
                "GET",
                "/finops/capacity/forecast",
                {
                    "generated_at": TIMESTAMP,
                    "parameters": {"horizon_hours": 24},
                    "items": [
                        {
                            "asset_id": 11,
                            "hostname": "pay-db",
                            "status": "ok",
                            "applications": [{"id": 8, "code": "PAY", "name": "核心支付"}],
                            "metrics": {
                                "cpu": {
                                    "status": "ok",
                                    "current_usage_pct": 40,
                                    "projected_usage_pct": 55,
                                    "projected_peak_pct": 60,
                                },
                                "memory": {
                                    "status": "ok",
                                    "current_usage_pct": 50,
                                    "projected_usage_pct": 65,
                                    "projected_peak_pct": 70,
                                },
                            },
                        }
                    ],
                    "high_water_alerts": [
                        {
                            "asset_id": 11,
                            "hostname": "pay-db",
                            "resource": "cpu",
                            "alert_level": "critical",
                            "current_usage_pct": 80,
                            "projected_usage_pct": 95,
                            "projected_peak_pct": 100,
                            "reason": "24 小时内超过 CPU 阈值",
                        }
                    ],
                },
            ),
            _call(
                "GET",
                "/finops/zombie-assets",
                {
                    "items": [
                        {
                            "asset_id": 12,
                            "hostname": "idle-vm",
                            "applications": [{"id": 9, "code": "REPORT", "name": "报表"}],
                            "avg_cpu_pct": 1.5,
                            "matched_rule": "平均 CPU/内存均低于阈值",
                            "recommendation": "人工复核后再评估回收",
                        }
                    ]
                },
            ),
            _call(
                "GET",
                "/finops/cost-allocation",
                {
                    "summary": {"allocated_to_departments_monthly_cost": 200, "estimated_monthly_cost": 250},
                    "currency": "CNY",
                    "pricing": {"complete": True},
                    "by_department": [
                        {
                            "department": "零售金融",
                            "asset_ids": [11],
                            "asset_count": 1,
                            "application_count": 1,
                            "applications": [{"id": 8, "code": "PAY", "name": "核心支付"}],
                            "allocated_resources": {"cpu_cores": 8, "memory_gb": 32, "disk_gb": 500},
                            "capacity_incomplete": False,
                            "estimated_monthly_cost": 200,
                            "cost_status": "estimated",
                        }
                    ],
                    "by_application": [
                        {
                            "application_id": 8,
                            "code": "PAY",
                            "name": "核心支付",
                            "department": "零售金融",
                            "asset_count": 1,
                            "allocated_resources": {"cpu_cores": 8, "memory_gb": 32, "disk_gb": 500},
                            "estimated_monthly_cost": 200,
                            "cost_status": "estimated",
                            "capacity_incomplete": False,
                        }
                    ],
                },
            ),
        ],
        {
            "source": "live",
            "capacity_points": [
                {
                    "asset_id": 11,
                    "hostname": "pay-db",
                    "applications": [{"id": 8, "code": "PAY", "name": "核心支付"}],
                    "cpu_pct": 40,
                    "mem_pct": 50,
                    "forecast_pct": 70,
                }
            ],
            "scaling_suggestions": [
                {"asset_id": 11, "hostname": "pay-db", "resource": "cpu", "reason": "24 小时内超过 CPU 阈值"}
            ],
            "idle_assets": [
                {
                    "asset_id": 12,
                    "hostname": "idle-vm",
                    "applications": [{"id": 9, "code": "REPORT", "name": "报表"}],
                    "avg_cpu_pct": 1.5,
                    "matched_rule": "平均 CPU/内存均低于阈值",
                    "recommendation": "人工复核后再评估回收",
                }
            ],
            "cost_allocation": [{"business_line": "零售金融", "monthly_cost": 200, "share_pct": 100}],
            "cost_by_application": [
                {"application_id": 8, "code": "PAY", "monthly_cost": 200, "department": "零售金融"}
            ],
            "currency": "CNY",
            "cost_pricing_complete": True,
            "sections": {"forecast": {"status": "ok"}, "zombies": {"status": "ok"}, "cost": {"status": "ok"}},
        },
        subset=True,
    ),
    _fixture(
        "fetchUnifiedInbox",
        ["alice"],
        [_call("GET", "/itsm/inbox", {"items": [INBOX_RAW], "counts": {"incident": 1}})],
        {
            "unread_count": 1,
            "p1_unclaimed_count": 1,
            "items": [INBOX_MAPPED],
            "counts": {"incident": 1},
            "source": "live",
        },
    ),
    _fixture(
        "fetchInboxUnreadCount",
        ["alice"],
        [_call("GET", "/itsm/inbox/unread-count", {"unread_count": 2, "p1_unclaimed_count": 1})],
        {"unread_count": 2, "p1_unclaimed_count": 1, "source": "live"},
    ),
    _fixture(
        "markInboxItemRead",
        ["incident:4", "alice"],
        [_call("POST", "/itsm/inbox/incident%3A4/read", {"ok": True}, {})],
        {"persisted": "backend"},
    ),
    _fixture(
        "listChangeRequests",
        [],
        [_call("GET", "/itsm/changes", {"items": [CHANGE_RAW], "total": 1})],
        {"items": [CHANGE_MAPPED], "source": "live"},
    ),
    _fixture(
        "createChangeRequest",
        [
            {
                "title": " 核心支付升级 ",
                "description": " 升级支付路由 ",
                "app_code": " PAY ",
                "app_tier": "A",
                "change_level": "major",
                "impact_summary": " 支付流量短时切换 ",
                "rollback_plan": " 恢复上一版本并切回流量 ",
                "planned_window_start": "2026-12-25T12:00:00Z",
                "planned_window_end": "2026-12-25T13:00:00Z",
                "freeze_exemption_ref": "EX-7",
                "cab_approvers": [" bob ", "carol", "bob"],
            }
        ],
        [
            _call(
                "POST",
                "/itsm/changes",
                CHANGE_RESPONSE,
                {
                    "title": "核心支付升级",
                    "application": "PAY",
                    "system_tier": "A",
                    "change_type": "major",
                    "impact_scope": "支付流量短时切换",
                    "rollback_plan": "恢复上一版本并切回流量",
                    "cab_approvers": ["bob", "carol"],
                    "emergency_exemption_no": "EX-7",
                    "description": "升级支付路由",
                    "planned_start": "2026-12-25T12:00:00Z",
                    "planned_end": "2026-12-25T13:00:00Z",
                },
            )
        ],
        CHANGE_MAPPED,
    ),
    _change_fixture("submitChangeRequest", [7], "/itsm/changes/7/submit"),
    _change_fixture(
        "approveChangeRequest",
        [7, {"comment": " 同意 ", "approval_token": "token-1"}],
        "/itsm/changes/7/approve",
        {"comment": "同意", "approval_token": "token-1"},
    ),
    _change_fixture("rejectChangeRequest", [7, {"comment": " 驳回 "}], "/itsm/changes/7/reject", {"comment": "驳回"}),
    _change_fixture("executeChangeRequest", [7], "/itsm/changes/7/execute"),
    _change_fixture("startPvtChangeRequest", [7], "/itsm/changes/7/start-pvt"),
    _change_fixture(
        "closeChangeRequestPvt",
        [7, {"result": "passed", "summary": " 验证通过 ", "approval_token": "token-2"}],
        "/itsm/changes/7/pvt",
        {"result": "passed", "summary": "验证通过", "approval_token": "token-2"},
    ),
    _change_fixture(
        "rollbackChangeRequest", [7, {"reason": " 验证失败 "}], "/itsm/changes/7/rollback", {"reason": "验证失败"}
    ),
    _fixture(
        "listMajorIncidents",
        [],
        [_call("GET", "/itsm/incidents", {"items": [INCIDENT_RAW], "total": 1})],
        {"items": [INCIDENT_MAPPED], "source": "live"},
    ),
    _fixture(
        "configureChangeApprovals",
        [7, [{"stage": "CAB 终审", "required_role": "admin"}]],
        [
            _call(
                "POST",
                "/itsm/changes/7/approvals",
                CHANGE_RESPONSE,
                {"stages": [{"stage": "CAB 终审", "required_role": "admin"}]},
            )
        ],
        CHANGE_RESPONSE,
    ),
    _change_fixture(
        "decideChangeApprovalStage",
        [7, "CAB 终审", {"decision": "approved", "comment": " 同意 "}],
        "/itsm/changes/7/approvals/CAB%20%E7%BB%88%E5%AE%A1/decide",
        {"decision": "approved", "comment": "同意"},
    ),
    _fixture(
        "fetchChangeCalendar",
        [{"application": "PAY", "from": "2026-12-24", "to": "2026-12-31"}],
        [
            _call(
                "GET",
                "/itsm/calendar?application=PAY&from=2026-12-24&to=2026-12-31",
                {
                    "freeze_windows": [
                        {"id": 1, "title": "年末封网", "start": TIMESTAMP, "end": "2026-12-31T00:00:00Z"}
                    ],
                    "changes": [CHANGE_RAW],
                    "capacity_conflicts": [{"application": "PAY", "window": "年末封网", "change_ids": [7]}],
                },
            )
        ],
        {
            "freeze_windows": [{"id": 1, "title": "年末封网", "start": TIMESTAMP, "end": "2026-12-31T00:00:00Z"}],
            "changes": [CHANGE_MAPPED],
            "capacity_conflicts": [{"application": "PAY", "window": "年末封网", "change_ids": [7]}],
            "source": "live",
        },
    ),
    _fixture(
        "recordChangeExecution",
        [7, {"center": "release", "external_run_ref": " run-9 ", "result": "success", "evidence_digest": "abc123"}],
        [
            _call(
                "POST",
                "/itsm/changes/7/executions",
                {
                    "item": {
                        "id": 3,
                        "change_id": 7,
                        "ticket_id": 7,
                        "executor": "alice",
                        "center": "release",
                        "external_run_ref": "run-9",
                        "result": "success",
                        "evidence_digest": "abc123",
                        "created_at": TIMESTAMP,
                    }
                },
                {"center": "release", "external_run_ref": "run-9", "result": "success", "evidence_digest": "abc123"},
            )
        ],
        {
            "item": {
                "id": 3,
                "change_id": 7,
                "ticket_id": 7,
                "executor": "alice",
                "center": "release",
                "external_run_ref": "run-9",
                "result": "success",
                "evidence_digest": "abc123",
                "created_at": TIMESTAMP,
            }
        },
    ),
    _fixture(
        "submitChangePostReview",
        [
            7,
            {"outcome": "success", "incident_ref": " INC-4 ", "lesson": " 提前扩容 ", "action_items": [" 补监控 ", ""]},
        ],
        [
            _call(
                "POST",
                "/itsm/changes/7/post-review",
                {
                    "item": {
                        "id": 2,
                        "change_id": 7,
                        "ticket_id": 7,
                        "outcome": "success",
                        "incident_ref": "INC-4",
                        "lesson": "提前扩容",
                        "action_items": ["补监控"],
                        "reviewed_by": "alice",
                        "reviewed_at": TIMESTAMP,
                        "created_at": TIMESTAMP,
                    }
                },
                {"outcome": "success", "incident_ref": "INC-4", "lesson": "提前扩容", "action_items": ["补监控"]},
            )
        ],
        {
            "item": {
                "id": 2,
                "change_id": 7,
                "ticket_id": 7,
                "outcome": "success",
                "incident_ref": "INC-4",
                "lesson": "提前扩容",
                "action_items": ["补监控"],
                "reviewed_by": "alice",
                "reviewed_at": TIMESTAMP,
                "created_at": TIMESTAMP,
            }
        },
    ),
    _fixture(
        "createEmergencyExemption",
        [{"ticket_id": 7, "reason": " 年末紧急修复 ", "expires_at": "2030-01-01T00:00:00Z", "reviewer": " admin "}],
        [
            _call(
                "POST",
                "/itsm/emergency-exemptions",
                {
                    "item": {
                        "id": 1,
                        "exemption_no": "EX-1",
                        "ticket_id": 7,
                        "change_id": 7,
                        "reason": "年末紧急修复",
                        "expires_at": "2030-01-01T00:00:00Z",
                        "reviewer": "admin",
                        "status": "active",
                        "active": True,
                        "post_review_id": None,
                        "reviewed_at": None,
                        "created_by": "admin",
                        "created_at": TIMESTAMP,
                        "updated_at": TIMESTAMP,
                    }
                },
                {"ticket_id": 7, "reason": "年末紧急修复", "expires_at": "2030-01-01T00:00:00Z", "reviewer": "admin"},
            )
        ],
        {
            "id": 1,
            "exemption_no": "EX-1",
            "ticket_id": 7,
            "change_id": 7,
            "reason": "年末紧急修复",
            "expires_at": "2030-01-01T00:00:00Z",
            "reviewer": "admin",
            "status": "active",
            "active": True,
            "post_review_id": None,
            "reviewed_at": None,
            "created_by": "admin",
            "created_at": TIMESTAMP,
            "updated_at": TIMESTAMP,
        },
    ),
    _fixture(
        "fetchChangeMetrics",
        [],
        [
            _call(
                "GET",
                "/itsm/changes/metrics",
                {
                    "active_freeze_windows": 1,
                    "avg_approval_hours": 2.5,
                    "change_success_rate": 98.0,
                    "rollback_rate": 1.0,
                    "unreviewed_count": 2,
                },
            )
        ],
        {
            "active_freeze_windows": 1,
            "avg_approval_hours": 2.5,
            "change_success_rate": 98.0,
            "rollback_rate": 1.0,
            "unreviewed_count": 2,
            "source": "live",
        },
    ),
    _fixture("mapBackendChange", [CHANGE_RAW], [], CHANGE_MAPPED),
    _fixture("mapBackendIncident", [INCIDENT_RAW], [], INCIDENT_MAPPED),
    _fixture("mapBackendInboxItem", [INBOX_RAW], [], INBOX_MAPPED),
]


# ---------------------------------------------------------------------------
# D-89 / D-88 Stage A API fixtures (itsm_hub only, pending antigravity TS modules)
# ---------------------------------------------------------------------------

SA_TS = TIMESTAMP
SA_DIGEST = "a" * 64
SA_CID = "dto-stage-a-correlation-001"


def _api_fixture(domain: str, label: str, *calls: dict[str, Any]) -> dict[str, Any]:
    return {"domain": domain, "label": label, "calls": list(calls)}


def _problem_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 101,
        "problem_no": "PRB-2026-0101",
        "title": "支付网关间歇性超时",
        "description": "高峰时段上游连接池等待升高",
        "severity": "P2",
        "status": "new",
        "application_id": 8,
        "service_id": None,
        "owner": "alice",
        "assigned_to": "alice",
        "root_cause": "",
        "workaround": "",
        "evidence": [],
        "change_ref": None,
        "execution_ref": None,
        "execution_evidence_digest": None,
        "resolution_summary": "",
        "reopen_reason": None,
        "reopen_count": 0,
        "workflow_instance_id": None,
        "correlation_id": SA_CID,
        "created_by": "admin",
        "created_at": SA_TS,
        "updated_at": SA_TS,
        "resolved_at": None,
        "closed_at": None,
    }
    return {**base, **overrides}


SA_PROBLEM = _problem_response()
SA_INCIDENT_LINK = {
    "id": 201,
    "problem_id": 101,
    "incident_source": "external",
    "incident_id": None,
    "incident_ref": "INC-OPS-2026-0042",
    "evidence_digest": SA_DIGEST,
    "linked_by": "admin",
    "created_at": SA_TS,
}


def _known_error_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 301,
        "known_error_no": "KE-2026-0042",
        "problem_id": 101,
        "title": "支付网关连接池等待",
        "symptom": "高峰偶发超时",
        "root_cause": "连接池配置不足",
        "workaround": "切换备用连接池",
        "status": "draft",
        "workflow_instance_id": None,
        "created_by": "admin",
        "reviewed_by": None,
        "published_at": None,
        "retired_at": None,
        "retire_reason": None,
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return {**base, **overrides}


SA_KNOWN_ERROR = _known_error_response()


def _knowledge_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 401,
        "article_no": "KB-2026-0042",
        "title": "支付网关连接池排障手册",
        "summary": "从连接池等待指标定位到临时切换",
        "content": "先核对等待指标，再联系应用负责人；本系统不执行生产命令。",
        "category": "runbook",
        "status": "draft",
        "workflow_instance_id": None,
        "author": "alice",
        "reviewer": None,
        "published_at": None,
        "retired_at": None,
        "retire_reason": None,
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return {**base, **overrides}


SA_KNOWLEDGE = _knowledge_response()


def _action_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 501,
        "action_no": "IMP-2026-0042",
        "title": "补充连接池容量巡检",
        "description": "复盘后补齐高峰容量基线巡检",
        "source_type": "problem",
        "source_ref": "PRB-2026-0101",
        "problem_id": 101,
        "owner": "alice",
        "priority": "high",
        "status": "open",
        "due_at": "2027-01-05T09:00:00Z",
        "completed_at": None,
        "created_by": "admin",
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return {**base, **overrides}


SA_ACTION = _action_response()
SA_CALENDAR = {
    "id": 601,
    "code": "CN-SH-IT",
    "name": "上海工作日历",
    "timezone": "Asia/Shanghai",
    "weekly_schedule": {"mon": [["09:00", "17:00"]], "tue": [["09:00", "17:00"]]},
    "holidays": ["2027-01-01"],
    "enabled": True,
    "created_at": SA_TS,
    "updated_at": SA_TS,
}
SA_POLICY = {
    "id": 611,
    "code": "P2-STANDARD",
    "name": "P2 标准响应与解决 SLA",
    "description": "仅在工作日历内计时",
    "service_id": None,
    "severity": "P2",
    "response_minutes": 60,
    "resolution_minutes": 480,
    "calendar_id": 601,
    "pause_statuses": ["paused"],
    "escalation_rules": [
        {"at_percent": 75.0, "level": 1, "notify_roles": ["operator", "admin"]},
        {"at_percent": 100.0, "level": 2, "notify_roles": ["admin"]},
    ],
    "enabled": True,
    "created_by": "admin",
    "created_at": SA_TS,
    "updated_at": SA_TS,
}


def _tracker_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 621,
        "tracker_id": 621,
        "policy_id": 611,
        "policy_code": "P2-STANDARD",
        "calendar_id": 601,
        "subject_type": "problem",
        "subject_id": 101,
        "started_at": SA_TS,
        "paused_at": None,
        "pause_reason": None,
        "paused": False,
        "state": "active",
        "last_state": "active",
        "paused_seconds_total": 0,
        "paused_business_seconds_now": 0,
        "elapsed_seconds": 900,
        "response_target_seconds": 3600,
        "resolution_target_seconds": 28800,
        "response_remaining_seconds": 2700,
        "resolution_remaining_seconds": 27900,
        "remaining_seconds": 2700,
        "response_breached": False,
        "resolution_breached": False,
        "breached": False,
        "escalated": False,
        "escalation_level": 0,
        "consumed_percent": 25.0,
        "next_escalation": {"at_percent": 75.0, "level": 1, "notify_roles": ["operator", "admin"]},
        "new_escalations": [],
        "projected_due_at": "2026-12-26T17:00:00Z",
        "projected_response_due_at": "2026-12-26T09:00:00Z",
        "projected_resolution_due_at": "2026-12-26T17:00:00Z",
        "last_evaluated_at": "2026-12-26T08:15:00Z",
        "evaluated_at": "2026-12-26T08:15:00Z",
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return {**base, **overrides}


SA_TRACKER = _tracker_response()

SA_WORKFLOW_STAGE_SPEC = {
    "stage_key": "editor_review",
    "name": "管理员复核",
    "approval_mode": "all",
    "required_roles": ["admin"],
    "required_count": 1,
    "due_minutes": 60,
    "escalation_target": None,
}
SA_WORKFLOW_DEFINITION = {
    "id": 301,
    "key": "knowledge_publish",
    "version": 1,
    "name": "知识文章发布审核",
    "description": "Stage A 知识发布双人复核编排",
    "stages": [SA_WORKFLOW_STAGE_SPEC],
    "status": "active",
    "created_by": "admin",
    "created_at": SA_TS,
}
SA_WORKFLOW_STAGE = {
    "id": 411,
    "instance_id": 301,
    "stage_key": "editor_review",
    "name": "管理员复核",
    "position": 1,
    "approval_mode": "all",
    "required_roles": ["admin"],
    "status": "active",
    "required_count": 1,
    "decided_count": 0,
    "due_at": "2026-12-26T09:00:00Z",
    "escalated_at": None,
    "escalation_target": None,
    "completed_at": None,
    "created_at": SA_TS,
    "updated_at": SA_TS,
}
SA_WORKFLOW_DECISION = {
    "id": 421,
    "instance_id": 301,
    "stage_id": 411,
    "reviewer": "alice",
    "acted_as": None,
    "decision": "approve",
    "comment": "同意发布",
    "evidence": {"article_id": 401, "reviewed": True},
    "correlation_id": SA_CID,
    "created_at": SA_TS,
}
SA_WORKFLOW_EVENT = {
    "id": 431,
    "instance_id": 301,
    "stage_id": 411,
    "event_type": "workflow.instance.created",
    "payload": {"definition_key": "knowledge_publish", "version": 1},
    "correlation_id": SA_CID,
    "created_at": SA_TS,
}


def _workflow_instance(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 301,
        "instance_no": "WF-20261226-0001",
        "definition_id": 301,
        "definition_key": "knowledge_publish",
        "definition_version": 1,
        "business_type": "knowledge_publish",
        "business_id": "401",
        "title": "知识文章发布审核",
        "status": "running",
        "outcome": "pending",
        "current_stage": "editor_review",
        "context": {"article_id": 401, "reviewer_role": "operator"},
        "correlation_id": SA_CID,
        "idempotency_key": "stage-a-dto-instance-001",
        "created_by": "admin",
        "created_at": SA_TS,
        "updated_at": SA_TS,
        "completed_at": None,
        "stages": [SA_WORKFLOW_STAGE],
        "decisions": [],
        "events": [SA_WORKFLOW_EVENT],
    }
    return {**base, **overrides}


SA_WORKFLOW_INSTANCE = _workflow_instance()
SA_WORKFLOW_DECISION_RESULT = {
    "item": SA_WORKFLOW_DECISION,
    "instance": _workflow_instance(
        status="approved",
        outcome="approved",
        current_stage=None,
        completed_at=SA_TS,
        stages=[{**SA_WORKFLOW_STAGE, "status": "approved", "decided_count": 1, "completed_at": SA_TS}],
        decisions=[SA_WORKFLOW_DECISION],
        events=[SA_WORKFLOW_EVENT],
    ),
}
SA_WORKFLOW_DELEGATION = {
    "id": 441,
    "delegator": "alice",
    "delegate": "bob",
    "workflow_key": "knowledge_publish",
    "starts_at": "2026-12-26T00:00:00Z",
    "ends_at": "2027-01-02T00:00:00Z",
    "enabled": True,
    "active": True,
    "reason": "休假期间委托审批",
    "created_by": "admin",
    "created_at": SA_TS,
    "updated_at": SA_TS,
}

SA_ORGANIZATION = {
    "id": 11,
    "code": "PAYMENTS",
    "name": "支付平台部",
    "parent_id": None,
    "status": "active",
    "owner": "alice",
    "description": "负责核心支付平台",
    "created_by": "admin",
    "created_at": SA_TS,
    "updated_at": SA_TS,
}
SA_VENDOR = {
    "id": 21,
    "code": "ACME-CLOUD",
    "name": "示例云服务供应商",
    "status": "active",
    "risk_level": "high",
    "contact_ref": "vendor://acme-cloud/esc",
    "description": "核心基础设施供应商",
    "created_by": "admin",
    "created_at": SA_TS,
    "updated_at": SA_TS,
}
SA_SERVICE = {
    "id": 31,
    "code": "PAY-CORE",
    "name": "核心支付网关",
    "description": "支付路由与渠道路由服务",
    "criticality": "critical",
    "status": "active",
    "owning_org_id": 11,
    "vendor_id": 21,
    "owner_username": "alice",
    "created_by": "admin",
    "created_at": SA_TS,
    "updated_at": SA_TS,
}


def _notification_envelope(**extra: Any) -> dict[str, Any]:
    return {"schema_version": "1.0", "correlation_id": SA_CID, **extra}


def _subscription(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 701,
        "username": "alice",
        "event_type": "alert.firing",
        "min_severity": "warning",
        "channels": ["inbox", "email"],
        "delivery_mode": "immediate",
        "enabled": True,
        "created_by": "admin",
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return _notification_envelope(**{**base, **overrides})


SA_SUBSCRIPTION = _subscription()
SA_PREFERENCES = {
    "timezone": "Asia/Shanghai",
    "dnd_enabled": True,
    "dnd_start": "22:00",
    "dnd_end": "07:00",
    "digest_enabled": True,
    "digest_frequency": "daily",
    "digest_hour": 9,
    "digest_minute": 30,
}
SA_PREFERENCE = _notification_envelope(
    id=711, username="alice", created_at=SA_TS, updated_at=SA_TS, **SA_PREFERENCES
)


def _oncall(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 721,
        "principal_username": "alice",
        "agent_username": "bob",
        "starts_at": "2026-12-26T00:00:00Z",
        "ends_at": "2027-01-02T00:00:00Z",
        "enabled": True,
        "created_by": "admin",
        "created_at": SA_TS,
        "updated_at": SA_TS,
    }
    return _notification_envelope(**{**base, **overrides})


SA_ONCALL = _oncall()
SA_DELIVERY = _notification_envelope(
    id=731,
    alert_event_id=91,
    source_outbox_id=None,
    event_type="alert.firing",
    severity="critical",
    recipient="alice",
    principal_username="alice",
    on_call_routed=False,
    channel="inbox",
    title="支付网关超时告警",
    message="连接池等待时间超过阈值",
    status="delivered",
    delivery_mode="immediate",
    dedupe_key="alert:91:alice:inbox",
    correlation_id=SA_CID,
    attempts=1,
    max_attempts=3,
    next_attempt_at=None,
    last_error=None,
    digest_id=None,
    created_at=SA_TS,
    updated_at=SA_TS,
    delivered_at=SA_TS,
)
SA_DELIVERY_ATTEMPT = _notification_envelope(
    id=741,
    delivery_id=731,
    attempt_no=1,
    channel="inbox",
    status="delivered",
    error=None,
    correlation_id=SA_CID,
    attempted_at=SA_TS,
)
SA_NOTIFICATION_DIGEST = _notification_envelope(
    id=751,
    username="alice",
    window_start="2026-12-25T00:00:00Z",
    window_end=SA_TS,
    scheduled_for=SA_TS,
    status="sent",
    item_count=2,
    attempts=1,
    max_attempts=3,
    last_error=None,
    correlation_id=SA_CID,
    dedupe_key="digest:alice:2026-12-26",
    created_at=SA_TS,
    updated_at=SA_TS,
    sent_at=SA_TS,
)
SA_DIGEST_RUN = _notification_envelope(
    checked_at=SA_TS,
    digests_generated=1,
    digests_attempted=1,
    digests_sent=1,
    digest_failures=0,
    deliveries_attempted=2,
    deliveries_delivered=2,
    deliveries_failed=0,
)

SA_OUTBOX_EVENT = {
    "id": 801,
    "event_id": "11111111-2222-4333-8444-555555555555",
    "event_type": "workflow.completed",
    "event_version": 1,
    "aggregate_type": "workflow_instance",
    "aggregate_id": "301",
    "payload_json": '{"business_type":"knowledge_publish","outcome":"approved"}',
    "payload": {"business_type": "knowledge_publish", "outcome": "approved"},
    "correlation_id": SA_CID,
    "idempotency_key": "workflow:301:completed:v1",
    "status": "unknown",
    "attempts": 3,
    "max_attempts": 3,
    "next_attempt_at": None,
    "lease_owner": None,
    "lease_expires_at": None,
    "last_error": "timeout after side effect ambiguous",
    "claim_reason": "ambiguous",
    "created_at": SA_TS,
    "updated_at": SA_TS,
    "processed_at": None,
}
SA_EVENT_DELIVERY = {
    "id": 811,
    "consumer_name": "itsm_workflow_adapter",
    "outbox_id": 801,
    "event_id": SA_OUTBOX_EVENT["event_id"],
    "status": "unknown",
    "attempts": 1,
    "last_error": "downstream response timeout",
    "correlation_id": SA_CID,
    "idempotency_key": "itsm_workflow_adapter:11111111:1",
    "created_at": SA_TS,
    "processed_at": None,
}
SA_DEAD_LETTER = {
    "id": 821,
    "outbox_id": 801,
    "event_id": SA_OUTBOX_EVENT["event_id"],
    "consumer_name": "itsm_workflow_adapter",
    "event_type": "workflow.completed",
    "event_version": 1,
    "payload_json": SA_OUTBOX_EVENT["payload_json"],
    "payload": SA_OUTBOX_EVENT["payload"],
    "error": "downstream response timeout",
    "attempts": 3,
    "resolution_status": "open",
    "correlation_id": SA_CID,
    "created_at": SA_TS,
    "updated_at": SA_TS,
    "resolved_by": None,
    "resolved_at": None,
    "resolution_note": None,
}
SA_CONSUMER_OFFSET = {
    "id": 831,
    "consumer_name": "itsm_workflow_adapter",
    "event_type": "workflow.completed",
    "last_event_id": SA_OUTBOX_EVENT["event_id"],
    "last_outbox_id": 801,
    "updated_at": SA_TS,
}


# Request/response fixtures are validated against the resolved itsm_hub OpenAPI.
# When antigravity lands its new TS modules, _adapter_definitions discovers them and
# the existing executable-adapter gate requires function-level fixtures as well.
STAGE_A_API_FIXTURES: tuple[dict[str, Any], ...] = (
    _api_fixture(
        "itsm_mvp",
        "create problem + list/detail",
        _call(
            "POST",
            "/itsm/problems",
            {"item": SA_PROBLEM},
            {
                "title": "支付网关间歇性超时",
                "description": "高峰时段上游连接池等待升高",
                "severity": "P2",
                "application_id": 8,
                "owner": "alice",
                "assigned_to": "alice",
                "evidence": [{"source": "monitoring", "summary": "连接池等待时间升高"}],
            },
        ),
        _call("GET", "/itsm/problems", {"items": [SA_PROBLEM], "total": 1}),
        _call("GET", "/itsm/problems/101", {"item": SA_PROBLEM}),
    ),
    _api_fixture(
        "itsm_mvp",
        "problem lifecycle + cross-domain references",
        _call(
            "POST",
            "/itsm/problems/101/transition",
            {
                "item": _problem_response(
                    status="root_cause_known",
                    root_cause="连接池配置不足",
                    workaround="切换备用连接池",
                )
            },
            {"status": "root_cause_known", "root_cause": "连接池配置不足", "workaround": "切换备用连接池"},
        ),
        _call(
            "POST",
            "/itsm/problems/101/reopen",
            {"item": _problem_response(status="assessing", reopen_reason="监控再次发现同类超时", reopen_count=1)},
            {"reason": "监控再次发现同类超时"},
        ),
        _call("GET", "/itsm/problems/101/incidents", {"items": [SA_INCIDENT_LINK], "total": 1}),
        _call(
            "POST",
            "/itsm/problems/101/incidents",
            {"item": SA_INCIDENT_LINK},
            {"incident_source": "external", "incident_ref": "INC-OPS-2026-0042", "evidence_digest": SA_DIGEST},
        ),
        _call(
            "POST",
            "/itsm/problems/101/change-reference",
            {
                "item": _problem_response(
                    change_ref="CR-2026-0042",
                    execution_ref="EXEC-RELEASE-9001",
                    execution_evidence_digest=SA_DIGEST,
                )
            },
            {"change_ref": "CR-2026-0042", "execution_ref": "EXEC-RELEASE-9001", "evidence_digest": SA_DIGEST},
        ),
    ),
    _api_fixture(
        "itsm_mvp",
        "known-error workflow-gated lifecycle",
        _call(
            "POST",
            "/itsm/known-errors",
            {"item": SA_KNOWN_ERROR},
            {
                "title": "支付网关连接池等待",
                "symptom": "高峰偶发超时",
                "root_cause": "连接池配置不足",
                "workaround": "切换备用连接池",
                "problem_id": 101,
            },
        ),
        _call("GET", "/itsm/known-errors", {"items": [SA_KNOWN_ERROR], "total": 1}),
        _call("GET", "/itsm/known-errors/301", {"item": SA_KNOWN_ERROR}),
        _call(
            "POST",
            "/itsm/known-errors/301/submit-review",
            {"item": _known_error_response(status="in_review", workflow_instance_id=301)},
            {"now": SA_TS},
        ),
        _call(
            "POST",
            "/itsm/known-errors/301/retire",
            {"item": _known_error_response(status="retired", retired_at=SA_TS, retire_reason="已被新版本替代")},
            {"reason": "已被新版本替代", "now": SA_TS},
        ),
    ),
    _api_fixture(
        "itsm_mvp",
        "knowledge workflow-gated lifecycle",
        _call(
            "POST",
            "/itsm/knowledge",
            {"item": SA_KNOWLEDGE},
            {
                "title": "支付网关连接池排障手册",
                "summary": "从连接池等待指标定位到临时切换",
                "content": "先核对等待指标，再联系应用负责人；本系统不执行生产命令。",
                "category": "runbook",
                "author": "alice",
            },
        ),
        _call("GET", "/itsm/knowledge", {"items": [SA_KNOWLEDGE], "total": 1}),
        _call("GET", "/itsm/knowledge/401", {"item": SA_KNOWLEDGE}),
        _call(
            "POST",
            "/itsm/knowledge/401/submit-review",
            {"item": _knowledge_response(status="in_review", workflow_instance_id=301)},
            {"now": SA_TS},
        ),
        _call(
            "POST",
            "/itsm/knowledge/401/retire",
            {"item": _knowledge_response(status="retired", retired_at=SA_TS, retire_reason="内容已被新版本替代")},
            {"reason": "内容已被新版本替代", "now": SA_TS},
        ),
    ),
    _api_fixture(
        "itsm_mvp",
        "SLA calendars and policies",
        _call(
            "POST",
            "/itsm/sla/calendars",
            {"item": SA_CALENDAR},
            {
                "code": "CN-SH-IT",
                "name": "上海工作日历",
                "timezone": "Asia/Shanghai",
                "weekly_schedule": {"mon": [["09:00", "17:00"]], "tue": [["09:00", "17:00"]]},
                "holidays": ["2027-01-01"],
                "enabled": True,
            },
        ),
        _call("GET", "/itsm/sla/calendars", {"items": [SA_CALENDAR], "total": 1}),
        _call("GET", "/itsm/sla/calendars/601", {"item": SA_CALENDAR}),
        _call(
            "POST",
            "/itsm/sla/policies",
            {"item": SA_POLICY},
            {
                "code": "P2-STANDARD",
                "name": "P2 标准响应与解决 SLA",
                "description": "仅在工作日历内计时",
                "severity": "P2",
                "response_minutes": 60,
                "resolution_minutes": 480,
                "calendar_id": 601,
                "pause_statuses": ["paused"],
                "escalation_rules": [
                    {"at_percent": 75, "level": 1, "notify_roles": ["operator", "admin"]},
                    {"at_percent": 100, "level": 2, "notify_roles": ["admin"]},
                ],
                "enabled": True,
            },
        ),
        _call("GET", "/itsm/sla/policies", {"items": [SA_POLICY], "total": 1}),
        _call("GET", "/itsm/sla/policies/611", {"item": SA_POLICY}),
    ),
    _api_fixture(
        "itsm_mvp",
        "SLA tracker business-calendar lifecycle",
        _call(
            "POST",
            "/itsm/sla/trackers",
            {"item": SA_TRACKER},
            {
                "policy_id": 611,
                "subject_type": "problem",
                "subject_id": 101,
                "started_at": SA_TS,
                "now": SA_TS,
            },
        ),
        _call("GET", "/itsm/sla/trackers", {"items": [SA_TRACKER], "total": 1}),
        _call("GET", "/itsm/sla/trackers/621", {"item": SA_TRACKER}),
        _call(
            "POST",
            "/itsm/sla/trackers/621/pause",
            {
                "item": _tracker_response(
                    paused=True,
                    state="paused",
                    last_state="active",
                    paused_at="2026-12-26T09:00:00Z",
                    pause_reason="等待客户确认变更窗口",
                )
            },
            {"reason": "等待客户确认变更窗口", "status": "paused", "now": "2026-12-26T09:00:00Z"},
        ),
        _call(
            "POST",
            "/itsm/sla/trackers/621/resume",
            {"item": _tracker_response(paused=False, state="active", last_state="active")},
            {"now": "2026-12-26T10:00:00Z"},
        ),
        _call(
            "POST",
            "/itsm/sla/trackers/621/evaluate",
            {
                "item": _tracker_response(
                    consumed_percent=80.0,
                    escalated=True,
                    escalation_level=1,
                    new_escalations=[{"level": 1, "at_percent": 75.0}],
                )
            },
            {"now": "2026-12-26T11:00:00Z"},
        ),
    ),
    _api_fixture(
        "itsm_mvp",
        "improvement actions create/from-event/patch",
        _call(
            "POST",
            "/itsm/improvement-actions",
            {"item": SA_ACTION},
            {
                "title": "补充连接池容量巡检",
                "description": "复盘后补齐高峰容量基线巡检",
                "source_type": "problem",
                "source_ref": "PRB-2026-0101",
                "problem_id": 101,
                "owner": "alice",
                "priority": "high",
                "status": "open",
                "due_at": "2027-01-05T09:00:00Z",
            },
        ),
        _call(
            "POST",
            "/itsm/improvement-actions/from-event",
            {
                "item": _action_response(
                    source_type="post_review",
                    source_ref="CR-2026-0042",
                    title="补充连接池容量巡检",
                )
            },
            {
                "source_type": "post_review",
                "source_ref": "CR-2026-0042",
                "title": "补充连接池容量巡检",
                "description": "复盘后补齐高峰容量基线巡检",
                "owner": "alice",
                "priority": "medium",
                "due_at": "2027-01-05T09:00:00Z",
            },
        ),
        _call("GET", "/itsm/improvement-actions", {"items": [SA_ACTION], "total": 1}),
        _call("GET", "/itsm/improvement-actions/501", {"item": SA_ACTION}),
        _call(
            "PATCH",
            "/itsm/improvement-actions/501",
            {
                "item": _action_response(
                    owner="bob",
                    priority="critical",
                    status="in_progress",
                    due_at="2027-01-07T09:00:00Z",
                )
            },
            {"owner": "bob", "priority": "critical", "status": "in_progress", "due_at": "2027-01-07T09:00:00Z"},
        ),
    ),
    _api_fixture(
        "workflow",
        "definitions create/list/detail",
        _call(
            "POST",
            "/workflow/definitions",
            {"item": SA_WORKFLOW_DEFINITION},
            {
                "key": "knowledge_publish",
                "version": 1,
                "name": "知识文章发布审核",
                "description": "Stage A 知识发布双人复核编排",
                "stages": [SA_WORKFLOW_STAGE_SPEC],
            },
        ),
        _call("GET", "/workflow/definitions", {"items": [SA_WORKFLOW_DEFINITION], "total": 1}),
        _call("GET", "/workflow/definitions/knowledge_publish?version=1", {"item": SA_WORKFLOW_DEFINITION}),
    ),
    _api_fixture(
        "workflow",
        "instances create/list/detail",
        _call(
            "POST",
            "/workflow/instances",
            {"item": SA_WORKFLOW_INSTANCE},
            {
                "definition_key": "knowledge_publish",
                "business_type": "knowledge_publish",
                "business_id": 401,
                "title": "知识文章发布审核",
                "context": {"article_id": 401, "reviewer_role": "operator"},
                "idempotency_key": "stage-a-dto-instance-001",
            },
        ),
        _call(
            "GET",
            "/workflow/instances",
            {
                "items": [
                    {
                        key: value
                        for key, value in SA_WORKFLOW_INSTANCE.items()
                        if key not in {"stages", "decisions", "events"}
                    }
                ],
                "total": 1,
            },
        ),
        _call("GET", "/workflow/instances/301", {"item": SA_WORKFLOW_INSTANCE}),
    ),
    _api_fixture(
        "workflow",
        "decision and delegations",
        _call(
            "POST",
            "/workflow/instances/301/stages/editor_review/decisions",
            SA_WORKFLOW_DECISION_RESULT,
            {"decision": "approve", "comment": "同意发布", "evidence": {"article_id": 401, "reviewed": True}},
        ),
        _call(
            "POST",
            "/workflow/instances/301/delegate",
            {"item": SA_WORKFLOW_DELEGATION},
            {
                "delegate": "bob",
                "starts_at": "2026-12-26T00:00:00Z",
                "ends_at": "2027-01-02T00:00:00Z",
                "enabled": True,
                "reason": "休假期间委托审批",
            },
        ),
        _call(
            "POST",
            "/workflow/delegations",
            {"item": SA_WORKFLOW_DELEGATION},
            {
                "delegator": "alice",
                "delegate": "bob",
                "workflow_key": "knowledge_publish",
                "starts_at": "2026-12-26T00:00:00Z",
                "ends_at": "2027-01-02T00:00:00Z",
                "enabled": True,
                "reason": "休假期间委托审批",
            },
        ),
        _call("GET", "/workflow/delegations", {"items": [SA_WORKFLOW_DELEGATION], "total": 1}),
    ),
    _api_fixture(
        "notifications",
        "subscriptions create/list/update/delete",
        _call(
            "POST",
            "/notifications/subscriptions",
            SA_SUBSCRIPTION,
            {
                "username": "alice",
                "event_type": "alert.firing",
                "min_severity": "warning",
                "channels": ["inbox", "email"],
                "delivery_mode": "immediate",
                "enabled": True,
            },
        ),
        _call(
            "GET",
            "/notifications/subscriptions?username=alice",
            _notification_envelope(items=[SA_SUBSCRIPTION], total=1),
        ),
        _call(
            "PUT",
            "/notifications/subscriptions/701",
            _subscription(channels=["inbox"], delivery_mode="digest", enabled=False),
            {"channels": ["inbox"], "delivery_mode": "digest", "enabled": False},
        ),
        _call("DELETE", "/notifications/subscriptions/701", _notification_envelope(deleted=True, id=701)),
    ),
    _api_fixture(
        "notifications",
        "preferences and on-call CRUD",
        _call("GET", "/notifications/preferences", SA_PREFERENCE),
        _call(
            "PUT",
            "/notifications/preferences",
            SA_PREFERENCE,
            SA_PREFERENCES,
        ),
        _call("GET", "/notifications/on-call", _notification_envelope(items=[SA_ONCALL], total=1)),
        _call(
            "POST",
            "/notifications/on-call",
            SA_ONCALL,
            {
                "principal_username": "alice",
                "agent_username": "bob",
                "starts_at": "2026-12-26T00:00:00Z",
                "ends_at": "2027-01-02T00:00:00Z",
                "enabled": True,
            },
        ),
        _call(
            "PUT",
            "/notifications/on-call/721",
            _oncall(enabled=False),
            {"enabled": False},
        ),
        _call("DELETE", "/notifications/on-call/721", _notification_envelope(deleted=True, id=721)),
    ),
    _api_fixture(
        "notifications",
        "deliveries, attempts, digests and maintenance run",
        _call(
            "GET",
            "/notifications/deliveries?recipient=alice",
            _notification_envelope(items=[SA_DELIVERY], total=1, limit=100, offset=0),
        ),
        _call(
            "GET",
            "/notifications/deliveries/731/attempts",
            _notification_envelope(items=[SA_DELIVERY_ATTEMPT], total=1),
        ),
        _call(
            "GET",
            "/notifications/digests",
            _notification_envelope(items=[SA_NOTIFICATION_DIGEST], total=1, limit=100, offset=0),
        ),
        _call("POST", "/notifications/digests/run", SA_DIGEST_RUN, {"now": SA_TS}),
    ),
    _api_fixture(
        "domain_events",
        "outbox inspection and dead-letter redrive",
        _call("GET", "/domain-events/outbox", {"items": [SA_OUTBOX_EVENT], "total": 1, "limit": 50, "offset": 0}),
        _call(
            "GET",
            f"/domain-events/outbox/{SA_OUTBOX_EVENT['event_id']}",
            {
                "event": SA_OUTBOX_EVENT,
                "deliveries": [SA_EVENT_DELIVERY],
                "dead_letters": [SA_DEAD_LETTER],
                "consumer_offsets": [SA_CONSUMER_OFFSET],
            },
        ),
        _call(
            "GET",
            "/domain-events/dead-letters?resolution_status=open",
            {"items": [SA_DEAD_LETTER], "total": 1, "limit": 50, "offset": 0},
        ),
        _call("GET", "/domain-events/unknown", {"items": [], "total": 0, "limit": 50, "offset": 0}),
        _call(
            "POST",
            "/domain-events/dead-letters/821/redrive",
            {
                "dead_letter": {
                    **SA_DEAD_LETTER,
                    "resolution_status": "redriven",
                    "resolved_by": "admin",
                    "resolved_at": SA_TS,
                },
                "event": {**SA_OUTBOX_EVENT, "status": "pending", "attempts": 0, "next_attempt_at": SA_TS},
            },
            {"reason": "下游恢复后重投", "acknowledge_unknown": True, "resolution_note": "已核对幂等键"},
        ),
    ),
    _api_fixture(
        "master_data",
        "organization create/list/detail/patch",
        _call(
            "POST",
            "/master-data/organizations",
            SA_ORGANIZATION,
            {"code": "PAYMENTS", "name": "支付平台部", "owner": "alice", "description": "负责核心支付平台"},
        ),
        _call(
            "GET",
            "/master-data/organizations",
            {"items": [SA_ORGANIZATION], "total": 1, "page": 1, "page_size": 20},
        ),
        _call("GET", "/master-data/organizations/11", SA_ORGANIZATION),
        _call("PATCH", "/master-data/organizations/11", {**SA_ORGANIZATION, "owner": "bob"}, {"owner": "bob"}),
    ),
    _api_fixture(
        "master_data",
        "vendor create/list/detail/patch",
        _call(
            "POST",
            "/master-data/vendors",
            SA_VENDOR,
            {
                "code": "ACME-CLOUD",
                "name": "示例云服务供应商",
                "risk_level": "high",
                "contact_ref": "vendor://acme-cloud/esc",
                "description": "核心基础设施供应商",
            },
        ),
        _call("GET", "/master-data/vendors", {"items": [SA_VENDOR], "total": 1, "page": 1, "page_size": 20}),
        _call("GET", "/master-data/vendors/21", SA_VENDOR),
        _call("PATCH", "/master-data/vendors/21", {**SA_VENDOR, "risk_level": "critical"}, {"risk_level": "critical"}),
    ),
    _api_fixture(
        "master_data",
        "service catalog create/list/detail/patch",
        _call(
            "POST",
            "/master-data/service-catalog",
            SA_SERVICE,
            {
                "code": "PAY-CORE",
                "name": "核心支付网关",
                "description": "支付路由与渠道路由服务",
                "criticality": "critical",
                "owning_org_id": 11,
                "vendor_id": 21,
                "owner_username": "alice",
            },
        ),
        _call(
            "GET",
            "/master-data/service-catalog",
            {"items": [SA_SERVICE], "total": 1, "page": 1, "page_size": 20},
        ),
        _call("GET", "/master-data/service-catalog/31", SA_SERVICE),
        _call(
            "PATCH",
            "/master-data/service-catalog/31",
            {**SA_SERVICE, "owner_username": "bob"},
            {"owner_username": "bob"},
        ),
    ),
)


def _form(
    module: str,
    method: str,
    path: str,
    response: dict[str, Any],
    body: Any = ...,
    *,
    required: tuple[str, ...] = (),
    content_type: str = "application/json",
) -> dict[str, Any]:
    fixture = {
        "module": f"frontend/src/{module}",
        "method": method,
        "path": path,
        "response": response,
        "required": list(required),
        "content_type": content_type,
    }
    if body is not ...:
        fixture["body"] = body
    return fixture


USER_OUT = {
    "id": 2,
    "username": "operator",
    "full_name": "运维操作员",
    "email": "operator@example.test",
    "role": "operator",
    "is_active": True,
    "created_at": TIMESTAMP,
    "last_login_at": None,
}
ALERT_RULE_OUT = {
    "id": 3,
    "name": "CPU 高水位",
    "metric": "cpu_usage",
    "operator": ">",
    "threshold": 90,
    "severity": "critical",
    "target_group": "ALL",
    "denoise_window_seconds": 0,
    "for_seconds": 60,
    "notify_on_resolve": True,
    "enabled": True,
    "channel_ids": [1],
}
CHANNEL_OUT = {
    "id": 1,
    "name": "运维 webhook",
    "channel_type": "webhook",
    "config": {"webhook_url": "https://ops.example.test/hook", "secret": "masked"},
    "enabled": True,
}
PAM_GRANT_OUT = {
    "id": 9,
    "request_no": "JIT-20261224-09",
    "asset_id": 2,
    "operation": "ssh.connect",
    "reason": "发布故障排查",
    "status": "pending",
    "expires_at": None,
}


VUE_FORM_FIXTURES: list[dict[str, Any]] = [
    _form(
        "components/ChangePasswordModal.vue",
        "POST",
        "/auth/change-password",
        {"status": "ok"},
        {"old_password": "old-secret", "new_password": "NewPass-123!"},
        required=("status",),
    ),
    _form(
        "components/cmdb/LegacyEnvAssetsPanel.vue",
        "POST",
        "/release-audit/assets",
        {
            "item": {
                "id": 4,
                "category": "middleware",
                "service_name": "PAY",
                "item_key": "pool.size",
                "item_value": "32",
                "status": "healthy",
                "release_date": "2026-12-25",
            }
        },
        {
            "category": "middleware",
            "service_name": "PAY",
            "release_date": "2026-12-25",
            "item_key": "pool.size",
            "item_value": "32",
            "status": "healthy",
        },
        required=("item.id", "item.item_key", "item.item_value"),
    ),
    _form(
        "components/cmdb/LegacyEnvAssetsPanel.vue",
        "DELETE",
        "/release-audit/assets/4",
        {"deleted": True},
        required=("deleted",),
    ),
    _form(
        "components/modals/ChannelModal.vue",
        "PUT",
        "/alerts/channels/1",
        CHANNEL_OUT,
        {"name": "运维 webhook", "config": CHANNEL_OUT["config"], "enabled": True},
        required=("id", "name", "config", "enabled"),
    ),
    _form(
        "components/modals/ChannelModal.vue",
        "POST",
        "/alerts/channels",
        CHANNEL_OUT,
        {"name": "运维 webhook", "channel_type": "webhook", "config": CHANNEL_OUT["config"], "enabled": True},
        required=("id", "name", "channel_type", "config", "enabled"),
    ),
    _form(
        "components/modals/ResetPasswordModal.vue",
        "POST",
        "/users/2/reset-password",
        {"status": "ok"},
        {"new_password": "NewPass-123!"},
        required=("status",),
    ),
    _form(
        "components/modals/RuleModal.vue",
        "PUT",
        "/alerts/rules/3",
        ALERT_RULE_OUT,
        {
            "name": "CPU 高水位",
            "metric": "cpu_usage",
            "operator": ">",
            "threshold": 90,
            "severity": "critical",
            "target_group": "ALL",
            "denoise_window_seconds": 0,
            "for_seconds": 60,
            "notify_on_resolve": True,
            "channel_ids": [1],
        },
        required=("id", "name", "channel_ids"),
    ),
    _form(
        "components/modals/RuleModal.vue",
        "POST",
        "/alerts/rules",
        ALERT_RULE_OUT,
        {
            "name": "CPU 高水位",
            "metric": "cpu_usage",
            "operator": ">",
            "threshold": 90,
            "severity": "critical",
            "target_group": "ALL",
            "denoise_window_seconds": 0,
            "for_seconds": 60,
            "notify_on_resolve": True,
            "channel_ids": [1],
        },
        required=("id", "name", "channel_ids"),
    ),
    _form(
        "components/modals/UserModal.vue",
        "POST",
        "/users",
        USER_OUT,
        {
            "username": "operator",
            "password": "NewPass-123!",
            "full_name": "运维操作员",
            "email": "operator@example.test",
            "role": "operator",
        },
        required=("id", "username", "role", "is_active"),
    ),
    _form(
        "components/release/AiReleaseAuditPanel.vue",
        "POST",
        "/release-audit/audit",
        {"run": {"id": 6, "verdict": "PASS", "summary": "审核通过", "status": "completed"}},
        {
            "service_name": "PAY",
            "release_date": "2026-12-25",
            "pipeline_id": None,
            "deploy_doc": "# 部署文档",
            "param_doc": "# 参数文档",
        },
        required=("run.id", "run.verdict"),
    ),
    _form(
        "components/release/legacy/LegacyReleaseBatchDeployPanel.vue",
        "POST",
        "/release-audit/batch-deployments",
        {"run": {"id": 7, "status": "running", "total_hosts": 1}},
        {
            "application": "PAY",
            "release_date": "2026-12-25",
            "version": "2026.12.25",
            "image_digest": "sha256:" + "a" * 64,
            "environment": "production",
            "asset_ids": [2],
            "hostnames": [],
            "note": "生产批量部署",
        },
        required=("run.id", "run.status", "run.total_hosts"),
    ),
    _form(
        "components/release/legacy/LegacyReleasePipelinesPanel.vue",
        "POST",
        "/release-audit/pipelines",
        {
            "item": {
                "id": 8,
                "service_name": "PAY",
                "release_date": "2026-12-25",
                "branch": "release/2026.12.25",
                "author": "alice",
                "commit_msg": "升级支付路由",
            }
        },
        {
            "service_name": "PAY",
            "release_date": "2026-12-25",
            "branch": "release/2026.12.25",
            "author": "alice",
            "commit_msg": "升级支付路由",
            "git_diff": "diff --git a/app b/app",
        },
        required=("item.id", "item.service_name", "item.release_date"),
    ),
    _form(
        "components/release/ReleaseKnowledgePanel.vue",
        "POST",
        "/release-audit/knowledge",
        {"item": {"id": 9, "title": "连接池规范", "category": "参数规范", "content": "连接池必须设上限"}},
        {"title": "连接池规范", "category": "参数规范", "content": "连接池必须设上限"},
        required=("item.id", "item.title", "item.content"),
    ),
    _form(
        "components/release/ReleaseKnowledgePanel.vue",
        "DELETE",
        "/release-audit/knowledge/9",
        {"deleted": True},
        required=("deleted",),
    ),
    _form(
        "components/release/StandardPipelinesPanel.vue",
        "POST",
        "/release-audit/standard-pipelines/5/deploy",
        {"run": {"id": 10, "status": "running"}},
        {
            "application": "PAY",
            "release_date": "2026-12-25",
            "version": "2026.12.25",
            "image_digest": "sha256:" + "b" * 64,
            "note": "",
        },
        required=("run.id", "run.status"),
    ),
    _form(
        "components/release/StandardPipelinesPanel.vue",
        "POST",
        "/release-audit/approvals",
        {"item": {"id": 11, "status": "pending"}},
        {
            "application": "PAY",
            "release_date": "2026-12-25",
            "title": "核心支付投产审批",
            "document_content": "# 投产步骤与回退方案",
        },
        required=("item.id", "item.status"),
    ),
    _form(
        "components/release/StandardPipelinesPanel.vue",
        "POST",
        "/release-audit/approvals/11/review",
        {"item": {"id": 11, "status": "approved", "reviewer": "admin"}},
        {"decision": "approved", "comment": "同意投产"},
        required=("item.id", "item.status"),
    ),
    _form(
        "components/ssh/SshJitModal.vue",
        "POST",
        "/pam/grants",
        {"item": PAM_GRANT_OUT},
        {
            "asset_id": 2,
            "asset_name": "pay-db",
            "operation": "ssh.connect",
            "reason": "发布故障排查",
            "duration_minutes": 30,
            "high_risk": True,
        },
        required=("item.id", "item.request_no", "item.status"),
    ),
    _form(
        "components/ssh/SshJitModal.vue",
        "POST",
        "/pam/grants/9/approve",
        {"item": {**PAM_GRANT_OUT, "status": "active", "expires_at": "2026-12-24T12:00:00Z"}},
        {"comment": "同意"},
        required=("item.id", "item.status", "item.expires_at"),
    ),
    _form(
        "components/ssh/SshJitModal.vue",
        "POST",
        "/pam/grants/9/reject",
        {"item": {**PAM_GRANT_OUT, "status": "rejected"}},
        {"comment": "驳回"},
        required=("item.id", "item.status"),
    ),
    _form(
        "components/ssh/SshJitModal.vue",
        "POST",
        "/pam/grants/9/revoke",
        {"item": {**PAM_GRANT_OUT, "status": "revoked"}},
        {"reason": "排障完成"},
        required=("item.id", "item.status"),
    ),
    _form(
        "components/ssh/SshSftpDrawer.vue",
        "POST",
        "/ssh/2/sftp/upload",
        {"name": "notes.txt", "path": "/safe/notes.txt", "size": 4},
        {"path": "/safe", "file": "Zml4dHVyZQ=="},
        required=("name", "path", "size"),
        content_type="multipart/form-data",
    ),
    _form(
        "views/AlertsView.vue",
        "POST",
        "/alerts/events/4/ack",
        {"status": "acknowledged"},
        {},
        required=("status",),
    ),
    _form(
        "views/AlertsView.vue",
        "POST",
        "/alerts/events/4/resolve",
        {"status": "resolved"},
        {},
        required=("status",),
    ),
    _form(
        "views/AlertsView.vue",
        "POST",
        "/alerts/evaluate",
        {"triggered_count": 1, "skipped_rules": []},
        {},
        required=("triggered_count", "skipped_rules"),
    ),
    _form(
        "views/AlertsView.vue",
        "PUT",
        "/alerts/rules/3",
        {**ALERT_RULE_OUT, "enabled": False},
        {"enabled": False},
        required=("id", "enabled"),
    ),
    _form(
        "views/AlertsView.vue",
        "POST",
        "/alerts/rules/3/silence",
        ALERT_RULE_OUT,
        {"minutes": 30},
        required=("id", "name"),
    ),
    _form("views/AlertsView.vue", "DELETE", "/alerts/rules/3", {"status": "deleted"}, required=("status",)),
    _form(
        "views/AlertsView.vue",
        "POST",
        "/alerts/channels/1/test",
        {"ok": True, "detail": "测试通知已发送"},
        {},
        required=("ok", "detail"),
    ),
    _form("views/AlertsView.vue", "DELETE", "/alerts/channels/1", {"status": "deleted"}, required=("status",)),
    _form(
        "views/BatchView.vue",
        "POST",
        "/batch/jobs",
        {"id": 12, "status": "pending", "runner": "async_pool"},
        {
            "name": "批量命令下发",
            "execution_type": "command",
            "command": "uptime",
            "target_asset_ids": [2],
            "confirm": False,
        },
        required=("id", "status"),
    ),
    _form(
        "views/BatchView.vue",
        "POST",
        "/batch/jobs",
        {"id": 13, "status": "pending", "runner": "async_pool"},
        {
            "name": "批量命令下发",
            "execution_type": "command",
            "command": "uptime",
            "target_asset_ids": [2],
            "confirm": True,
            "change_ticket": "CR-7",
        },
        required=("id", "status"),
    ),
    _form(
        "views/BatchView.vue",
        "POST",
        "/batch/jobs",
        {"id": 14, "status": "pending", "runner": "async_pool"},
        {
            "name": "批量命令下发",
            "execution_type": "command",
            "command": "uptime",
            "target_asset_ids": [2],
            "confirm": True,
            "dual_control_token": "dual-token",
        },
        required=("id", "status"),
    ),
    _form(
        "views/ObservabilityView.vue",
        "POST",
        "/observability/logs",
        {"id": 15, "hostname": "pay-db", "service": "payment", "level": "INFO", "message": "fixture log"},
        {"hostname": "pay-db", "service": "payment", "level": "INFO", "message": "fixture log"},
        required=("id", "hostname", "service", "level", "message"),
    ),
    _form(
        "views/ReleaseSettingsView.vue",
        "POST",
        "/release-audit/settings",
        {
            "settings": {
                "llm_mode": "mock",
                "llm_base_url": "https://llm.example.test/v1",
                "llm_model": "ops-auditor",
                "llm_temperature": "0.1",
                "llm_timeout": "30",
                "llm_max_steps": "6",
                "llm_api_key_set": True,
            }
        },
        {
            "llm_mode": "mock",
            "llm_base_url": "https://llm.example.test/v1",
            "llm_model": "ops-auditor",
            "llm_temperature": "0.1",
            "llm_timeout": "30",
            "llm_max_steps": "6",
            "llm_api_key": "fixture-secret",
        },
        required=("settings.llm_mode", "settings.llm_model", "settings.llm_api_key_set"),
    ),
    _form(
        "views/UsersView.vue",
        "PUT",
        "/users/2",
        {**USER_OUT, "role": "admin"},
        {"role": "admin"},
        required=("id", "username", "role"),
    ),
    _form(
        "views/UsersView.vue",
        "PUT",
        "/users/2",
        {**USER_OUT, "is_active": False},
        {"is_active": False},
        required=("id", "username", "is_active"),
    ),
]


NODE_HARNESS = r"""
const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')
const ts = require(process.argv[3])

const fixtures = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))
let activeApi
const moduleCache = new Map()
const storage = new Map()
const localStorage = {
  getItem: (key) => storage.has(key) ? storage.get(key) : null,
  setItem: (key, value) => { storage.set(key, String(value)) },
  removeItem: (key) => { storage.delete(key) },
}
const context = vm.createContext({ console, window: { localStorage }, localStorage, URLSearchParams })

class ApiError extends Error {
  constructor(message, status = 0) {
    super(message)
    this.status = status
  }
}

function loadModule(filename) {
  const resolved = path.resolve(filename)
  if (moduleCache.has(resolved)) return moduleCache.get(resolved).exports
  const source = fs.readFileSync(resolved, 'utf8')
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
    fileName: resolved,
  }).outputText
  const module = { exports: {} }
  moduleCache.set(resolved, module)
  const requireMock = (id) => {
    if (id === '@/api/client') return { api: activeApi, ApiError }
    if (id.startsWith('@/api/')) {
      const target = path.resolve(process.cwd(), 'src', 'api', id.slice('@/api/'.length) + '.ts')
      return fs.existsSync(target) ? loadModule(target) : {}
    }
    if (id.startsWith('.')) {
      let target = path.resolve(path.dirname(resolved), id)
      if (!path.extname(target)) target += '.ts'
      return loadModule(target)
    }
    return require(id)
  }
  const wrapper = `(function(require,exports,module){\n${output}\n})`
  vm.runInContext(wrapper, context, { filename: resolved })(requireMock, module.exports, module)
  return module.exports
}

function normalized(value) {
  if (value === undefined) return null
  return JSON.parse(JSON.stringify(value))
}

function assertSubset(actual, expected, location = 'result') {
  if (expected === null || typeof expected !== 'object') {
    assert.deepStrictEqual(normalized(actual), expected, location)
    return
  }
  if (Array.isArray(expected)) {
    assert.ok(Array.isArray(actual), `${location} must be an array`)
    assert.strictEqual(actual.length, expected.length, `${location} must be non-empty and match fixture length`)
    expected.forEach((item, index) => assertSubset(actual[index], item, `${location}[${index}]`))
    return
  }
  assert.ok(actual && typeof actual === 'object' && !Array.isArray(actual), `${location} must be an object`)
  for (const [key, value] of Object.entries(expected)) {
    assert.ok(Object.prototype.hasOwnProperty.call(actual, key), `${location}.${key} is missing`)
    assertSubset(actual[key], value, `${location}.${key}`)
  }
}

async function run() {
const failures = []
let passed = 0
for (const fixture of fixtures) {
  const transportErrors = []
  const used = new Set()
  const invoke = (method, args) => {
    const requestPath = args[0]
    const expectedMethod = method === 'DOWNLOAD' ? 'GET' : method
    const index = fixture.calls.findIndex(
      (call, idx) => !used.has(idx) && call.method === expectedMethod && call.path === requestPath,
    )
    if (index < 0) {
      const error = new assert.AssertionError({ message: `unexpected ${method} ${requestPath}` })
      transportErrors.push(error.message)
      throw error
    }
    used.add(index)
    const call = fixture.calls[index]
    try {
      if (method === 'GET' || method === 'DELETE') {
        // options is the second argument; there is no JSON request body.
      } else if (method === 'DOWNLOAD') {
        assert.deepStrictEqual(args[1], call.filename, 'download filename')
      } else {
        assert.deepStrictEqual(normalized(args[1]), call.body, `${method} ${requestPath} body`)
      }
    } catch (error) {
      transportErrors.push(error.message)
      throw error
    }
    return Promise.resolve(JSON.parse(JSON.stringify(call.response === undefined ? null : call.response)))
  }
  const api = {
    get: (...args) => invoke('GET', args),
    post: (...args) => invoke('POST', args),
    put: (...args) => invoke('PUT', args),
    patch: (...args) => invoke('PATCH', args),
    del: (...args) => invoke('DELETE', args),
    postFormData: (...args) => invoke('POST', args),
    download: (...args) => invoke('DOWNLOAD', args),
  }
  try {
    moduleCache.clear()
    activeApi = api
    const loaded = loadModule(fixture.module)
    assert.strictEqual(typeof loaded[fixture.function], 'function', `${fixture.function} export`)
    const result = await loaded[fixture.function](...fixture.args)
    assert.deepStrictEqual(transportErrors, [], 'transport errors must not be swallowed by an adapter fallback')
    assert.strictEqual(used.size, fixture.calls.length, 'all fixture transports must be called exactly once')
    if (fixture.subset) assertSubset(result, fixture.expected)
    else assert.deepStrictEqual(normalized(result), fixture.expected)
    passed += 1
  } catch (error) {
    failures.push(`${fixture.function} (${fixture.module}): ${error.stack || error}`)
  }
}
console.log(JSON.stringify({ passed, failed: failures.length, failures }))
}

run().catch((error) => {
  console.error(error.stack || error)
  process.exitCode = 1
})
"""


def _adapter_definitions() -> dict[str, str]:
    """Locate exported functions, including after the domain-module split."""
    definitions: dict[str, str] = {}
    for file_path in sorted(API_DIR.rglob("*.ts")):
        source = file_path.read_text(encoding="utf-8")
        if (
            file_path.name not in {"itsm.ts", *STAGE_A_ADAPTER_MODULES}
            and not any(marker in source for marker in DOMAIN_MARKERS)
        ):
            continue
        for match in re.finditer(r"export\s+(?:async\s+)?function\s+(\w+)\s*\(", source):
            name = match.group(1)
            previous = definitions.get(name)
            if previous is not None and previous != file_path.as_posix():
                # During A-74 migration the unused legacy facade can coexist
                # with the authoritative domain module. Execute the new module
                # without dropping any finding from the route scanner.
                if file_path.name == "round3Subsystems.ts":
                    continue
                assert Path(previous).name == "round3Subsystems.ts", f"duplicate adapter export {name}"
            definitions[name] = file_path.as_posix()
    return definitions


def _covered_adapter_functions() -> set[str]:
    definitions = _adapter_definitions()
    covered: set[str] = set()
    for name, module in definitions.items():
        source = Path(module).read_text(encoding="utf-8")
        if re.search(rf"export\s+async\s+function\s+{re.escape(name)}\s*\(", source):
            covered.add(name)
        elif name.startswith("mapBackend"):
            covered.add(name)
    return covered


def _with_modules(tmp_path: Path) -> list[dict[str, Any]]:
    definitions = _adapter_definitions()
    fixtures = copy.deepcopy(ADAPTER_FIXTURES)
    for fixture in fixtures:
        function = fixture["function"]
        assert function in definitions, f"missing TypeScript adapter export: {function}"
        fixture["module"] = definitions[function]
    return fixtures


def test_all_domain_mutating_and_non_crud_adapters_have_request_response_fixtures():
    covered = _covered_adapter_functions()
    fixture_names = [fixture["function"] for fixture in ADAPTER_FIXTURES]
    assert len(fixture_names) == len(set(fixture_names)), "duplicate adapter fixture"
    assert set(fixture_names) == covered, {
        "missing": sorted(covered - set(fixture_names)),
        "stale": sorted(set(fixture_names) - covered),
    }
    for fixture in ADAPTER_FIXTURES:
        assert "expected" in fixture
        assert fixture["calls"] or fixture["function"].startswith("mapBackend")
        for call in fixture["calls"]:
            assert "response" in call, (fixture["function"], call)


def _operation_for(document: dict[str, Any], method: str, relative_path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    concrete_path = f"/api/v1{relative_path.split('?', 1)[0]}"
    for path, operations in document["paths"].items():
        pattern = "^" + re.sub(r"\{[^{}/]+\}", r"[^/]+", path) + "$"
        if re.match(pattern, concrete_path) and method.lower() in operations:
            return operations[method.lower()], document.get("components", {})
    raise AssertionError(f"no resolved OpenAPI operation for {method} {concrete_path}")


def _resolve_ref(schema: dict[str, Any], components: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if not ref:
        return schema
    assert ref.startswith("#/components/schemas/"), ref
    name = ref.rsplit("/", 1)[-1]
    return components["schemas"][name]


def _validate_json(value: Any, schema: dict[str, Any], components: dict[str, Any], location: str = "body") -> None:
    schema = _resolve_ref(schema, components)
    if "allOf" in schema:
        for part in schema["allOf"]:
            _validate_json(value, part, components, location)
        return
    for union_key in ("anyOf", "oneOf"):
        if union_key in schema:
            errors = []
            for part in schema[union_key]:
                try:
                    _validate_json(value, part, components, location)
                    return
                except AssertionError as exc:
                    errors.append(str(exc))
            raise AssertionError(f"{location} does not match {union_key}: {errors}")
    if "enum" in schema:
        assert value in schema["enum"], f"{location}: {value!r} not in {schema['enum']}"
    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        assert any(_json_type_matches(value, item) for item in expected_type), (location, value, expected_type)
    elif expected_type:
        assert _json_type_matches(value, expected_type), (
            f"{location}: expected {expected_type}, got {type(value).__name__}"
        )
    if expected_type == "object" or "properties" in schema:
        assert isinstance(value, dict), f"{location}: expected object"
        for required in schema.get("required", []):
            assert required in value, f"{location}.{required} is required"
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extras = sorted(set(value) - set(properties))
            assert not extras, f"{location}: unknown fields {extras}"
        for key, item in value.items():
            if key in properties:
                _validate_json(item, properties[key], components, f"{location}.{key}")
    if expected_type == "array" or "items" in schema:
        assert isinstance(value, list), f"{location}: expected array"
        for index, item in enumerate(value):
            _validate_json(item, schema.get("items", {}), components, f"{location}[{index}]")


def _json_type_matches(value: Any, expected: str) -> bool:
    return {
        "object": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list),
        "string": lambda: isinstance(value, str),
        "integer": lambda: isinstance(value, int) and not isinstance(value, bool),
        "number": lambda: isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": lambda: isinstance(value, bool),
        "null": lambda: value is None,
    }.get(expected, lambda: True)()


def _host_for_path(path: str) -> str:
    # D-89: all ITSM writes and the new Stage A surfaces are owned by itsm_hub.
    # release-audit retains only its release/compliance domain.
    if path.startswith(("/itsm/", "/workflow/", "/notifications/", "/domain-events/", "/master-data/")):
        return "itsm_hub"
    if path.startswith(("/compliance/", "/release-audit/")):
        return "release_audit_hub"
    if path.startswith(("/obs-collab/", "/alerts/", "/observability/")):
        return "obs_collab"
    if path.startswith(("/users", "/auth/")):
        return "aam_portal"
    return "infra_ops"


@pytest.fixture(scope="module")
def openapi_documents(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    return _load_host_openapi_documents(tmp_path_factory.mktemp("frontend_dto_contract"))


def _validate_request_fixture(call: dict[str, Any], documents: dict[str, dict[str, Any]], label: str) -> bool:
    if call["method"] not in MUTATING_METHODS:
        return False
    operation, components = _operation_for(documents[_host_for_path(call["path"])], call["method"], call["path"])
    request_body = operation.get("requestBody", {})
    content_type = call.get("content_type", "application/json")
    content = request_body.get("content", {}).get(content_type)
    if "body" not in call:
        assert not request_body.get("required"), (label, call["path"], "request body required")
        return False
    if not content:
        # FastAPI operations without a request model ignore an empty JSON
        # object. A non-empty payload is not part of their contract.
        assert call["body"] in ({}, None), (label, call["method"], call["path"], "no request body schema")
        return True
    assert "schema" in content, (label, call["method"], call["path"], content_type)
    _validate_json(call["body"], content["schema"], components)
    return True


def _validate_documented_response(call: dict[str, Any], documents: dict[str, dict[str, Any]]) -> bool:
    if call["method"] == "DOWNLOAD":
        return False
    operation, components = _operation_for(documents[_host_for_path(call["path"])], call["method"], call["path"])
    for status in ("200", "201", "default"):
        content = operation.get("responses", {}).get(status, {}).get("content", {}).get("application/json", {})
        if "schema" in content:
            _validate_json(call["response"], content["schema"], components, "response")
            return True
    return False


def test_request_fixtures_match_resolved_openapi_schemas(openapi_documents):
    checked = 0
    for fixture in ADAPTER_FIXTURES:
        for call in fixture["calls"]:
            checked += _validate_request_fixture(call, openapi_documents, fixture["function"])
    for call in VUE_FORM_FIXTURES:
        checked += _validate_request_fixture(call, openapi_documents, call["module"])
    assert checked >= 45, "mutating request fixture coverage unexpectedly shrank"


def test_response_fixtures_match_documented_openapi_schemas(openapi_documents):
    checked = 0
    for fixture in ADAPTER_FIXTURES:
        for call in fixture["calls"]:
            checked += _validate_documented_response(call, openapi_documents)
    for call in VUE_FORM_FIXTURES:
        checked += _validate_documented_response(call, openapi_documents)
    assert checked >= 5, "response schema coverage unexpectedly shrank"


def test_stage_a_api_fixtures_cover_itsm_workflow_notification_events_and_master_data(openapi_documents):
    labels = [fixture["label"] for fixture in STAGE_A_API_FIXTURES]
    assert len(labels) == len(set(labels)), "duplicate Stage A fixture label"
    assert {fixture["domain"] for fixture in STAGE_A_API_FIXTURES} == {
        "itsm_mvp",
        "workflow",
        "notifications",
        "domain_events",
        "master_data",
    }
    request_checked = 0
    response_checked = 0
    seen_mutations: set[tuple[str, str]] = set()
    total_calls = 0
    for fixture in STAGE_A_API_FIXTURES:
        assert fixture["label"].strip() and fixture["calls"]
        for call in fixture["calls"]:
            total_calls += 1
            label = f"{fixture['domain']}:{fixture['label']}"
            assert call["response"] is not None, (label, call["path"])
            if _validate_request_fixture(call, openapi_documents, label):
                request_checked += 1
            if call["method"] in MUTATING_METHODS:
                seen_mutations.add((call["method"], call["path"]))
            response_checked += int(_validate_documented_response(call, openapi_documents))
    assert request_checked >= 37, "Stage A request DTO fixture coverage unexpectedly shrank"
    assert response_checked == total_calls, "every Stage A response fixture must hit a documented JSON schema"
    for method, path in (
        ("POST", "/itsm/problems"),
        ("POST", "/itsm/problems/101/transition"),
        ("POST", "/itsm/problems/101/reopen"),
        ("POST", "/itsm/problems/101/incidents"),
        ("POST", "/itsm/problems/101/change-reference"),
        ("POST", "/itsm/known-errors/301/submit-review"),
        ("POST", "/itsm/knowledge/401/submit-review"),
        ("POST", "/itsm/sla/trackers/621/evaluate"),
        ("POST", "/workflow/definitions"),
        ("POST", "/workflow/instances/301/stages/editor_review/decisions"),
        ("POST", "/notifications/subscriptions"),
        ("PUT", "/notifications/preferences"),
        ("POST", "/notifications/digests/run"),
        ("POST", "/domain-events/dead-letters/821/redrive"),
        ("POST", "/master-data/organizations"),
        ("PATCH", "/master-data/service-catalog/31"),
    ):
        assert (method, path) in seen_mutations, (method, path)


def test_stage_a_adapter_module_names_are_registered_for_future_antigravity_delivery():
    # Presence is intentionally not required yet: antigravity delivers these files.
    # If any appears, _adapter_definitions includes it and the executable adapter
    # coverage gate requires per-export request/response fixtures without relaxation.
    assert STAGE_A_ADAPTER_MODULES == {
        "itsmPortal.ts",
        "workflowCenter.ts",
        "notificationCenter.ts",
        "aamIga.ts",
    }
    pending = sorted(name for name in STAGE_A_ADAPTER_MODULES if not (API_DIR / name).is_file())
    if pending:
        assert all(not (API_DIR / name).exists() for name in pending)


def test_every_direct_vue_mutating_form_has_request_and_response_fixtures():
    actual = {
        (finding.method, finding.path)
        for finding in scan_repository().findings
        if finding.module.endswith(".vue") and finding.method in MUTATING_METHODS
    }
    expected = {
        (
            fixture["method"],
            canonicalize_path(re.sub(r"(?<=/)\d+(?=/|$)", "{param}", f"/api/v1{fixture['path']}")),
        )
        for fixture in VUE_FORM_FIXTURES
    }
    assert expected == actual, {"missing": sorted(actual - expected), "stale": sorted(expected - actual)}
    for fixture in VUE_FORM_FIXTURES:
        assert fixture["response"], fixture
        for dotted_key in fixture["required"]:
            value = fixture["response"]
            for key in dotted_key.split("."):
                assert isinstance(value, dict) and key in value, (fixture["module"], dotted_key)
                value = value[key]


def test_vue_form_request_fields_are_present_in_the_real_component():
    missing: list[tuple[str, str]] = []
    for fixture in VUE_FORM_FIXTURES:
        body = fixture.get("body")
        if not isinstance(body, dict):
            continue
        source = (ROOT / fixture["module"]).read_text(encoding="utf-8")
        for field in body:
            if fixture["content_type"] == "multipart/form-data":
                if f"form.append('{field}'" not in source:
                    missing.append((fixture["module"], field))
            elif not re.search(
                rf"(?:[\"']?{re.escape(field)}[\"']?\s*:|\b{re.escape(field)}\s*[,}}=])",
                source,
            ):
                missing.append((fixture["module"], field))
    assert not missing, f"frontend request DTO fields missing from real forms: {missing}"


def test_real_typescript_adapters_map_request_response_fixtures(tmp_path):
    node = shutil.which("node")
    assert node is not None, "Node.js is required for executable TypeScript DTO fixtures"
    assert (FRONTEND_DIR / "node_modules" / "typescript" / "package.json").is_file()
    fixtures = _with_modules(tmp_path)
    fixture_path = tmp_path / "adapter-fixtures.json"
    fixture_path.write_text(json.dumps(fixtures, ensure_ascii=False), encoding="utf-8")
    harness_path = tmp_path / "adapter-harness.cjs"
    harness_path.write_text(NODE_HARNESS, encoding="utf-8")
    completed = subprocess.run(
        [
            node,
            str(harness_path),
            str(fixture_path),
            str(FRONTEND_DIR / "node_modules" / "typescript"),
        ],
        cwd=FRONTEND_DIR,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    assert result["failed"] == 0, "\n\n".join(result["failures"])
    assert result["passed"] == len(fixtures)
