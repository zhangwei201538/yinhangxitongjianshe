"""Unified read views and state sync between legacy alerting and obs domain models."""

from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AlertCollaboration, Application
from backend.models.models import AlertRule
from backend.models.obs_collab import ObsAlertRule, ObsIncident, ObsIncidentTimeline


def _json_list(raw: Optional[str]) -> list[Any]:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _legacy_severity(value: str) -> str:
    return {"P1": "critical", "P2": "warning", "P3": "info", "P4": "info"}.get(str(value).upper(), "warning")


def _obs_severity(value: str) -> str:
    return {"critical": "P1", "warning": "P2", "info": "P4", "error": "P1", "debug": "P4"}.get(str(value).lower(), "P2")


def list_unified_alert_rules(db: Session) -> list[dict[str, Any]]:
    """Return one queryable shape over legacy AlertRule and ObsAlertRule rows."""
    items: list[dict[str, Any]] = []
    for row in db.query(AlertRule).order_by(AlertRule.id.asc()).all():
        items.append(
            {
                "id": row.id,
                "source": "legacy",
                "source_id": row.id,
                "code": "",
                "name": row.name,
                "metric": row.metric,
                "operator": row.operator,
                "threshold": float(row.threshold or 0),
                "severity": row.severity,
                "target": row.target_group or "ALL",
                "duration_seconds": int(row.for_seconds or 0),
                "enabled": bool(row.enabled),
                "state": "enabled" if row.enabled else "disabled",
                "channels": _json_list(row.channel_ids),
                "updated_at": utc_iso_z(row.updated_at or row.created_at),
            }
        )
    for row in db.query(ObsAlertRule).order_by(ObsAlertRule.id.asc()).all():
        items.append(
            {
                "id": row.id,
                "source": "obs",
                "source_id": row.id,
                "code": row.code,
                "name": row.name,
                "metric": row.metric,
                "operator": row.operator,
                "threshold": float(row.threshold or 0),
                "severity": row.severity,
                "target": row.target,
                "duration_seconds": int(row.duration_seconds or 0),
                "enabled": bool(row.enabled),
                "state": row.state,
                "channels": _json_list(row.channels_json),
                "updated_at": utc_iso_z(row.updated_at or row.created_at),
            }
        )
    return items


def sync_obs_rule_to_legacy(db: Session, obs_rule: ObsAlertRule) -> AlertRule:
    """Idempotently upsert an obs rule into the legacy alert evaluator."""
    mirror_name = f"[OBS:{obs_rule.code}] {obs_rule.name}"
    row = db.query(AlertRule).filter(AlertRule.name == mirror_name).first()
    if row is None:
        row = AlertRule(name=mirror_name)
        db.add(row)
    row.metric = obs_rule.metric
    row.operator = obs_rule.operator
    row.threshold = float(obs_rule.threshold)
    row.severity = _legacy_severity(obs_rule.severity)
    row.target_group = obs_rule.target or "ALL"
    row.for_seconds = int(obs_rule.duration_seconds or 0)
    row.denoise_window_seconds = int(obs_rule.duration_seconds or 0)
    row.enabled = bool(obs_rule.enabled)
    row.channel_ids = "[]"
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    return row


def list_unified_incidents(db: Session) -> list[dict[str, Any]]:
    """Unify AlertCollaboration work orders and ObsIncident response records."""
    apps = {row.id: row for row in db.query(Application).all()}
    items: list[dict[str, Any]] = []
    for row in db.query(AlertCollaboration).order_by(AlertCollaboration.id.asc()).all():
        app_obj = apps.get(row.app_id)
        items.append(
            {
                "id": f"collaboration:{row.id}",
                "source": "collaboration",
                "source_id": row.id,
                "entity_id": row.id,
                "code": f"COLLAB-{row.id}",
                "title": row.title,
                "severity": row.severity,
                "status": row.status,
                "summary": row.summary or "",
                "application": app_obj.code if app_obj is not None else "",
                "created_by": row.created_by or "",
                "created_at": utc_iso_z(row.created_at),
                "updated_at": utc_iso_z(row.updated_at),
            }
        )
    for row in db.query(ObsIncident).order_by(ObsIncident.id.asc()).all():
        items.append(
            {
                "id": f"obs:{row.id}",
                "source": "obs",
                "source_id": row.id,
                "entity_id": row.id,
                "code": row.code,
                "title": row.title,
                "severity": row.severity,
                "status": row.status,
                "summary": row.summary or "",
                "application": ",".join(str(x) for x in _json_list(row.systems_json)),
                "created_by": row.created_by or "",
                "created_at": utc_iso_z(row.created_at),
                "updated_at": utc_iso_z(row.updated_at),
            }
        )
    return items


def sync_alert_collaboration_to_incident(db: Session, collab: AlertCollaboration) -> ObsIncident:
    """Idempotently mirror a collaboration ticket into ObsIncident by deterministic code."""
    code = f"COLLAB-{collab.id}"
    row = db.query(ObsIncident).filter(ObsIncident.code == code).first()
    app_obj = db.get(Application, collab.app_id)
    now = utc_now()
    created = row is None
    old_status = row.status if row is not None else ""
    if row is None:
        row = ObsIncident(
            code=code,
            title=collab.title,
            severity=_obs_severity(collab.severity),
            status=collab.status,
            summary=collab.summary or "",
            commander="",
            owner="",
            impact_json="[]",
            systems_json=json.dumps([app_obj.code] if app_obj is not None else [], ensure_ascii=False),
            created_by=(collab.created_by or "system")[:64],
            created_at=collab.created_at or now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
    else:
        row.title = collab.title
        row.severity = _obs_severity(collab.severity)
        row.status = collab.status
        row.summary = collab.summary or ""
        row.systems_json = json.dumps([app_obj.code] if app_obj is not None else [], ensure_ascii=False)
        row.updated_at = now
        row.resolved_at = now if row.status == "resolved" else None
    if created:
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="system",
                actor="sync",
                text=f"由告警协同单 #{collab.id} 同步创建",
                created_at=now,
            )
        )
    elif old_status != row.status:
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="system",
                actor="sync",
                text=f"状态由 {old_status} 同步为 {row.status}",
                created_at=now,
            )
        )
    db.commit()
    db.refresh(row)
    return row
