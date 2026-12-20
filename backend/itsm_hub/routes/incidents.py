"""Major incident report, action-item closure and RCA gate routes."""
import json
import secrets
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import MajorIncidentReport
from backend.itsm_hub.routes.common import (
    INCIDENT_SEVERITIES,
    INCIDENT_STATUSES,
    _as_naive_utc,
    _commit_audit,
    _get_incident,
    _loads,
    _serialize_incident,
    _StrictRequest,
)
from backend.models.models import User

router = APIRouter()


class IncidentCreate(_StrictRequest):
    # Preserve the historical module path used by OpenAPI schema disambiguation.
    __module__ = "backend.itsm_hub.router"

    title: str = Field(..., min_length=1, max_length=240)
    severity: str = Field("P1", max_length=16)
    application: str = Field("", max_length=128)
    summary: str = Field("", max_length=12000)
    impact_scope: str = Field("", max_length=8000)
    regulatory_report: str = Field("", max_length=20000)
    root_cause: str = Field("", max_length=12000)
    rca: str = Field("", max_length=12000)
    action_items: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    detected_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None


class IncidentUpdate(_StrictRequest):
    __module__ = "backend.itsm_hub.router"

    title: Optional[str] = Field(None, min_length=1, max_length=240)
    severity: Optional[str] = Field(None, max_length=16)
    application: Optional[str] = Field(None, max_length=128)
    summary: Optional[str] = Field(None, max_length=12000)
    impact_scope: Optional[str] = Field(None, max_length=8000)
    regulatory_report: Optional[str] = Field(None, max_length=20000)
    root_cause: Optional[str] = Field(None, max_length=12000)
    rca: Optional[str] = Field(None, max_length=12000)
    action_items: Optional[list[dict[str, Any]]] = Field(None, max_length=100)
    status: Optional[str] = Field(None, max_length=24)
    resolved_at: Optional[datetime] = None


class ActionCloseIn(_StrictRequest):
    __module__ = "backend.itsm_hub.router"

    completion_note: str = Field(..., min_length=1, max_length=4000)
    evidence: str = Field("", max_length=1000)


def _normalized_actions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, raw in enumerate(items):
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="整改行动项必须是对象")
        title = str(raw.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="整改行动项标题不能为空")
        status = str(raw.get("status") or "open").lower()
        if status not in {"open", "in_progress", "closed"}:
            raise HTTPException(status_code=400, detail="整改行动项状态只能是 open / in_progress / closed")
        action = dict(raw)
        action.update(
            {
                "id": int(raw.get("id") or index + 1),
                "title": title[:240],
                "owner": str(raw.get("owner") or "")[:64],
                "due_date": str(raw.get("due_date") or "")[:32],
                "status": status,
            }
        )
        result.append(action)
    return result


@router.post("/incidents", status_code=201)
def create_incident_report(
    payload: IncidentCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    severity = payload.severity.strip().upper()
    if severity not in INCIDENT_SEVERITIES:
        raise HTTPException(status_code=400, detail="事件级别只能是 P1 / P2 / P3 / P4")
    actions = _normalized_actions(payload.action_items)
    now = utc_now()
    row = MajorIncidentReport(
        incident_no=f"MIR-{now:%Y%m%d}-{secrets.token_hex(3).upper()}",
        title=payload.title.strip(),
        severity=severity,
        application=payload.application.strip(),
        summary=payload.summary.strip(),
        impact_scope=payload.impact_scope.strip(),
        regulatory_report=payload.regulatory_report.strip(),
        root_cause=payload.root_cause.strip(),
        rca=payload.rca.strip(),
        action_items_json=json.dumps(actions, ensure_ascii=False),
        status="open",
        detected_at=_as_naive_utc(payload.detected_at) or now,
        resolved_at=_as_naive_utc(payload.resolved_at),
        reported_at=now if severity == "P1" and payload.regulatory_report.strip() else None,
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _commit_audit(
        db, user=user, request=request, action="MAJOR_INCIDENT_CREATE", target=row.incident_no,
        detail=f"登记 {severity} 重大故障报告，整改项={len(actions)}",
    )
    db.refresh(row)
    return {"item": _serialize_incident(row)}


@router.get("/incidents")
def list_incident_reports(
    severity: Optional[str] = Query(None, max_length=16),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(MajorIncidentReport)
    if severity:
        query = query.filter(MajorIncidentReport.severity == severity.upper())
    if status_filter:
        query = query.filter(MajorIncidentReport.status == status_filter)
    rows = query.order_by(MajorIncidentReport.id.desc()).all()
    return {"items": [_serialize_incident(row) for row in rows], "total": len(rows)}


@router.get("/incidents/{incident_id}")
def get_incident_report(incident_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return {"item": _serialize_incident(_get_incident(db, incident_id))}


@router.put("/incidents/{incident_id}")
def update_incident_report(
    incident_id: int,
    payload: IncidentUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_incident(db, incident_id)
    if row.status == "closed":
        raise HTTPException(status_code=409, detail="已关闭的重大故障报告不可修改")
    data = payload.model_dump(exclude_unset=True)
    if "severity" in data and data["severity"] is not None:
        sev = data["severity"].strip().upper()
        if sev not in INCIDENT_SEVERITIES:
            raise HTTPException(status_code=400, detail="事件级别只能是 P1 / P2 / P3 / P4")
        row.severity = sev
    for key in ("title", "application", "summary", "impact_scope", "regulatory_report", "root_cause", "rca"):
        if key in data and data[key] is not None:
            setattr(row, key, str(data[key]).strip())
    if "resolved_at" in data:
        row.resolved_at = _as_naive_utc(data["resolved_at"])
    if "action_items" in data and data["action_items"] is not None:
        row.action_items_json = json.dumps(_normalized_actions(data["action_items"]), ensure_ascii=False)
    if "status" in data and data["status"] is not None:
        new_status = str(data["status"]).strip().lower()
        if new_status not in INCIDENT_STATUSES or new_status == "closed":
            raise HTTPException(status_code=400, detail="状态只能更新为 open / investigating / reported / correcting")
        row.status = new_status
        if new_status == "reported":
            row.reported_at = row.reported_at or utc_now()
    row.updated_at = utc_now()
    _commit_audit(
        db, user=user, request=request, action="MAJOR_INCIDENT_UPDATE", target=row.incident_no,
        detail=f"更新重大故障报告字段: {', '.join(sorted(data.keys()))}",
    )
    db.refresh(row)
    return {"item": _serialize_incident(row)}


@router.post("/incidents/{incident_id}/actions/{action_index}/close")
def close_incident_action(
    incident_id: int,
    action_index: int,
    payload: ActionCloseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_incident(db, incident_id)
    if row.status == "closed":
        raise HTTPException(status_code=409, detail="整改项已归档，报告处于关闭状态")
    actions = _loads(row.action_items_json, [])
    if action_index < 0 or action_index >= len(actions):
        raise HTTPException(status_code=404, detail="整改行动项不存在")
    action = actions[action_index]
    action["status"] = "closed"
    action["completion_note"] = payload.completion_note.strip()
    action["evidence"] = payload.evidence.strip()
    action["closed_by"] = user.username
    action["closed_at"] = utc_iso_z(utc_now())
    row.action_items_json = json.dumps(actions, ensure_ascii=False)
    row.updated_at = utc_now()
    if row.status == "open":
        row.status = "correcting"
    _commit_audit(
        db, user=user, request=request, action="MAJOR_INCIDENT_ACTION_CLOSE", target=row.incident_no,
        detail=f"关闭整改行动项 #{action_index + 1}: {action.get('title', '')}",
    )
    db.refresh(row)
    return {"item": _serialize_incident(row)}


@router.post("/incidents/{incident_id}/close")
def close_incident_report(
    incident_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_incident(db, incident_id)
    if row.status == "closed":
        raise HTTPException(status_code=409, detail="重大故障报告已经关闭")
    actions = _loads(row.action_items_json, [])
    open_actions = [a for a in actions if not isinstance(a, dict) or a.get("status") != "closed"]
    if open_actions:
        raise HTTPException(status_code=409, detail=f"仍有 {len(open_actions)} 个整改行动项未闭环，不能关闭报告")
    if row.severity == "P1" and not row.root_cause.strip():
        raise HTTPException(status_code=409, detail="P1 重大故障关闭前必须填写根因 RCA")
    if row.severity == "P1" and not row.regulatory_report.strip():
        raise HTTPException(status_code=409, detail="P1 重大故障关闭前必须完成监管快报登记")
    now = utc_now()
    row.status = "closed"
    row.closed_at = now
    row.closed_by = user.username
    row.updated_at = now
    _commit_audit(
        db, user=user, request=request, action="MAJOR_INCIDENT_CLOSE", target=row.incident_no,
        detail=f"重大故障报告闭环关闭，RCA 已归档，整改项 {len(actions)} 项全部完成",
    )
    db.refresh(row)
    return {"item": _serialize_incident(row)}
