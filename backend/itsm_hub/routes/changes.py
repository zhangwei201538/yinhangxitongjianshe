"""Change request, CAB approval, PVT closure, rollback and freeze-gate routes."""
import json
import secrets
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator, role_at_least
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeApproval, ChangeRequest, EmergencyExemption
from backend.itsm_hub.routes.change_center import (
    _claim_legacy_decision,
    _compute_change_metrics,
    _validate_change_fields,
)
from backend.itsm_hub.routes.common import (
    CHANGE_STATUSES,
    CHANGE_TYPES,
    TIER_LABELS,
    _approval_gate_satisfied,
    _as_naive_utc,
    _audit_failure,
    _change_requires_post_review,
    _commit_audit,
    _get_change,
    _is_frozen,
    _loads,
    _normalize_tier,
    _post_review_exists,
    _resolve_application,
    _serialize_change,
    _StrictRequest,
    _transition,
)
from backend.models.models import User
from backend.services.dual_control import DualControlError, verify_dual_control

router = APIRouter()


class ChangeCreate(_StrictRequest):
    # Preserve the historical module path used by OpenAPI schema disambiguation.
    __module__ = "backend.itsm_hub.router"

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
    __module__ = "backend.itsm_hub.router"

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
    __module__ = "backend.itsm_hub.router"

    comment: str = Field("", max_length=2000)
    approval_token: Optional[str] = Field(None, max_length=512)


class PvtIn(_StrictRequest):
    __module__ = "backend.itsm_hub.router"

    result: str = Field(..., max_length=16)
    summary: str = Field("", max_length=4000)
    approval_token: Optional[str] = Field(None, max_length=512)


class RollbackIn(_StrictRequest):
    __module__ = "backend.itsm_hub.router"

    reason: str = Field(..., min_length=1, max_length=4000)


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


@router.get("/changes/metrics")
def get_change_metrics(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return _compute_change_metrics(db)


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
        exemptions = (
            db.query(EmergencyExemption).filter(EmergencyExemption.ticket_id == row.id).all()
        )
        if exemptions:
            # Formal exemptions are time-bounded; an expired one never falls back to the
            # legacy manual exemption number stored on the change.
            exempted = any(
                item.status == "active" and item.expires_at is not None and item.expires_at > now
                for item in exemptions
            )
        else:
            exempted = bool(row.emergency_exemption_no.strip())
        if row.change_type != "emergency" or not exempted:
            _audit_failure(
                db, user, request, "CHANGE_FREEZE_BLOCKED", row.change_no,
                "封网期内仅允许带豁免批复的紧急变更",
            )
            raise HTTPException(status_code=409, detail="当前处于封网期，仅允许带豁免批复的紧急变更")
    else:
        # An exemption only matters during a freeze; keep it visible for audit but do not require it.
        pass
    staged = (row.approval_mode or "legacy") == "staged"
    if not staged:
        row.approvals.clear()
        db.flush()
        for level, approver in enumerate(_loads(row.cab_approvers_json, []), start=1):
            row.approvals.append(
                ChangeApproval(
                    change_id=row.id,
                    approver=approver,
                    level=level,
                    stage=str(level),
                    required_role="admin",
                    decision="pending",
                )
            )
    row.status = "pending_cab"
    row.submitted_at = now
    row.updated_at = now
    approvers_text = ",".join(_loads(row.cab_approvers_json, [])) or "见审批阶段"
    _commit_audit(
        db,
        user=user,
        request=request,
        action="CHANGE_SUBMIT",
        target=row.change_no,
        detail=(
            f"提交 CAB 审批：类型={row.change_type}，等级={row.system_tier}，模式={'staged' if staged else 'legacy'}，"
            f"要求通过数={row.required_approvals}，审批人={approvers_text}"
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
    if (row.approval_mode or "legacy") == "staged":
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", row.change_no, "多阶段审批必须调用 decide 端点")
        raise HTTPException(status_code=409, detail="该变更已配置多阶段审批，请使用阶段决策接口")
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
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", row.change_no, f"{exc.code}: {exc}")
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    now = utc_now()
    change_id_value, change_no = row.id, row.change_no
    approval_id = approval.id
    username = user.username
    comment = payload.comment.strip()
    app_id = row.application_id
    # Close the read snapshot before the conditional claim (PostgreSQL row lock, SQLite writer).
    db.rollback()
    claimed, reason = _claim_legacy_decision(
        db, change_id=change_id_value, approval_id=approval_id, username=username,
        decision="approved", comment=comment, now=now,
        approval_token=payload.approval_token,
    )
    if not claimed:
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", change_no, reason)
        raise HTTPException(status_code=409, detail=reason)
    approved_count = (
        db.query(func.count(ChangeApproval.id))
        .filter(ChangeApproval.change_id == change_id_value, ChangeApproval.decision == "approved")
        .scalar()
        or 0
    )
    if approved_count >= int(row.required_approvals or 1):
        db.execute(
            update(ChangeRequest)
            .where(ChangeRequest.id == change_id_value, ChangeRequest.status == "pending_cab")
            .values(status="approved", updated_at=now)
            .execution_options(synchronize_session=False)
        )
    _commit_audit(
        db, user=user, request=request, action="CHANGE_CAB_APPROVE", target=change_no,
        detail=(
            f"CAB 会签通过 ({approved_count}/{row.required_approvals})；意见={comment}"
            f"；dual_ticket={decision.get('ticket_id', '')}"
        ),
        app_id=app_id,
    )
    return {"item": _serialize_change(_get_change(db, change_id_value))}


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
    if (row.approval_mode or "legacy") == "staged":
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", row.change_no, "多阶段审批必须调用 decide 端点")
        raise HTTPException(status_code=409, detail="该变更已配置多阶段审批，请使用阶段决策接口")
    if user.username == row.applicant:
        _audit_failure(db, user, request, "CHANGE_SOD_DENIED", row.change_no, "申请人不得处理本人变更审批")
        raise HTTPException(status_code=403, detail="职责分离：审批人必须不同于申请人")
    approval = _pending_approval_for(row, user.username)
    if approval is None:
        raise HTTPException(status_code=403, detail="当前用户不在本变更单待会签人列表")
    now = utc_now()
    change_id_value, change_no = row.id, row.change_no
    approval_id = approval.id
    username = user.username
    comment = payload.comment.strip()
    app_id = row.application_id
    db.rollback()
    claimed, reason = _claim_legacy_decision(
        db, change_id=change_id_value, approval_id=approval_id, username=username,
        decision="rejected", comment=comment, now=now,
    )
    if not claimed:
        _audit_failure(db, user, request, "CHANGE_APPROVE_DENIED", change_no, reason)
        raise HTTPException(status_code=409, detail=reason)
    db.execute(
        update(ChangeRequest)
        .where(ChangeRequest.id == change_id_value, ChangeRequest.status == "pending_cab")
        .values(status="rejected", updated_at=now)
        .execution_options(synchronize_session=False)
    )
    _commit_audit(
        db, user=user, request=request, action="CHANGE_CAB_REJECT", target=change_no,
        detail=f"CAB 驳回；意见={comment}",
        app_id=app_id,
    )
    return {"item": _serialize_change(_get_change(db, change_id_value))}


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
    if not _approval_gate_satisfied(db, row):
        _audit_failure(
            db, user, request, "CHANGE_EXECUTE_DENIED", row.change_no, "全部必需审批阶段尚未通过"
        )
        raise HTTPException(status_code=409, detail="全部必需审批阶段通过后才能进入实施阶段")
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
        if _change_requires_post_review(db, row) and not _post_review_exists(db, row.id):
            _audit_failure(
                db, user, request, "ITSM_POST_REVIEW_REQUIRED", row.change_no,
                "失败、回滚或紧急豁免变更未完成复盘，禁止关闭",
            )
            raise HTTPException(status_code=409, detail="失败、回滚或紧急豁免变更必须先完成复盘，才能关闭")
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
    # Rollback is a failure outcome, not a closure; closure requires post-review.
    row.closed_at = None
    row.updated_at = now
    _commit_audit(
        db, user=user, request=request, action="CHANGE_ROLLBACK", target=row.change_no,
        detail=f"变更回滚：{payload.reason.strip()}", app_id=row.application_id, status="failed",
    )
    db.refresh(row)
    return {"item": _serialize_change(row)}
