"""REST API for change requests, CAB approvals, PVT closure and major incidents."""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamDualControlChallenge
from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator, role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import ChangeApproval, ChangeRequest, InboxReadReceipt, MajorIncidentReport
from backend.models.bank_platform import Application, PermissionRequest
from backend.models.infra_ops import ChangeWindow
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import ObsIncident
from backend.models.release_audit import ReleaseProductionApproval
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import record_audit
from backend.services.dual_control import DualControlError, verify_dual_control

router = APIRouter(prefix="/itsm", tags=["ITSM 变更与重大故障"])
logger = logging.getLogger(__name__)

CHANGE_TYPES = {"standard", "major", "emergency"}
CHANGE_STATUSES = {"draft", "pending_cab", "approved", "executing", "pvt_pending", "closed", "rolled_back", "rejected"}
INCIDENT_STATUSES = {"open", "investigating", "reported", "correcting", "closed"}
INCIDENT_SEVERITIES = {"P1", "P2", "P3", "P4"}
TIER_ALIASES = {"A": "A", "TIER1": "A", "1": "A", "B": "B", "TIER2": "B", "2": "B", "C": "C", "TIER3": "C", "3": "C"}
TIER_LABELS = {"A": "核心", "B": "重要", "C": "一般"}


def _loads(raw: str | None, fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _as_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _normalize_tier(raw: Optional[str], default: str = "B") -> str:
    key = str(raw or default).strip().upper()
    if key not in TIER_ALIASES:
        raise HTTPException(status_code=400, detail="系统等级只能是 A / B / C（核心 / 重要 / 一般）")
    return TIER_ALIASES[key]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _commit_audit(
    db: Session,
    *,
    user: User,
    request: Request,
    action: str,
    target: str,
    detail: str,
    status: str = "success",
    app_id: Optional[int] = None,
) -> None:
    try:
        record_audit(
            db,
            username=user.username,
            module="ITSM",
            action=action,
            target=target,
            detail=detail,
            client_ip=_client_ip(request),
            status=status,
            app_id=app_id,
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise


def _audit_failure(
    db: Session, user: User, request: Request, action: str, target: str, detail: str
) -> None:
    """Persist a denial reason before raising the HTTP error; audit errors are never swallowed."""
    db.rollback()
    record_audit(
        db,
        username=user.username,
        module="ITSM",
        action=action,
        target=target,
        detail=detail,
        client_ip=_client_ip(request),
        status="failed",
    )


def _resolve_application(
    db: Session, application_id: Optional[int], application_text: Optional[str]
) -> tuple[Optional[int], str, Optional[Application]]:
    app_obj: Optional[Application] = None
    if application_id is not None:
        app_obj = db.get(Application, application_id)
        if app_obj is None:
            raise HTTPException(status_code=404, detail="关联应用不存在")
    elif (application_text or "").strip():
        key = application_text.strip()
        app_obj = (
            db.query(Application)
            .filter((Application.code == key) | (Application.name == key))
            .first()
        )
    if app_obj is None:
        return application_id, (application_text or "").strip()[:128], None
    return app_obj.id, app_obj.code, app_obj


def _serialize_approval(row: ChangeApproval) -> dict[str, Any]:
    return {
        "id": row.id,
        "change_id": row.change_id,
        "approver": row.approver,
        "level": row.level,
        "decision": row.decision,
        "comment": row.comment,
        "aam_verified": bool(row.aam_verified),
        "decided_at": utc_iso_z(row.decided_at),
        "created_at": utc_iso_z(row.created_at),
    }


def _serialize_change(row: ChangeRequest, include_approvals: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "change_no": row.change_no,
        "title": row.title,
        "description": row.description,
        "change_type": row.change_type,
        "application_id": row.application_id,
        "application": row.application,
        "system_tier": row.system_tier,
        "system_classification": TIER_LABELS.get(row.system_tier, "重要"),
        "impact_scope": row.impact_scope,
        "rollback_plan": row.rollback_plan,
        "planned_start": utc_iso_z(row.planned_start),
        "planned_end": utc_iso_z(row.planned_end),
        "status": row.status,
        "applicant": row.applicant,
        "cab_approvers": _loads(row.cab_approvers_json, []),
        "dual_approval_required": bool(row.dual_approval_required),
        "required_approvals": int(row.required_approvals or 1),
        "emergency_exemption_no": row.emergency_exemption_no or "",
        "emergency_exemption_note": row.emergency_exemption_note or "",
        "pvt_result": row.pvt_result or "",
        "pvt_summary": row.pvt_summary or "",
        "pvt_verified_by": row.pvt_verified_by,
        "pvt_verified_at": utc_iso_z(row.pvt_verified_at),
        "submitted_at": utc_iso_z(row.submitted_at),
        "closed_at": utc_iso_z(row.closed_at),
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
    if include_approvals:
        data["approvals"] = [_serialize_approval(a) for a in sorted(row.approvals, key=lambda x: x.id or 0)]
    return data


def _serialize_incident(row: MajorIncidentReport) -> dict[str, Any]:
    items = _loads(row.action_items_json, [])
    closed_count = sum(1 for item in items if isinstance(item, dict) and item.get("status") == "closed")
    return {
        "id": row.id,
        "incident_no": row.incident_no,
        "title": row.title,
        "severity": row.severity,
        "application": row.application,
        "summary": row.summary,
        "impact_scope": row.impact_scope,
        "regulatory_report": row.regulatory_report,
        "root_cause": row.root_cause,
        "rca": row.rca,
        "action_items": items,
        "action_item_total": len(items),
        "action_item_closed": closed_count,
        "action_items_open": max(0, len(items) - closed_count),
        "status": row.status,
        "detected_at": utc_iso_z(row.detected_at),
        "resolved_at": utc_iso_z(row.resolved_at),
        "reported_at": utc_iso_z(row.reported_at),
        "closed_at": utc_iso_z(row.closed_at),
        "created_by": row.created_by,
        "closed_by": row.closed_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _get_change(db: Session, change_id: int) -> ChangeRequest:
    row = db.get(ChangeRequest, change_id)
    if row is None:
        raise HTTPException(status_code=404, detail="变更单不存在")
    return row


def _get_incident(db: Session, incident_id: int) -> MajorIncidentReport:
    row = db.get(MajorIncidentReport, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="重大故障报告不存在")
    return row


def _is_frozen(db: Session, now: datetime) -> bool:
    legacy = (
        db.query(ChangeWindow)
        .filter(ChangeWindow.enabled == True, ChangeWindow.starts_at <= now, ChangeWindow.ends_at >= now)  # noqa: E712
        .first()
    )
    if legacy is not None:
        return True
    return (
        db.query(ChangeFreezeWindow)
        .filter(
            ChangeFreezeWindow.enabled == True,  # noqa: E712
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at >= now,
        )
        .first()
        is not None
    )


def _validate_change_fields(db: Session, row: ChangeRequest) -> None:
    if row.change_type not in CHANGE_TYPES:
        raise HTTPException(status_code=400, detail="变更类型只能是 standard / major / emergency")
    if not row.title.strip():
        raise HTTPException(status_code=400, detail="变更标题不能为空")
    if row.planned_start and row.planned_end and row.planned_end <= row.planned_start:
        raise HTTPException(status_code=400, detail="计划结束时间必须晚于计划开始时间")
    dual = row.change_type == "major" or row.system_tier == "A"
    if dual and not row.rollback_plan.strip():
        raise HTTPException(status_code=400, detail="重大或核心系统变更必须填写可执行的回退/回滚方案")
    required = 2 if dual else 1
    applicant = row.applicant
    approvers = list(dict.fromkeys(str(x).strip() for x in _loads(row.cab_approvers_json, []) if str(x).strip()))
    if len(approvers) < required:
        # For ordinary changes without an explicit list, all other active admins are eligible CAB members.
        if not approvers and not dual:
            admins = (
                db.query(User.username)
                .filter(User.role == "admin", User.is_active == True, User.username != applicant)  # noqa: E712
                .order_by(User.id.asc())
                .all()
            )
            approvers = [name for (name,) in admins][:1]
        else:
            raise HTTPException(status_code=400, detail=f"该变更需要至少 {required} 名不同的 CAB 审批人（双人会签）")
    eligible = [name for name in approvers if name != applicant]
    if len(eligible) < required:
        raise HTTPException(
            status_code=400,
            detail=f"强制职责分离：申请人不能作为会签人，至少需要 {required} 名其他 CAB 审批人",
        )
    row.cab_approvers_json = json.dumps(approvers, ensure_ascii=False)
    row.dual_approval_required = dual
    row.required_approvals = required


class _StrictRequest(BaseModel):
    """Reject unknown request fields instead of silently dropping them."""

    model_config = ConfigDict(extra="forbid")


class ChangeCreate(_StrictRequest):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field("", max_length=8000)
    change_type: str = Field("standard", max_length=24)
    application_id: Optional[int] = Field(None, ge=1)
    application: str = Field("", max_length=128)
    system_tier: Optional[str] = Field(None, max_length=16)
    impact_scope: str = Field("", max_length=8000)
    rollback_plan: str = Field("", max_length=8000)
    planned_start: Optional[datetime] = None
    planned_end: Optional[datetime] = None
    cab_approvers: list[str] = Field(default_factory=list, max_length=20)
    emergency_exemption_no: str = Field("", max_length=128)
    emergency_exemption_note: str = Field("", max_length=2000)


class ChangeUpdate(_StrictRequest):
    title: Optional[str] = Field(None, min_length=1, max_length=240)
    description: Optional[str] = Field(None, max_length=8000)
    change_type: Optional[str] = Field(None, max_length=24)
    application_id: Optional[int] = Field(None, ge=1)
    application: Optional[str] = Field(None, max_length=128)
    system_tier: Optional[str] = Field(None, max_length=16)
    impact_scope: Optional[str] = Field(None, max_length=8000)
    rollback_plan: Optional[str] = Field(None, max_length=8000)
    planned_start: Optional[datetime] = None
    planned_end: Optional[datetime] = None
    cab_approvers: Optional[list[str]] = Field(None, max_length=20)
    emergency_exemption_no: Optional[str] = Field(None, max_length=128)
    emergency_exemption_note: Optional[str] = Field(None, max_length=2000)


class DecisionIn(_StrictRequest):
    comment: str = Field("", max_length=2000)
    approval_token: Optional[str] = Field(None, max_length=512)


class PvtIn(_StrictRequest):
    result: str = Field(..., max_length=16)
    summary: str = Field("", max_length=4000)
    approval_token: Optional[str] = Field(None, max_length=512)


class RollbackIn(_StrictRequest):
    reason: str = Field(..., min_length=1, max_length=4000)


class IncidentCreate(_StrictRequest):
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


@router.post("/changes", status_code=201)
def create_change(
    payload: ChangeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    step = payload.change_type.strip().lower()
    now = utc_now()
    app_id, app_name, app_obj = _resolve_application(db, payload.application_id, payload.application)
    if payload.system_tier:
        tier = _normalize_tier(payload.system_tier)
    elif app_obj is not None:
        tier = _normalize_tier(app_obj.tier, "B")
    else:
        tier = "B"
    row = ChangeRequest(
        change_no=f"CR-{now:%Y%m%d}-{secrets.token_hex(3).upper()}",
        title=payload.title.strip(),
        description=payload.description.strip(),
        change_type=step,
        application_id=app_id,
        application=app_name,
        system_tier=tier,
        impact_scope=payload.impact_scope.strip(),
        rollback_plan=payload.rollback_plan.strip(),
        planned_start=_as_naive_utc(payload.planned_start),
        planned_end=_as_naive_utc(payload.planned_end),
        status="draft",
        applicant=user.username,
        cab_approvers_json=json.dumps(
            list(dict.fromkeys(x.strip() for x in payload.cab_approvers if x.strip()))[:20], ensure_ascii=False
        ),
        emergency_exemption_no=payload.emergency_exemption_no.strip(),
        emergency_exemption_note=payload.emergency_exemption_note.strip(),
        created_at=now,
        updated_at=now,
    )
    if step not in CHANGE_TYPES:
        raise HTTPException(status_code=400, detail="变更类型只能是 standard / major / emergency")
    db.add(row)
    try:
        db.flush()
        _commit_audit(
            db,
            user=user,
            request=request,
            action="CHANGE_CREATE",
            target=row.change_no,
            detail=f"创建{TIER_LABELS.get(tier)}系统 {step} 变更：{row.title}",
            app_id=app_id,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.get("/changes")
def list_changes(
    status_filter: Optional[str] = Query(None, alias="status"),
    application: Optional[str] = Query(None, max_length=128),
    change_type: Optional[str] = Query(None, max_length=24),
    limit: int = Query(100, ge=1, le=300),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(ChangeRequest)
    if status_filter:
        if status_filter not in CHANGE_STATUSES:
            raise HTTPException(status_code=400, detail="变更状态不合法")
        query = query.filter(ChangeRequest.status == status_filter)
    if application:
        query = query.filter(ChangeRequest.application == application)
    if change_type:
        query = query.filter(ChangeRequest.change_type == change_type)
    rows = query.order_by(ChangeRequest.id.desc()).limit(limit).all()
    return {"items": [_serialize_change(row) for row in rows], "total": len(rows)}


@router.get("/changes/{change_id}")
def get_change(change_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return {"item": _serialize_change(_get_change(db, change_id))}


@router.put("/changes/{change_id}")
def update_change(
    change_id: int,
    payload: ChangeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status != "draft":
        _audit_failure(db, user, request, "CHANGE_UPDATE_DENIED", row.change_no, f"状态 {row.status} 不允许编辑")
        raise HTTPException(status_code=409, detail="仅草稿状态的变更单可以编辑")
    if row.applicant != user.username and not role_at_least(user.role, "admin"):
        _audit_failure(db, user, request, "CHANGE_UPDATE_DENIED", row.change_no, "仅申请人或管理员可编辑草稿")
        raise HTTPException(status_code=403, detail="仅申请人或管理员可编辑该变更草稿")
    data = payload.model_dump(exclude_unset=True)
    if "application_id" in data or "application" in data:
        app_id, app_name, app_obj = _resolve_application(
            db, data.get("application_id", row.application_id), data.get("application", row.application)
        )
        row.application_id, row.application = app_id, app_name
        if "system_tier" not in data and data.get("application_id") is not None and app_obj is not None:
            row.system_tier = _normalize_tier(app_obj.tier, row.system_tier)
    if "system_tier" in data and data["system_tier"] is not None:
        row.system_tier = _normalize_tier(data["system_tier"])
    for key in (
        "title", "description", "impact_scope", "rollback_plan", "emergency_exemption_no", "emergency_exemption_note"
    ):
        if key in data and data[key] is not None:
            setattr(row, key, str(data[key]).strip())
    if "change_type" in data and data["change_type"] is not None:
        value = str(data["change_type"]).strip().lower()
        if value not in CHANGE_TYPES:
            raise HTTPException(status_code=400, detail="变更类型只能是 standard / major / emergency")
        row.change_type = value
    for key in ("planned_start", "planned_end"):
        if key in data:
            setattr(row, key, _as_naive_utc(data[key]))
    if "cab_approvers" in data and data["cab_approvers"] is not None:
        row.cab_approvers_json = json.dumps(
            list(dict.fromkeys(x.strip() for x in data["cab_approvers"] if x.strip()))[:20], ensure_ascii=False
        )
    if row.planned_start and row.planned_end and row.planned_end <= row.planned_start:
        raise HTTPException(status_code=400, detail="计划结束时间必须晚于计划开始时间")
    row.updated_at = utc_now()
    _commit_audit(
        db,
        user=user,
        request=request,
        action="CHANGE_UPDATE",
        target=row.change_no,
        detail=f"编辑变更草稿字段: {', '.join(sorted(data.keys()))}",
        app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.delete("/changes/{change_id}")
def delete_change(
    change_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status != "draft":
        _audit_failure(db, user, request, "CHANGE_DELETE_DENIED", row.change_no, "非草稿变更不可删除")
        raise HTTPException(status_code=409, detail="仅草稿状态的变更单可以删除；已提交记录必须留痕")
    if row.applicant != user.username and not role_at_least(user.role, "admin"):
        raise HTTPException(status_code=403, detail="仅申请人或管理员可删除该变更草稿")
    change_no = row.change_no
    db.delete(row)
    db.flush()
    _commit_audit(db, user=user, request=request, action="CHANGE_DELETE", target=change_no, detail="删除未提交变更草稿")
    return {"deleted": True}


@router.post("/changes/{change_id}/submit")
def submit_change(
    change_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.applicant != user.username and not role_at_least(user.role, "admin"):
        _audit_failure(db, user, request, "CHANGE_SUBMIT_DENIED", row.change_no, "非申请人提交变更")
        raise HTTPException(status_code=403, detail="仅申请人或管理员可以提交该变更单")
    if row.status != "draft":
        _audit_failure(db, user, request, "CHANGE_SUBMIT_DENIED", row.change_no, f"非法状态 {row.status}")
        raise HTTPException(status_code=409, detail="仅草稿状态的变更单可以提交审批")
    try:
        _validate_change_fields(db, row)
    except HTTPException as exc:
        _audit_failure(db, user, request, "CHANGE_SUBMIT_DENIED", row.change_no, str(exc.detail))
        raise
    now = utc_now()
    if _is_frozen(db, now):
        if row.change_type != "emergency" or not row.emergency_exemption_no.strip():
            _audit_failure(
                db, user, request, "CHANGE_FREEZE_BLOCKED", row.change_no,
                "封网期内仅允许带豁免批复的紧急变更",
            )
            raise HTTPException(status_code=409, detail="当前处于封网期，仅允许带豁免批复的紧急变更")
    else:
        # An exemption only matters during a freeze; keep it visible for audit but do not require it.
        pass
    row.approvals.clear()
    db.flush()
    for level, approver in enumerate(_loads(row.cab_approvers_json, []), start=1):
        row.approvals.append(ChangeApproval(change_id=row.id, approver=approver, level=level, decision="pending"))
    row.status = "pending_cab"
    row.submitted_at = now
    row.updated_at = now
    _commit_audit(
        db,
        user=user,
        request=request,
        action="CHANGE_SUBMIT",
        target=row.change_no,
        detail=(
            f"提交 CAB 审批：类型={row.change_type}，等级={row.system_tier}，"
            f"要求会签数={row.required_approvals}，审批人={','.join(_loads(row.cab_approvers_json, []))}"
        ),
        app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


def _pending_approval_for(row: ChangeRequest, username: str) -> Optional[ChangeApproval]:
    return next((a for a in row.approvals if a.approver == username and a.decision == "pending"), None)


@router.post("/changes/{change_id}/approve")
def approve_change(
    change_id: int,
    payload: DecisionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_change(db, change_id)
    if row.status != "pending_cab":
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", row.change_no, f"非法状态 {row.status}")
        raise HTTPException(status_code=409, detail="仅待 CAB 审批的变更单可以审批")
    if user.username == row.applicant:
        _audit_failure(db, user, request, "CHANGE_SOD_DENIED", row.change_no, "申请人不得审批本人提交的变更")
        raise HTTPException(status_code=403, detail="职责分离：审批人必须不同于申请人")
    approval = _pending_approval_for(row, user.username)
    if approval is None:
        existing = next((a for a in row.approvals if a.approver == user.username), None)
        detail = (
            "该审批人已完成审批，不能重复会签"
            if existing is not None
            else "当前用户不在本变更单指定的 CAB 会签人列表"
        )
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", row.change_no, detail)
        raise HTTPException(status_code=409 if existing is not None else 403, detail=detail)
    try:
        decision = verify_dual_control(
            payload.approval_token,
            username=user.username,
            operation="ticket:ops_approve",
            target=row.change_no,
            required=True,
        )
    except DualControlError as exc:
        _audit_failure(
            db,
            user,
            request,
            "CHANGE_APPROVE_DENIED",
            row.change_no,
            f"{exc.code}: {exc}",
        )
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    now = utc_now()
    approval.decision = "approved"
    approval.comment = payload.comment.strip()
    approval.decided_at = now
    approval.aam_verified = True
    if payload.approval_token:
        # Only a non-reversible reference is retained; a raw reusable token never enters audit/DB.
        approval.approval_token = "sha256:" + hashlib.sha256(payload.approval_token.encode("utf-8")).hexdigest()
    approved_count = sum(1 for a in row.approvals if a.decision == "approved")
    if approved_count >= int(row.required_approvals or 1):
        row.status = "approved"
    row.updated_at = now
    _commit_audit(
        db,
        user=user,
        request=request,
        action="CHANGE_CAB_APPROVE",
        target=row.change_no,
        detail=(
            f"CAB 会签通过 ({approved_count}/{row.required_approvals})；意见={approval.comment}"
            f"；dual_ticket={decision.get('ticket_id', '')}"
        ),
        app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.post("/changes/{change_id}/reject")
def reject_change(
    change_id: int,
    payload: DecisionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_change(db, change_id)
    if row.status != "pending_cab":
        raise HTTPException(status_code=409, detail="仅待 CAB 审批的变更单可以驳回")
    if user.username == row.applicant:
        _audit_failure(db, user, request, "CHANGE_SOD_DENIED", row.change_no, "申请人不得处理本人变更审批")
        raise HTTPException(status_code=403, detail="职责分离：审批人必须不同于申请人")
    approval = _pending_approval_for(row, user.username)
    if approval is None:
        raise HTTPException(status_code=403, detail="当前用户不在本变更单待会签人列表")
    now = utc_now()
    approval.decision = "rejected"
    approval.comment = payload.comment.strip()
    approval.decided_at = now
    row.status = "rejected"
    row.updated_at = now
    _commit_audit(
        db,
        user=user,
        request=request,
        action="CHANGE_CAB_REJECT",
        target=row.change_no,
        detail=f"CAB 驳回；意见={approval.comment}",
        app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


def _transition(
    db: Session, row: ChangeRequest, from_statuses: set[str], to_status: str
) -> None:
    if row.status not in from_statuses:
        raise HTTPException(status_code=409, detail=f"当前状态 {row.status} 不允许流转到 {to_status}")
    row.status = to_status
    row.updated_at = utc_now()


@router.post("/changes/{change_id}/execute")
def execute_change(
    change_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status != "approved":
        _audit_failure(db, user, request, "CHANGE_EXECUTE_DENIED", row.change_no, f"非法状态 {row.status}")
        raise HTTPException(status_code=409, detail="仅审批通过的变更单可以进入实施阶段")
    _transition(db, row, {"approved"}, "executing")
    _commit_audit(
        db, user=user, request=request, action="CHANGE_EXECUTE", target=row.change_no,
        detail="变更实施开始", app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.post("/changes/{change_id}/start-pvt")
def start_pvt(
    change_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status != "executing":
        raise HTTPException(status_code=409, detail="仅实施中的变更单可以进入 PVT 生产验证")
    _transition(db, row, {"executing"}, "pvt_pending")
    _commit_audit(
        db, user=user, request=request, action="CHANGE_PVT_START", target=row.change_no,
        detail="进入 PVT 生产验证阶段", app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.post("/changes/{change_id}/pvt")
def verify_pvt(
    change_id: int,
    payload: PvtIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status not in {"executing", "pvt_pending"}:
        raise HTTPException(status_code=409, detail="仅实施中或待 PVT 验证的变更单可以登记生产验证结果")
    result = payload.result.strip().lower()
    if result not in {"passed", "failed"}:
        raise HTTPException(status_code=400, detail="PVT 结果只能是 passed / failed")
    if result == "passed" and not payload.summary.strip():
        raise HTTPException(status_code=400, detail="PVT 通过必须填写生产验证结论")
    now = utc_now()
    row.status = "pvt_pending"
    row.pvt_result = result
    row.pvt_summary = payload.summary.strip()
    row.pvt_verified_by = user.username
    row.pvt_verified_at = now
    if result == "passed":
        row.status = "closed"
        row.closed_at = now
    row.updated_at = now
    _commit_audit(
        db, user=user, request=request,
        action="CHANGE_PVT_CLOSED" if result == "passed" else "CHANGE_PVT_FAILED",
        target=row.change_no,
        detail=f"PVT 结果={result}；结论={row.pvt_summary}",
        app_id=row.application_id,
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


@router.post("/changes/{change_id}/rollback")
def rollback_change(
    change_id: int,
    payload: RollbackIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status not in {"approved", "executing", "pvt_pending"}:
        raise HTTPException(status_code=409, detail="当前状态不允许登记回滚")
    now = utc_now()
    row.status = "rolled_back"
    row.pvt_result = "rolled_back"
    row.pvt_summary = payload.reason.strip()
    row.closed_at = now
    row.updated_at = now
    _commit_audit(
        db, user=user, request=request, action="CHANGE_ROLLBACK", target=row.change_no,
        detail=f"变更回滚：{payload.reason.strip()}", app_id=row.application_id, status="failed",
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}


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


def _dual_control_items(db: Session, user: User, now: datetime) -> list[dict[str, Any]]:
    """Pending four-eyes reviews raised by other users; old schemas degrade to no items."""
    try:
        rows = (
            db.query(AamDualControlChallenge)
            .filter(
                AamDualControlChallenge.status == "pending",
                AamDualControlChallenge.expires_at > now,
                AamDualControlChallenge.requester != user.username,
            )
            .order_by(AamDualControlChallenge.id.asc())
            .limit(200)
            .all()
        )
    except (OperationalError, ProgrammingError):
        # The challenge table belongs to the AAM schema and may be absent in an old DB.
        # Clear the failed transaction so the remaining inbox sources still load.
        db.rollback()
        logger.warning("AAM dual-control table unavailable; /itsm/inbox omits dual_control items")
        return []
    items: list[dict[str, Any]] = []
    for row in rows:
        reason = str(row.reason or "").strip()
        if len(reason) > 80:
            reason = reason[:80] + "…"
        change_ref = str(row.change_request_id or "").strip() or str(row.resource_id or "")
        items.append(
            {
                "id": f"dual-control:{row.challenge_id}",
                "type": "dual_control",
                "source": "release-audit",
                "entity_id": row.challenge_id,
                "title": f"双人复核：{row.action}",
                "description": f"{row.resource_id} · 申请人 {row.requester} · {reason}",
                "priority": "P2",
                "status": "pending",
                "created_at": utc_iso_z(row.created_at),
                "link": f"/release-audit?tab=itsm&cr={change_ref}",
                "actions": ["review"],
            }
        )
    return items


@router.get("/inbox")
def unified_inbox(
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    items: list[dict[str, Any]] = []
    now = utc_now()
    if user.role == "admin":
        rows = (
            db.query(ChangeApproval)
            .join(ChangeRequest, ChangeRequest.id == ChangeApproval.change_id)
            .filter(
                ChangeApproval.approver == user.username,
                ChangeApproval.decision == "pending",
                ChangeRequest.status == "pending_cab",
            )
            .order_by(ChangeApproval.id.asc())
            .all()
        )
        for approval in rows:
            change = approval.change
            items.append(
                {
                    "id": f"change-approval:{approval.id}",
                    "type": "change_approval",
                    "source": "itsm",
                    "entity_id": change.id,
                    "approval_id": approval.id,
                    "title": change.title,
                    "description": (
                        f"{change.change_no} · {change.change_type} · "
                        f"{TIER_LABELS.get(change.system_tier)}系统"
                    ),
                    "priority": "P1" if change.system_tier == "A" or change.change_type == "major" else "P2",
                    "status": "pending",
                    "created_at": utc_iso_z(change.created_at),
                    "link": f"/release-audit?tab=itsm&change={change.id}",
                    "actions": ["approve", "reject"],
                }
            )
        permission_rows = (
            db.query(PermissionRequest)
            .filter(PermissionRequest.status == "pending")
            .order_by(PermissionRequest.id.asc())
            .all()
        )
        for perm in permission_rows:
            items.append(
                {
                    "id": f"permission:{perm.id}",
                    "type": "permission_request",
                    "source": "aam",
                    "entity_id": perm.id,
                    "title": f"权限申请 · {perm.applicant_username} · {perm.role}",
                    "description": f"应用 #{perm.app_id} · 环境 {perm.envs}",
                    "priority": "P2",
                    "status": "pending",
                    "created_at": utc_iso_z(perm.created_at),
                    "link": "/aam?tab=permissions",
                    "actions": ["review"],
                }
            )
        release_rows = (
            db.query(ReleaseProductionApproval)
            .filter(ReleaseProductionApproval.status == "pending")
            .order_by(ReleaseProductionApproval.id.asc())
            .all()
        )
        for rel in release_rows:
            items.append(
                {
                    "id": f"release-approval:{rel.id}",
                    "type": "release_approval",
                    "source": "release-audit",
                    "entity_id": rel.id,
                    "title": rel.title,
                    "description": f"{rel.application} · 投产日期 {rel.release_date}",
                    "priority": "P2",
                    "status": "pending",
                    "created_at": utc_iso_z(rel.created_at),
                    "link": f"/dev-release?tab=workbench&approval={rel.id}",
                    "actions": ["review"],
                }
            )
    alert_rows = (
        db.query(AlertEvent)
        .filter(AlertEvent.status == "firing", AlertEvent.acknowledged_by.is_(None))
        .order_by(AlertEvent.id.asc())
        .limit(100)
        .all()
    )
    for alert in alert_rows:
        items.append(
            {
                "id": f"alert:{alert.id}",
                "type": "alert",
                "source": "alerting",
                "entity_id": alert.id,
                "title": alert.message,
                "description": (
                    f"{alert.hostname or '全局'} · {alert.severity} · "
                    f"{alert.current_value}/{alert.threshold}"
                ),
                "priority": "P1" if alert.severity == "critical" else "P2",
                "status": alert.status,
                "created_at": utc_iso_z(alert.fired_at),
                "link": "/obs?tab=alerts",
                "actions": ["claim"],
            }
        )
    incident_rows = (
        db.query(ObsIncident)
        .filter(ObsIncident.status.in_(["open", "investigating"]))
        .order_by(ObsIncident.id.asc())
        .limit(100)
        .all()
    )
    for incident in incident_rows:
        if incident.owner.strip() and incident.commander.strip():
            # Already claimed by an owner and commander; no claim action remains for the current user.
            continue
        items.append(
            {
                "id": f"incident:{incident.id}",
                "type": "incident",
                "source": "obs",
                "entity_id": incident.id,
                "title": incident.title,
                "description": f"{incident.code} · {incident.severity} · {incident.status}",
                "priority": incident.severity,
                "status": incident.status,
                "created_at": utc_iso_z(incident.created_at),
                "link": "/obs?tab=incident",
                "actions": ["claim"],
            }
        )
    items.extend(_dual_control_items(db, user, now))
    try:
        receipt_ids = {
            row.item_id
            for row in db.query(InboxReadReceipt.item_id).filter(InboxReadReceipt.username == user.username).all()
        }
    except (OperationalError, ProgrammingError):
        db.rollback()
        logger.warning("Inbox read-receipt table unavailable; /itsm/inbox returns read=false")
        receipt_ids = set()
    for item in items:
        item["read"] = item["id"] in receipt_ids
    items.sort(key=lambda item: (str(item.get("created_at") or ""), item["id"]), reverse=True)
    counts = {
        "changes": sum(1 for i in items if i["type"] == "change_approval"),
        "permissions": sum(1 for i in items if i["type"] == "permission_request"),
        "releases": sum(1 for i in items if i["type"] == "release_approval"),
        "alerts": sum(1 for i in items if i["type"] == "alert"),
        "incidents": sum(1 for i in items if i["type"] == "incident"),
        "dual_control": sum(1 for i in items if i["type"] == "dual_control"),
    }
    counts["total"] = len(items)
    return {"generated_at": utc_iso_z(now), "user": user.username, "counts": counts, "items": items}


@router.get("/inbox/unread-count")
def inbox_unread_count(
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    body = unified_inbox(db=db, user=user)
    unread = [item for item in body["items"] if not item.get("read")]
    return {
        "unread_count": len(unread),
        "p1_count": sum(1 for item in unread if item.get("priority") == "P1"),
    }


@router.post("/inbox/{item_id}/read")
def mark_inbox_item_read(
    item_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    clean_id = item_id.strip()
    if not clean_id or len(clean_id) > 191:
        raise HTTPException(status_code=400, detail="待办事项标识不合法")
    now = utc_now()
    receipt = (
        db.query(InboxReadReceipt)
        .filter(InboxReadReceipt.username == user.username, InboxReadReceipt.item_id == clean_id)
        .first()
    )
    if receipt is None:
        receipt = InboxReadReceipt(username=user.username, item_id=clean_id, read_at=now)
        db.add(receipt)
        try:
            db.flush()
            record_audit(
                db,
                username=user.username,
                module="ITSM",
                action="INBOX_ITEM_READ",
                target=clean_id,
                detail="统一待办事项标记为已读",
                client_ip=_client_ip(request),
                commit=False,
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            receipt = (
                db.query(InboxReadReceipt)
                .filter(InboxReadReceipt.username == user.username, InboxReadReceipt.item_id == clean_id)
                .one()
            )
        except Exception:
            db.rollback()
            raise
    db.refresh(receipt)
    return {"item_id": clean_id, "read": True, "read_at": utc_iso_z(receipt.read_at)}
