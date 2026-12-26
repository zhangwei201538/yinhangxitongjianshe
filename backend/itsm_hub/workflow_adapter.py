"""Workflow-gated publication/retirement for known errors and knowledge articles.

The workflow engine only orchestrates approvals.  This adapter is the local consumer:
it starts review/retirement instances on explicit commands and changes ITSM state only
after re-reading the durable workflow instance and its terminal outcome.  Outbox event
payloads are claims, never sufficient evidence by themselves.  Handled events and their
ITSM audit rows share the event worker's transaction (``handle_workflow_event`` never
commits); :func:`process_itsm_workflow_events` delegates finalisation to the outbox
service so delivery receipt, offset and business state commit atomically.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, MutableMapping
from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import and_, update
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.time_utils import utc_now
from backend.itsm_hub.mvp_models import (
    ItsmKnowledgeArticle,
    ItsmKnownError,
)
from backend.itsm_hub.mvp_routes.schemas import RetireIn
from backend.itsm_hub.mvp_service import (
    _get_knowledge,
    _get_known_error,
    knowledge_to_dict,
    known_error_to_dict,
)
from backend.services.audit_service import record_audit

CONSUMER_NAME = "itsm-workflow-adapter"
WORKER_ID = "itsm-workflow-adapter"
TERMINAL_EVENT_TYPES = (
    "workflow.completed",
    "workflow.rejected",
    "workflow.cancelled",
    "workflow.timed_out",
)
INTERMEDIATE_EVENT_TYPES = (
    "workflow.instance.started",
    "workflow.decision.recorded",
    "workflow.stage.advanced",
)
DEFINITION_KEYS = {
    "knowledge_publish": "itsm_knowledge_review",
    "knowledge_retire": "itsm_knowledge_retire",
    "known_error_publish": "itsm_known_error_review",
    "known_error_retire": "itsm_known_error_retire",
}
_TARGETS: dict[str, tuple[Any, str, str]] = {
    "knowledge_publish": (ItsmKnowledgeArticle, "publish", "article_no"),
    "knowledge_retire": (ItsmKnowledgeArticle, "retire", "article_no"),
    "known_error_publish": (ItsmKnownError, "publish", "known_error_no"),
    "known_error_retire": (ItsmKnownError, "retire", "known_error_no"),
}


class WorkflowEventVerificationError(RuntimeError):
    """An outbox claim conflicts with durable workflow state; fail closed and dead-letter."""


def _now(now: Optional[datetime]) -> datetime:
    if now is None:
        return utc_now()
    if now.tzinfo is None:
        return now
    return now.astimezone(UTC).replace(tzinfo=None)


def _corr(raw: Optional[str]) -> str:
    return normalize_correlation_id(raw or get_correlation_id() or uuid.uuid4().hex)


def _rowcount(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def _http_from_workflow_error(exc: Exception, *, operation: str) -> HTTPException:
    from backend.workflow import WorkflowConflict, WorkflowForbidden

    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, WorkflowForbidden):
        return HTTPException(status_code=403, detail=exc.detail)
    if isinstance(exc, WorkflowConflict):
        if getattr(exc, "code", "") == "no_active_definition":
            return HTTPException(
                status_code=409,
                detail=f"{operation}未配置可用的工作流审核定义，已拒绝提交（fail-closed）",
            )
        return HTTPException(status_code=409, detail=exc.detail)
    status_code = int(getattr(exc, "status_code", 409))
    detail = str(getattr(exc, "detail", "工作流暂不可用，已拒绝提交（fail-closed）"))
    return HTTPException(status_code=status_code, detail=detail)


def _audit_stage(
    db: Session,
    *,
    actor: str,
    action: str,
    target: str,
    detail: str,
    correlation_id: str,
) -> None:
    """Stage an audit row in the caller-owned transaction (no commit)."""

    record_audit(
        db,
        username=actor or "system",
        module="ITSM",
        action=action,
        target=target,
        detail=detail,
        status="success",
        correlation_id=correlation_id,
        commit=False,
    )


def _workflow_start(
    db: Session,
    *,
    actor: str,
    business_type: str,
    business_id: int,
    title: str,
    context: dict[str, Any],
    correlation_id: str,
    idempotency_key: str,
    clock: datetime,
) -> Any:
    from backend.workflow import start_instance

    return start_instance(
        db,
        actor=actor,
        definition_key=DEFINITION_KEYS[business_type],
        business_type=business_type,
        business_id=str(business_id),
        title=title,
        context=context,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        now=clock,
        commit=False,
    )


# ---------------------------------------------------------------------------
# Explicit submission commands (the only non-workflow ways into in_review)
# ---------------------------------------------------------------------------


def submit_knowledge_review(
    db: Session,
    article_id: int,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> ItsmKnowledgeArticle:
    row = _get_knowledge(db, article_id)
    if row.status != "draft":
        raise HTTPException(status_code=409, detail=f"只有 draft 文章可提交审核，当前为 {row.status}")
    clock = _now(now)
    corr = _corr(correlation_id)
    try:
        instance = _workflow_start(
            db,
            actor=actor,
            business_type="knowledge_publish",
            business_id=row.id,
            title=row.title,
            context={"article_no": row.article_no, "action": "publish"},
            correlation_id=corr,
            idempotency_key=f"itsm:knowledge:{row.id}:publish:{uuid.uuid4().hex}",
            clock=clock,
        )
    except Exception as exc:
        raise _http_from_workflow_error(exc, operation="知识文章审核") from exc
    old_instance = row.workflow_instance_id
    result = db.execute(
        update(ItsmKnowledgeArticle)
        .where(
            and_(
                ItsmKnowledgeArticle.id == article_id,
                ItsmKnowledgeArticle.status == "draft",
                ItsmKnowledgeArticle.workflow_instance_id.is_(None)
                if old_instance is None
                else ItsmKnowledgeArticle.workflow_instance_id == old_instance,
            )
        )
        .values(status="in_review", workflow_instance_id=instance.id, updated_at=clock)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="知识文章状态已被并发修改")
    try:
        _audit_stage(
            db,
            actor=actor,
            action="KNOWLEDGE_SUBMIT_REVIEW",
            target=row.article_no,
            detail=f"提交审核 workflow_instance_id={instance.id} correlation_id={corr}",
            correlation_id=corr,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def submit_known_error_review(
    db: Session,
    known_error_id: int,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> ItsmKnownError:
    row = _get_known_error(db, known_error_id)
    if row.status != "draft":
        raise HTTPException(status_code=409, detail=f"只有 draft 已知错误可提交审核，当前为 {row.status}")
    clock = _now(now)
    corr = _corr(correlation_id)
    try:
        instance = _workflow_start(
            db,
            actor=actor,
            business_type="known_error_publish",
            business_id=row.id,
            title=row.title,
            context={"known_error_no": row.known_error_no, "action": "publish"},
            correlation_id=corr,
            idempotency_key=f"itsm:known-error:{row.id}:publish:{uuid.uuid4().hex}",
            clock=clock,
        )
    except Exception as exc:
        raise _http_from_workflow_error(exc, operation="已知错误审核") from exc
    old_instance = row.workflow_instance_id
    result = db.execute(
        update(ItsmKnownError)
        .where(
            and_(
                ItsmKnownError.id == known_error_id,
                ItsmKnownError.status == "draft",
                ItsmKnownError.workflow_instance_id.is_(None)
                if old_instance is None
                else ItsmKnownError.workflow_instance_id == old_instance,
            )
        )
        .values(status="in_review", workflow_instance_id=instance.id, updated_at=clock)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="已知错误状态已被并发修改")
    try:
        _audit_stage(
            db,
            actor=actor,
            action="KNOWN_ERROR_SUBMIT_REVIEW",
            target=row.known_error_no,
            detail=f"提交审核 workflow_instance_id={instance.id} correlation_id={corr}",
            correlation_id=corr,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def _retire_allowed(db: Session, row: ItsmKnowledgeArticle | ItsmKnownError, business_type: str) -> bool:
    if row.status == "published":
        return True
    if row.status != "in_review" or row.workflow_instance_id is None:
        return False
    from backend.workflow.models import WorkflowInstance

    previous = db.get(WorkflowInstance, row.workflow_instance_id)
    return bool(
        previous is not None
        and previous.business_type == business_type
        and str(previous.business_id) == str(row.id)
        and previous.status in {"rejected", "cancelled", "timed_out"}
        and previous.outcome != "approved"
    )


def retire_knowledge(
    db: Session,
    article_id: int,
    payload: RetireIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> ItsmKnowledgeArticle:
    row = _get_knowledge(db, article_id)
    if not _retire_allowed(db, row, "knowledge_retire"):
        raise HTTPException(status_code=409, detail="只有 published 文章可提交退役审核")
    clock = _now(payload.now if payload.now is not None else now)
    corr = _corr(correlation_id)
    previous_status = row.status
    previous_instance = row.workflow_instance_id
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="退役原因不能为空")
    try:
        instance = _workflow_start(
            db,
            actor=actor,
            business_type="knowledge_retire",
            business_id=row.id,
            title=row.title,
            context={"article_no": row.article_no, "action": "retire", "reason": reason},
            correlation_id=corr,
            idempotency_key=f"itsm:knowledge:{row.id}:retire:{uuid.uuid4().hex}",
            clock=clock,
        )
    except Exception as exc:
        raise _http_from_workflow_error(exc, operation="知识文章退役") from exc
    condition = (
        ItsmKnowledgeArticle.workflow_instance_id.is_(None)
        if previous_instance is None
        else ItsmKnowledgeArticle.workflow_instance_id == previous_instance
    )
    result = db.execute(
        update(ItsmKnowledgeArticle)
        .where(
            and_(
                ItsmKnowledgeArticle.id == article_id,
                ItsmKnowledgeArticle.status == previous_status,
                condition,
            )
        )
        .values(
            status="in_review",
            workflow_instance_id=instance.id,
            retire_reason=reason,
            updated_at=clock,
        )
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="知识文章状态已被并发修改")
    try:
        _audit_stage(
            db,
            actor=actor,
            action="KNOWLEDGE_RETIRE_REQUESTED",
            target=row.article_no,
            detail=f"提交退役审核 workflow_instance_id={instance.id} reason={reason}",
            correlation_id=corr,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def retire_known_error(
    db: Session,
    known_error_id: int,
    payload: RetireIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> ItsmKnownError:
    row = _get_known_error(db, known_error_id)
    if not _retire_allowed(db, row, "known_error_retire"):
        raise HTTPException(status_code=409, detail="只有 published 已知错误可提交退役审核")
    clock = _now(payload.now if payload.now is not None else now)
    corr = _corr(correlation_id)
    previous_status = row.status
    previous_instance = row.workflow_instance_id
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="退役原因不能为空")
    try:
        instance = _workflow_start(
            db,
            actor=actor,
            business_type="known_error_retire",
            business_id=row.id,
            title=row.title,
            context={"known_error_no": row.known_error_no, "action": "retire", "reason": reason},
            correlation_id=corr,
            idempotency_key=f"itsm:known-error:{row.id}:retire:{uuid.uuid4().hex}",
            clock=clock,
        )
    except Exception as exc:
        raise _http_from_workflow_error(exc, operation="已知错误退役") from exc
    condition = (
        ItsmKnownError.workflow_instance_id.is_(None)
        if previous_instance is None
        else ItsmKnownError.workflow_instance_id == previous_instance
    )
    result = db.execute(
        update(ItsmKnownError)
        .where(
            and_(
                ItsmKnownError.id == known_error_id,
                ItsmKnownError.status == previous_status,
                condition,
            )
        )
        .values(
            status="in_review",
            workflow_instance_id=instance.id,
            retire_reason=reason,
            updated_at=clock,
        )
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="已知错误状态已被并发修改")
    try:
        _audit_stage(
            db,
            actor=actor,
            action="KNOWN_ERROR_RETIRE_REQUESTED",
            target=row.known_error_no,
            detail=f"提交退役审核 workflow_instance_id={instance.id} reason={reason}",
            correlation_id=corr,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Terminal workflow event consumer
# ---------------------------------------------------------------------------


def _event_payload(event: Any) -> dict[str, Any]:
    try:
        payload = json.loads(getattr(event, "payload_json", "") or "")
    except (TypeError, ValueError) as exc:
        raise WorkflowEventVerificationError("workflow event payload_json 不合法") from exc
    if not isinstance(payload, dict):
        raise WorkflowEventVerificationError("workflow event payload 必须为对象")
    return payload


def _latest_approver(db: Session, instance_id: int, fallback: str) -> str:
    from backend.workflow.models import WorkflowDecision

    row = (
        db.query(WorkflowDecision)
        .filter(
            WorkflowDecision.instance_id == instance_id,
            WorkflowDecision.decision == "approve",
        )
        .order_by(WorkflowDecision.id.desc())
        .first()
    )
    if row is not None and row.reviewer:
        return str(row.reviewer)
    return fallback


def _refresh_row(db: Session, row: Any) -> None:
    db.flush()
    db.expire(row)
    db.refresh(row)


def handle_workflow_event(
    db: Session,
    event: Any,
    *,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Re-verify and apply one terminal workflow event without committing.

    Called by ``process_pending_events`` under its durable lease; the worker commits
    the local ITSM update, audit row, processed delivery and consumer offset together.
    """

    event_type = str(getattr(event, "event_type", "") or "")
    if event_type not in TERMINAL_EVENT_TYPES:
        return {"status": "ignored", "reason": "not_terminal", "event_type": event_type}
    if int(getattr(event, "event_version", 0) or 0) != 1:
        raise WorkflowEventVerificationError("workflow event_version 不受支持")
    payload = _event_payload(event)
    business_type = str(payload.get("business_type") or "")
    if business_type not in _TARGETS:
        return {"status": "ignored", "reason": "foreign_business_type", "business_type": business_type}

    raw_instance_id = payload.get("workflow_instance_id")
    if isinstance(raw_instance_id, bool) or raw_instance_id is None:
        raise WorkflowEventVerificationError("workflow event 缺少 workflow_instance_id")
    try:
        instance_id = int(raw_instance_id)
    except (TypeError, ValueError) as exc:
        raise WorkflowEventVerificationError("workflow_instance_id 不合法") from exc
    if getattr(event, "aggregate_type", None) != "workflow_instance":
        raise WorkflowEventVerificationError("workflow event aggregate_type 不匹配")
    if str(getattr(event, "aggregate_id", "")) != str(instance_id):
        raise WorkflowEventVerificationError("workflow event aggregate_id 与实例不一致")

    from backend.workflow.models import WorkflowInstance

    instance = (
        db.query(WorkflowInstance)
        .filter(WorkflowInstance.id == instance_id)
        .execution_options(populate_existing=True)
        .one_or_none()
    )
    if instance is None:
        raise WorkflowEventVerificationError("本地工作流实例不存在")
    event_correlation = str(getattr(event, "correlation_id", "") or "")
    if not instance.correlation_id or payload.get("correlation_id") != instance.correlation_id:
        raise WorkflowEventVerificationError("payload correlation_id 与本地工作流实例不一致")
    if not event_correlation:
        raise WorkflowEventVerificationError("事件缺少 correlation_id")
    if event_correlation != instance.correlation_id:
        # The engine records the approving/rejecting action's correlation on the
        # terminal outbox envelope, while payload.instance correlation remains the
        # instance-start correlation.  Verify the envelope against the durable
        # workflow_events row rather than assuming those two ids are identical.
        from backend.workflow.models import WorkflowEvent

        evidence = (
            db.query(WorkflowEvent.id)
            .filter(
                WorkflowEvent.instance_id == instance.id,
                WorkflowEvent.event_type == event_type,
                WorkflowEvent.correlation_id == event_correlation,
            )
            .first()
        )
        if evidence is None:
            raise WorkflowEventVerificationError(
                "事件 correlation_id 与本地工作流事件证据不一致"
            )
    if payload.get("business_type") != instance.business_type:
        raise WorkflowEventVerificationError("payload business_type 与本地工作流实例不一致")
    if str(payload.get("business_id")) != str(instance.business_id):
        raise WorkflowEventVerificationError("payload business_id 与本地工作流实例不一致")
    if instance.business_type != business_type:
        raise WorkflowEventVerificationError("event business_type 与本地工作流实例不一致")
    try:
        business_id = int(instance.business_id)
    except (TypeError, ValueError) as exc:
        raise WorkflowEventVerificationError("workflow instance business_id 不是合法 ITSM ID") from exc
    if payload.get("status") != instance.status or payload.get("outcome") != instance.outcome:
        raise WorkflowEventVerificationError("payload status/outcome 与本地工作流实例不一致")

    if event_type == "workflow.completed":
        if instance.status != "approved" or instance.outcome != "approved":
            raise WorkflowEventVerificationError("完成事件对应的本地实例并非 approved/approved")
    elif event_type == "workflow.rejected":
        if instance.status != "rejected" or instance.outcome != "rejected":
            raise WorkflowEventVerificationError("拒绝事件对应的本地实例并非 rejected")
    elif event_type == "workflow.timed_out":
        if instance.status != "timed_out" or instance.outcome != "unknown":
            raise WorkflowEventVerificationError("超时事件对应的本地实例并非 timed_out/unknown")
    elif event_type == "workflow.cancelled":
        if instance.status != "cancelled" or instance.outcome == "approved":
            raise WorkflowEventVerificationError("取消事件对应的本地实例并非 cancelled/非 approved")

    model: Any
    action: str
    target_attr: str
    model, action, target_attr = _TARGETS[business_type]
    row = (
        db.query(model)
        .filter(model.id == business_id)
        .execution_options(populate_existing=True)
        .one_or_none()
    )
    if row is None:
        raise WorkflowEventVerificationError("工作流指向的 ITSM 业务对象不存在")
    if row.workflow_instance_id != instance.id:
        return {
            "status": "ignored",
            "reason": "stale_or_unbound_instance",
            "business_type": business_type,
            "business_id": business_id,
            "workflow_instance_id": instance.id,
        }

    clock = _now(now)
    correlation = instance.correlation_id
    target = str(getattr(row, target_attr))
    reviewer = _latest_approver(db, instance.id, instance.created_by)
    approved = event_type == "workflow.completed"
    known_error = isinstance(row, ItsmKnownError)
    reviewer_field = "reviewed_by" if known_error else "reviewer"
    label = "已知错误" if known_error else "知识文章"
    kind = "KNOWN_ERROR" if known_error else "KNOWLEDGE"

    if approved and action == "publish":
        if row.status == "published":
            return {"status": "ignored", "reason": "already_published", "business_id": business_id}
        values: dict[str, Any] = {
            "status": "published",
            "published_at": clock,
            "updated_at": clock,
            reviewer_field: reviewer,
        }
        result = db.execute(
            update(model)
            .where(
                and_(
                    model.id == business_id,
                    model.status == "in_review",
                    model.workflow_instance_id == instance.id,
                )
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(result) != 1:
            raise WorkflowEventVerificationError(
                f"{label}当前状态 {row.status} 不允许工作流发布，已 fail-closed"
            )
        _audit_stage(
            db,
            actor=reviewer,
            action=f"{kind}_PUBLISHED",
            target=target,
            detail=(
                f"{label}经工作流批准发布 instance={instance.instance_no} "
                f"instance_id={instance.id} reviewer={reviewer} correlation_id={correlation}"
            ),
            correlation_id=correlation,
        )
        _refresh_row(db, row)
        return {
            "status": "applied",
            "action": "published",
            "business_type": business_type,
            "business_id": business_id,
            "workflow_instance_id": instance.id,
            "status_after": row.status,
        }

    if approved and action == "retire":
        if row.status == "retired":
            return {"status": "ignored", "reason": "already_retired", "business_id": business_id}
        result = db.execute(
            update(model)
            .where(
                and_(
                    model.id == business_id,
                    model.status == "in_review",
                    model.workflow_instance_id == instance.id,
                )
            )
            .values(
                status="retired",
                retired_at=clock,
                updated_at=clock,
                **{reviewer_field: reviewer},
            )
            .execution_options(synchronize_session=False)
        )
        if _rowcount(result) != 1:
            raise WorkflowEventVerificationError(
                f"{label}当前状态 {row.status} 不允许工作流退役，已 fail-closed"
            )
        _audit_stage(
            db,
            actor=reviewer,
            action=f"{kind}_RETIRED",
            target=target,
            detail=(
                f"{label}经工作流批准退役 instance={instance.instance_no} "
                f"instance_id={instance.id} reviewer={reviewer} correlation_id={correlation}"
            ),
            correlation_id=correlation,
        )
        _refresh_row(db, row)
        return {
            "status": "applied",
            "action": "retired",
            "business_type": business_type,
            "business_id": business_id,
            "workflow_instance_id": instance.id,
            "status_after": row.status,
        }

    # Rejected, cancelled or timed-out: never publish/retire, and never infer approval.
    if action == "publish":
        if row.status == "draft":
            return {"status": "ignored", "reason": "already_conservative_draft", "business_id": business_id}
        result = db.execute(
            update(model)
            .where(
                and_(
                    model.id == business_id,
                    model.status == "in_review",
                    model.workflow_instance_id == instance.id,
                )
            )
            .values(status="draft", updated_at=clock)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(result) != 1:
            raise WorkflowEventVerificationError(
                f"{label}当前状态 {row.status} 无法回落 draft，已 fail-closed"
            )
        _audit_stage(
            db,
            actor="system",
            action=f"{kind}_REVIEW_NOT_APPROVED",
            target=target,
            detail=(
                f"{label}审核未通过 event={event_type} instance={instance.instance_no} "
                f"instance_id={instance.id} status={instance.status} outcome={instance.outcome} "
                f"conservative_state=draft correlation_id={correlation}"
            ),
            correlation_id=correlation,
        )
        _refresh_row(db, row)
        return {
            "status": "applied",
            "action": "conservative_draft",
            "event_type": event_type,
            "business_type": business_type,
            "business_id": business_id,
            "workflow_instance_id": instance.id,
            "status_after": row.status,
        }

    # A rejected retirement is withdrawn conservatively: the item remains in_review
    # (not silently re-published) with no retire intent.  It may be submitted for
    # retirement review again, which allocates a fresh instance id.
    if row.status == "in_review" and row.retire_reason is None:
        return {"status": "ignored", "reason": "already_conservative_in_review", "business_id": business_id}
    result = db.execute(
        update(model)
        .where(
            and_(
                model.id == business_id,
                model.status == "in_review",
                model.workflow_instance_id == instance.id,
                model.retire_reason.is_not(None),
            )
        )
        .values(retire_reason=None, updated_at=clock)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        raise WorkflowEventVerificationError(
            f"{label}当前状态 {row.status} 无法保守撤回退役意图，已 fail-closed"
        )
    _audit_stage(
        db,
        actor="system",
        action=f"{kind}_RETIRE_NOT_APPROVED",
        target=target,
        detail=(
            f"{label}退役审核未通过 event={event_type} instance={instance.instance_no} "
            f"instance_id={instance.id} status={instance.status} outcome={instance.outcome} "
            f"conservative_state=in_review correlation_id={correlation}"
        ),
        correlation_id=correlation,
    )
    _refresh_row(db, row)
    return {
        "status": "applied",
        "action": "conservative_in_review",
        "event_type": event_type,
        "business_type": business_type,
        "business_id": business_id,
        "workflow_instance_id": instance.id,
        "status_after": row.status,
    }


def register_itsm_workflow_consumers(
    db: Optional[Session] = None,
    *,
    now: Optional[datetime] = None,
    registry: Optional[MutableMapping[str, Callable[[Any], Any]]] = None,
) -> dict[str, Callable[[Any], Any]]:
    """Register terminal workflow handlers in the domain-event handler registry shape.

    Pass the worker's own ``db`` session so the handler shares its leased transaction.
    ``process_itsm_workflow_events`` performs exactly this binding.  With no session,
    the returned handlers fail closed when invoked rather than opening a side session.
    """

    handlers: MutableMapping[str, Callable[[Any], Any]] = (
        registry if registry is not None else {}
    )

    def _unbound(event: Any) -> Any:
        raise RuntimeError(
            "register_itsm_workflow_consumers requires the worker's db session"
        )

    if db is None:
        for event_type in TERMINAL_EVENT_TYPES:
            handlers[event_type] = _unbound
        return dict(handlers)
    worker_db: Session = db
    for event_type in TERMINAL_EVENT_TYPES:
        def _bound(event: Any, _db: Session = worker_db, _now: Optional[datetime] = now) -> Any:
            return handle_workflow_event(_db, event, now=_now)

        handlers[event_type] = _bound
    return dict(handlers)


def process_itsm_workflow_events(
    db: Session,
    now: Optional[datetime] = None,
    *,
    worker_id: str = WORKER_ID,
    batch_size: int = 100,
) -> Any:
    """Claim and apply due terminal workflow events through the durable outbox service."""

    from backend.domain_events import process_pending_events

    clock = _now(now)
    handlers = register_itsm_workflow_consumers(db, now=clock)
    return process_pending_events(
        db,
        handlers,
        CONSUMER_NAME,
        worker_id,
        now=clock,
        batch_size=batch_size,
        event_types=TERMINAL_EVENT_TYPES,
    )


__all__ = [
    "CONSUMER_NAME",
    "DEFINITION_KEYS",
    "INTERMEDIATE_EVENT_TYPES",
    "TERMINAL_EVENT_TYPES",
    "WORKER_ID",
    "WorkflowEventVerificationError",
    "handle_workflow_event",
    "knowledge_to_dict",
    "known_error_to_dict",
    "process_itsm_workflow_events",
    "register_itsm_workflow_consumers",
    "retire_knowledge",
    "retire_known_error",
    "submit_knowledge_review",
    "submit_known_error_review",
]
