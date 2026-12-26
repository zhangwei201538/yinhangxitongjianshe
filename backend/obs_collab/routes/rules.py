"""Alert rule and routing rule routes for the observability and collaboration router."""

from __future__ import annotations

import json
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsRoutingRule,
)
from backend.obs_collab.routes.common import (
    OPERATORS,
    SEVERITIES,
    _audit,
    _check_finite,
    _normalize_channels,
)
from backend.obs_collab.routes.incidents import _create_incident_row
from backend.obs_collab.routes.schemas import (
    RoutingCreate,
    RoutingUpdate,
    RuleCreate,
    RuleEvaluate,
    RuleUpdate,
)
from backend.obs_collab.routes.serializers import (
    _serialize_incident,
    _serialize_routing,
    _serialize_rule,
)
from backend.obs_collab.unified import (
    legacy_rule_for_obs,
    normalize_target_group,
    sync_obs_rule_to_legacy,
)
from backend.services.alert_service import close_alert_rule_events, evaluate_alert_rule_value

router = APIRouter()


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
    db.flush()
    sync_obs_rule_to_legacy(db, row, commit=False)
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
    legacy = sync_obs_rule_to_legacy(db, row, commit=False)
    if not row.enabled:
        close_alert_rule_events(db, legacy, reason="规则已停用")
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
    legacy = legacy_rule_for_obs(db, row)
    if legacy is not None:
        close_alert_rule_events(db, legacy, reason="规则已删除")
        db.delete(legacy)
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
    legacy = legacy_rule_for_obs(db, row)
    if legacy is None:
        legacy = sync_obs_rule_to_legacy(db, row, commit=False)
    row.state = "firing" if firing else "ok"
    if firing:
        row.last_fired_at = now
    evaluate_alert_rule_value(db, legacy, value, hostname=normalize_target_group(row.target), now=now)
    matched_routing = []
    if firing:
        for route in db.query(ObsRoutingRule).filter(ObsRoutingRule.enabled == True).all():  # noqa: E712
            if route.match_severity and route.match_severity != row.severity:
                continue
            if normalize_target_group(route.match_target) != "ALL" and normalize_target_group(
                route.match_target
            ) != normalize_target_group(row.target):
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
