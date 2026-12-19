"""REST API for 可观测性与协同中心 (bank-observability-collab)."""

from __future__ import annotations

import json
import math
import secrets
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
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
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/obs", tags=["可观测性与协同中心 (bank-observability-collab)"])

SEVERITIES = {"P1", "P2", "P3", "P4"}
OPERATORS = {">", ">=", "<", "<=", "==", "!="}
CHANNELS = {"钉钉", "企微", "短信", "邮件", "Webhook"}
LOG_LEVELS = {"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}
INCIDENT_STATUSES = {"open", "investigating", "resolved"}
WIKI_CATEGORIES = {"sop", "runbook", "postmortem", "faq"}
TIMELINE_KINDS = {"system", "notify", "human", "comms"}
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(db: Session, user: User, request: Request, action: str, target: str, detail: str = "") -> None:
    record_audit(
        db,
        username=user.username,
        module="OBSERVABILITY",
        action=action,
        target=target,
        detail=detail,
        client_ip=_client_ip(request),
    )


def _loads(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _normalize_channels(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for item in values:
        name = (item or "").strip()
        if name not in CHANNELS:
            raise HTTPException(status_code=400, detail=f"不支持的通知渠道: {name}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _check_finite(value: float, label: str) -> float:
    if not math.isfinite(value):
        raise HTTPException(status_code=422, detail=f"{label}必须为有限数值")
    return float(value)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class RuleCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    target: str = Field("GLOBAL", min_length=1, max_length=64)
    metric: str = Field(..., min_length=1, max_length=128)
    operator: str = Field(">", max_length=8)
    threshold: float
    unit: str = Field("", max_length=32)
    duration_seconds: int = Field(300, ge=0, le=86400)
    severity: str = Field("P2", max_length=16)
    enabled: bool = True
    channels: list[str] = Field(default_factory=list)


class RuleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    target: Optional[str] = Field(None, min_length=1, max_length=64)
    metric: Optional[str] = Field(None, min_length=1, max_length=128)
    operator: Optional[str] = None
    threshold: Optional[float] = None
    unit: Optional[str] = Field(None, max_length=32)
    duration_seconds: Optional[int] = Field(None, ge=0, le=86400)
    severity: Optional[str] = None
    enabled: Optional[bool] = None
    channels: Optional[list[str]] = None


class RuleEvaluate(BaseModel):
    value: float
    create_incident: bool = False


class RoutingCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    match_severity: str = Field("", max_length=16)
    match_target: str = Field("", max_length=64)
    channels: list[str] = Field(default_factory=list)
    dedup_window_seconds: int = Field(300, ge=0, le=86400)
    enabled: bool = True
    description: str = Field("", max_length=512)


class RoutingUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    match_severity: Optional[str] = Field(None, max_length=16)
    match_target: Optional[str] = Field(None, max_length=64)
    channels: Optional[list[str]] = None
    dedup_window_seconds: Optional[int] = Field(None, ge=0, le=86400)
    enabled: Optional[bool] = None
    description: Optional[str] = Field(None, max_length=512)


class LogIngest(BaseModel):
    service: str = Field(..., min_length=1, max_length=96)
    level: str = Field("INFO", max_length=16)
    message: str = Field(..., min_length=1, max_length=8000)
    trace_id: str = Field("", max_length=64)
    host: str = Field("", max_length=96)


class SpanIngest(BaseModel):
    trace_id: str = Field(..., min_length=1, max_length=64)
    span_id: str = Field(..., min_length=1, max_length=32)
    parent_span_id: str = Field("", max_length=32)
    service: str = Field(..., min_length=1, max_length=96)
    operation: str = Field(..., min_length=1, max_length=160)
    status: str = Field("ok", max_length=16)
    duration_ms: float = Field(0, ge=0)
    attributes: dict[str, Any] = Field(default_factory=dict)


class OncallUpdate(BaseModel):
    primary_name: str = Field(..., min_length=1, max_length=64)
    secondary_name: str = Field("", max_length=64)
    manager_name: str = Field("", max_length=64)
    phone_masked: str = Field("", max_length=32)
    change_note: str = Field("", max_length=512)


class IncidentCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    severity: str = Field("P2", max_length=16)
    summary: str = Field("", max_length=8000)
    commander: str = Field("", max_length=64)
    owner: str = Field("", max_length=64)
    impact: list[str] = Field(default_factory=list)
    systems: list[str] = Field(default_factory=list)
    alert_rule_id: Optional[int] = None
    responders: list[dict[str, str]] = Field(default_factory=list)


class IncidentStatusUpdate(BaseModel):
    status: str = Field(..., max_length=24)
    summary: Optional[str] = Field(None, max_length=8000)


class TimelineCreate(BaseModel):
    kind: str = Field("human", max_length=16)
    text: str = Field(..., min_length=1, max_length=4000)


class ResponderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    role: str = Field("处置成员", max_length=64)
    team: str = Field("", max_length=64)


class PromoteWikiBody(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    extra_notes: str = Field("", max_length=8000)


class WikiCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field("runbook", max_length=32)
    tags: list[str] = Field(default_factory=list)
    summary: str = Field("", max_length=512)
    content_md: str = Field("", max_length=100000)


class WikiUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    category: Optional[str] = None
    tags: Optional[list[str]] = None
    summary: Optional[str] = Field(None, max_length=512)
    content_md: Optional[str] = Field(None, max_length=100000)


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


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


@router.get("/overview")
def obs_overview(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.seed import DEMO_LOGS, DEMO_ROUTING, DEMO_RULES, DEMO_TRACES, DEMO_WIKI

    seeded = 0
    total = 0
    rule_codes = {row[0] for row in DEMO_RULES}
    for (code,) in db.query(ObsAlertRule.code).all():
        total += 1
        seeded += int(code in rule_codes)
    routing_names = {row[0] for row in DEMO_ROUTING}
    for (name,) in db.query(ObsRoutingRule.name).all():
        total += 1
        seeded += int(name in routing_names)
    demo_log_keys = {(row[0], row[2], row[3]) for row in DEMO_LOGS}
    for row in db.query(ObsLogEntry).all():
        total += 1
        seeded += int((row.service, row.message, row.trace_id) in demo_log_keys)
    trace_ids = set(DEMO_TRACES)
    for trace_id in {row[0] for row in db.query(ObsTraceSpan.trace_id).distinct().all()}:
        total += 1
        seeded += int(trace_id in trace_ids)
    wiki_titles = {row["title"] for row in DEMO_WIKI}
    for (title,) in db.query(ObsWikiDoc.title).all():
        total += 1
        seeded += int(title in wiki_titles)
    for (code,) in db.query(ObsIncident.code).all():
        total += 1
        seeded += int(code == "INC-DEMO-014")
    real = total - seeded
    if seeded > 0 and real == 0:
        data_source, demo_seeded = "seeded_demo", True
    elif seeded > 0 and real > 0:
        data_source, demo_seeded = "mixed", True
    else:
        data_source, demo_seeded = "live", False
    rules = db.query(ObsAlertRule).all()
    enabled = [r for r in rules if r.enabled]
    firing = [r for r in enabled if r.state == "firing"]
    healthy = len(enabled) - len(firing)
    health_rate = round((healthy / len(enabled) * 100), 2) if enabled else 100.0
    by_severity: dict[str, int] = {}
    for rule in firing:
        by_severity[rule.severity] = by_severity.get(rule.severity, 0) + 1
    open_incidents = db.query(ObsIncident).filter(ObsIncident.status != "resolved").count()
    today = utc_now().date().isoformat()
    shift = db.query(ObsOncallShift).filter(ObsOncallShift.shift_date == today).first()
    return {
        "rules_total": len(rules),
        "rules_enabled": len(enabled),
        "rules_firing": len(firing),
        "rule_health_rate": health_rate,
        "firing_by_severity": by_severity,
        "routing_rules_enabled": db.query(ObsRoutingRule).filter(ObsRoutingRule.enabled == True).count(),  # noqa: E712
        "logs_total": db.query(ObsLogEntry).count(),
        "traces_total": db.query(func.count(func.distinct(ObsTraceSpan.trace_id))).scalar() or 0,
        "open_incidents": open_incidents,
        "wiki_docs": db.query(ObsWikiDoc).count(),
        "today_oncall": _serialize_oncall(shift) if shift else None,
        "data_source": data_source,
        "demo_seeded": demo_seeded,
    }


# ---------------------------------------------------------------------------
# Alert rules & routing rules
# ---------------------------------------------------------------------------


def _validate_rule_fields(data: dict) -> None:
    if "severity" in data and data["severity"] not in SEVERITIES:
        raise HTTPException(status_code=400, detail="告警级别只能是 P1 / P2 / P3 / P4")
    if "operator" in data and data["operator"] not in OPERATORS:
        raise HTTPException(status_code=400, detail="比较运算符只能是 > >= < <= == !=")
    if "threshold" in data and data["threshold"] is not None:
        data["threshold"] = _check_finite(data["threshold"], "阈值")
    if "channels" in data and data["channels"] is not None:
        data["channels"] = _normalize_channels(data["channels"])


@router.get("/rules")
def list_rules(
    target: Optional[str] = Query(None),
    enabled: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(ObsAlertRule)
    if target:
        query = query.filter(ObsAlertRule.target == target)
    if enabled is not None:
        query = query.filter(ObsAlertRule.enabled == enabled)
    rows = query.order_by(ObsAlertRule.id.asc()).all()
    return [_serialize_rule(r) for r in rows]


@router.post("/rules", status_code=status.HTTP_201_CREATED)
def create_rule(
    payload: RuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    data = payload.model_dump()
    _validate_rule_fields(data)
    channels = data.pop("channels")
    row = ObsAlertRule(
        code=f"R-{secrets.token_hex(3).upper()}",
        **data,
        channels_json=json.dumps(channels, ensure_ascii=False),
        state="ok",
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "CREATE_ALERT_RULE",
        row.code,
        f"新增阈值规则 {row.name}: {row.metric} {row.operator} {row.threshold}{row.unit}",
    )
    return _serialize_rule(row)


@router.put("/rules/{rule_id}")
def update_rule(
    rule_id: int,
    payload: RuleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsAlertRule, rule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    data = payload.model_dump(exclude_unset=True)
    _validate_rule_fields(data)
    channels = data.pop("channels", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    if channels is not None:
        row.channels_json = json.dumps(channels, ensure_ascii=False)
    if not row.enabled:
        row.state = "ok"
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "UPDATE_ALERT_RULE",
        row.code,
        f"更新规则 {row.name}: enabled={row.enabled}, threshold={row.threshold}{row.unit}",
    )
    return _serialize_rule(row)


@router.delete("/rules/{rule_id}")
def delete_rule(
    rule_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(ObsAlertRule, rule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    code = row.code
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_ALERT_RULE", code, "删除告警阈值规则")
    return {"ok": True}


def _compare(value: float, operator: str, threshold: float) -> bool:
    return {
        ">": value > threshold,
        ">=": value >= threshold,
        "<": value < threshold,
        "<=": value <= threshold,
        "==": value == threshold,
        "!=": value != threshold,
    }[operator]


@router.post("/rules/{rule_id}/evaluate")
def evaluate_rule(
    rule_id: int,
    payload: RuleEvaluate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsAlertRule, rule_id)
    if row is None:
        raise HTTPException(status_code=404, detail="告警规则不存在")
    value = _check_finite(payload.value, "指标值")
    firing = bool(row.enabled) and _compare(value, row.operator, row.threshold)
    now = utc_now()
    row.state = "firing" if firing else "ok"
    if firing:
        row.last_fired_at = now
    matched_routing = []
    if firing:
        for route in db.query(ObsRoutingRule).filter(ObsRoutingRule.enabled == True).all():  # noqa: E712
            if route.match_severity and route.match_severity != row.severity:
                continue
            if route.match_target and route.match_target != row.target:
                continue
            matched_routing.append(_serialize_routing(route))
    db.commit()
    incident = None
    if firing and payload.create_incident:
        existing = (
            db.query(ObsIncident).filter(ObsIncident.alert_rule_id == row.id, ObsIncident.status != "resolved").first()
        )
        if existing is not None:
            incident = existing
        else:
            incident = _create_incident_row(
                db,
                title=f"{row.name}（{row.target}）",
                severity=row.severity,
                summary=(
                    f"规则 {row.code} 触发：{row.metric} 当前值 {value}{row.unit} "
                    f"{row.operator} 阈值 {row.threshold}{row.unit}"
                ),
                commander=user.username,
                owner="",
                impact=[],
                systems=[row.target] if row.target else [],
                alert_rule_id=row.id,
                responders=[],
                username=user.username,
            )
            db.commit()
            db.refresh(incident)
    _audit(
        db,
        user,
        request,
        "EVALUATE_ALERT_RULE",
        row.code,
        f"指标 {row.metric}={value}{row.unit}，状态={row.state}，命中路由={[r['name'] for r in matched_routing]}",
    )
    return {
        "rule": _serialize_rule(row),
        "firing": firing,
        "matched_routing_rules": matched_routing,
        "incident": _serialize_incident(incident) if incident is not None else None,
    }


def _validate_routing_fields(data: dict) -> None:
    if "match_severity" in data and data["match_severity"] and data["match_severity"] not in SEVERITIES:
        raise HTTPException(status_code=400, detail="匹配级别只能是 P1 / P2 / P3 / P4 或留空")
    if "channels" in data and data["channels"] is not None:
        data["channels"] = _normalize_channels(data["channels"])


@router.get("/routing-rules")
def list_routing_rules(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    rows = db.query(ObsRoutingRule).order_by(ObsRoutingRule.id.asc()).all()
    return [_serialize_routing(r) for r in rows]


@router.post("/routing-rules", status_code=status.HTTP_201_CREATED)
def create_routing_rule(
    payload: RoutingCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    data = payload.model_dump()
    _validate_routing_fields(data)
    channels = data.pop("channels")
    row = ObsRoutingRule(
        **data,
        channels_json=json.dumps(channels, ensure_ascii=False),
        updated_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "CREATE_ROUTING_RULE",
        row.name,
        f"匹配 severity={row.match_severity or '*'} target={row.match_target or '*'} → {channels}",
    )
    return _serialize_routing(row)


@router.put("/routing-rules/{route_id}")
def update_routing_rule(
    route_id: int,
    payload: RoutingUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsRoutingRule, route_id)
    if row is None:
        raise HTTPException(status_code=404, detail="路由规则不存在")
    data = payload.model_dump(exclude_unset=True)
    _validate_routing_fields(data)
    channels = data.pop("channels", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    if channels is not None:
        row.channels_json = json.dumps(channels, ensure_ascii=False)
    row.updated_by = user.username
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_ROUTING_RULE", row.name, f"更新路由规则 enabled={row.enabled}")
    return _serialize_routing(row)


@router.delete("/routing-rules/{route_id}")
def delete_routing_rule(
    route_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(ObsRoutingRule, route_id)
    if row is None:
        raise HTTPException(status_code=404, detail="路由规则不存在")
    name = row.name
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_ROUTING_RULE", name, "删除告警路由规则")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Logs & traces
# ---------------------------------------------------------------------------


@router.get("/logs")
def search_logs(
    service: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    trace_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(ObsLogEntry)
    if service and service != "all":
        query = query.filter(ObsLogEntry.service == service)
    if level and level.upper() != "ALL":
        query = query.filter(ObsLogEntry.level == level.upper())
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        query = query.filter(or_(ObsLogEntry.message.ilike(like), ObsLogEntry.trace_id.ilike(like)))
    if trace_id:
        query = query.filter(ObsLogEntry.trace_id == trace_id)
    rows = query.order_by(ObsLogEntry.ts.desc(), ObsLogEntry.id.desc()).limit(limit).all()
    return [_serialize_log(r) for r in rows]


@router.post("/logs", status_code=status.HTTP_201_CREATED)
def ingest_log(
    payload: LogIngest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    level = payload.level.strip().upper()
    if level not in LOG_LEVELS:
        raise HTTPException(status_code=400, detail="日志级别只能是 DEBUG / INFO / WARN / ERROR / CRITICAL")
    row = ObsLogEntry(
        service=payload.service.strip(),
        level=level,
        message=payload.message,
        trace_id=payload.trace_id.strip(),
        host=payload.host.strip(),
        ts=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_log(row)


@router.post("/traces/spans", status_code=status.HTTP_201_CREATED)
def ingest_span(
    payload: SpanIngest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    if payload.status not in {"ok", "error"}:
        raise HTTPException(status_code=400, detail="Span 状态只能是 ok 或 error")
    duration = _check_finite(payload.duration_ms, "Span 耗时")
    if duration < 0:
        raise HTTPException(status_code=400, detail="Span 耗时不能为负")
    row = ObsTraceSpan(
        trace_id=payload.trace_id,
        span_id=payload.span_id,
        parent_span_id=payload.parent_span_id,
        service=payload.service,
        operation=payload.operation,
        status=payload.status,
        duration_ms=duration,
        started_at=utc_now(),
        attributes_json=json.dumps(payload.attributes, ensure_ascii=False, default=str)[:16000],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_span(row)


def _trace_summary(trace_id: str, spans: list[ObsTraceSpan]) -> dict:
    root = next((s for s in spans if not s.parent_span_id), None) or min(spans, key=lambda s: s.started_at)
    return {
        "trace_id": trace_id,
        "root_service": root.service,
        "root_operation": root.operation,
        "status": "error" if any(s.status == "error" for s in spans) else "ok",
        "duration_ms": root.duration_ms,
        "span_count": len(spans),
        "started_at": utc_iso_z(min(s.started_at for s in spans)),
        "services": sorted({s.service for s in spans}),
    }


@router.get("/traces")
def list_traces(
    service: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    spans = db.query(ObsTraceSpan).order_by(ObsTraceSpan.started_at.desc()).limit(5000).all()
    grouped: dict[str, list[ObsTraceSpan]] = {}
    for span in spans:
        grouped.setdefault(span.trace_id, []).append(span)
    summaries = []
    for trace_id, items in grouped.items():
        if service and service != "all" and not any(s.service == service for s in items):
            continue
        summary = _trace_summary(trace_id, items)
        if status_filter and status_filter != "all" and summary["status"] != status_filter:
            continue
        summaries.append(summary)
    summaries.sort(key=lambda s: s["started_at"] or "", reverse=True)
    return summaries[:limit]


@router.get("/traces/{trace_id}")
def get_trace(trace_id: str, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    spans = (
        db.query(ObsTraceSpan)
        .filter(ObsTraceSpan.trace_id == trace_id)
        .order_by(ObsTraceSpan.started_at.asc(), ObsTraceSpan.id.asc())
        .all()
    )
    if not spans:
        raise HTTPException(status_code=404, detail="链路不存在")
    summary = _trace_summary(trace_id, spans)
    summary["spans"] = [_serialize_span(s) for s in spans]
    return summary


# ---------------------------------------------------------------------------
# On-call roster
# ---------------------------------------------------------------------------


@router.get("/oncall")
def list_oncall(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    rows = db.query(ObsOncallShift).order_by(ObsOncallShift.shift_date.asc()).all()
    return [_serialize_oncall(r) for r in rows]


@router.put("/oncall/{shift_date}")
def upsert_oncall(
    shift_date: str,
    payload: OncallUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        day = datetime.strptime(shift_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="值班日期格式应为 YYYY-MM-DD") from exc
    row = db.query(ObsOncallShift).filter(ObsOncallShift.shift_date == shift_date).first()
    created = row is None
    if row is None:
        row = ObsOncallShift(shift_date=shift_date, day_label=WEEKDAY_LABELS[day.weekday()])
        db.add(row)
    row.primary_name = payload.primary_name.strip()
    row.secondary_name = payload.secondary_name.strip()
    row.manager_name = payload.manager_name.strip()
    row.phone_masked = payload.phone_masked.strip()
    row.changed = True
    row.change_note = payload.change_note.strip()
    row.changed_by = user.username
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "UPDATE_ONCALL",
        row.shift_date,
        (
            f"{'新增' if created else '换班'}：主值班={row.primary_name}，"
            f"备值班={row.secondary_name}，备注={row.change_note}"
            f"，值班经理={row.manager_name}"
        ),
    )
    return _serialize_oncall(row)


# ---------------------------------------------------------------------------
# Incidents & responders
# ---------------------------------------------------------------------------


def _create_incident_row(
    db: Session,
    *,
    title: str,
    severity: str,
    summary: str,
    commander: str,
    owner: str,
    impact: list[str],
    systems: list[str],
    alert_rule_id: Optional[int],
    responders: list[dict[str, str]],
    username: str,
) -> ObsIncident:
    if severity not in SEVERITIES:
        raise HTTPException(status_code=400, detail="事件级别只能是 P1 / P2 / P3 / P4")
    now = utc_now()
    row = ObsIncident(
        code=f"INC-{now:%Y%m%d}-{secrets.token_hex(2).upper()}",
        title=title.strip(),
        severity=severity,
        status="open",
        summary=summary.strip(),
        commander=commander.strip(),
        owner=owner.strip(),
        impact_json=json.dumps([str(x)[:128] for x in impact if str(x).strip()][:20], ensure_ascii=False),
        systems_json=json.dumps([str(x)[:64] for x in systems if str(x).strip()][:20], ensure_ascii=False),
        alert_rule_id=alert_rule_id,
        created_by=username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    db.add(
        ObsIncidentTimeline(
            incident_id=row.id,
            kind="system",
            actor=username,
            text=f"事件已创建：{row.title}（{row.severity}）",
            created_at=now,
        )
    )
    added: set[str] = set()
    for spec in responders[:20]:
        name = str(spec.get("name") or "").strip()[:64]
        if not name or name in added:
            continue
        added.add(name)
        db.add(
            ObsIncidentResponder(
                incident_id=row.id,
                name=name,
                role=str(spec.get("role") or "处置成员")[:64],
                team=str(spec.get("team") or "")[:64],
                state="pending",
            )
        )
    if username not in added:
        db.add(
            ObsIncidentResponder(
                incident_id=row.id,
                name=username,
                role="事件发起人",
                team="",
                state="acked",
                acked_at=now,
            )
        )
    db.flush()
    return row


@router.get("/incidents")
def list_incidents(
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(ObsIncident)
    if status_filter:
        query = query.filter(ObsIncident.status == status_filter)
    if severity:
        query = query.filter(ObsIncident.severity == severity)
    rows = query.order_by(ObsIncident.created_at.desc(), ObsIncident.id.desc()).all()
    return [_serialize_incident(r) for r in rows]


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
def create_incident(
    payload: IncidentCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if payload.alert_rule_id is not None and db.get(ObsAlertRule, payload.alert_rule_id) is None:
        raise HTTPException(status_code=404, detail="关联的告警规则不存在")
    row = _create_incident_row(
        db,
        title=payload.title,
        severity=payload.severity,
        summary=payload.summary,
        commander=payload.commander,
        owner=payload.owner,
        impact=payload.impact,
        systems=payload.systems,
        alert_rule_id=payload.alert_rule_id,
        responders=payload.responders,
        username=user.username,
    )
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_INCIDENT", row.code, f"创建应急事件 {row.title}（{row.severity}）")
    return _serialize_incident(row, detail=True)


@router.get("/incidents/{incident_id}")
def get_incident(
    incident_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    return _serialize_incident(row, detail=True)


@router.post("/incidents/{incident_id}/status")
def update_incident_status(
    incident_id: int,
    payload: IncidentStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    new_status = payload.status.strip().lower()
    if new_status not in INCIDENT_STATUSES:
        raise HTTPException(status_code=400, detail="事件状态只能是 open / investigating / resolved")
    old_status = row.status
    row.status = new_status
    if payload.summary is not None:
        row.summary = payload.summary.strip()
    now = utc_now()
    row.resolved_at = now if new_status == "resolved" else None
    row.updated_at = now
    if new_status != old_status:
        label = {"open": "重新打开", "investigating": "进入处置中", "resolved": "确认恢复并关闭"}[new_status]
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="system",
                actor=user.username,
                text=f"事件状态由 {old_status} 变更为 {new_status}（{label}）",
                created_at=now,
            )
        )
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_INCIDENT_STATUS", row.code, f"{old_status} → {new_status}")
    return _serialize_incident(row, detail=True)


@router.post("/incidents/{incident_id}/timeline", status_code=status.HTTP_201_CREATED)
def add_incident_timeline(
    incident_id: int,
    payload: TimelineCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    kind = payload.kind if payload.kind in TIMELINE_KINDS else "human"
    entry = ObsIncidentTimeline(
        incident_id=row.id, kind=kind, actor=user.username, text=payload.text.strip(), created_at=utc_now()
    )
    row.updated_at = utc_now()
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return _serialize_timeline(entry)


@router.post("/incidents/{incident_id}/responders", status_code=status.HTTP_201_CREATED)
def add_incident_responder(
    incident_id: int,
    payload: ResponderCreate,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    responder = ObsIncidentResponder(
        incident_id=row.id,
        name=payload.name.strip(),
        role=payload.role.strip() or "处置成员",
        team=payload.team.strip(),
        state="pending",
    )
    db.add(responder)
    db.commit()
    db.refresh(responder)
    return _serialize_responder(responder)


@router.post("/incidents/{incident_id}/responders/{responder_id}/ack")
def ack_incident_responder(
    incident_id: int,
    responder_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    responder = db.get(ObsIncidentResponder, responder_id)
    if responder is None or responder.incident_id != row.id:
        raise HTTPException(status_code=404, detail="处置成员不存在")
    if responder.state != "acked":
        now = utc_now()
        responder.state = "acked"
        responder.acked_at = now
        row.updated_at = now
        db.add(
            ObsIncidentTimeline(
                incident_id=row.id,
                kind="human",
                actor=user.username,
                text=f"{responder.name}（{responder.role}）已确认响应并加入处置",
                created_at=now,
            )
        )
    db.commit()
    db.refresh(responder)
    return _serialize_responder(responder)


@router.post("/incidents/{incident_id}/promote-to-wiki")
def promote_incident_to_wiki(
    incident_id: int,
    request: Request,
    response: Response,
    payload: Optional[PromoteWikiBody] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    """告警/事件一键沉淀为复盘 Wiki 文档（幂等：已沉淀时返回原文档）。"""
    row = db.get(ObsIncident, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="应急事件不存在")
    if row.promoted_wiki_id:
        existing = db.get(ObsWikiDoc, row.promoted_wiki_id)
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return {
                "incident": _serialize_incident(row, detail=True),
                "wiki_doc": _serialize_wiki(existing),
                "created": False,
            }
    body = payload or PromoteWikiBody()
    now = utc_now()
    title = (body.title or f"[故障复盘] {row.title}").strip()[:200]
    systems = _loads(row.systems_json, [])
    impact = _loads(row.impact_json, [])
    lines = [
        f"# {title}",
        "",
        "## 基本信息",
        f"- 事件编号：`{row.code}`",
        f"- 严重级别：`{row.severity}`",
        f"- 当前状态：`{row.status}`",
        f"- 处置指挥：{row.commander or '—'}",
        f"- 责任人：{row.owner or '—'}",
        f"- 影响系统：{', '.join(systems) if systems else '—'}",
        f"- 影响业务：{', '.join(impact) if impact else '—'}",
        "",
        "## 事件摘要",
        row.summary or "（暂无摘要）",
        "",
        "## 处置时间线",
    ]
    for item in row.timeline:
        lines.append(f"- `{item.created_at:%Y-%m-%d %H:%M}` [{item.kind}] {item.actor or '系统'}：{item.text}")
    lines += ["", "## 响应人员"]
    for resp in row.responders:
        acked = f"已响应（{resp.acked_at:%H:%M}）" if resp.acked_at else "待响应"
        lines.append(f"- {resp.name} · {resp.role} · {resp.team or '—'} · {acked}")
    if body.extra_notes.strip():
        lines += ["", "## 复盘补充与改进项", body.extra_notes.strip()]
    doc = ObsWikiDoc(
        title=title,
        category="postmortem",
        tags_json=json.dumps([row.severity, *systems][:12], ensure_ascii=False),
        summary=(row.summary or row.title)[:500],
        content_md="\n".join(lines),
        source_incident_id=row.id,
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(doc)
    db.flush()
    row.promoted_wiki_id = doc.id
    row.updated_at = now
    db.add(
        ObsIncidentTimeline(
            incident_id=row.id,
            kind="system",
            actor=user.username,
            text=f"已沉淀为 Wiki 复盘文档 #{doc.id}《{doc.title}》",
            created_at=now,
        )
    )
    db.commit()
    db.refresh(doc)
    db.refresh(row)
    _audit(db, user, request, "PROMOTE_INCIDENT_WIKI", row.code, f"事件沉淀为 Wiki 文档 #{doc.id}《{doc.title}》")
    response.status_code = status.HTTP_201_CREATED
    return {"incident": _serialize_incident(row, detail=True), "wiki_doc": _serialize_wiki(doc), "created": True}


# ---------------------------------------------------------------------------
# Wiki docs
# ---------------------------------------------------------------------------


def _validate_wiki_fields(data: dict) -> None:
    if "category" in data and data["category"] is not None and data["category"] not in WIKI_CATEGORIES:
        raise HTTPException(status_code=400, detail="Wiki 分类只能是 sop / runbook / postmortem / faq")
    if "tags" in data and data["tags"] is not None:
        data["tags"] = [str(t).strip()[:32] for t in data["tags"] if str(t).strip()][:12]


@router.get("/wiki")
def list_wiki(
    query: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    q = db.query(ObsWikiDoc)
    if category:
        q = q.filter(ObsWikiDoc.category == category)
    if query and query.strip():
        like = f"%{query.strip()}%"
        q = q.filter(
            or_(ObsWikiDoc.title.ilike(like), ObsWikiDoc.summary.ilike(like), ObsWikiDoc.content_md.ilike(like))
        )
    rows = q.order_by(ObsWikiDoc.updated_at.desc(), ObsWikiDoc.id.desc()).all()
    return [_serialize_wiki(r) for r in rows]


@router.get("/wiki/{doc_id}")
def get_wiki(doc_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    return _serialize_wiki(row)


@router.post("/wiki", status_code=status.HTTP_201_CREATED)
def create_wiki(
    payload: WikiCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    data = payload.model_dump()
    _validate_wiki_fields(data)
    tags = data.pop("tags")
    row = ObsWikiDoc(**data, tags_json=json.dumps(tags, ensure_ascii=False), created_by=user.username)
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_OBS_WIKI", row.title, f"新增知识文档 #{row.id} 分类={row.category}")
    return _serialize_wiki(row)


@router.put("/wiki/{doc_id}")
def update_wiki(
    doc_id: int,
    payload: WikiUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    data = payload.model_dump(exclude_unset=True)
    _validate_wiki_fields(data)
    tags = data.pop("tags", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    if tags is not None:
        row.tags_json = json.dumps(tags, ensure_ascii=False)
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_OBS_WIKI", row.title, f"更新知识文档 #{row.id}")
    return _serialize_wiki(row)


@router.delete("/wiki/{doc_id}")
def delete_wiki(
    doc_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    title = row.title
    db.query(ObsIncident).filter(ObsIncident.promoted_wiki_id == doc_id).update({ObsIncident.promoted_wiki_id: None})
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_OBS_WIKI", title, "删除知识文档")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Unified legacy/obs views and explicit projection sync
# ---------------------------------------------------------------------------


@router.get("/unified/alert-rules")
def unified_alert_rules_view(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.unified import list_unified_alert_rules

    items = list_unified_alert_rules(db)
    return {"items": items, "total": len(items)}


@router.get("/unified/incidents")
def unified_incidents_view(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.unified import list_unified_incidents

    items = list_unified_incidents(db)
    return {"items": items, "total": len(items)}


@router.post("/unified/sync/alert-rules")
def sync_unified_alert_rules(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    from backend.obs_collab.unified import sync_obs_rule_to_legacy

    rows = db.query(ObsAlertRule).order_by(ObsAlertRule.id.asc()).all()
    for row in rows:
        sync_obs_rule_to_legacy(db, row)
    _audit(db, user, request, "SYNC_OBS_ALERT_RULES", "legacy-alert-rules", f"同步 {len(rows)} 条 Obs 告警规则")
    return {"synced": len(rows)}


@router.post("/unified/sync/incidents")
def sync_unified_incidents(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    from backend.models.bank_platform import AlertCollaboration
    from backend.obs_collab.unified import sync_alert_collaboration_to_incident

    rows = db.query(AlertCollaboration).order_by(AlertCollaboration.id.asc()).all()
    for row in rows:
        sync_alert_collaboration_to_incident(db, row)
    _audit(db, user, request, "SYNC_COLLAB_INCIDENTS", "obs-incidents", f"同步 {len(rows)} 条告警协同单到故障视图")
    return {"synced": len(rows)}


# ---------------------------------------------------------------------------
# Timeout-driven alert escalation policies
# ---------------------------------------------------------------------------


class EscalationPolicyCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    severity: str = Field("critical", max_length=24)
    ack_timeout_seconds: int = Field(300, ge=1, le=86400)
    notify_secondary: bool = True
    notify_manager: bool = True
    secondary_target: str = Field("", max_length=64)
    manager_target: str = Field("", max_length=64)
    enabled: bool = True


class EscalationPolicyUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    severity: Optional[str] = Field(None, max_length=24)
    ack_timeout_seconds: Optional[int] = Field(None, ge=1, le=86400)
    notify_secondary: Optional[bool] = None
    notify_manager: Optional[bool] = None
    secondary_target: Optional[str] = Field(None, max_length=64)
    manager_target: Optional[str] = Field(None, max_length=64)
    enabled: Optional[bool] = None


def _normalize_escalation_severity(raw: str) -> str:
    return {"p1": "critical", "p2": "warning", "p3": "info", "p4": "info"}.get(
        (raw or "").strip().lower(), (raw or "").strip().lower()
    )


@router.get("/escalation-policies")
def list_escalation_policies(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.models.obs_collab import ObsAlertEscalationPolicy
    from backend.obs_collab.escalation import serialize_policy

    rows = db.query(ObsAlertEscalationPolicy).order_by(ObsAlertEscalationPolicy.id.asc()).all()
    return {"items": [serialize_policy(row) for row in rows]}


@router.post("/escalation-policies", status_code=status.HTTP_201_CREATED)
def create_escalation_policy(
    payload: EscalationPolicyCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    from backend.models.obs_collab import ObsAlertEscalationPolicy
    from backend.obs_collab.escalation import serialize_policy

    name = payload.name.strip()
    if db.query(ObsAlertEscalationPolicy).filter(ObsAlertEscalationPolicy.name == name).first():
        raise HTTPException(status_code=409, detail="同名告警升级策略已存在")
    severity = _normalize_escalation_severity(payload.severity)
    if severity not in {"critical", "warning", "info"}:
        raise HTTPException(status_code=400, detail="severity 只能是 critical / warning / info（或 P1/P2/P3）")
    row = ObsAlertEscalationPolicy(
        name=name,
        severity=severity,
        ack_timeout_seconds=payload.ack_timeout_seconds,
        notify_secondary=payload.notify_secondary,
        notify_manager=payload.notify_manager,
        secondary_target=payload.secondary_target.strip(),
        manager_target=payload.manager_target.strip(),
        enabled=payload.enabled,
        created_by=user.username,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "CREATE_ESCALATION_POLICY",
        row.name,
        (
            f"severity={row.severity}, timeout={row.ack_timeout_seconds}s, "
            f"secondary={row.notify_secondary}, manager={row.notify_manager}"
        ),
    )
    return {"item": serialize_policy(row)}


@router.put("/escalation-policies/{policy_id}")
def update_escalation_policy(
    policy_id: int,
    payload: EscalationPolicyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    from backend.models.obs_collab import ObsAlertEscalationPolicy
    from backend.obs_collab.escalation import serialize_policy

    row = db.get(ObsAlertEscalationPolicy, policy_id)
    if row is None:
        raise HTTPException(status_code=404, detail="告警升级策略不存在")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data and data["name"] is not None:
        name = data["name"].strip()
        duplicate = (
            db.query(ObsAlertEscalationPolicy)
            .filter(ObsAlertEscalationPolicy.name == name, ObsAlertEscalationPolicy.id != policy_id)
            .first()
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="同名告警升级策略已存在")
        row.name = name
    if "severity" in data and data["severity"] is not None:
        severity = _normalize_escalation_severity(data["severity"])
        if severity not in {"critical", "warning", "info"}:
            raise HTTPException(status_code=400, detail="severity 只能是 critical / warning / info（或 P1/P2/P3）")
        row.severity = severity
    for key in ("ack_timeout_seconds", "notify_secondary", "notify_manager", "enabled"):
        if key in data and data[key] is not None:
            setattr(row, key, data[key])
    for key in ("secondary_target", "manager_target"):
        if key in data and data[key] is not None:
            setattr(row, key, data[key].strip())
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_ESCALATION_POLICY", row.name, f"更新告警升级策略字段: {', '.join(sorted(data))}")
    return {"item": serialize_policy(row)}


@router.delete("/escalation-policies/{policy_id}")
def delete_escalation_policy(
    policy_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    from backend.models.obs_collab import ObsAlertEscalationPolicy

    row = db.get(ObsAlertEscalationPolicy, policy_id)
    if row is None:
        raise HTTPException(status_code=404, detail="告警升级策略不存在")
    name = row.name
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_ESCALATION_POLICY", name, "删除告警升级策略")
    return {"deleted": True}


@router.get("/escalations")
def list_escalation_events(
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    from backend.models.obs_collab import ObsAlertEscalationEvent
    from backend.obs_collab.escalation import serialize_escalation_event

    rows = db.query(ObsAlertEscalationEvent).order_by(ObsAlertEscalationEvent.id.desc()).limit(limit).all()
    return {"items": [serialize_escalation_event(row) for row in rows], "total": len(rows)}


@router.post("/escalations/evaluate")
def trigger_alert_escalation(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    from backend.obs_collab.escalation import evaluate_alert_escalations

    result = evaluate_alert_escalations(db=db)
    _audit(db, user, request, "EVALUATE_ALERT_ESCALATIONS", "all", f"超时升级评估新建通知 {result['new']} 条")
    return result
