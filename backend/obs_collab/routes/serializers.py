"""Response serializers for the observability and collaboration router."""

from __future__ import annotations

from backend.core.time_utils import utc_iso_z
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsIncidentResponder,
    ObsIncidentTimeline,
    ObsLogEntry,
    ObsOncallShift,
    ObsRoutingRule,
    ObsTraceSpan,
    ObsWikiDoc,
)
from backend.obs_collab.routes.common import _loads

# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def _serialize_rule(row: ObsAlertRule) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "target": row.target,
        "metric": row.metric,
        "operator": row.operator,
        "threshold": row.threshold,
        "unit": row.unit or "",
        "duration_seconds": row.duration_seconds,
        "severity": row.severity,
        "enabled": bool(row.enabled),
        "state": row.state,
        "channels": _loads(row.channels_json, []),
        "last_fired_at": utc_iso_z(row.last_fired_at),
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _serialize_routing(row: ObsRoutingRule) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "match_severity": row.match_severity or "",
        "match_target": row.match_target or "",
        "channels": _loads(row.channels_json, []),
        "dedup_window_seconds": row.dedup_window_seconds,
        "enabled": bool(row.enabled),
        "description": row.description or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _serialize_log(row: ObsLogEntry) -> dict:
    return {
        "id": row.id,
        "ts": utc_iso_z(row.ts),
        "service": row.service,
        "level": row.level,
        "message": row.message,
        "trace_id": row.trace_id or "",
        "host": row.host or "",
    }


def _serialize_span(row: ObsTraceSpan) -> dict:
    return {
        "id": row.id,
        "trace_id": row.trace_id,
        "span_id": row.span_id,
        "parent_span_id": row.parent_span_id or "",
        "service": row.service,
        "operation": row.operation,
        "status": row.status,
        "duration_ms": row.duration_ms,
        "started_at": utc_iso_z(row.started_at),
        "attributes": _loads(row.attributes_json, {}),
    }


def _serialize_oncall(row: ObsOncallShift) -> dict:
    return {
        "id": row.id,
        "shift_date": row.shift_date,
        "day_label": row.day_label or "",
        "primary_name": row.primary_name,
        "secondary_name": row.secondary_name or "",
        "manager_name": row.manager_name or "",
        "phone_masked": row.phone_masked or "",
        "shift_range": row.shift_range or "",
        "changed": bool(row.changed),
        "change_note": row.change_note or "",
        "changed_by": row.changed_by or "",
        "updated_at": utc_iso_z(row.updated_at),
    }


def _serialize_timeline(row: ObsIncidentTimeline) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "actor": row.actor or "",
        "text": row.text,
        "created_at": utc_iso_z(row.created_at),
    }


def _serialize_responder(row: ObsIncidentResponder) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "role": row.role or "",
        "team": row.team or "",
        "state": row.state,
        "acked_at": utc_iso_z(row.acked_at),
    }


def _serialize_incident(row: ObsIncident, *, detail: bool = False) -> dict:
    data = {
        "id": row.id,
        "code": row.code,
        "title": row.title,
        "severity": row.severity,
        "status": row.status,
        "summary": row.summary or "",
        "commander": row.commander or "",
        "owner": row.owner or "",
        "impact": _loads(row.impact_json, []),
        "systems": _loads(row.systems_json, []),
        "alert_rule_id": row.alert_rule_id,
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
        "resolved_at": utc_iso_z(row.resolved_at),
        "promoted_wiki_id": row.promoted_wiki_id,
        "timeline_count": len(row.timeline),
        "responder_count": len(row.responders),
    }
    if detail:
        data["timeline"] = [_serialize_timeline(t) for t in row.timeline]
        data["responders"] = [_serialize_responder(r) for r in row.responders]
    return data


def _serialize_wiki(row: ObsWikiDoc) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "category": row.category,
        "tags": _loads(row.tags_json, []),
        "summary": row.summary or "",
        "content_md": row.content_md or "",
        "source_incident_id": row.source_incident_id,
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
