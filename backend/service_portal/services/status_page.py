"""Public status page aggregation: evidence-based health by product line and tier."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application, AppServer
from backend.models.models import AlertEvent, ServerAsset, User
from backend.models.obs_collab import ObsIncident
from backend.qa_gate.gate import application_class
from backend.service_portal.services.common import (
    OPEN_ALERT_STATUSES,
    SLA_UNCONFIGURED_REASON,
    SLA_WINDOW_DAYS,
    TIER_LABELS,
    TIER_SLA_TARGETS,
    _health_label,
    _loads_json,
)
from backend.services.cmdb_topology import canonical_tier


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
