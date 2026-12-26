"""Staged ITSM approvals, calendar, executions, post-review, exemptions and metrics."""
from __future__ import annotations

import hashlib
import json
import secrets
from collections import defaultdict
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, field_validator
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator, role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.infra_ops.change_control import window_to_dict
from backend.itsm_hub.models import (
    ChangeApproval,
    ChangeExecution,
    ChangePostReview,
    ChangeRequest,
    EmergencyExemption,
)
from backend.itsm_hub.routes.common import (
    CHANGE_TYPES,
    _approval_gate_satisfied,
    _as_naive_utc,
    _audit_failure,
    _commit_audit,
    _get_change,
    _loads,
    _serialize_change,
    _serialize_execution,
    _serialize_exemption,
    _serialize_post_review,
    _StrictRequest,
)
from backend.models.infra_ops import ChangeWindow
from backend.models.models import User
from backend.release_audit.freeze import ChangeFreezeWindow, freeze_window_to_dict

router = APIRouter()

EXECUTION_CENTERS = {"release", "pipeline", "manual"}
SUCCESS_RESULTS = {"success", "succeeded", "passed"}
FAILURE_RESULTS = {"failed", "rolled_back"}
ALLOWED_EXECUTION_RESULTS = SUCCESS_RESULTS | FAILURE_RESULTS
REVIEW_OUTCOMES = {
    "success", "succeeded", "successful", "passed",
    "failed", "failure", "rolled_back", "rollback", "partial",
}


class ApprovalStageIn(_StrictRequest):
    stage: str = Field(..., min_length=1, max_length=64)
    required_role: Literal["admin", "operator"]

    @field_validator("stage")
    @classmethod
    def _clean_stage(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("stage 不能为空")
        if any(ch in clean for ch in ("/", "\\")) or any(ord(ch) < 32 for ch in clean):
            raise ValueError("stage 不能包含路径分隔符或控制字符")
        return clean


class ApprovalStagesIn(_StrictRequest):
    stages: list[ApprovalStageIn] = Field(..., min_length=1, max_length=20)

    @field_validator("stages")
    @classmethod
    def _unique_stages(cls, value: list[ApprovalStageIn]) -> list[ApprovalStageIn]:
        names = [item.stage for item in value]
        if len(names) != len(set(names)):
            raise ValueError("审批阶段 stage 不能重复")
        return value


class StageDecisionIn(_StrictRequest):
    decision: Literal["approved", "rejected"]
    comment: str = Field("", max_length=2000)


class ExecutionIn(_StrictRequest):
    center: Literal["release", "pipeline", "manual"]
    external_run_ref: str = Field(..., min_length=1, max_length=256)
    result: str = Field(..., min_length=1, max_length=24)
    evidence_digest: str = Field("", max_length=256)

    @field_validator("external_run_ref")
    @classmethod
    def _clean_ref(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("external_run_ref 不能为空")
        return clean

    @field_validator("result")
    @classmethod
    def _clean_result(cls, value: str) -> str:
        clean = value.strip().lower()
        if clean not in ALLOWED_EXECUTION_RESULTS:
            raise ValueError("result 只能是 success/succeeded/passed/failed/rolled_back")
        return clean


class PostReviewIn(_StrictRequest):
    outcome: str = Field(..., min_length=1, max_length=24)
    incident_ref: str = Field("", max_length=256)
    lesson: str = Field(..., min_length=1, max_length=8000)
    action_items: list[Any] = Field(default_factory=list, max_length=100)

    @field_validator("outcome")
    @classmethod
    def _clean_outcome(cls, value: str) -> str:
        clean = value.strip().lower()
        if clean not in REVIEW_OUTCOMES:
            raise ValueError("outcome 不是受支持的复盘结论")
        return clean

    @field_validator("lesson")
    @classmethod
    def _clean_lesson(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("lesson 不能为空")
        return clean


class EmergencyExemptionIn(_StrictRequest):
    ticket_id: int = Field(..., ge=1)
    reason: str = Field(..., min_length=1, max_length=4000)
    expires_at: datetime
    reviewer: str = Field(..., min_length=1, max_length=64)

    @field_validator("reason", "reviewer")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("该字段不能为空")
        return clean


def _validate_change_fields(db: Session, row: ChangeRequest) -> None:
    if row.change_type not in CHANGE_TYPES:
        raise HTTPException(status_code=400, detail="变更类型只能是 standard / major / emergency")
    if not row.title.strip():
        raise HTTPException(status_code=400, detail="变更标题不能为空")
    if row.planned_start and row.planned_end and row.planned_end <= row.planned_start:
        raise HTTPException(status_code=400, detail="计划结束时间必须晚于计划开始时间")
    dual = row.change_type == "major" or row.system_tier == "A"
    if dual and not (row.rollback_plan or "").strip():
        raise HTTPException(status_code=400, detail="重大或核心系统变更必须填写可执行的回退/回滚方案")
    if (row.approval_mode or "legacy") == "staged":
        stages = list(row.approvals)
        if not stages or any(not (item.stage or "").strip() for item in stages):
            raise HTTPException(status_code=400, detail="多阶段审批至少配置一个有效阶段")
        row.required_approvals = len(stages)
        row.cab_approvers_json = json.dumps([], ensure_ascii=False)
        return
    required = 2 if dual else 1
    applicant = row.applicant
    approvers = list(
        dict.fromkeys(str(x).strip() for x in _loads(row.cab_approvers_json, []) if str(x).strip())
    )
    if len(approvers) < required:
        # For ordinary changes without an explicit list, other active admins are eligible.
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


def _claim_stage_decision(
    db: Session,
    *,
    change_id: int,
    approval_id: int,
    stage: str,
    username: str,
    decision: str,
    comment: str,
    now: datetime,
) -> tuple[bool, str]:
    """Atomically claim the change and one pending stage.

    Updating the parent first serializes decisions for one change (row lock on PostgreSQL,
    writer serialization on SQLite); the conditional stage update then makes a second
    decision on the same stage lose with ``rowcount == 0``.
    """
    claimed_change = db.execute(
        update(ChangeRequest)
        .where(ChangeRequest.id == change_id, ChangeRequest.status == "pending_cab")
        .values(updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(claimed_change) != 1:
        db.rollback()
        return False, "变更单状态已变更或审批流程已结束"
    claimed_stage = db.execute(
        update(ChangeApproval)
        .where(
            ChangeApproval.id == approval_id,
            ChangeApproval.change_id == change_id,
            ChangeApproval.stage == stage,
            ChangeApproval.decision == "pending",
            ChangeApproval.approver == "",
        )
        .values(
            approver=username,
            decision=decision,
            comment=comment,
            decided_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if _rowcount(claimed_stage) != 1:
        db.rollback()
        return False, "该审批阶段已决策，不能重复决策"
    return True, ""


def _claim_legacy_decision(
    db: Session,
    *,
    change_id: int,
    approval_id: int,
    username: str,
    decision: str,
    comment: str,
    now: datetime,
    approval_token: Optional[str] = None,
) -> tuple[bool, str]:
    """Conditional update used by the retained single-level approve/reject endpoints."""
    claimed_change = db.execute(
        update(ChangeRequest)
        .where(ChangeRequest.id == change_id, ChangeRequest.status == "pending_cab")
        .values(updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(claimed_change) != 1:
        db.rollback()
        return False, "变更单状态已变更"
    values: dict[str, Any] = {"decision": decision, "comment": comment, "decided_at": now}
    if decision == "approved":
        values["aam_verified"] = True
        if approval_token:
            values["approval_token"] = "sha256:" + hashlib.sha256(
                approval_token.encode("utf-8")
            ).hexdigest()
    claimed_approval = db.execute(
        update(ChangeApproval)
        .where(
            ChangeApproval.id == approval_id,
            ChangeApproval.change_id == change_id,
            ChangeApproval.approver == username,
            ChangeApproval.decision == "pending",
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(claimed_approval) != 1:
        db.rollback()
        return False, "该审批人已完成审批，不能重复操作"
    return True, ""


@router.post("/changes/{change_id}/approvals")
def configure_approval_stages(
    change_id: int,
    payload: ApprovalStagesIn | list[ApprovalStageIn],
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    stages = payload.stages if isinstance(payload, ApprovalStagesIn) else payload
    if not stages or len(stages) > 20:
        raise HTTPException(status_code=422, detail="审批阶段数量必须为 1..20")
    row = _get_change(db, change_id)
    if row.status not in {"draft", "pending_cab"}:
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_CONFIG_DENIED", row.change_no,
            f"状态 {row.status} 不允许配置多阶段审批",
        )
        raise HTTPException(status_code=409, detail="仅草稿或尚未产生决策的待审批变更可配置审批阶段")
    if any(item.decision != "pending" for item in row.approvals):
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_CONFIG_DENIED", row.change_no,
            "已有审批阶段产生决策，禁止重配",
        )
        raise HTTPException(status_code=409, detail="已产生审批决策的变更单不能再重配审批阶段")

    now = utc_now()
    row.approvals.clear()
    db.flush()
    for index, stage in enumerate(stages, start=1):
        row.approvals.append(
            ChangeApproval(
                change_id=row.id,
                approver="",
                level=index,
                stage=stage.stage,
                required_role=stage.required_role,
                decision="pending",
            )
        )
    row.approval_mode = "staged"
    row.required_approvals = len(stages)
    row.updated_at = now
    _commit_audit(
        db,
        user=user,
        request=request,
        action="ITSM_APPROVAL_STAGES_CONFIGURED",
        target=row.change_no,
        detail="配置多阶段审批: " + json.dumps(
            [{"stage": item.stage, "required_role": item.required_role} for item in stages],
            ensure_ascii=False,
        ),
        app_id=row.application_id,
    )
    return {"item": _serialize_change(_get_change(db, change_id))}


@router.post("/changes/{change_id}/approvals/{stage}/decide")
def decide_approval_stage(
    change_id: int,
    stage: str,
    payload: StageDecisionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    stage_name = stage.strip()
    approval = (
        db.query(ChangeApproval)
        .filter(ChangeApproval.change_id == row.id, ChangeApproval.stage == stage_name)
        .first()
    )
    if approval is None:
        raise HTTPException(status_code=404, detail="审批阶段不存在")
    if (row.approval_mode or "legacy") != "staged":
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_DECISION_DENIED", row.change_no,
            "该变更未配置多阶段审批",
        )
        raise HTTPException(status_code=409, detail="该变更未配置多阶段审批")
    if row.status != "pending_cab":
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_DECISION_DENIED", row.change_no,
            f"状态 {row.status} 不允许审批",
        )
        raise HTTPException(status_code=409, detail="仅待审批的变更单可以执行阶段决策")
    if user.username == row.applicant:
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_SOD_DENIED", row.change_no,
            f"申请人不得审批本人提交的变更：stage={stage_name} reviewer={user.username}",
        )
        raise HTTPException(status_code=403, detail="职责分离：审批人必须不同于变更申请人")
    required_role = approval.required_role or "admin"
    if not role_at_least(user.role, required_role):
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_ROLE_DENIED", row.change_no,
            f"当前角色 {user.role} 不满足阶段 {stage_name} 要求 {required_role}",
        )
        raise HTTPException(status_code=403, detail=f"当前角色不满足该阶段要求的 {required_role}")
    if approval.decision != "pending" or approval.approver:
        _audit_failure(
            db, user, request, "ITSM_APPROVAL_DECISION_DENIED", row.change_no,
            f"阶段 {stage_name} 已决策或已被认领",
        )
        raise HTTPException(status_code=409, detail="该审批阶段已决策，不能重复决策")

    change_no = row.change_no
    app_id = row.application_id
    approval_id = approval.id
    username = user.username
    decision = payload.decision
    comment = payload.comment.strip()
    now = utc_now()
    # End the read snapshot; only primitive values captured above are used across the claim.
    db.rollback()
    claimed, reason = _claim_stage_decision(
        db,
        change_id=change_id,
        approval_id=approval_id,
        stage=stage_name,
        username=username,
        decision=decision,
        comment=comment,
        now=now,
    )
    if not claimed:
        _audit_failure(db, user, request, "ITSM_APPROVAL_DECISION_DENIED", change_no, reason)
        raise HTTPException(status_code=409, detail=reason)

    decisions = [
        item
        for (item,) in db.query(ChangeApproval.decision)
        .filter(ChangeApproval.change_id == change_id)
        .all()
    ]
    new_status = "pending_cab"
    if decision == "rejected":
        new_status = "rejected"
    elif decisions and all(item == "approved" for item in decisions):
        new_status = "approved"
    if new_status != "pending_cab":
        changed = db.execute(
            update(ChangeRequest)
            .where(ChangeRequest.id == change_id, ChangeRequest.status == "pending_cab")
            .values(status=new_status, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(changed) != 1:
            db.rollback()
            _audit_failure(
                db, user, request, "ITSM_APPROVAL_DECISION_DENIED", change_no,
                "变更状态并发冲突",
            )
            raise HTTPException(status_code=409, detail="变更状态已变更，请刷新后重试")
    _commit_audit(
        db,
        user=user,
        request=request,
        action="ITSM_APPROVAL_APPROVED" if decision == "approved" else "ITSM_APPROVAL_REJECTED",
        target=change_no,
        detail=f"阶段 {stage_name} 决策={decision} reviewer={username}；意见={comment}；变更状态={new_status}",
        app_id=app_id,
    )
    return {"item": _serialize_change(_get_change(db, change_id))}


@router.get("/calendar")
def get_change_calendar(
    application: Optional[str] = Query(None, max_length=128),
    from_: Optional[datetime] = Query(None, alias="from"),
    to: Optional[datetime] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    start = _as_naive_utc(from_)
    end = _as_naive_utc(to)
    if start is not None and end is not None and end <= start:
        raise HTTPException(status_code=400, detail="日历结束时间必须晚于开始时间")
    app = (application or "").strip()
    now = utc_now()

    freeze_windows: list[dict[str, Any]] = []
    release_query = db.query(ChangeFreezeWindow).filter(ChangeFreezeWindow.enabled.is_(True))
    if start is not None:
        release_query = release_query.filter(ChangeFreezeWindow.ends_at > start)
    if end is not None:
        release_query = release_query.filter(ChangeFreezeWindow.starts_at < end)
    for release_item in release_query.order_by(
        ChangeFreezeWindow.starts_at.asc(), ChangeFreezeWindow.id.asc()
    ).all():
        if app and (release_item.application or "") not in {"", app}:
            continue
        data = freeze_window_to_dict(release_item, at=now)
        data["source"] = "release"
        data["scope"] = "all"
        freeze_windows.append(data)

    legacy_query = db.query(ChangeWindow).filter(ChangeWindow.enabled.is_(True))
    if start is not None:
        legacy_query = legacy_query.filter(ChangeWindow.ends_at > start)
    if end is not None:
        legacy_query = legacy_query.filter(ChangeWindow.starts_at < end)
    for legacy_item in legacy_query.order_by(
        ChangeWindow.starts_at.asc(), ChangeWindow.id.asc()
    ).all():
        data = window_to_dict(legacy_item, now=now)
        data["source"] = "legacy"
        data["application"] = None
        # Unified half-open freeze semantics: [starts_at, ends_at).
        data["active"] = bool(
            legacy_item.enabled and legacy_item.starts_at <= now < legacy_item.ends_at
        )
        freeze_windows.append(data)
    freeze_windows.sort(key=lambda item: (str(item.get("starts_at") or ""), item.get("id", 0)))

    change_query = db.query(ChangeRequest).filter(
        ChangeRequest.planned_start.isnot(None), ChangeRequest.planned_end.isnot(None)
    )
    if app:
        change_query = change_query.filter(ChangeRequest.application == app)
    if start is not None:
        change_query = change_query.filter(ChangeRequest.planned_end > start)
    if end is not None:
        change_query = change_query.filter(ChangeRequest.planned_start < end)
    changes = change_query.order_by(
        ChangeRequest.planned_start.asc(), ChangeRequest.id.asc()
    ).limit(1000).all()

    available_statuses = {"draft", "pending_cab", "approved", "executing", "pvt_pending"}
    grouped: dict[str, list[ChangeRequest]] = defaultdict(list)
    for change_item in changes:
        if change_item.application and change_item.status in available_statuses:
            grouped[change_item.application].append(change_item)
    capacity_conflicts: list[dict[str, Any]] = []
    for app_name, rows in grouped.items():
        ordered = sorted(rows, key=lambda x: (x.planned_start or datetime.min, x.id))
        for index, left in enumerate(ordered):
            for right in ordered[index + 1:]:
                if (
                    left.planned_start is None
                    or left.planned_end is None
                    or right.planned_start is None
                    or right.planned_end is None
                ):
                    continue
                if left.planned_end <= right.planned_start:
                    break
                overlap_start = max(left.planned_start, right.planned_start)
                overlap_end = min(left.planned_end, right.planned_end)
                if overlap_start < overlap_end:
                    capacity_conflicts.append(
                        {
                            "application": app_name,
                            "change_ids": [left.id, right.id],
                            "change_nos": [left.change_no, right.change_no],
                            "window_start": utc_iso_z(overlap_start),
                            "window_end": utc_iso_z(overlap_end),
                            "reason": "同一应用变更计划窗口重叠",
                        }
                    )
    capacity_conflicts.sort(
        key=lambda item: (item["application"], item["window_start"], item["change_ids"])
    )
    return {
        "freeze_windows": freeze_windows,
        "changes": [_serialize_change(item, include_approvals=False) for item in changes],
        "capacity_conflicts": capacity_conflicts,
    }


@router.post("/changes/{change_id}/executions", status_code=201)
def record_change_execution(
    change_id: int,
    payload: ExecutionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status not in {"approved", "executing", "pvt_pending"}:
        _audit_failure(
            db, user, request, "ITSM_EXECUTION_DENIED", row.change_no,
            f"状态 {row.status} 不允许登记执行结果",
        )
        raise HTTPException(status_code=409, detail="仅审批通过、实施中或待 PVT 的变更可登记执行")
    if not _approval_gate_satisfied(db, row):
        _audit_failure(
            db, user, request, "ITSM_EXECUTION_DENIED", row.change_no,
            "全部必需审批阶段尚未通过",
        )
        raise HTTPException(status_code=409, detail="全部必需审批阶段通过后才能登记执行")
    duplicate = (
        db.query(ChangeExecution.id)
        .filter(
            ChangeExecution.change_id == row.id,
            ChangeExecution.center == payload.center,
            ChangeExecution.external_run_ref == payload.external_run_ref,
        )
        .first()
    )
    if duplicate is not None:
        _audit_failure(
            db, user, request, "ITSM_EXECUTION_DENIED", row.change_no,
            f"重复执行引用 center={payload.center} ref={payload.external_run_ref}",
        )
        raise HTTPException(status_code=409, detail="该中心的执行引用已登记，不能重复登记")

    now = utc_now()
    item = ChangeExecution(
        change_id=row.id,
        executor=user.username,
        center=payload.center,
        external_run_ref=payload.external_run_ref,
        result=payload.result,
        evidence_digest=payload.evidence_digest.strip(),
        created_at=now,
    )
    db.add(item)
    if payload.result in FAILURE_RESULTS:
        row.status = "rolled_back" if payload.result == "rolled_back" else "failed"
        row.pvt_result = row.status
        row.closed_at = None
    elif row.status == "approved":
        row.status = "executing"
    row.updated_at = now
    try:
        db.flush()
        _commit_audit(
            db,
            user=user,
            request=request,
            action="ITSM_EXECUTION_RECORDED",
            target=row.change_no,
            detail=(
                f"登记执行引用 center={payload.center} ref={payload.external_run_ref} "
                f"result={payload.result} evidence_digest={payload.evidence_digest.strip()}"
            ),
            app_id=row.application_id,
        )
    except IntegrityError as exc:
        db.rollback()
        _audit_failure(
            db, user, request, "ITSM_EXECUTION_DENIED", row.change_no,
            "执行引用唯一约束冲突",
        )
        raise HTTPException(status_code=409, detail="该中心的执行引用已登记，不能重复登记") from exc
    db.refresh(item)
    return {"item": _serialize_execution(item)}


@router.post("/changes/{change_id}/post-review", status_code=201)
def create_change_post_review(
    change_id: int,
    payload: PostReviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_change(db, change_id)
    if row.status in {"draft", "pending_cab", "approved", "rejected"}:
        _audit_failure(
            db, user, request, "ITSM_POST_REVIEW_DENIED", row.change_no,
            f"状态 {row.status} 不允许复盘",
        )
        raise HTTPException(status_code=409, detail="仅已进入实施、失败、回滚或关闭的变更可以复盘")
    existing = db.query(ChangePostReview.id).filter(ChangePostReview.change_id == row.id).first()
    if existing is not None:
        _audit_failure(
            db, user, request, "ITSM_POST_REVIEW_DENIED", row.change_no, "该变更已完成复盘",
        )
        raise HTTPException(status_code=409, detail="该变更已完成复盘，不能重复提交")

    now = utc_now()
    review = ChangePostReview(
        change_id=row.id,
        outcome=payload.outcome,
        incident_ref=payload.incident_ref.strip(),
        lesson=payload.lesson.strip(),
        action_items_json=json.dumps(payload.action_items, ensure_ascii=False),
        reviewed_by=user.username,
        reviewed_at=now,
        created_at=now,
    )
    db.add(review)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        _audit_failure(
            db, user, request, "ITSM_POST_REVIEW_DENIED", row.change_no, "复盘唯一约束冲突",
        )
        raise HTTPException(status_code=409, detail="该变更已完成复盘，不能重复提交") from exc
    db.execute(
        update(EmergencyExemption)
        .where(
            EmergencyExemption.ticket_id == row.id,
            EmergencyExemption.post_review_id.is_(None),
        )
        .values(post_review_id=review.id, reviewed_at=now, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    row.status = "closed"
    row.closed_at = now
    if not row.pvt_result:
        if payload.outcome in SUCCESS_RESULTS or payload.outcome in {"successful"}:
            row.pvt_result = "passed"
        elif payload.outcome in {"failed", "failure"}:
            row.pvt_result = "failed"
        elif payload.outcome in {"rolled_back", "rollback"}:
            row.pvt_result = "rolled_back"
    row.updated_at = now
    _commit_audit(
        db,
        user=user,
        request=request,
        action="ITSM_POST_REVIEW_CREATED",
        target=row.change_no,
        detail=(
            f"复盘完成 outcome={payload.outcome} incident_ref={payload.incident_ref.strip()} "
            f"action_items={len(payload.action_items)}；变更置 closed"
        ),
        app_id=row.application_id,
    )
    db.refresh(review)
    return {"item": _serialize_post_review(review)}


@router.post("/emergency-exemptions", status_code=201)
def create_emergency_exemption(
    payload: EmergencyExemptionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_change(db, payload.ticket_id)
    if row.change_type != "emergency":
        _audit_failure(
            db, user, request, "ITSM_EMERGENCY_EXEMPTION_DENIED", row.change_no,
            "仅 emergency 类型变更可申请紧急豁免",
        )
        raise HTTPException(status_code=400, detail="仅 emergency 类型变更可申请紧急豁免")
    if row.status in {"closed", "rejected", "failed", "rolled_back"}:
        _audit_failure(
            db, user, request, "ITSM_EMERGENCY_EXEMPTION_DENIED", row.change_no,
            f"状态 {row.status} 不允许创建豁免",
        )
        raise HTTPException(status_code=409, detail="已结束的变更不能创建紧急豁免")
    now = utc_now()
    expires_at = _as_naive_utc(payload.expires_at)
    if expires_at is None or expires_at <= now:
        raise HTTPException(status_code=400, detail="豁免到期时间必须晚于当前时间")
    existing = (
        db.query(EmergencyExemption.id)
        .filter(
            EmergencyExemption.ticket_id == row.id,
            EmergencyExemption.status == "active",
            EmergencyExemption.expires_at > now,
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="该变更已有生效中的紧急豁免")
    db.execute(
        update(EmergencyExemption)
        .where(
            EmergencyExemption.ticket_id == row.id,
            EmergencyExemption.status == "active",
            EmergencyExemption.expires_at <= now,
        )
        .values(status="expired", updated_at=now)
        .execution_options(synchronize_session=False)
    )
    exemption = EmergencyExemption(
        exemption_no=f"EX-{now:%Y%m%d}-{secrets.token_hex(4).upper()}",
        ticket_id=row.id,
        reason=payload.reason.strip(),
        expires_at=expires_at,
        reviewer=payload.reviewer.strip(),
        status="active",
        created_by=user.username,
        post_review_id=None,
        reviewed_at=None,
        created_at=now,
        updated_at=now,
    )
    db.add(exemption)
    row.emergency_exemption_no = exemption.exemption_no
    row.emergency_exemption_note = exemption.reason
    row.updated_at = now
    try:
        db.flush()
        _commit_audit(
            db,
            user=user,
            request=request,
            action="ITSM_EMERGENCY_EXEMPTION_CREATED",
            target=row.change_no,
            detail=(
                f"紧急豁免 exemption_no={exemption.exemption_no} reviewer={exemption.reviewer} "
                f"expires_at={utc_iso_z(exemption.expires_at)} reason={exemption.reason}"
            ),
            app_id=row.application_id,
        )
    except IntegrityError as exc:
        db.rollback()
        _audit_failure(
            db, user, request, "ITSM_EMERGENCY_EXEMPTION_DENIED", row.change_no,
            "豁免编号或活动豁免唯一约束冲突",
        )
        raise HTTPException(status_code=409, detail="该变更已有生效中的紧急豁免") from exc
    db.refresh(exemption)
    return {"item": _serialize_exemption(exemption, now=utc_now())}


def _derive_change_outcome(row: ChangeRequest, latest_result: Optional[str]) -> Optional[str]:
    if row.status in {"draft", "pending_cab", "rejected", "approved", "executing", "pvt_pending"}:
        if latest_result in FAILURE_RESULTS:
            return latest_result
        return None
    if row.status == "failed":
        return "failed"
    if row.status == "rolled_back":
        return "rolled_back"
    if row.status == "closed":
        if latest_result == "rolled_back" or row.pvt_result == "rolled_back":
            return "rolled_back"
        if latest_result == "failed" or row.pvt_result == "failed":
            return "failed"
        return "success"
    return None


def _rowcount(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def _require_naive_utc(value: datetime) -> datetime:
    normalized = _as_naive_utc(value)
    if normalized is None:
        raise ValueError("datetime value is required")
    return normalized


def _compute_change_metrics(db: Session) -> dict[str, Any]:
    now = utc_now()
    release_active = (
        db.query(func.count(ChangeFreezeWindow.id))
        .filter(
            ChangeFreezeWindow.enabled.is_(True),
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at > now,
        )
        .scalar()
        or 0
    )
    legacy_active = (
        db.query(func.count(ChangeWindow.id))
        .filter(
            ChangeWindow.enabled.is_(True),
            ChangeWindow.starts_at <= now,
            ChangeWindow.ends_at > now,
        )
        .scalar()
        or 0
    )

    durations = (
        db.query(ChangeRequest.submitted_at, func.max(ChangeApproval.decided_at))
        .join(ChangeApproval, ChangeApproval.change_id == ChangeRequest.id)
        .filter(
            ChangeRequest.submitted_at.isnot(None),
            ChangeRequest.status != "pending_cab",
            ChangeApproval.decision.in_(("approved", "rejected")),
            ChangeApproval.decided_at.isnot(None),
        )
        .group_by(ChangeRequest.id, ChangeRequest.submitted_at)
        .all()
    )
    hours: list[float] = []
    for submitted_at, decided_at in durations:
        if submitted_at is None or decided_at is None:
            continue
        delta = (_require_naive_utc(submitted_at) - _require_naive_utc(decided_at))
        elapsed = -delta.total_seconds() / 3600.0
        if elapsed >= 0:
            hours.append(elapsed)
    avg_hours = round(sum(hours) / len(hours), 2) if hours else 0.0

    changes = db.query(ChangeRequest).all()
    latest_results: dict[int, str] = {}
    for change_id, result in (
        db.query(ChangeExecution.change_id, ChangeExecution.result)
        .order_by(ChangeExecution.id.asc())
        .all()
    ):
        latest_results[change_id] = result
    reviewed_ids = {
        change_id for (change_id,) in db.query(ChangePostReview.change_id).all()
    }
    exemption_ids = {
        ticket_id for (ticket_id,) in db.query(EmergencyExemption.ticket_id).all()
    }
    outcomes = [
        _derive_change_outcome(row, latest_results.get(row.id))
        for row in changes
    ]
    terminal = [item for item in outcomes if item is not None]
    success_count = sum(1 for item in terminal if item == "success")
    rollback_count = sum(1 for item in terminal if item == "rolled_back")
    success_rate = round(success_count / len(terminal) * 100.0, 2) if terminal else 0.0
    rollback_rate = round(rollback_count / len(terminal) * 100.0, 2) if terminal else 0.0

    unreviewed = 0
    for row in changes:
        latest = latest_results.get(row.id)
        needs_review = (
            row.status in {"failed", "rolled_back"}
            or row.pvt_result in FAILURE_RESULTS
            or latest in FAILURE_RESULTS
            or row.id in exemption_ids
        )
        if needs_review and row.id not in reviewed_ids:
            unreviewed += 1
    return {
        "active_freeze_windows": int(release_active) + int(legacy_active),
        "avg_approval_hours": avg_hours,
        "change_success_rate": success_rate,
        "rollback_rate": rollback_rate,
        "unreviewed_count": unreviewed,
    }
