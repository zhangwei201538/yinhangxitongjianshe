"""Timeout-driven alert escalation routes for the observability and collaboration router."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.obs_collab.routes.common import _audit

router = APIRouter()


# ---------------------------------------------------------------------------
# Timeout-driven alert escalation policies
# ---------------------------------------------------------------------------


class EscalationPolicyCreate(BaseModel):
    __module__ = "backend.obs_collab.router"
    name: str = Field(..., min_length=2, max_length=160)
    severity: str = Field("critical", max_length=24)
    ack_timeout_seconds: int = Field(300, ge=1, le=86400)
    notify_secondary: bool = True
    notify_manager: bool = True
    secondary_target: str = Field("", max_length=64)
    manager_target: str = Field("", max_length=64)
    enabled: bool = True


class EscalationPolicyUpdate(BaseModel):
    __module__ = "backend.obs_collab.router"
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
