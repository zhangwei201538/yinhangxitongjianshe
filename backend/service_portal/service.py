"""Business logic for the D-36 portal, CMDB extensions, and shared helpers.

All timestamps are stored as naive UTC datetime values. API output is serialized with an
explicit ``Z`` suffix through ``utc_iso_z``.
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
from backend.services.audit_service import GENESIS_HASH, record_audit
from backend.services.cmdb_topology import canonical_tier, normalize_node_type

logger = logging.getLogger(__name__)

TIER_ORDER = {"A": 3, "B": 2, "C": 1}
TIER_LABELS = {
    "A": "核心系统（A 类）",
    "B": "重要系统（B 类）",
    "C": "一般系统（C 类）",
}
TIER_SLA_TARGETS = {"A": 99.99, "B": 99.9, "C": 99.5}
HEALTH_LABELS = {
    "green": "绿色（运行正常）",
    "yellow": "黄色（需要关注）",
    "red": "红色（重大影响）",
    "unknown": "未知（暂无观测对象）",
}
SLA_WINDOW_DAYS = 30
SLA_UNCONFIGURED_REASON = "当前仅接入 CMDB、事件与告警数据，未采集可用率时序，SLA 实际值与达标率保持 null。"

MAINTENANCE_TYPES = ("planned_downtime", "planned_maintenance", "emergency_maintenance")
IMPACT_LEVELS = ("low", "medium", "high", "critical")
REQUEST_TYPES = ("environment", "permission", "release_window")
REQUEST_TYPE_LABELS = {
    "environment": "环境申请",
    "permission": "权限申请",
    "release_window": "发布窗口申请",
}
REQUEST_PRIORITIES = ("low", "medium", "high")
REQUEST_STATUSES = ("pending", "in_progress", "completed", "rejected")
NODE_STATUSES = ("pending", "in_progress", "completed", "rejected")
REQUEST_NO_PREFIXES = {"environment": "ENV", "permission": "PERM", "release_window": "RELW"}

# (node_key, sequence, name, description) for each catalog type.
PROGRESS_PLANS: dict[str, list[tuple[str, int, str, str]]] = {
    "environment": [
        ("submitted", 1, "提交申请", "申请人提交环境申请，系统生成审计链。"),
        ("triage", 2, "服务台受理", "核验申请范围、环境用途与业务理由。"),
        ("provision", 3, "环境交付与验证", "按批复配置交付环境并完成可用性验证。"),
        ("confirm", 4, "申请人验收归档", "申请人确认交付结果并完成归档。"),
    ],
    "permission": [
        ("submitted", 1, "提交申请", "申请人提交权限申请，系统生成审计链。"),
        ("triage", 2, "权限合规审核", "核验最小权限、环境范围与有效期。"),
        ("grant", 3, "权限开通", "按批复范围开通权限并登记结果。"),
        ("confirm", 4, "申请人验收归档", "申请人确认权限可用并完成归档。"),
    ],
    "release_window": [
        ("submitted", 1, "提交申请", "申请人提交发布窗口申请，系统生成审计链。"),
        ("triage", 2, "窗口冲突与变更审核", "核验发布窗口、封网窗口与变更依赖。"),
        ("reserve", 3, "发布窗口预留", "为审批通过的发布计划预留窗口。"),
        ("confirm", 4, "申请人验收归档", "申请人确认窗口预留结果并完成归档。"),
    ],
}

NODE_ACTIONS: dict[str, tuple[str, ...]] = {
    "pending": ("start", "reject"),
    "in_progress": ("complete", "reject"),
    "completed": (),
    "rejected": (),
}

# Change requests that are still in flight after CAB approval. Approved-but-not-started
# and pending_cab requests are not "in progress" yet.
IN_PROGRESS_CHANGE_STATUSES = ("executing", "pvt_pending")
OPEN_ALERT_STATUSES = ("firing", "acknowledged")
OPEN_INCIDENT_STATUSES = ("open", "investigating")


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        from datetime import UTC

        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _loads_json(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _clean_text(value: Optional[str], limit: int = 2000) -> str:
    return redact_sensitive_text(str(value or "")).strip()[:limit]


def _client_ip(request: Any) -> str:
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "127.0.0.1")


def _health_label(health: str) -> str:
    return HEALTH_LABELS.get(health, HEALTH_LABELS["unknown"])


# ---------------------------------------------------------------------------
# Public status page
# ---------------------------------------------------------------------------


def _sla_block(tier: Optional[str]) -> dict[str, Any]:
    target = TIER_SLA_TARGETS.get(tier or "")
    return {
        "tier": tier,
        "window_days": SLA_WINDOW_DAYS,
        "target_sla_pct": target,
        "actual_sla_pct": None,
        "attainment_rate_pct": None,
        "sla_attainment_rate_pct": None,
        "error_budget_used_pct": None,
        "meets_target": None,
        "status": "unconfigured",
        "data_available": False,
        "reason": SLA_UNCONFIGURED_REASON,
    }


def build_status_page(db: Session, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Aggregate current health by product line and tier without inventing SLAs.

    Health rules (evidence based):
    * red: an unresolved P1 incident mapped to the application, a critical/offline bound
      host, or an unresolved critical alert on a bound host;
    * yellow: an unresolved P2 incident mapped to the application, a warning/degraded
      bound host, or an unresolved warning alert on a bound host;
    * green: the application exists and none of those negative signals are present.
    """

    current = now or utc_now()
    apps = [
        app
        for app in db.query(Application).order_by(Application.id.asc()).all()
        if (app.status or "active") != "archived"
    ]
    app_by_id: dict[int, Application] = {int(app.id): app for app in apps}
    all_app_ids = {int(app.id) for app in apps}

    users_by_id: dict[int, str] = {}
    user_ids = {int(app.owner_user_id) for app in apps if app.owner_user_id is not None}
    if user_ids:
        for user in db.query(User).filter(User.id.in_(sorted(user_ids))).all():
            users_by_id[int(user.id)] = str(user.username or "")

    bindings = (
        db.query(AppServer)
        .filter(AppServer.app_id.in_(sorted(all_app_ids)), AppServer.env.in_(("prod", "production")))
        .order_by(AppServer.id.asc())
        .all()
        if all_app_ids
        else []
    )
    bound_assets: dict[int, list[ServerAsset]] = {app_id: [] for app_id in all_app_ids}
    server_ids = {int(binding.server_id) for binding in bindings if binding.server_id is not None}
    assets_by_id: dict[int, ServerAsset] = {}
    if server_ids:
        for asset in db.query(ServerAsset).filter(ServerAsset.id.in_(sorted(server_ids))).all():
            assets_by_id[int(asset.id)] = asset
    for binding in bindings:
        asset = assets_by_id.get(int(binding.server_id))
        if asset is not None and int(binding.app_id) in bound_assets:
            bound_assets[int(binding.app_id)].append(asset)

    # Maps incident ``systems`` tokens to applications. An exact app code/name/id or a
    # product-line department name is accepted; substring guessing is deliberately avoided.
    alias_to_apps: dict[str, set[int]] = {}

    def _add_alias(alias: Optional[str], app_id: int) -> None:
        key = str(alias or "").strip().casefold()
        if key:
            alias_to_apps.setdefault(key, set()).add(app_id)

    for app in apps:
        app_id = int(app.id)
        _add_alias(str(app.id), app_id)
        _add_alias(app.code, app_id)
        _add_alias(app.name, app_id)
        _add_alias(app.department, app_id)

    active_incidents = [
        incident
        for incident in db.query(ObsIncident)
        .filter(ObsIncident.status != "resolved", ObsIncident.severity.in_(("P1", "P2")))
        .order_by(ObsIncident.created_at.desc(), ObsIncident.id.desc())
        .all()
    ]
    evidence: dict[int, list[dict[str, str]]] = {app_id: [] for app_id in all_app_ids}
    incident_product_lines: dict[int, list[str]] = {}
    for incident in active_incidents:
        systems = [str(item) for item in _loads_json(incident.systems_json, [])]
        matched: set[int] = set()
        for token in systems:
            matched.update(alias_to_apps.get(token.strip().casefold(), set()))
        incident_product_lines[int(incident.id)] = sorted(
            {
                (app_by_id[app_id].department or "未归属产品线").strip() or "未归属产品线"
                for app_id in matched
                if app_id in app_by_id
            }
        )
        for app_id in matched:
            evidence[app_id].append(
                {
                    "kind": "incident",
                    "severity": str(incident.severity),
                    "ref": str(incident.code),
                    "message": str(incident.title),
                }
            )

    unresolved_alerts = (
        db.query(AlertEvent)
        .filter(AlertEvent.status.in_(OPEN_ALERT_STATUSES))
        .order_by(AlertEvent.fired_at.desc(), AlertEvent.id.desc())
        .all()
    )
    alerts_by_asset_id: dict[int, list[AlertEvent]] = {}
    alerts_by_hostname: dict[str, list[AlertEvent]] = {}
    for alert in unresolved_alerts:
        if alert.asset_id is not None:
            alerts_by_asset_id.setdefault(int(alert.asset_id), []).append(alert)
        if alert.hostname:
            alerts_by_hostname.setdefault(str(alert.hostname), []).append(alert)

    app_health: dict[int, str] = {}
    for app_id, _app in app_by_id.items():
        app_alerts: list[AlertEvent] = []
        seen_alert_ids: set[int] = set()
        for asset in bound_assets[app_id]:
            for alert in alerts_by_asset_id.get(int(asset.id), []) + alerts_by_hostname.get(asset.hostname, []):
                if int(alert.id) not in seen_alert_ids:
                    seen_alert_ids.add(int(alert.id))
                    app_alerts.append(alert)
            asset_status = str(asset.status or "").strip().lower()
            if asset_status in ("critical", "offline"):
                evidence[app_id].append(
                    {
                        "kind": "asset",
                        "severity": asset_status,
                        "ref": f"asset:{asset.id}",
                        "message": f"{asset.hostname} 状态为 {asset_status}",
                    }
                )
            elif asset_status in ("warning", "degraded"):
                evidence[app_id].append(
                    {
                        "kind": "asset",
                        "severity": asset_status,
                        "ref": f"asset:{asset.id}",
                        "message": f"{asset.hostname} 状态为 {asset_status}",
                    }
                )
        for alert in app_alerts:
            severity = str(alert.severity or "").strip().lower()
            if severity in ("critical", "warning"):
                evidence[app_id].append(
                    {
                        "kind": "alert",
                        "severity": severity,
                        "ref": f"alert:{alert.id}",
                        "message": f"{alert.rule_name}: {alert.message}",
                    }
                )
        severities = {item["severity"].lower() for item in evidence[app_id]}
        if severities & {"p1", "critical", "offline"}:
            app_health[app_id] = "red"
        elif severities & {"p2", "warning", "degraded"}:
            app_health[app_id] = "yellow"
        else:
            app_health[app_id] = "green"

    def _worst(colors: list[str]) -> str:
        if "red" in colors:
            return "red"
        if "yellow" in colors:
            return "yellow"
        if colors and all(color == "green" for color in colors):
            return "green"
        return "unknown"

    def _app_item(app: Application) -> dict[str, Any]:
        app_id = int(app.id)
        tier = canonical_tier(app.tier)
        owner = (app.owner_username or "").strip()
        if not owner and app.owner_user_id is not None:
            owner = users_by_id.get(int(app.owner_user_id), "")
        return {
            "id": app_id,
            "code": app.code,
            "name": app.name,
            "tier": tier,
            "tier_label": TIER_LABELS.get(tier, tier),
            "classification": application_class(app.tier),
            "department": app.department or "",
            "product_line": (app.department or "").strip() or "未归属产品线",
            "owner_username": owner,
            "dev_owner_username": app.dev_owner_username or "",
            "qa_owner_username": app.qa_owner_username or "",
            "ops_owner_username": app.ops_owner_username or "",
            "health": app_health[app_id],
            "health_label": _health_label(app_health[app_id]),
            "health_reasons": evidence[app_id],
        }

    # product_line -> tier -> apps
    grouped: dict[str, dict[str, list[Application]]] = {}
    for app in apps:
        line = (app.department or "").strip() or "未归属产品线"
        tier = canonical_tier(app.tier)
        grouped.setdefault(line, {}).setdefault(tier, []).append(app)

    product_lines: list[dict[str, Any]] = []
    group_counts = {"green": 0, "yellow": 0, "red": 0}
    for line in sorted(grouped):
        tier_groups: list[dict[str, Any]] = []
        line_colors: list[str] = []
        line_app_count = 0
        for tier in ("A", "B", "C"):
            tier_apps = grouped[line].get(tier) or []
            if not tier_apps:
                continue
            app_items = [_app_item(app) for app in sorted(tier_apps, key=lambda item: int(item.id))]
            colors = [item["health"] for item in app_items]
            health = _worst(colors)
            line_colors.extend(colors)
            line_app_count += len(app_items)
            group_counts[health] += 1
            tier_groups.append(
                {
                    "tier": tier,
                    "tier_label": TIER_LABELS[tier],
                    "health": health,
                    "status": health,
                    "health_label": _health_label(health),
                    "application_count": len(app_items),
                    "applications": app_items,
                    "active_incident_codes": sorted(
                        {
                            reason["ref"]
                            for item in app_items
                            for reason in item["health_reasons"]
                            if reason["kind"] == "incident"
                        }
                    ),
                    "sla": _sla_block(tier),
                }
            )
        line_health = _worst(line_colors)
        product_lines.append(
            {
                "product_line": line,
                "department": line,
                "health": line_health,
                "status": line_health,
                "health_label": _health_label(line_health),
                "application_count": line_app_count,
                "system_tiers": tier_groups,
                "tiers": tier_groups,
                "sla": _sla_block(None),
            }
        )

    incident_items: list[dict[str, Any]] = []
    p1_count = 0
    p2_count = 0
    for incident in active_incidents:
        if incident.severity == "P1":
            p1_count += 1
        elif incident.severity == "P2":
            p2_count += 1
        incident_items.append(
            {
                "id": int(incident.id),
                "code": incident.code,
                "title": incident.title,
                "severity": incident.severity,
                "status": incident.status,
                "summary": incident.summary or "",
                "commander": incident.commander or "",
                "owner": incident.owner or "",
                "systems": _loads_json(incident.systems_json, []),
                "impact": _loads_json(incident.impact_json, []),
                "product_lines": incident_product_lines.get(int(incident.id), []),
                "created_at": utc_iso_z(incident.created_at),
                "updated_at": utc_iso_z(incident.updated_at),
            }
        )

    all_colors = [app_health[app_id] for app_id in app_health]
    evidence_health = _worst(all_colors)
    if p1_count:
        overall = "red"
    elif p2_count or evidence_health in ("red", "yellow"):
        overall = "yellow" if evidence_health != "red" else "red"
    elif evidence_health == "green":
        overall = "green"
    else:
        overall = "unknown"

    window_start = current - timedelta(days=SLA_WINDOW_DAYS)
    return {
        "generated_at": utc_iso_z(current),
        "window": {
            "days": SLA_WINDOW_DAYS,
            "start": utc_iso_z(window_start),
            "end": utc_iso_z(current),
        },
        "overall_health": overall,
        "summary": {
            "overall_health": overall,
            "overall_health_label": _health_label(overall),
            "applications_total": len(apps),
            "product_lines_total": len(product_lines),
            "groups_total": sum(group_counts.values()),
            "green_groups": group_counts["green"],
            "yellow_groups": group_counts["yellow"],
            "red_groups": group_counts["red"],
            "active_p1_incidents": p1_count,
            "active_p2_incidents": p2_count,
            "active_p1_p2_incidents": len(incident_items),
            "unresolved_alerts": len(unresolved_alerts),
        },
        "product_lines": product_lines,
        "active_incidents": incident_items,
        "sla": {
            "window_days": SLA_WINDOW_DAYS,
            "window_start": utc_iso_z(window_start),
            "window_end": utc_iso_z(current),
            "targets_pct": dict(TIER_SLA_TARGETS),
            "actual_sla_pct": None,
            "attainment_rate_pct": None,
            "sla_attainment_rate_pct": None,
            "status": "unconfigured",
            "data_available": False,
            "reason": SLA_UNCONFIGURED_REASON,
        },
        "permissions": {"read_only": True, "audience": ["business_owner", "customer_service"]},
    }


# ---------------------------------------------------------------------------
# Maintenance window helpers
# ---------------------------------------------------------------------------


def maintenance_effective_status(row: MaintenanceWindow, *, now: Optional[datetime] = None) -> str:
    if row.status == "cancelled":
        return "cancelled"
    moment = now or utc_now()
    starts_at = _naive_utc(row.starts_at)
    ends_at = _naive_utc(row.ends_at)
    if starts_at is None or ends_at is None:
        return row.status or "scheduled"
    if moment < starts_at:
        return "scheduled"
    if moment <= ends_at:
        return "in_progress"
    return "completed"


def serialize_maintenance(row: MaintenanceWindow, *, now: Optional[datetime] = None) -> dict[str, Any]:
    moment = now or utc_now()
    applications = [str(item) for item in _loads_json(row.affected_applications_json, [])]
    channels = [str(item) for item in _loads_json(row.affected_channels_json, [])]
    starts_at = _naive_utc(row.starts_at)
    ends_at = _naive_utc(row.ends_at)
    duration_minutes = (
        int((ends_at - starts_at).total_seconds() // 60) if starts_at is not None and ends_at is not None else None
    )
    return {
        "id": int(row.id),
        "code": row.code,
        "title": row.title,
        "description": row.description or "",
        "maintenance_type": row.maintenance_type,
        "starts_at": utc_iso_z(starts_at),
        "ends_at": utc_iso_z(ends_at),
        "duration_minutes": duration_minutes,
        "affected_applications": applications,
        "affected_channels": channels,
        "impact_level": row.impact_level,
        "announcement": row.announcement or "",
        "status": maintenance_effective_status(row, now=moment),
        "lifecycle_status": row.status,
        "cancelled_at": utc_iso_z(row.cancelled_at),
        "cancelled_by": row.cancelled_by or "",
        "created_by": row.created_by or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def find_maintenance_conflict(
    db: Session,
    *,
    starts_at: datetime,
    ends_at: datetime,
    affected_applications: list[str],
    affected_channels: list[str],
    exclude_id: Optional[int] = None,
) -> Optional[MaintenanceWindow]:
    """Return an overlapping scheduled window for the same channel or application."""
    candidates = (
        db.query(MaintenanceWindow)
        .filter(MaintenanceWindow.status == "scheduled", MaintenanceWindow.ends_at > starts_at)
        .order_by(MaintenanceWindow.starts_at.asc(), MaintenanceWindow.id.asc())
        .all()
    )
    channel_set = {item.casefold() for item in affected_channels}
    app_set = {item.casefold() for item in affected_applications}
    for row in candidates:
        if exclude_id is not None and int(row.id) == exclude_id:
            continue
        other_start = _naive_utc(row.starts_at)
        other_end = _naive_utc(row.ends_at)
        if other_start is None or other_end is None:
            continue
        if not (starts_at < other_end and ends_at > other_start):
            continue
        other_channels = {str(item).casefold() for item in _loads_json(row.affected_channels_json, [])}
        other_apps = {str(item).casefold() for item in _loads_json(row.affected_applications_json, [])}
        if channel_set & other_channels or (app_set and app_set & other_apps):
            return row
    return None


# ---------------------------------------------------------------------------
# Service catalog requests and per-request audit hash chain
# ---------------------------------------------------------------------------


def _request_audit_digest(
    *,
    prev_hash: str,
    request_id: int,
    seq: int,
    action: str,
    node_id: Optional[int],
    node_key: str,
    actor_username: str,
    actor_role: str,
    from_status: str,
    to_status: str,
    detail: str,
    created_at: datetime,
) -> str:
    payload = {
        "version": 1,
        "prev_hash": prev_hash,
        "request_id": request_id,
        "seq": seq,
        "action": action,
        "node_id": node_id,
        "node_key": node_key,
        "actor_username": actor_username,
        "actor_role": actor_role,
        "from_status": from_status,
        "to_status": to_status,
        "detail": detail,
        "created_at": created_at.isoformat(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_request_audit(
    db: Session,
    request_row: ServiceCatalogRequest,
    *,
    action: str,
    actor_username: str,
    actor_role: str,
    detail: str = "",
    node: Optional[ServiceCatalogProgressNode] = None,
    from_status: str = "",
    to_status: str = "",
) -> ServiceCatalogAuditEvent:
    """Append one hash-chained audit event; caller owns commit/rollback."""
    seq = int(request_row.audit_event_count or 0) + 1
    prev_hash = request_row.audit_head_hash or GENESIS_HASH
    created_at = utc_now()
    clean_detail = _clean_text(detail, 2000)
    node_id = int(node.id) if node is not None and node.id is not None else None
    node_key = str(node.node_key) if node is not None else ""
    digest = _request_audit_digest(
        prev_hash=prev_hash,
        request_id=int(request_row.id),
        seq=seq,
        action=action,
        node_id=node_id,
        node_key=node_key,
        actor_username=actor_username,
        actor_role=actor_role,
        from_status=from_status,
        to_status=to_status,
        detail=clean_detail,
        created_at=created_at,
    )
    event = ServiceCatalogAuditEvent(
        request_id=int(request_row.id),
        seq=seq,
        action=action,
        node_id=node_id,
        node_key=node_key,
        actor_username=actor_username,
        actor_role=actor_role,
        from_status=from_status,
        to_status=to_status,
        detail=clean_detail,
        prev_hash=prev_hash,
        entry_hash=digest,
        created_at=created_at,
    )
    db.add(event)
    db.flush()
    request_row.audit_head_hash = digest
    request_row.audit_event_count = seq
    db.flush()
    return event


def serialize_request_audit_event(event: ServiceCatalogAuditEvent) -> dict[str, Any]:
    return {
        "id": int(event.id),
        "seq": int(event.seq),
        "action": event.action,
        "node_id": int(event.node_id) if event.node_id is not None else None,
        "node_key": event.node_key or "",
        "actor_username": event.actor_username,
        "actor_role": event.actor_role or "",
        "from_status": event.from_status or "",
        "to_status": event.to_status or "",
        "detail": event.detail or "",
        "prev_hash": event.prev_hash,
        "entry_hash": event.entry_hash,
        "created_at": utc_iso_z(event.created_at),
    }


def verify_request_audit_chain(
    db: Session, request_row: ServiceCatalogRequest
) -> dict[str, Any]:
    events = (
        db.query(ServiceCatalogAuditEvent)
        .filter(ServiceCatalogAuditEvent.request_id == int(request_row.id))
        .order_by(ServiceCatalogAuditEvent.seq.asc(), ServiceCatalogAuditEvent.id.asc())
        .all()
    )
    expected_prev = GENESIS_HASH
    checked = 0
    first_break: Optional[dict[str, Any]] = None
    expected_seq = 1
    for event in events:
        checked += 1
        created_at = _naive_utc(event.created_at)
        digest_ok = False
        if created_at is not None:
            digest_ok = (
                _request_audit_digest(
                    prev_hash=event.prev_hash or "",
                    request_id=int(event.request_id),
                    seq=int(event.seq),
                    action=event.action,
                    node_id=int(event.node_id) if event.node_id is not None else None,
                    node_key=event.node_key or "",
                    actor_username=event.actor_username,
                    actor_role=event.actor_role or "",
                    from_status=event.from_status or "",
                    to_status=event.to_status or "",
                    detail=event.detail or "",
                    created_at=created_at,
                )
                == event.entry_hash
            )
        if int(event.seq) != expected_seq or (event.prev_hash or "") != expected_prev or not digest_ok:
            first_break = {"id": int(event.id), "seq": int(event.seq), "expected_seq": expected_seq}
            break
        expected_prev = event.entry_hash
        expected_seq += 1
    counters_ok = (
        int(request_row.audit_event_count or 0) == len(events)
        and (request_row.audit_head_hash or GENESIS_HASH) == expected_prev
    )
    if first_break is None and not counters_ok:
        first_break = {"id": None, "seq": expected_seq, "expected_seq": expected_seq}
    return {
        "ok": first_break is None,
        "checked": checked,
        "first_break": first_break,
        "head_hash": expected_prev,
        "counters_ok": counters_ok,
        "events": [serialize_request_audit_event(event) for event in events],
    }


def serialize_progress_node(node: ServiceCatalogProgressNode) -> dict[str, Any]:
    actions = NODE_ACTIONS.get(node.status, ()) if node.node_key != "submitted" else ()
    return {
        "id": int(node.id),
        "node_key": node.node_key,
        "sequence": int(node.sequence),
        "name": node.name,
        "description": node.description or "",
        "status": node.status,
        "actor_username": node.actor_username or "",
        "actor_role": node.actor_role or "",
        "comment": node.comment or "",
        "available_actions": list(actions),
        "started_at": utc_iso_z(node.started_at),
        "completed_at": utc_iso_z(node.completed_at),
        "created_at": utc_iso_z(node.created_at),
        "updated_at": utc_iso_z(node.updated_at),
    }


def serialize_service_request(
    db: Session,
    row: ServiceCatalogRequest,
    *,
    include_audit: bool = False,
) -> dict[str, Any]:
    nodes = (
        db.query(ServiceCatalogProgressNode)
        .filter(ServiceCatalogProgressNode.request_id == int(row.id))
        .order_by(ServiceCatalogProgressNode.sequence.asc(), ServiceCatalogProgressNode.id.asc())
        .all()
    )
    counts = {status: 0 for status in NODE_STATUSES}
    for node in nodes:
        counts[node.status] = counts.get(node.status, 0) + 1
    actionable: Optional[ServiceCatalogProgressNode] = None
    if row.status not in ("completed", "rejected"):
        actionable = next((node for node in nodes if node.status in ("pending", "in_progress")), None)
    data: dict[str, Any] = {
        "id": int(row.id),
        "request_no": row.request_no,
        "request_type": row.request_type,
        "request_type_label": REQUEST_TYPE_LABELS.get(row.request_type, row.request_type),
        "title": row.title,
        "reason": row.reason or "",
        "application_id": int(row.application_id) if row.application_id is not None else None,
        "application_code": row.application_code or "",
        "application_name": row.application_name or "",
        "environment": row.environment or "",
        "permission_name": row.permission_name or "",
        "planned_start": utc_iso_z(row.planned_start),
        "planned_end": utc_iso_z(row.planned_end),
        "priority": row.priority,
        "status": row.status,
        "requester_user_id": int(row.requester_user_id) if row.requester_user_id is not None else None,
        "requester_username": row.requester_username or "",
        "requester_role": row.requester_role or "",
        "progress": [serialize_progress_node(node) for node in nodes],
        "progress_counts": counts,
        "current_node_id": int(actionable.id) if actionable is not None else None,
        "current_node_key": actionable.node_key if actionable is not None else None,
        "completed_at": utc_iso_z(row.completed_at),
        "audit_event_count": int(row.audit_event_count or 0),
        "audit_head_hash": row.audit_head_hash or GENESIS_HASH,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
    if include_audit:
        verification = verify_request_audit_chain(db, row)
        data["audit_chain"] = verification["events"]
        data["audit_chain_valid"] = bool(verification["ok"])
        data["audit_chain_checked"] = int(verification["checked"])
    return data


def resolve_catalog_application(
    db: Session, *, application_id: Optional[int], application_code: Optional[str]
) -> Optional[Application]:
    code = str(application_code or "").strip()
    app_row: Optional[Application] = None
    if application_id is not None:
        app_row = db.get(Application, int(application_id))
        if app_row is None:
            raise HTTPException(status_code=404, detail="申请关联的应用不存在")
    if code:
        by_code = db.query(Application).filter(Application.code == code).first()
        if by_code is None:
            if app_row is None:
                raise HTTPException(status_code=404, detail="申请关联的应用不存在")
            raise HTTPException(status_code=400, detail="application_id 与 application_code 指向不同应用")
        if app_row is not None and int(app_row.id) != int(by_code.id):
            raise HTTPException(status_code=400, detail="application_id 与 application_code 指向不同应用")
        app_row = by_code
    return app_row


def create_service_request(
    db: Session,
    *,
    request_type: str,
    title: str,
    reason: str,
    application_id: Optional[int],
    application_code: str,
    environment: str,
    permission_name: str,
    planned_start: Optional[datetime],
    planned_end: Optional[datetime],
    priority: str,
    user: User,
    client_ip: str = "127.0.0.1",
) -> ServiceCatalogRequest:
    import secrets

    if request_type not in PROGRESS_PLANS:
        raise HTTPException(status_code=400, detail="request_type 只能是 environment / permission / release_window")
    app_row = resolve_catalog_application(db, application_id=application_id, application_code=application_code)
    now = utc_now()
    prefix = REQUEST_NO_PREFIXES[request_type]
    request_no = f"SR-{prefix}-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"
    clean_title = _clean_text(title, 200)
    if not clean_title:
        suffix = (
            app_row.code
            if app_row is not None
            else (environment.strip() or permission_name.strip() or "未指定对象")
        )
        clean_title = f"{REQUEST_TYPE_LABELS[request_type]} - {suffix}"
    clean_reason = _clean_text(reason, 4000)
    row = ServiceCatalogRequest(
        request_no=request_no,
        request_type=request_type,
        title=clean_title,
        reason=clean_reason,
        application_id=int(app_row.id) if app_row is not None else None,
        application_code=app_row.code if app_row is not None else "",
        application_name=app_row.name if app_row is not None else "",
        environment=_clean_text(environment, 64),
        permission_name=_clean_text(permission_name, 128),
        planned_start=_naive_utc(planned_start),
        planned_end=_naive_utc(planned_end),
        priority=priority,
        status="pending",
        requester_user_id=int(user.id),
        requester_username=user.username,
        requester_role=user.role or "",
        audit_head_hash=GENESIS_HASH,
        audit_event_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    nodes: list[ServiceCatalogProgressNode] = []
    for node_key, sequence, name, description in PROGRESS_PLANS[request_type]:
        submitted = sequence == 1
        node = ServiceCatalogProgressNode(
            request_id=int(row.id),
            node_key=node_key,
            sequence=sequence,
            name=name,
            description=description,
            status="completed" if submitted else "pending",
            actor_username=user.username if submitted else "",
            actor_role=(user.role or "") if submitted else "",
            comment="申请已提交" if submitted else "",
            started_at=now if submitted else None,
            completed_at=now if submitted else None,
            created_at=now,
            updated_at=now,
        )
        db.add(node)
        nodes.append(node)
    db.flush()
    append_request_audit(
        db,
        row,
        action="REQUEST_CREATED",
        actor_username=user.username,
        actor_role=user.role or "",
        detail=f"创建{REQUEST_TYPE_LABELS[request_type]}：{clean_title}",
        from_status="",
        to_status="pending",
    )
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action="SERVICE_REQUEST_CREATE",
        target=row.request_no,
        detail=(
            f"创建自助申请 type={request_type}, app={row.application_code or '-'}, "
            f"env={row.environment or '-'}, permission={row.permission_name or '-'}, priority={priority}"
        ),
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


def transition_service_node(
    db: Session,
    *,
    request_id: int,
    node_id: int,
    action: str,
    comment: str,
    user: User,
    client_ip: str = "127.0.0.1",
) -> tuple[ServiceCatalogRequest, ServiceCatalogProgressNode]:
    if action not in ("start", "complete", "reject"):
        raise HTTPException(status_code=422, detail="action 只能是 start / complete / reject")
    request_row = (
        db.query(ServiceCatalogRequest)
        .filter(ServiceCatalogRequest.id == request_id)
        .with_for_update()
        .first()
    )
    if request_row is None:
        raise HTTPException(status_code=404, detail="自助申请不存在")
    node = (
        db.query(ServiceCatalogProgressNode)
        .filter(
            ServiceCatalogProgressNode.id == node_id,
            ServiceCatalogProgressNode.request_id == request_id,
        )
        .first()
    )
    if node is None:
        raise HTTPException(status_code=404, detail="进度节点不存在")
    if request_row.status in ("completed", "rejected"):
        raise HTTPException(status_code=409, detail=f"申请已处于终态 {request_row.status}，进度节点不可再操作")
    if node.node_key == "submitted":
        raise HTTPException(status_code=409, detail="提交节点为系统自动完成节点，不可人工操作")
    if node.status not in ("pending", "in_progress"):
        raise HTTPException(status_code=409, detail=f"进度节点已处于终态 {node.status}，不可重复操作")
    allowed = NODE_ACTIONS.get(node.status, ())
    if action not in allowed:
        if node.status == "pending" and action == "complete":
            raise HTTPException(status_code=409, detail="请先执行 start 启动节点，再执行 complete")
        raise HTTPException(status_code=409, detail=f"节点当前状态 {node.status} 不支持操作 {action}")

    current = (
        db.query(ServiceCatalogProgressNode)
        .filter(
            ServiceCatalogProgressNode.request_id == request_id,
            ServiceCatalogProgressNode.status.in_(("pending", "in_progress")),
        )
        .order_by(ServiceCatalogProgressNode.sequence.asc())
        .first()
    )
    if current is None or int(current.id) != int(node.id):
        raise HTTPException(status_code=409, detail="请先完成前置进度节点，再操作当前节点")
    if node.node_key == "confirm" and user.username != request_row.requester_username and user.role != "admin":
        raise HTTPException(status_code=403, detail="验收确认节点仅申请人本人或管理员可操作")

    now = utc_now()
    old_request_status = request_row.status
    old_node_status = node.status
    clean_comment = _clean_text(comment, 2000)
    node.actor_username = user.username
    node.actor_role = user.role or ""
    if clean_comment:
        node.comment = clean_comment
    if action == "start":
        node.status = "in_progress"
        node.started_at = now
        request_row.status = "in_progress"
        event_action = "NODE_STARTED"
    elif action == "complete":
        node.status = "completed"
        node.completed_at = now
        remaining = (
            db.query(ServiceCatalogProgressNode)
            .filter(
                ServiceCatalogProgressNode.request_id == request_id,
                ServiceCatalogProgressNode.id != node.id,
                ServiceCatalogProgressNode.status.notin_(("completed", "rejected")),
            )
            .count()
        )
        if remaining == 0:
            request_row.status = "completed"
            request_row.completed_at = now
        else:
            request_row.status = "in_progress"
        event_action = "NODE_COMPLETED"
    else:
        node.status = "rejected"
        node.completed_at = now
        request_row.status = "rejected"
        request_row.completed_at = now
        event_action = "NODE_REJECTED"
    request_row.updated_at = now
    node.updated_at = now
    db.flush()
    detail_text = f"节点[{node.sequence}.{node.node_key} {node.name}] {old_node_status} -> {node.status}"
    if clean_comment:
        detail_text += f"；意见：{clean_comment}"
    append_request_audit(
        db,
        request_row,
        action=event_action,
        actor_username=user.username,
        actor_role=user.role or "",
        detail=detail_text,
        node=node,
        from_status=old_request_status,
        to_status=request_row.status,
    )
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action=f"SERVICE_REQUEST_NODE_{action.upper()}",
        target=request_row.request_no,
        detail=(
            f"操作进度节点 #{node.id} {node.node_key} {old_node_status}->{node.status}; "
            f"申请状态 {old_request_status}->{request_row.status}; 意见={clean_comment or '-'}"
        ),
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(request_row)
    db.refresh(node)
    return request_row, node


# ---------------------------------------------------------------------------
# CMDB recursive impact (host / middleware -> upstream business applications)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _GraphEdge:
    source_type: str
    source_id: str
    source_name: str
    target_type: str
    target_id: str
    target_name: str
    relation_type: str
    criticality: str
    origin: str


@dataclass
class _ImpactNode:
    node_type: str
    canonical_id: str
    aliases: set[str] = field(default_factory=set)
    display: str = ""
    asset: Optional[ServerAsset] = None
    application: Optional[Application] = None

    @property
    def key(self) -> tuple[str, str]:
        return self.node_type, self.canonical_id.lower()


def _safe_node_type(raw: str) -> str:
    try:
        return normalize_node_type(raw)
    except ValueError:
        return str(raw or "").strip().lower() or "middleware"


def _extended_aliases(*values: Any) -> set[str]:
    result = {str(value).strip() for value in values if value is not None and str(value).strip()}
    return result | {item.casefold() for item in result}


def _resolve_asset_node(asset: ServerAsset) -> _ImpactNode:
    return _ImpactNode(
        node_type="host",
        canonical_id=str(asset.id),
        aliases=_extended_aliases(asset.id, asset.hostname, asset.ip),
        display=str(asset.hostname or asset.ip or asset.id),
        asset=asset,
    )


def _resolve_app_node(app: Application) -> _ImpactNode:
    return _ImpactNode(
        node_type="application",
        canonical_id=str(app.id),
        aliases=_extended_aliases(app.id, app.code, app.name),
        display=str(app.name or app.code),
        application=app,
    )


def _resolve_graph_source(
    edge: _GraphEdge,
    *,
    assets: list[ServerAsset],
    apps_by_alias: dict[str, Application],
) -> _ImpactNode:
    node_type = _safe_node_type(edge.source_type)
    raw_aliases = _extended_aliases(edge.source_id, edge.source_name)
    if node_type == "application":
        for alias in (edge.source_id, edge.source_name):
            app_obj = apps_by_alias.get(str(alias or "").strip().casefold())
            if app_obj is not None:
                return _resolve_app_node(app_obj)
        return _ImpactNode(
            node_type="application",
            canonical_id=f"external:{edge.source_id}",
            aliases=raw_aliases,
            display=edge.source_name or edge.source_id,
        )
    if node_type == "host":
        for asset in assets:
            if raw_aliases & _extended_aliases(asset.id, asset.hostname, asset.ip):
                return _resolve_asset_node(asset)
        return _ImpactNode(
            node_type="host",
            canonical_id=edge.source_id,
            aliases=raw_aliases,
            display=edge.source_name or edge.source_id,
        )
    return _ImpactNode(
        node_type=node_type,
        canonical_id=edge.source_id,
        aliases=raw_aliases,
        display=edge.source_name or edge.source_id,
    )


def _resolve_impact_start(
    db: Session,
    *,
    asset_id: Optional[int],
    node_id: Optional[str],
    generic_id: Optional[str],
    node_type: Optional[str],
    assets: list[ServerAsset],
    applications: list[Application],
    edges: list[_GraphEdge],
) -> _ImpactNode:
    supplied = [
        ("asset_id", asset_id),
        ("node_id", node_id.strip() if isinstance(node_id, str) and node_id.strip() else None),
        ("id", generic_id.strip() if isinstance(generic_id, str) and generic_id.strip() else None),
    ]
    active = [(name, value) for name, value in supplied if value is not None]
    if not active:
        raise HTTPException(status_code=400, detail="需要提供 asset_id、node_id 或 id 之一")
    if len(active) > 1:
        raise HTTPException(status_code=400, detail="asset_id、node_id、id 一次只能提供一种，避免标识歧义")
    query_name, query_value = active[0]
    requested_type: Optional[str] = None
    if node_type:
        try:
            requested_type = normalize_node_type(node_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)

    if query_name == "asset_id":
        if requested_type is not None and requested_type != "host":
            raise HTTPException(status_code=400, detail="asset_id 只能查询 host 类型节点")
        asset = next((item for item in assets if int(item.id) == int(query_value)), None)
        if asset is None:
            raise HTTPException(status_code=404, detail="CMDB 服务器资产不存在")
        return _resolve_asset_node(asset)

    raw = str(query_value).strip()
    if requested_type == "application":
        app_obj = apps_by_alias.get(raw.casefold())
        if app_obj is None:
            raise HTTPException(status_code=404, detail="CMDB 应用节点不存在")
        return _resolve_app_node(app_obj)
    if requested_type in (None, "host"):
        for asset in assets:
            aliases = _extended_aliases(asset.id, asset.hostname, asset.ip)
            if raw in aliases or raw.casefold() in aliases:
                return _resolve_asset_node(asset)
        if requested_type == "host":
            referenced = any(
                raw.casefold() in _extended_aliases(e.source_id, e.source_name, e.target_id, e.target_name)
                for e in edges
            )
            if referenced:
                return _ImpactNode("host", raw, _extended_aliases(raw), raw)
            raise HTTPException(status_code=404, detail="CMDB 主机节点不存在")
    if requested_type is None:
        app_obj = apps_by_alias.get(raw.casefold())
        if app_obj is not None and query_name == "node_id":
            return _resolve_app_node(app_obj)
    kind = requested_type or ("middleware" if query_name == "node_id" else "middleware")
    matching = [
        edge
        for edge in edges
        if edge.target_type == kind and raw.casefold() in _extended_aliases(edge.target_id, edge.target_name)
    ] + [
        edge
        for edge in edges
        if edge.source_type == kind and raw.casefold() in _extended_aliases(edge.source_id, edge.source_name)
    ]
    if not matching:
        raise HTTPException(status_code=404, detail="CMDB 节点不存在（未在资产或依赖关系中找到）")
    # Prefer target rows so the returned canonical id/name matches how consumers reference it.
    target_hit = next(
        (
            edge
            for edge in matching
            if edge.target_type == kind
            and raw.casefold() in _extended_aliases(edge.target_id, edge.target_name)
        ),
        None,
    )
    chosen = target_hit or matching[0]
    if chosen.target_type == kind and raw.casefold() in _extended_aliases(chosen.target_id, chosen.target_name):
        canonical = chosen.target_id if raw.casefold() == str(chosen.target_id).casefold() else chosen.target_name
        display = chosen.target_name or chosen.target_id
        aliases = _extended_aliases(chosen.target_id, chosen.target_name, raw)
    else:
        canonical = chosen.source_id if raw.casefold() == str(chosen.source_id).casefold() else chosen.source_name
        display = chosen.source_name or chosen.source_id
        aliases = _extended_aliases(chosen.source_id, chosen.source_name, raw)
    return _ImpactNode(kind, canonical, aliases, display)


def _application_owner_fields(app: Optional[Application], users_by_id: dict[int, str]) -> dict[str, Any]:
    if app is None:
        return {
            "id": None,
            "code": "",
            "name": "",
            "owner_user_id": None,
            "owner_username": "",
            "owner": "",
            "dev_owner_username": "",
            "qa_owner_username": "",
            "ops_owner_username": "",
            "owners": {"business": "", "dev": "", "qa": "", "ops": ""},
            "department": "",
            "product_line": "未归属产品线",
        }

    def _name(user_id: Any, snapshot: Optional[str]) -> str:
        if snapshot and str(snapshot).strip():
            return str(snapshot).strip()
        if user_id is not None:
            return users_by_id.get(int(user_id), "")
        return ""

    owner = _name(app.owner_user_id, app.owner_username)
    dev_owner = _name(app.dev_owner_user_id, app.dev_owner_username)
    qa_owner = _name(app.qa_owner_user_id, app.qa_owner_username)
    ops_owner = _name(app.ops_owner_user_id, app.ops_owner_username)
    return {
        "owner_user_id": int(app.owner_user_id) if app.owner_user_id is not None else None,
        "owner_username": owner,
        "owner": owner,
        "dev_owner_username": dev_owner,
        "qa_owner_username": qa_owner,
        "ops_owner_username": ops_owner,
        "owners": {"business": owner, "dev": dev_owner, "qa": qa_owner, "ops": ops_owner},
        "department": app.department or "",
        "product_line": (app.department or "").strip() or "未归属产品线",
    }


def _load_impact_graph_data(
    db: Session,
) -> tuple[list[ServerAsset], list[Application], list[_GraphEdge]]:
    """Load the canonical entities and every edge (explicit dependency + AppServer binding)."""
    assets = db.query(ServerAsset).order_by(ServerAsset.id.asc()).all()
    applications = db.query(Application).order_by(Application.id.asc()).all()
    edges: list[_GraphEdge] = []
    for row in db.query(CmdbDependency).order_by(CmdbDependency.id.asc()).all():
        edges.append(
            _GraphEdge(
                source_type=_safe_node_type(row.source_type),
                source_id=str(row.source_id),
                source_name=str(row.source_name or ""),
                target_type=_safe_node_type(row.target_type),
                target_id=str(row.target_id),
                target_name=str(row.target_name or ""),
                relation_type=str(row.relation_type or "depends_on"),
                criticality=str(row.criticality or "medium"),
                origin="dependency",
            )
        )
    # Explicit AppServer bindings are real CMDB edges even when nobody registered a
    # duplicate CmdbDependency row. They make host(outage) -> bound apps work out of the box.
    app_by_id = {int(app.id): app for app in applications}
    asset_by_id = {int(asset.id): asset for asset in assets}
    seen_bindings: set[tuple[int, int]] = set()
    for binding in db.query(AppServer).order_by(AppServer.id.asc()).all():
        app_obj = app_by_id.get(int(binding.app_id))
        asset = asset_by_id.get(int(binding.server_id))
        if app_obj is None or asset is None or (int(app_obj.id), int(asset.id)) in seen_bindings:
            continue
        seen_bindings.add((int(app_obj.id), int(asset.id)))
        edges.append(
            _GraphEdge(
                source_type="application",
                source_id=str(app_obj.id),
                source_name=str(app_obj.code or app_obj.name),
                target_type="host",
                target_id=str(asset.id),
                target_name=str(asset.hostname),
                relation_type="runs_on",
                criticality="critical" if canonical_tier(app_obj.tier) == "A" else "high",
                origin="app_server_binding",
            )
        )
    return assets, applications, edges


def _graph_node_id(node_type: str, canonical_id: Any) -> str:
    return f"{node_type}:{canonical_id}"


def _impact_node_graph_id(
    node: _ImpactNode,
    *,
    assets_by_id: dict[int, ServerAsset],
) -> Optional[str]:
    if node.application is not None:
        return _graph_node_id("application", int(node.application.id))
    if node.asset is not None:
        return _graph_node_id("host", int(node.asset.id))
    if node.node_type == "host":
        if node.canonical_id.isdigit() and int(node.canonical_id) in assets_by_id:
            return _graph_node_id("host", int(node.canonical_id))
        return None
    if node.node_type in ("middleware", "cluster"):
        return _graph_node_id(node.node_type, node.canonical_id)
    return None


def _resolve_graph_endpoint_id(
    *,
    node_type: str,
    raw_id: Any,
    raw_name: Any,
    assets: list[ServerAsset],
    apps_by_alias: dict[str, Application],
) -> Optional[str]:
    aliases = _extended_aliases(raw_id, raw_name)
    if node_type == "application":
        for alias in (str(raw_id or "").strip(), str(raw_name or "").strip()):
            app_obj = apps_by_alias.get(alias.casefold())
            if app_obj is not None:
                return _graph_node_id("application", int(app_obj.id))
        return None
    if node_type == "host":
        for asset in assets:
            if aliases & _extended_aliases(asset.id, asset.hostname, asset.ip):
                return _graph_node_id("host", int(asset.id))
        return None
    canonical = str(raw_id or "").strip() or str(raw_name or "").strip()
    if node_type in ("middleware", "cluster") and canonical:
        return _graph_node_id(node_type, canonical)
    return None


def build_topology_impact_graph(
    db: Session,
    *,
    focus: Optional[str] = None,
) -> dict[str, Any]:
    """Build C2 graph payload; ``focus`` reuses the existing reverse-BFS implementation."""
    assets, applications, edges = _load_impact_graph_data(db)
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)

    nodes_by_id: dict[str, dict[str, Any]] = {}
    for asset in assets:
        node_id = _graph_node_id("host", int(asset.id))
        nodes_by_id[node_id] = {
            "id": node_id,
            "name": str(asset.hostname or asset.ip or asset.id),
            "category": "host",
            "node_type": "host",
            "type_id": str(int(asset.id)),
            "product_line": None,
            "tier": None,
            "asset_id": int(asset.id),
            "hostname": str(asset.hostname or ""),
        }
    for app in applications:
        node_id = _graph_node_id("application", int(app.id))
        nodes_by_id[node_id] = {
            "id": node_id,
            "name": str(app.name or app.code or app.id),
            "category": "application",
            "node_type": "application",
            "type_id": str(int(app.id)),
            "product_line": (app.department or "").strip() or "未归属产品线",
            "tier": canonical_tier(app.tier),
            "asset_id": None,
            "hostname": None,
        }

    links: list[dict[str, Any]] = []
    for edge in edges:
        source_id = _resolve_graph_endpoint_id(
            node_type=edge.source_type,
            raw_id=edge.source_id,
            raw_name=edge.source_name,
            assets=assets,
            apps_by_alias=apps_by_alias,
        )
        target_id = _resolve_graph_endpoint_id(
            node_type=edge.target_type,
            raw_id=edge.target_id,
            raw_name=edge.target_name,
            assets=assets,
            apps_by_alias=apps_by_alias,
        )
        if source_id is None or target_id is None:
            logger.debug(
                "skip dangling topology edge %s:%s -> %s:%s",
                edge.source_type,
                edge.source_id,
                edge.target_type,
                edge.target_id,
            )
            continue
        for endpoint_id, raw_id, raw_name in (
            (source_id, edge.source_id, edge.source_name),
            (target_id, edge.target_id, edge.target_name),
        ):
            if endpoint_id in nodes_by_id:
                continue
            node_type, _, canonical = endpoint_id.partition(":")
            nodes_by_id[endpoint_id] = {
                "id": endpoint_id,
                "name": str(raw_name or raw_id or canonical),
                "category": node_type,
                "node_type": node_type,
                "type_id": canonical,
                "product_line": None,
                "tier": None,
                "asset_id": None,
                "hostname": None,
            }
        links.append(
            {
                "source": source_id,
                "target": target_id,
                "relation_type": edge.relation_type,
                "criticality": edge.criticality,
            }
        )

    clean_focus = focus.strip() if isinstance(focus, str) else ""
    impacted_node_ids: list[str] = []
    impacted_business_lines: list[str] = []
    if clean_focus:
        if clean_focus not in nodes_by_id:
            raise HTTPException(status_code=404, detail="拓扑节点不存在")
        focus_type, _, focus_value = clean_focus.partition(":")
        impact_kwargs: dict[str, Any] = {}
        if focus_type == "host":
            if not focus_value.isdigit():
                raise HTTPException(status_code=404, detail="拓扑节点不存在")
            impact_kwargs["asset_id"] = int(focus_value)
        elif focus_type == "application":
            impact_kwargs["node_type"] = "application"
            impact_kwargs["node_id"] = focus_value
        else:
            impact_kwargs["node_type"] = focus_type
            impact_kwargs["node_id"] = focus_value
        impact = _query_topology_impact_core(db, include_impacted_node_ids=True, **impact_kwargs)
        impacted_node_ids = impact.pop("_impacted_node_ids")
        impacted_business_lines = sorted(
            {
                str(item["product_line"])
                for item in impact["affected_applications"]
                if str(item.get("product_line") or "").strip()
            }
        )

    return {
        "mode": "graph",
        "nodes": list(nodes_by_id.values()),
        "links": links,
        "impacted_node_ids": impacted_node_ids,
        "impacted_business_lines": impacted_business_lines,
        "focus_node_id": clean_focus or None,
        "data_source": "cmdb_dependency_graph",
    }


def _query_topology_impact_core(
    db: Session,
    *,
    include_impacted_node_ids: bool = False,
    asset_id: Optional[int] = None,
    node_id: Optional[str] = None,
    generic_id: Optional[str] = None,
    node_type: Optional[str] = None,
) -> dict[str, Any]:
    """Reverse BFS: ``source depends_on target`` means target failure affects sources."""
    assets, applications, edges = _load_impact_graph_data(db)
    explicit_edge_count = sum(1 for edge in edges if edge.origin == "dependency")
    start = _resolve_impact_start(
        db,
        asset_id=asset_id,
        node_id=node_id,
        generic_id=generic_id,
        node_type=node_type,
        assets=assets,
        applications=applications,
        edges=edges,
    )
    apps_by_alias: dict[str, Application] = {}
    for app in applications:
        for alias in _extended_aliases(app.id, app.code, app.name):
            apps_by_alias.setdefault(alias.casefold(), app)
    users_by_id: dict[int, str] = {}
    user_ids: set[int] = set()
    for app in applications:
        for value in (app.owner_user_id, app.dev_owner_user_id, app.qa_owner_user_id, app.ops_owner_user_id):
            if value is not None:
                user_ids.add(int(value))
    if user_ids:
        for user in db.query(User).filter(User.id.in_(sorted(user_ids))).all():
            users_by_id[int(user.id)] = str(user.username or "")

    affected: dict[str, dict[str, Any]] = {}
    if start.application is not None:
        app = start.application
        tier = canonical_tier(app.tier)
        affected[str(app.id)] = {
            "id": int(app.id),
            "code": app.code,
            "name": app.name,
            **{k: v for k, v in _application_owner_fields(app, users_by_id).items() if k != "id"},
            "tier": tier,
            "tier_label": TIER_LABELS.get(tier, tier),
            "classification": application_class(app.tier),
            "depth": 0,
            "path": [start.display],
            "criticality": "self",
            "via_relation": "self",
        }
    visited: set[tuple[str, str]] = {start.key}
    visited_nodes: dict[tuple[str, str], _ImpactNode] = {start.key: start}
    queue: deque[tuple[_ImpactNode, tuple[str, ...], int]] = deque([(start, (start.display,), 0)])
    traversed = 0
    while queue:
        current, path, depth = queue.popleft()
        current_aliases = current.aliases | {alias.casefold() for alias in current.aliases}
        for edge in edges:
            if edge.target_type != current.node_type:
                continue
            edge_target_aliases = _extended_aliases(edge.target_id, edge.target_name)
            if not (current_aliases & edge_target_aliases):
                continue
            source = _resolve_graph_source(edge, assets=assets, apps_by_alias=apps_by_alias)
            if source.key == current.key:
                continue
            traversed += 1
            next_path = (source.display,) + path
            if source.application is not None:
                app = source.application
                app_key = str(app.id)
                tier = canonical_tier(app.tier)
                candidate = {
                    "id": int(app.id),
                    "code": app.code,
                    "name": app.name,
                    **{k: v for k, v in _application_owner_fields(app, users_by_id).items() if k != "id"},
                    "tier": tier,
                    "tier_label": TIER_LABELS.get(tier, tier),
                    "classification": application_class(app.tier),
                    "depth": depth + 1,
                    "path": list(next_path),
                    "criticality": edge.criticality,
                    "via_relation": edge.relation_type,
                    "via_origin": edge.origin,
                }
                existing = affected.get(app_key)
                if existing is None or candidate["depth"] < existing["depth"]:
                    affected[app_key] = candidate
            if source.key in visited:
                continue
            visited.add(source.key)
            visited_nodes[source.key] = source
            queue.append((source, next_path, depth + 1))

    affected_apps = sorted(
        affected.values(),
        key=lambda item: (0 if item["depth"] == 0 else 1, int(item["depth"]), str(item["code"])),
    )
    highest = max(affected_apps, key=lambda item: TIER_ORDER.get(item["tier"], 0)) if affected_apps else None

    product_map: dict[str, list[dict[str, Any]]] = {}
    for item in affected_apps:
        product_map.setdefault(str(item["product_line"]), []).append(item)
    affected_product_lines: list[dict[str, Any]] = []
    for line in sorted(product_map):
        line_apps = product_map[line]
        line_highest = max(line_apps, key=lambda item: TIER_ORDER.get(item["tier"], 0))
        owners = {
            "business": sorted({str(item["owner_username"]) for item in line_apps if item["owner_username"]}),
            "dev": sorted({str(item["dev_owner_username"]) for item in line_apps if item["dev_owner_username"]}),
            "qa": sorted({str(item["qa_owner_username"]) for item in line_apps if item["qa_owner_username"]}),
            "ops": sorted({str(item["ops_owner_username"]) for item in line_apps if item["ops_owner_username"]}),
        }
        affected_product_lines.append(
            {
                "product_line": line,
                "department": line,
                "application_count": len(line_apps),
                "highest_tier": line_highest["tier"],
                "highest_classification": line_highest["classification"],
                "owners": owners,
                "applications": [
                    {
                        "id": item["id"],
                        "code": item["code"],
                        "name": item["name"],
                        "tier": item["tier"],
                        "depth": item["depth"],
                        "owner_username": item["owner_username"],
                    }
                    for item in sorted(line_apps, key=lambda entry: int(entry["depth"]))
                ],
            }
        )
    result: dict[str, Any] = {
        "node": {
            "type": start.node_type,
            "id": start.canonical_id,
            "name": start.display,
            "asset_id": int(start.asset.id) if start.asset is not None else None,
            "hostname": str(start.asset.hostname) if start.asset is not None else None,
            "resolved": True,
        },
        "affected_applications": affected_apps,
        "affected_product_lines": affected_product_lines,
        "affected_count": len(affected_apps),
        "highest_tier": highest["tier"] if highest is not None else None,
        "highest_classification": highest["classification"] if highest is not None else None,
        "edges_traversed": traversed,
        "edges_total": explicit_edge_count,
        "edges_with_bindings": len(edges),
        "data_source": "cmdb_dependency_graph",
    }
    if include_impacted_node_ids:
        assets_by_id = {int(asset.id): asset for asset in assets}
        result["_impacted_node_ids"] = [
            graph_id
            for node in visited_nodes.values()
            if (graph_id := _impact_node_graph_id(node, assets_by_id=assets_by_id)) is not None
        ]
    return result


def query_topology_impact(
    db: Session,
    *,
    asset_id: Optional[int] = None,
    node_id: Optional[str] = None,
    generic_id: Optional[str] = None,
    node_type: Optional[str] = None,
) -> dict[str, Any]:
    return _query_topology_impact_core(
        db,
        asset_id=asset_id,
        node_id=node_id,
        generic_id=generic_id,
        node_type=node_type,
    )


# ---------------------------------------------------------------------------
# Pluggable CMDB asset discovery (K8s / Prometheus built-ins)
# ---------------------------------------------------------------------------


class DiscoveryFetchError(RuntimeError):
    """Raised when a configured discovery source cannot be fetched or decoded."""


@dataclass(frozen=True)
class DiscoveredAsset:
    """Normalized asset candidate produced by any discovery provider."""

    hostname: str
    ip: str = ""
    status: str = "unknown"
    group_name: str = "自动发现"
    region: str = ""
    os_info: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()


class DiscoveryProvider:
    """Base class for pluggable discovery providers.

    Register an instance with :func:`register_discovery_provider`; the router will call
    :meth:`fetch` only when :meth:`missing_config` is empty. Providers must never return
    fabricated assets: raise ``DiscoveryFetchError`` when the upstream source is unreachable
    or malformed.
    """

    name: str = ""
    required_env: tuple[str, ...] = ()

    def missing_config(self) -> list[str]:
        return [key for key in self.required_env if not os.environ.get(key, "").strip()]

    def fetch(self) -> list[DiscoveredAsset]:
        raise NotImplementedError


_DISCOVERY_HTTP_TIMEOUT_SECONDS = 10.0
_DISCOVERY_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _http_get_json(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DiscoveryFetchError("发现源地址必须是合法 http(s) URL")
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "aether-ops-cmdb-discovery/1.0", **(headers or {})},
        method="GET",
    )
    try:
        with urllib.request.urlopen(  # noqa: S310 - scheme is restricted to http/https above
            request, timeout=_DISCOVERY_HTTP_TIMEOUT_SECONDS, context=ssl_context
        ) as response:
            body = response.read(_DISCOVERY_MAX_RESPONSE_BYTES + 1)
            if len(body) > _DISCOVERY_MAX_RESPONSE_BYTES:
                raise DiscoveryFetchError("发现源响应体超过 8MiB 上限")
            try:
                return json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise DiscoveryFetchError("发现源响应不是合法 JSON") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DiscoveryFetchError(f"发现源请求失败：{type(exc).__name__}") from exc


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


class KubernetesDiscoveryProvider(DiscoveryProvider):
    """Read Kubernetes Node objects from the cluster API as host assets."""

    name = "k8s"
    required_env = ("OPS_K8S_DISCOVERY_URL",)

    def fetch(self) -> list[DiscoveredAsset]:
        base = os.environ.get("OPS_K8S_DISCOVERY_URL", "").strip().rstrip("/")
        token = os.environ.get("OPS_K8S_DISCOVERY_TOKEN", "").strip()
        ca_file = os.environ.get("OPS_K8S_DISCOVERY_CA_FILE", "").strip()
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        ssl_context: Optional[ssl.SSLContext] = None
        if base.startswith("https://") and ca_file:
            try:
                ssl_context = ssl.create_default_context(cafile=ca_file)
            except (OSError, ssl.SSLError) as exc:
                raise DiscoveryFetchError("K8s 发现源 CA 文件不可读取") from exc
        url = base if base.endswith("/api/v1/nodes") else base + "/api/v1/nodes"
        payload = _http_get_json(url, headers=headers, ssl_context=ssl_context)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise DiscoveryFetchError("K8s 节点列表响应格式不合法")
        result: list[DiscoveredAsset] = []
        for item in _as_list(payload.get("items")):
            if not isinstance(item, dict):
                continue
            metadata = _as_dict(item.get("metadata"))
            status_obj = _as_dict(item.get("status"))
            hostname = str(metadata.get("name") or "").strip()
            if not hostname:
                continue
            addresses = _as_list(status_obj.get("addresses"))
            internal_ip = ""
            for address in addresses:
                if isinstance(address, dict) and address.get("type") == "InternalIP":
                    internal_ip = str(address.get("address") or "").strip()
                    break
            conditions = _as_list(status_obj.get("conditions"))
            ready = next(
                (
                    _as_dict(condition).get("status")
                    for condition in conditions
                    if isinstance(condition, dict) and condition.get("type") == "Ready"
                ),
                None,
            )
            asset_status = "online" if ready == "True" else ("offline" if ready == "False" else "unknown")
            labels = _as_dict(metadata.get("labels"))
            node_info = _as_dict(status_obj.get("nodeInfo"))
            tags = ["discovered:k8s", "managed-by:k8s", f"kubernetes.io/hostname={hostname}"]
            for key in ("topology.kubernetes.io/region", "topology.kubernetes.io/zone"):
                if labels.get(key):
                    tags.append(f"{key}={labels[key]}")
            result.append(
                DiscoveredAsset(
                    hostname=hostname,
                    ip=internal_ip,
                    status=asset_status,
                    group_name="K8s 集群节点",
                    region=str(labels.get("topology.kubernetes.io/region") or ""),
                    os_info=str(node_info.get("osImage") or node_info.get("kubeletVersion") or "")[:128],
                    description=f"Kubernetes 自动发现节点 {hostname}",
                    tags=tuple(tags),
                )
            )
        return result


class PrometheusDiscoveryProvider(DiscoveryProvider):
    """Read active Prometheus scrape targets and map reachable instances to host assets."""

    name = "prometheus"
    required_env = ("OPS_PROMETHEUS_DISCOVERY_URL",)

    def fetch(self) -> list[DiscoveredAsset]:
        base = os.environ.get("OPS_PROMETHEUS_DISCOVERY_URL", "").strip().rstrip("/")
        token = os.environ.get("OPS_PROMETHEUS_DISCOVERY_TOKEN", "").strip()
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = base if base.endswith("/api/v1/targets") else base + "/api/v1/targets"
        payload = _http_get_json(url, headers=headers)
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise DiscoveryFetchError("Prometheus targets 响应不是 success 状态")
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("activeTargets"), list):
            raise DiscoveryFetchError("Prometheus targets 响应格式不合法")
        by_hostname: dict[str, DiscoveredAsset] = {}
        for target in _as_list(data.get("activeTargets")):
            if not isinstance(target, dict):
                continue
            labels = _as_dict(target.get("labels"))
            discovered = _as_dict(target.get("discoveredLabels"))
            instance = str(labels.get("instance") or target.get("scrapeUrl") or "").strip()
            instance_host = instance
            instance_port = ""
            if "://" in instance_host:
                instance_host = urllib.parse.urlparse(instance_host).hostname or ""
            if instance_host.count(":") == 1 and not instance_host.startswith("["):
                instance_host, instance_port = instance_host.rsplit(":", 1)
                instance_port = instance_port if instance_port.isdigit() else ""
            hostname = str(
                labels.get("node")
                or labels.get("hostname")
                or labels.get("node_name")
                or discovered.get("__meta_kubernetes_node_name")
                or instance_host
                or ""
            ).strip()
            if not hostname:
                continue
            ip_candidate = instance_host if _is_ip(instance_host) else ""
            job = str(labels.get("job") or "")
            health = str(target.get("health") or "").lower()
            status = "online" if health == "up" else ("offline" if health == "down" else "unknown")
            tags = tuple(
                item
                for item in (
                    "discovered:prometheus",
                    "managed-by:prometheus",
                    f"prometheus:job={job}" if job else "",
                    f"prometheus:instance={instance}" if instance else "",
                )
                if item
            )
            existing = by_hostname.get(hostname)
            if existing is None or (not existing.ip and ip_candidate):
                by_hostname[hostname] = DiscoveredAsset(
                    hostname=hostname,
                    ip=ip_candidate,
                    status=status,
                    group_name="Prometheus 监控目标",
                    region="",
                    os_info="",
                    description=f"Prometheus 自动发现 target job={job or '-'} instance={instance or '-'}",
                    tags=tags,
                )
        return list(by_hostname.values())


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
        return True
    except ValueError:
        return False


_DISCOVERY_REGISTRY: dict[str, DiscoveryProvider] = {}
_DISCOVERY_ALIASES = {"kubernetes": "k8s", "prom": "prometheus"}


def _normalize_provider_name(name: str) -> str:
    normalized = str(name or "").strip().lower()
    return _DISCOVERY_ALIASES.get(normalized, normalized)


def register_discovery_provider(provider: DiscoveryProvider, *, replace: bool = False) -> None:
    name = _normalize_provider_name(provider.name)
    if not name:
        raise ValueError("发现源 provider.name 不能为空")
    if name in _DISCOVERY_REGISTRY and not replace:
        raise ValueError(f"发现源 {name} 已注册；如需替换请显式 replace=True")
    _DISCOVERY_REGISTRY[name] = provider


def list_discovery_providers() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for name in sorted(_DISCOVERY_REGISTRY):
        provider = _DISCOVERY_REGISTRY[name]
        missing = provider.missing_config()
        result.append(
            {
                "provider": name,
                "configured": not missing,
                "status": "configured" if not missing else "unconfigured",
                "required_env": list(provider.required_env),
                "missing_config": missing,
            }
        )
    return result


def sync_discovered_assets(
    db: Session,
    *,
    provider_name: str,
    actor: User,
    dry_run: bool = False,
    client_ip: str = "127.0.0.1",
) -> dict[str, Any]:
    """Run a provider and idempotently upsert only assets it owns.

    Manually curated assets sharing a hostname are counted as ``skipped_manual`` and are
    never overwritten. Tags ending in ``managed-by:<provider>`` mark discovery ownership.
    """
    name = _normalize_provider_name(provider_name)
    provider = _DISCOVERY_REGISTRY.get(name)
    if provider is None:
        raise HTTPException(
            status_code=400,
            detail=f"不支持或未注册的发现源 {provider_name!r}；可用: {sorted(_DISCOVERY_REGISTRY)}",
        )
    missing = provider.missing_config()
    base_result: dict[str, Any] = {
        "provider": name,
        "dry_run": bool(dry_run),
        "discovered": 0,
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped_manual": 0,
        "failed": 0,
        "errors": [],
        "missing_config": missing,
    }
    if missing:
        base_result.update(
            {
                "status": "unconfigured",
                "message": "发现源尚未配置，未访问外部系统，未写入任何资产",
                "items": [],
            }
        )
        return base_result
    try:
        candidates = provider.fetch()
    except DiscoveryFetchError as exc:
        base_result.update({"status": "failed", "message": str(exc), "items": []})
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=f"自动发现失败（未写入资产）: {exc}",
            client_ip=client_ip,
            status="failed",
        )
        return base_result
    except Exception as exc:  # A broken third-party plugin must surface as failure, not fake success.
        base_result.update(
            {"status": "failed", "message": f"发现源插件执行异常：{type(exc).__name__}", "items": []}
        )
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=f"自动发现插件异常（未写入资产）: {type(exc).__name__}",
            client_ip=client_ip,
            status="failed",
        )
        return base_result

    now = utc_now()
    base_result["discovered"] = len(candidates)
    ownership_tag = f"managed-by:{name}"
    items: list[dict[str, Any]] = []
    created_rows: list[ServerAsset] = []
    updated_rows: list[tuple[ServerAsset, list[str]]] = []
    existing_rows = db.query(ServerAsset).order_by(ServerAsset.id.asc()).all()
    by_hostname = {str(row.hostname).casefold(): row for row in existing_rows}
    seen_hostnames: set[str] = set()
    for candidate in candidates:
        try:
            hostname = str(candidate.hostname or "").strip()
            if not hostname or len(hostname) > 128:
                raise ValueError("hostname 为空或超过 128 字符")
            host_key = hostname.casefold()
            if host_key in seen_hostnames:
                base_result["unchanged"] += 1
                continue
            seen_hostnames.add(host_key)
            ip_value = str(candidate.ip or "").strip()
            if ip_value:
                try:
                    ipaddress.ip_address(ip_value)
                except ValueError as exc:
                    raise ValueError(f"{hostname}: IP 地址不合法 {ip_value!r}") from exc
            status_value = str(candidate.status or "unknown").strip().lower()
            if status_value not in ("online", "offline", "warning", "critical", "degraded", "unknown"):
                status_value = "unknown"
            tags = sorted({str(tag).strip() for tag in candidate.tags if str(tag).strip()} | {ownership_tag})
            existing = by_hostname.get(host_key)
            if existing is None:
                if dry_run:
                    items.append({"hostname": hostname, "action": "would_create", "status": status_value})
                    base_result["created"] += 1
                    continue
                row = ServerAsset(
                    hostname=hostname,
                    ip=ip_value,
                    port=22,
                    ssh_user="discovered",
                    # Do not use "simulated" or a made-up auth type here: existing
                    # monitor_service falls through to fake telemetry drift for unknown
                    # auth types. "password" with blank credentials enters only the real
                    # TCP/SSH probe paths, which fail honestly and never invent metrics.
                    auth_type="password",
                    ssh_password="",
                    ssh_key="",
                    ssh_host_key_fingerprint="",
                    group_name=str(candidate.group_name or "自动发现")[:64],
                    region=str(candidate.region or "")[:64],
                    os_info=str(candidate.os_info or "")[:128],
                    cpu_cores=0,
                    memory_gb=0.0,
                    disk_gb=0.0,
                    tags=json.dumps(tags, ensure_ascii=False),
                    description=str(candidate.description or "")[:2000],
                    status=status_value,
                    cpu_usage=0.0,
                    mem_usage=0.0,
                    disk_usage=0.0,
                    disk_io_mbps=0.0,
                    net_in_kbps=0.0,
                    net_out_kbps=0.0,
                    load_avg=0.0,
                    services_json="{}",
                    last_heartbeat=None,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                created_rows.append(row)
                by_hostname[host_key] = row
                items.append({"hostname": hostname, "action": "created", "status": status_value})
                base_result["created"] += 1
                continue
            existing_tags = [str(tag) for tag in _loads_json(existing.tags, [])]
            if ownership_tag not in existing_tags:
                base_result["skipped_manual"] += 1
                items.append({"hostname": hostname, "action": "skipped_manual", "asset_id": int(existing.id)})
                continue
            changes: dict[str, Any] = {}
            if status_value != (existing.status or ""):
                changes["status"] = status_value
            if ip_value and ip_value != (existing.ip or ""):
                changes["ip"] = ip_value
            if candidate.group_name and str(candidate.group_name)[:64] != (existing.group_name or ""):
                changes["group_name"] = str(candidate.group_name)[:64]
            if candidate.region and str(candidate.region)[:64] != (existing.region or ""):
                changes["region"] = str(candidate.region)[:64]
            if candidate.os_info and str(candidate.os_info)[:128] != (existing.os_info or ""):
                changes["os_info"] = str(candidate.os_info)[:128]
            if candidate.description and str(candidate.description)[:2000] != (existing.description or ""):
                changes["description"] = str(candidate.description)[:2000]
            merged_tags = sorted(set(existing_tags) | set(tags))
            if merged_tags != sorted(existing_tags):
                changes["tags"] = json.dumps(merged_tags, ensure_ascii=False)
            if not changes:
                base_result["unchanged"] += 1
                items.append({"hostname": hostname, "action": "unchanged", "asset_id": int(existing.id)})
                continue
            if dry_run:
                items.append(
                    {
                        "hostname": hostname,
                        "action": "would_update",
                        "asset_id": int(existing.id),
                        "fields": sorted(changes),
                    }
                )
                base_result["updated"] += 1
                continue
            for field_name, field_value in changes.items():
                setattr(existing, field_name, field_value)
            existing.updated_at = now
            updated_rows.append((existing, sorted(changes)))
            items.append(
                {
                    "hostname": hostname,
                    "action": "updated",
                    "asset_id": int(existing.id),
                    "fields": sorted(changes),
                }
            )
            base_result["updated"] += 1
        except Exception as exc:
            base_result["failed"] += 1
            base_result["errors"].append(f"{type(exc).__name__}: {exc}")
            items.append({"hostname": str(getattr(candidate, "hostname", "")), "action": "failed", "error": str(exc)})
    base_result["items"] = items
    base_result["status"] = "success" if base_result["failed"] == 0 else "partial"
    base_result["message"] = (
        "已同步自动发现资产"
        if not dry_run
        else "dry-run 仅计算同步计划，未写入资产"
    )
    if not dry_run and (created_rows or updated_rows):
        db.flush()
        if created_rows:
            # ServerAsset.last_heartbeat has a model-level default; a discovery timestamp
            # is not a real agent heartbeat, so keep the column NULL for new assets.
            for created_row in created_rows:
                created_row.last_heartbeat = None
            db.flush()
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=(
                f"自动发现同步: discovered={len(candidates)}, created={base_result['created']}, "
                f"updated={base_result['updated']}, unchanged={base_result['unchanged']}, "
                f"skipped_manual={base_result['skipped_manual']}, failed={base_result['failed']}"
            ),
            client_ip=client_ip,
            status="success" if base_result["failed"] == 0 else "failed",
            commit=False,
        )
        db.commit()
    elif not dry_run:
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=(
                f"自动发现同步无变更: discovered={len(candidates)}, unchanged={base_result['unchanged']}, "
                f"skipped_manual={base_result['skipped_manual']}, failed={base_result['failed']}"
            ),
            client_ip=client_ip,
            status="success" if base_result["failed"] == 0 else "failed",
        )
    return base_result


register_discovery_provider(KubernetesDiscoveryProvider())
register_discovery_provider(PrometheusDiscoveryProvider())
