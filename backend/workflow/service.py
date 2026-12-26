"""Transactional versioned workflow engine.

All state transitions are guarded by database conditional UPDATE statements
(never by a Python-only SELECT/if/UPDATE decision).  A successful transition,
its anti-tamper audit row, its ``workflow_events`` row and the domain outbox
row share one database transaction.  The engine only coordinates approvals; it
never executes releases, production commands or other external side effects.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Mapping, Sequence

from pydantic import ValidationError
from sqlalchemy import case, or_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, object_session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.security import role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.workflow.models import (
    WorkflowDecision,
    WorkflowDefinition,
    WorkflowDelegation,
    WorkflowEvent,
    WorkflowInstance,
    WorkflowInstanceStage,
)
from backend.workflow.schemas import (
    JsonObject,
    WorkflowDecisionCreate,
    WorkflowDefinitionCreate,
    WorkflowDelegationCreate,
    WorkflowInstanceCreate,
    WorkflowStageSpec,
    load_json_list,
)

UNNAMED_STAGE_TARGET = "workflow_admin"
MAX_CONTEXT_BYTES = 16_384
MAX_EVIDENCE_BYTES = 32_768


class WorkflowError(Exception):
    """Base class for domain failures mapped by the HTTP router."""

    status_code = 400
    code = "workflow_error"

    def __init__(self, detail: str, *, code: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code or self.code


class WorkflowBadRequest(WorkflowError):
    status_code = 422
    code = "workflow_invalid_request"


class WorkflowForbidden(WorkflowError):
    status_code = 403
    code = "workflow_forbidden"


class WorkflowNotFound(WorkflowError):
    status_code = 404
    code = "workflow_not_found"


class WorkflowConflict(WorkflowError):
    status_code = 409
    code = "workflow_conflict"


class WorkflowEngineUnavailable(WorkflowError):
    """Fail-closed result for DB/audit/outbox failures; never a soft success."""

    status_code = 503
    code = "workflow_engine_unavailable"


@dataclass(frozen=True)
class WorkflowInstanceView:
    instance: WorkflowInstance
    stages: list[WorkflowInstanceStage]
    decisions: list[WorkflowDecision]
    events: list[WorkflowEvent]


def _safe_rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _username_of(actor: User | str) -> str:
    if isinstance(actor, User):
        return str(actor.username or "")
    return str(actor or "").strip()


def _as_utc_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _now(value: datetime | None = None) -> datetime:
    return _as_utc_naive(value) or utc_now()


def _correlation(value: str | None) -> str:
    return normalize_correlation_id(value or get_correlation_id() or uuid.uuid4().hex)


def _dump_json(value: Any, *, max_bytes: int | None = None) -> str:
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise WorkflowBadRequest("JSON 内容不合法", code="invalid_json") from exc
    if max_bytes is not None and len(encoded.encode("utf-8")) > max_bytes:
        raise WorkflowBadRequest("JSON 内容超出大小限制", code="json_too_large")
    return encoded


def _require_actor(db: Session, actor: User | str, minimum: str) -> User:
    username = _username_of(actor)
    user = db.query(User).filter(User.username == username).first() if username else None
    if user is None or not bool(user.is_active):
        raise WorkflowForbidden("工作流操作人不存在或已停用", code="actor_unavailable")
    if not role_at_least(user.role, minimum):
        raise WorkflowForbidden(
            f"工作流操作需要 {minimum} 及以上角色",
            code="insufficient_role",
        )
    return user


def _audit_denial(
    db: Session,
    *,
    actor: User | str,
    action: str,
    target: str,
    detail: str,
    correlation_id: str,
) -> None:
    """Best-effort denial audit after the failed workflow transaction rolled back."""
    try:
        record_audit(
            db,
            username=_username_of(actor) or "unknown",
            module="WORKFLOW",
            action=f"{action}_DENIED",
            target=target,
            detail=detail,
            status="denied",
            correlation_id=correlation_id,
            commit=True,
        )
    except Exception:
        _safe_rollback(db)


def _handle_write_error(
    db: Session,
    exc: Exception,
    *,
    actor: User | str,
    action: str,
    target: str,
    correlation_id: str,
    conflict_detail: str = "工作流状态已变化，请刷新后重试",
) -> WorkflowError:
    _safe_rollback(db)
    if isinstance(exc, WorkflowEngineUnavailable):
        return exc
    if isinstance(exc, WorkflowError):
        if isinstance(exc, (WorkflowForbidden, WorkflowConflict, WorkflowBadRequest)):
            _audit_denial(
                db,
                actor=actor,
                action=action,
                target=target,
                detail=exc.detail,
                correlation_id=correlation_id,
            )
        return exc
    if isinstance(exc, IntegrityError):
        _audit_denial(
            db,
            actor=actor,
            action=action,
            target=target,
            detail="数据库唯一性或约束冲突",
            correlation_id=correlation_id,
        )
        return WorkflowConflict(conflict_detail, code="state_conflict")
    if isinstance(exc, SQLAlchemyError):
        return WorkflowEngineUnavailable("工作流引擎暂不可用，请稍后重试")
    return WorkflowEngineUnavailable("工作流引擎暂不可用，请稍后重试")


def _definition_specs(definition: WorkflowDefinition) -> list[WorkflowStageSpec]:
    try:
        raw = load_json_list(definition.stages_json)
        return [WorkflowStageSpec.model_validate(item) for item in raw]
    except Exception as exc:
        raise WorkflowEngineUnavailable("工作流定义快照损坏，已拒绝继续") from exc


def _stage_spec_for(db: Session, instance: WorkflowInstance, stage_key: str) -> WorkflowStageSpec:
    # The instance's definition version is immutable, so its snapshot is authoritative.
    session = object_session(instance) or db
    definition = session.get(WorkflowDefinition, instance.definition_id)
    if definition is None:
        raise WorkflowEngineUnavailable("工作流定义快照缺失，已拒绝继续")
    for spec in _definition_specs(definition):
        if spec.stage_key == stage_key:
            return spec
    raise WorkflowEngineUnavailable("工作流阶段快照缺失，已拒绝继续")


def _enqueue_domain_event(
    db: Session,
    *,
    event_type: str,
    payload: Mapping[str, Any],
    aggregate_type: str,
    aggregate_id: str | int,
    idempotency_key: str,
    correlation_id: str,
    now: datetime,
) -> Any:
    """Lazily call the frozen domain-events interface; no duplicated outbox ORM."""
    try:
        from backend.domain_events.service import enqueue_domain_event
    except Exception as exc:
        raise WorkflowEngineUnavailable("领域事件存储不可用，已拒绝工作流迁移") from exc
    try:
        return enqueue_domain_event(
            db,
            event_type,
            dict(payload),
            aggregate_type=aggregate_type,
            aggregate_id=str(aggregate_id),
            idempotency_key=idempotency_key,
            event_version=1,
            correlation_id=correlation_id,
            created_at=now,
        )
    except WorkflowEngineUnavailable:
        raise
    except Exception as exc:
        raise WorkflowEngineUnavailable("领域事件入队失败，已拒绝工作流迁移") from exc


def _instance_payload(instance: WorkflowInstance, now: datetime, **extra: Any) -> JsonObject:
    payload: JsonObject = {
        "workflow_instance_id": instance.id,
        "instance_no": instance.instance_no,
        "definition_id": instance.definition_id,
        "definition_key": instance.definition_key,
        "definition_version": instance.definition_version,
        "business_type": instance.business_type,
        "business_id": str(instance.business_id),
        "title": instance.title,
        "status": instance.status,
        "outcome": instance.outcome,
        "current_stage": instance.current_stage,
        "correlation_id": instance.correlation_id,
        "occurred_at": utc_iso_z(now),
    }
    payload.update(extra)
    return payload


def _emit_transition_event(
    db: Session,
    *,
    instance: WorkflowInstance,
    stage: WorkflowInstanceStage | None,
    event_type: str,
    payload: JsonObject,
    event_idempotency_key: str,
    correlation_id: str,
    now: datetime,
) -> WorkflowEvent:
    event = WorkflowEvent(
        instance_id=instance.id,
        stage_id=stage.id if stage is not None else None,
        event_type=event_type,
        payload_json=_dump_json(payload),
        correlation_id=correlation_id,
        created_at=now,
    )
    db.add(event)
    _enqueue_domain_event(
        db,
        event_type=event_type,
        payload=payload,
        aggregate_type="workflow_instance",
        aggregate_id=str(instance.id),
        idempotency_key=event_idempotency_key,
        correlation_id=correlation_id,
        now=now,
    )
    return event


def _audit_detail(**values: Any) -> str:
    return json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _refresh(db: Session, row: Any) -> Any:
    db.expire(row)
    db.refresh(row)
    return row


def _rowcount(result: Any) -> int:
    """Return matched/written row count from a DML Result across DB dialects."""
    return int(getattr(result, "rowcount", 0) or 0)


def _actor_has_required_role(role: str | None, required_roles: Sequence[str]) -> bool:
    if not required_roles:
        return role_at_least(role, "operator")
    return any(role_at_least(role, required) for required in required_roles)


def register_definition(
    db: Session,
    *,
    actor: User | str,
    key: str,
    version: int,
    name: str,
    description: str = "",
    stages: Sequence[WorkflowStageSpec | Mapping[str, Any]],
    correlation_id: str | None = None,
) -> WorkflowDefinition:
    """Publish a new immutable definition version (admin only)."""
    corr = _correlation(correlation_id)
    target = f"{key or '?'}@v{version}"
    action = "WORKFLOW_DEFINITION_CREATE"
    try:
        try:
            payload = WorkflowDefinitionCreate.model_validate(
                {
                    "key": key,
                    "version": version,
                    "name": name,
                    "description": description,
                    "stages": stages,
                }
            )
        except ValidationError as exc:
            raise WorkflowBadRequest("工作流定义字段不合法", code="invalid_definition") from exc
        user = _require_actor(db, actor, "admin")
        target = f"{payload.key}@v{payload.version}"
        exists = (
            db.query(WorkflowDefinition.id)
            .filter(WorkflowDefinition.key == payload.key, WorkflowDefinition.version == payload.version)
            .first()
        )
        if exists is not None:
            raise WorkflowConflict("同 key/version 的工作流定义已存在，历史版本只读", code="definition_exists")
        stages_json = _dump_json([stage.model_dump(mode="json") for stage in payload.stages])
        now = utc_now()
        row = WorkflowDefinition(
            key=payload.key,
            version=payload.version,
            name=payload.name,
            description=payload.description,
            stages_json=stages_json,
            status="active",
            created_by=user.username,
            created_at=now,
        )
        db.add(row)
        db.flush()
        record_audit(
            db,
            username=user.username,
            module="WORKFLOW",
            action="WORKFLOW_DEFINITION_CREATED",
            target=target,
            detail=_audit_detail(
                definition_id=row.id,
                stage_count=len(payload.stages),
                content_digest=hashlib.sha256(stages_json.encode("utf-8")).hexdigest(),
            ),
            correlation_id=corr,
            commit=False,
        )
        db.commit()
        return row
    except Exception as exc:
        raise _handle_write_error(
            db,
            exc,
            actor=actor,
            action=action,
            target=target,
            correlation_id=corr,
            conflict_detail="同 key/version 的工作流定义已存在，历史版本只读",
        ) from exc


def get_definition(db: Session, key: str, version: int | None = None) -> WorkflowDefinition:
    if version is not None:
        row = (
            db.query(WorkflowDefinition)
            .filter(WorkflowDefinition.key == key, WorkflowDefinition.version == version)
            .first()
        )
    else:
        row = (
            db.query(WorkflowDefinition)
            .filter(WorkflowDefinition.key == key, WorkflowDefinition.status == "active")
            .order_by(WorkflowDefinition.version.desc())
            .first()
        )
        if row is None:
            row = (
                db.query(WorkflowDefinition)
                .filter(WorkflowDefinition.key == key)
                .order_by(WorkflowDefinition.version.desc())
                .first()
            )
    if row is None:
        raise WorkflowNotFound("工作流定义不存在", code="definition_not_found")
    return row


def list_definitions(
    db: Session,
    *,
    key: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[WorkflowDefinition], int]:
    if limit < 1 or limit > 1000 or offset < 0:
        raise WorkflowBadRequest("分页参数不合法", code="invalid_pagination")
    query = db.query(WorkflowDefinition)
    if key:
        query = query.filter(WorkflowDefinition.key == key)
    if status:
        query = query.filter(WorkflowDefinition.status == status)
    total = query.count()
    rows = (
        query.order_by(WorkflowDefinition.key.asc(), WorkflowDefinition.version.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return rows, total


def _instance_matches_request(
    row: WorkflowInstance,
    payload: WorkflowInstanceCreate,
    actor_username: str,
) -> bool:
    return (
        row.created_by == actor_username
        and row.definition_key == payload.definition_key
        and row.business_type == payload.business_type
        and str(row.business_id) == str(payload.business_id)
        and row.title == payload.title
        and row.context_json == _dump_json(payload.context, max_bytes=MAX_CONTEXT_BYTES)
    )


def start_instance(
    db: Session,
    *,
    actor: User | str,
    definition_key: str,
    business_type: str,
    business_id: str | int,
    title: str = "",
    context: Mapping[str, Any] | None = None,
    correlation_id: str | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
    commit: bool = True,
) -> WorkflowInstance:
    """Start an instance from the latest active definition version.

    Supplying an existing instance idempotency key with the same request
    returns that instance without creating another workflow or event.  Reusing
    the key for a different request is a 409 conflict.

    ``commit=False`` leaves the flushed instance, staged audit row and outbox
    row in the caller-owned transaction so a domain adapter can atomically
    update its own binding table before committing both together.
    """
    corr = _correlation(correlation_id)
    target = f"definition:{definition_key or '?'}"
    action = "WORKFLOW_INSTANCE_START"
    supplied_idempotency = idempotency_key
    effective_now = _now(now)
    try:
        try:
            payload = WorkflowInstanceCreate.model_validate(
                {
                    "definition_key": definition_key,
                    "business_type": business_type,
                    "business_id": business_id,
                    "title": title,
                    "context": dict(context or {}),
                    "idempotency_key": idempotency_key,
                }
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise WorkflowBadRequest("工作流实例请求字段不合法", code="invalid_instance") from exc
        user = _require_actor(db, actor, "operator")
        target = payload.definition_key
        context_json = _dump_json(payload.context, max_bytes=MAX_CONTEXT_BYTES)
        instance_key = supplied_idempotency or f"wf-inst:{uuid.uuid4().hex}"
        if supplied_idempotency:
            existing = (
                db.query(WorkflowInstance).filter(WorkflowInstance.idempotency_key == instance_key).first()
            )
            if existing is not None:
                if _instance_matches_request(existing, payload, user.username):
                    return existing
                raise WorkflowConflict("幂等键已用于不同的工作流启动请求", code="idempotency_key_reused")
        definition = (
            db.query(WorkflowDefinition)
            .filter(WorkflowDefinition.key == payload.definition_key, WorkflowDefinition.status == "active")
            .order_by(WorkflowDefinition.version.desc())
            .first()
        )
        if definition is None:
            raise WorkflowConflict("工作流没有可用的 active 定义版本", code="no_active_definition")
        specs = _definition_specs(definition)
        if not specs:
            raise WorkflowEngineUnavailable("工作流定义没有阶段，已拒绝启动")
        instance_no = f"WF-{effective_now:%Y%m%d}-{uuid.uuid4().hex[:16].upper()}"
        instance = WorkflowInstance(
            instance_no=instance_no,
            definition_id=definition.id,
            definition_key=definition.key,
            definition_version=definition.version,
            business_type=payload.business_type,
            business_id=str(payload.business_id),
            title=payload.title,
            status="running",
            outcome="pending",
            current_stage=specs[0].stage_key,
            context_json=context_json,
            correlation_id=corr,
            idempotency_key=instance_key,
            created_by=user.username,
            created_at=effective_now,
            updated_at=effective_now,
        )
        db.add(instance)
        db.flush()
        for position, spec in enumerate(specs):
            is_first = position == 0
            due_at = None
            if is_first and spec.due_minutes is not None:
                due_at = effective_now + timedelta(minutes=int(spec.due_minutes))
            db.add(
                WorkflowInstanceStage(
                    instance_id=instance.id,
                    stage_key=spec.stage_key,
                    name=spec.name,
                    position=position,
                    approval_mode=spec.approval_mode,
                    required_roles_json=_dump_json(list(spec.required_roles)),
                    status="active" if is_first else "pending",
                    required_count=int(spec.required_count or 1),
                    decided_count=0,
                    due_at=due_at,
                    created_at=effective_now,
                    updated_at=effective_now,
                )
            )
        db.flush()
        first_stage = (
            db.query(WorkflowInstanceStage)
            .filter(
                WorkflowInstanceStage.instance_id == instance.id,
                WorkflowInstanceStage.stage_key == specs[0].stage_key,
            )
            .one()
        )
        payload_event = _instance_payload(instance, effective_now)
        _emit_transition_event(
            db,
            instance=instance,
            stage=first_stage,
            event_type="workflow.instance.started",
            payload=payload_event,
            event_idempotency_key=f"workflow:instance.started:{instance.instance_no}",
            correlation_id=corr,
            now=effective_now,
        )
        record_audit(
            db,
            username=user.username,
            module="WORKFLOW",
            action="WORKFLOW_INSTANCE_STARTED",
            target=instance.instance_no,
            detail=_audit_detail(
                instance_id=instance.id,
                definition_key=instance.definition_key,
                definition_version=instance.definition_version,
                business_type=instance.business_type,
                business_id=instance.business_id,
                current_stage=instance.current_stage,
            ),
            correlation_id=corr,
            commit=False,
        )
        if commit:
            db.commit()
        else:
            db.flush()
        return instance
    except IntegrityError as exc:
        _safe_rollback(db)
        if supplied_idempotency:
            existing = (
                db.query(WorkflowInstance).filter(WorkflowInstance.idempotency_key == supplied_idempotency).first()
            )
            if existing is not None:
                if _instance_matches_request(existing, payload, _username_of(actor)):
                    return existing
                error: WorkflowError = WorkflowConflict(
                    "幂等键已用于不同的工作流启动请求", code="idempotency_key_reused"
                )
            else:
                error = WorkflowConflict("工作流实例唯一约束冲突", code="instance_conflict")
        else:
            error = WorkflowConflict("工作流实例唯一约束冲突", code="instance_conflict")
        _audit_denial(
            db,
            actor=actor,
            action=action,
            target=target,
            detail=error.detail,
            correlation_id=corr,
        )
        raise error from exc
    except Exception as exc:
        raise _handle_write_error(
            db,
            exc,
            actor=actor,
            action=action,
            target=target,
            correlation_id=corr,
        ) from exc


def get_instance(db: Session, instance_id: int) -> WorkflowInstance:
    row = db.get(WorkflowInstance, instance_id)
    if row is None:
        raise WorkflowNotFound("工作流实例不存在", code="instance_not_found")
    return row


def get_instance_view(db: Session, instance_id: int) -> WorkflowInstanceView:
    instance = get_instance(db, instance_id)
    stages = (
        db.query(WorkflowInstanceStage)
        .filter(WorkflowInstanceStage.instance_id == instance_id)
        .order_by(WorkflowInstanceStage.position.asc(), WorkflowInstanceStage.id.asc())
        .all()
    )
    decisions = (
        db.query(WorkflowDecision)
        .filter(WorkflowDecision.instance_id == instance_id)
        .order_by(WorkflowDecision.id.asc())
        .all()
    )
    events = (
        db.query(WorkflowEvent)
        .filter(WorkflowEvent.instance_id == instance_id)
        .order_by(WorkflowEvent.id.asc())
        .all()
    )
    return WorkflowInstanceView(instance=instance, stages=stages, decisions=decisions, events=events)


def list_instances(
    db: Session,
    *,
    status: str | None = None,
    outcome: str | None = None,
    definition_key: str | None = None,
    business_type: str | None = None,
    business_id: str | None = None,
    created_by: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[WorkflowInstance], int]:
    if limit < 1 or limit > 1000 or offset < 0:
        raise WorkflowBadRequest("分页参数不合法", code="invalid_pagination")
    query = db.query(WorkflowInstance)
    if status:
        query = query.filter(WorkflowInstance.status == status)
    if outcome:
        query = query.filter(WorkflowInstance.outcome == outcome)
    if definition_key:
        query = query.filter(WorkflowInstance.definition_key == definition_key)
    if business_type:
        query = query.filter(WorkflowInstance.business_type == business_type)
    if business_id:
        query = query.filter(WorkflowInstance.business_id == str(business_id))
    if created_by:
        query = query.filter(WorkflowInstance.created_by == created_by)
    total = query.count()
    rows = query.order_by(WorkflowInstance.id.desc()).offset(offset).limit(limit).all()
    return rows, total


def _resolve_acting_as(
    db: Session,
    *,
    actor: User,
    instance: WorkflowInstance,
    stage: WorkflowInstanceStage,
    required_roles: Sequence[str],
    now: datetime,
) -> str | None:
    """Return ``None`` for direct authority or the delegator username."""
    if _actor_has_required_role(actor.role, required_roles):
        return None
    rows = (
        db.query(WorkflowDelegation)
        .filter(
            WorkflowDelegation.delegate == actor.username,
            WorkflowDelegation.enabled == True,  # noqa: E712
            WorkflowDelegation.starts_at <= now,
            WorkflowDelegation.ends_at > now,
            or_(
                WorkflowDelegation.workflow_key.is_(None),
                WorkflowDelegation.workflow_key == instance.definition_key,
            ),
        )
        .order_by(WorkflowDelegation.id.asc())
        .all()
    )
    eligible: list[str] = []
    for row in rows:
        delegator = (
            db.query(User)
            .filter(User.username == row.delegator, User.is_active == True)  # noqa: E712
            .first()
        )
        if delegator is None or delegator.username == actor.username:
            continue
        # A delegate cannot launder self-review by acting as the creator of the instance.
        if delegator.username == instance.created_by:
            continue
        if _actor_has_required_role(delegator.role, required_roles):
            eligible.append(delegator.username)
    if len(eligible) == 1:
        return eligible[0]
    if len(eligible) > 1:
        raise WorkflowConflict(
            "存在多个有效委托，无法确定审批身份，请由管理员收敛委托",
            code="ambiguous_delegation",
        )
    raise WorkflowForbidden("当前用户不具备该阶段审批角色或有效委托", code="stage_role_forbidden")


def decide_stage(
    db: Session,
    *,
    actor: User | str,
    instance_id: int,
    stage_key: str,
    decision: str,
    comment: str = "",
    evidence: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
    now: datetime | None = None,
) -> WorkflowDecision:
    """Atomically approve/reject the active stage.

    Conditional UPDATE claims the stage before any decision row is inserted.
    Unique ``(stage_id, reviewer)`` and ``idempotency_key`` constraints remain
    the final backstop for concurrent requests.
    """
    corr = _correlation(correlation_id)
    target = f"instance:{instance_id}/{stage_key or '?'}"
    action = "WORKFLOW_DECISION"
    effective_now = _now(now)
    try:
        try:
            payload = WorkflowDecisionCreate.model_validate(
                {
                    "decision": decision,
                    "comment": comment or "",
                    "evidence": dict(evidence or {}),
                }
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise WorkflowBadRequest("审批决定字段不合法", code="invalid_decision") from exc
        if not isinstance(instance_id, int) or isinstance(instance_id, bool) or instance_id < 1:
            raise WorkflowBadRequest("实例编号不合法", code="invalid_instance_id")
        if not isinstance(stage_key, str) or not stage_key.strip() or len(stage_key) > 64:
            raise WorkflowBadRequest("阶段标识不合法", code="invalid_stage_key")
        user = _require_actor(db, actor, "operator")
        evidence_json = _dump_json(payload.evidence, max_bytes=MAX_EVIDENCE_BYTES)
        evidence_digest = hashlib.sha256(evidence_json.encode("utf-8")).hexdigest()
        decision_key = idempotency_key or f"wf-dec:{uuid.uuid4().hex}"
        if len(decision_key) > 160:
            raise WorkflowBadRequest("幂等键过长", code="invalid_idempotency_key")
        instance = get_instance(db, instance_id)
        stage = (
            db.query(WorkflowInstanceStage)
            .filter(
                WorkflowInstanceStage.instance_id == instance_id,
                WorkflowInstanceStage.stage_key == stage_key.strip(),
            )
            .first()
        )
        if stage is None:
            raise WorkflowNotFound("工作流阶段不存在", code="stage_not_found")
        target = f"instance:{instance.instance_no}/{stage.stage_key}"

        # Four-eyes / SoD checks happen before any write claim.
        if user.username == instance.created_by:
            raise WorkflowForbidden("实例创建人不能审批自己发起的流程", code="self_review_forbidden")
        required_roles = [str(item) for item in load_json_list(stage.required_roles_json)]
        acted_as = _resolve_acting_as(
            db,
            actor=user,
            instance=instance,
            stage=stage,
            required_roles=required_roles,
            now=effective_now,
        )
        if acted_as is not None and acted_as == instance.created_by:
            raise WorkflowForbidden("不能以实例创建人身份代理审批", code="self_review_forbidden")

        duplicate = (
            db.query(WorkflowDecision.id)
            .filter(WorkflowDecision.stage_id == stage.id, WorkflowDecision.reviewer == user.username)
            .first()
        )
        if duplicate is not None:
            raise WorkflowConflict("该审批人已对本阶段作出决定", code="duplicate_decision")
        reused_key = (
            db.query(WorkflowDecision.id).filter(WorkflowDecision.idempotency_key == decision_key).first()
        )
        if reused_key is not None:
            raise WorkflowConflict("决策幂等键已被使用", code="duplicate_idempotency_key")
        if instance.status != "running" or instance.current_stage != stage.stage_key or stage.status != "active":
            raise WorkflowConflict("该阶段当前不可决策", code="stage_not_active")
        if stage.due_at is not None and stage.due_at <= effective_now:
            raise WorkflowConflict("该阶段已超过截止时间，请先执行到期扫描", code="stage_overdue")

        next_count = WorkflowInstanceStage.decided_count + 1
        due_ok = or_(WorkflowInstanceStage.due_at.is_(None), WorkflowInstanceStage.due_at > effective_now)
        if payload.decision == "approve":
            if stage.approval_mode == "any":
                claim = (
                    update(WorkflowInstanceStage)
                    .where(
                        WorkflowInstanceStage.id == stage.id,
                        WorkflowInstanceStage.status == "active",
                        WorkflowInstanceStage.approval_mode == "any",
                        due_ok,
                    )
                    .values(
                        decided_count=next_count,
                        status="approved",
                        completed_at=effective_now,
                        updated_at=effective_now,
                    )
                    .execution_options(synchronize_session=False)
                )
            else:
                completed = next_count >= WorkflowInstanceStage.required_count
                claim = (
                    update(WorkflowInstanceStage)
                    .where(
                        WorkflowInstanceStage.id == stage.id,
                        WorkflowInstanceStage.status == "active",
                        WorkflowInstanceStage.approval_mode == "all",
                        WorkflowInstanceStage.decided_count < WorkflowInstanceStage.required_count,
                        due_ok,
                    )
                    .values(
                        decided_count=next_count,
                        status=case((completed, "approved"), else_="active"),
                        completed_at=case(
                            (completed, effective_now),
                            else_=WorkflowInstanceStage.completed_at,
                        ),
                        updated_at=effective_now,
                    )
                    .execution_options(synchronize_session=False)
                )
        else:
            claim = (
                update(WorkflowInstanceStage)
                .where(
                    WorkflowInstanceStage.id == stage.id,
                    WorkflowInstanceStage.status == "active",
                    due_ok,
                )
                .values(
                    decided_count=next_count,
                    status="rejected",
                    completed_at=effective_now,
                    updated_at=effective_now,
                )
                .execution_options(synchronize_session=False)
            )
        claim_result = db.execute(claim)
        if _rowcount(claim_result) != 1:
            raise WorkflowConflict("该阶段已被其他请求处理，请刷新后重试", code="decision_race_lost")

        decision_row = WorkflowDecision(
            instance_id=instance.id,
            stage_id=stage.id,
            reviewer=user.username,
            acted_as=acted_as,
            decision=payload.decision,
            comment=payload.comment,
            evidence_json=evidence_json,
            correlation_id=corr,
            idempotency_key=decision_key,
            created_at=effective_now,
        )
        db.add(decision_row)
        db.flush()  # unique(stage, reviewer) is the concurrency backstop

        _refresh(db, stage)
        if payload.decision == "reject":
            transition = (
                update(WorkflowInstance)
                .where(
                    WorkflowInstance.id == instance.id,
                    WorkflowInstance.status == "running",
                    WorkflowInstance.current_stage == stage.stage_key,
                )
                .values(
                    status="rejected",
                    outcome="rejected",
                    current_stage=None,
                    completed_at=effective_now,
                    updated_at=effective_now,
                )
                .execution_options(synchronize_session=False)
            )
            if _rowcount(db.execute(transition)) != 1:
                raise WorkflowConflict("实例状态已被其他请求改变", code="instance_race_lost")
            db.execute(
                update(WorkflowInstanceStage)
                .where(
                    WorkflowInstanceStage.instance_id == instance.id,
                    WorkflowInstanceStage.status == "pending",
                )
                .values(status="skipped", updated_at=effective_now)
                .execution_options(synchronize_session=False)
            )
            _refresh(db, instance)
            payload_event = _instance_payload(
                instance,
                effective_now,
                stage_key=stage.stage_key,
                stage_status=stage.status,
                decision="reject",
                decision_id=decision_row.id,
                reviewer=user.username,
                acted_as=acted_as,
                evidence_digest=evidence_digest,
            )
            _emit_transition_event(
                db,
                instance=instance,
                stage=stage,
                event_type="workflow.rejected",
                payload=payload_event,
                event_idempotency_key=f"workflow:rejected:{instance.instance_no}:{decision_row.id}",
                correlation_id=corr,
                now=effective_now,
            )
        elif stage.status == "active":
            advance = (
                update(WorkflowInstance)
                .where(
                    WorkflowInstance.id == instance.id,
                    WorkflowInstance.status == "running",
                    WorkflowInstance.current_stage == stage.stage_key,
                )
                .values(updated_at=effective_now)
                .execution_options(synchronize_session=False)
            )
            if _rowcount(db.execute(advance)) != 1:
                raise WorkflowConflict("实例状态已被其他请求改变", code="instance_race_lost")
            _refresh(db, instance)
            payload_event = _instance_payload(
                instance,
                effective_now,
                stage_key=stage.stage_key,
                stage_status=stage.status,
                decided_count=stage.decided_count,
                required_count=stage.required_count,
                decision="approve",
                decision_id=decision_row.id,
                reviewer=user.username,
                acted_as=acted_as,
                evidence_digest=evidence_digest,
            )
            _emit_transition_event(
                db,
                instance=instance,
                stage=stage,
                event_type="workflow.decision.recorded",
                payload=payload_event,
                event_idempotency_key=f"workflow:decision.recorded:{decision_row.id}",
                correlation_id=corr,
                now=effective_now,
            )
        else:  # stage transitioned to approved (any mode or final all-mode approval)
            next_stage = (
                db.query(WorkflowInstanceStage)
                .filter(
                    WorkflowInstanceStage.instance_id == instance.id,
                    WorkflowInstanceStage.status == "pending",
                    WorkflowInstanceStage.position > stage.position,
                )
                .order_by(WorkflowInstanceStage.position.asc())
                .first()
            )
            terminal = next_stage is None
            next_stage_key = next_stage.stage_key if next_stage is not None else None
            transition = (
                update(WorkflowInstance)
                .where(
                    WorkflowInstance.id == instance.id,
                    WorkflowInstance.status == "running",
                    WorkflowInstance.current_stage == stage.stage_key,
                )
                .values(
                    status="approved" if terminal else "running",
                    outcome="approved" if terminal else "pending",
                    current_stage=next_stage_key,
                    completed_at=effective_now if terminal else WorkflowInstance.completed_at,
                    updated_at=effective_now,
                )
                .execution_options(synchronize_session=False)
            )
            if _rowcount(db.execute(transition)) != 1:
                raise WorkflowConflict("实例状态已被其他请求改变", code="instance_race_lost")
            if next_stage is not None:
                next_spec = _stage_spec_for(db, instance, next_stage.stage_key)
                next_due = (
                    effective_now + timedelta(minutes=int(next_spec.due_minutes))
                    if next_spec.due_minutes is not None
                    else None
                )
                activate = (
                    update(WorkflowInstanceStage)
                    .where(
                        WorkflowInstanceStage.id == next_stage.id,
                        WorkflowInstanceStage.status == "pending",
                    )
                    .values(status="active", due_at=next_due, updated_at=effective_now)
                    .execution_options(synchronize_session=False)
                )
                if _rowcount(db.execute(activate)) != 1:
                    raise WorkflowConflict("下一阶段状态已被其他请求改变", code="stage_race_lost")
                _refresh(db, next_stage)
            _refresh(db, instance)
            payload_event = _instance_payload(
                instance,
                effective_now,
                stage_key=stage.stage_key,
                stage_status=stage.status,
                next_stage=next_stage.stage_key if next_stage is not None else None,
                decided_count=stage.decided_count,
                required_count=stage.required_count,
                decision="approve",
                decision_id=decision_row.id,
                reviewer=user.username,
                acted_as=acted_as,
                evidence_digest=evidence_digest,
            )
            event_type = "workflow.completed" if terminal else "workflow.stage.advanced"
            event_key = (
                f"workflow:completed:{instance.instance_no}"
                if terminal
                else f"workflow:stage.advanced:{decision_row.id}"
            )
            _emit_transition_event(
                db,
                instance=instance,
                stage=stage,
                event_type=event_type,
                payload=payload_event,
                event_idempotency_key=event_key,
                correlation_id=corr,
                now=effective_now,
            )

        record_audit(
            db,
            username=user.username,
            module="WORKFLOW",
            action="WORKFLOW_DECISION_RECORDED",
            target=target,
            detail=_audit_detail(
                decision_id=decision_row.id,
                decision=payload.decision,
                reviewer=user.username,
                acted_as=acted_as,
                stage_status=stage.status,
                instance_status=instance.status,
                outcome=instance.outcome,
                current_stage=instance.current_stage,
                evidence_digest=evidence_digest,
            ),
            correlation_id=corr,
            commit=False,
        )
        db.commit()
        return decision_row
    except Exception as exc:
        raise _handle_write_error(
            db,
            exc,
            actor=actor,
            action=action,
            target=target,
            correlation_id=corr,
            conflict_detail="重复决策或并发状态冲突",
        ) from exc


# Public alias used by integration callers.
decide = decide_stage


def _overlapping_path_exists(
    db: Session,
    *,
    delegator: str,
    delegate: str,
    workflow_key: str | None,
    starts_at: datetime,
    ends_at: datetime,
) -> bool:
    start_key = delegator.lower()
    end_key = delegate.lower()
    query = db.query(WorkflowDelegation).filter(
        WorkflowDelegation.enabled == True,  # noqa: E712
        WorkflowDelegation.starts_at < ends_at,
        WorkflowDelegation.ends_at > starts_at,
    )
    existing = query.all()
    adjacency: dict[str, list[str]] = {}
    for row in existing:
        if workflow_key is not None and row.workflow_key is not None and row.workflow_key != workflow_key:
            continue
        adjacency.setdefault(row.delegator.lower(), []).append(row.delegate.lower())
    adjacency.setdefault(start_key, []).append(end_key)
    stack = [end_key]
    visited = {end_key}
    while stack:
        current = stack.pop()
        if current == start_key:
            return True
        for target in adjacency.get(current, []):
            if target not in visited:
                visited.add(target)
                stack.append(target)
    return False


def create_delegation(
    db: Session,
    *,
    actor: User | str,
    delegate: str,
    starts_at: datetime | str,
    ends_at: datetime | str,
    workflow_key: str | None = None,
    enabled: bool = True,
    reason: str = "",
    delegator: str | None = None,
    correlation_id: str | None = None,
    now: datetime | None = None,
) -> WorkflowDelegation:
    """Create a time-windowed approval delegation with anti-cycle protection."""
    corr = _correlation(correlation_id)
    target = f"delegate:{delegate or '?'}"
    action = "WORKFLOW_DELEGATION_CREATE"
    try:
        try:
            delegation_payload = WorkflowDelegationCreate.model_validate(
                {
                    "delegator": delegator,
                    "delegate": delegate,
                    "workflow_key": workflow_key,
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "enabled": enabled,
                    "reason": reason,
                }
            )
        except ValidationError as exc:
            raise WorkflowBadRequest("委托字段不合法", code="invalid_delegation") from exc
        user = _require_actor(db, actor, "operator")
        effective_delegator = delegation_payload.delegator or user.username
        if effective_delegator != user.username and not role_at_least(user.role, "admin"):
            raise WorkflowForbidden("仅管理员可为其他审批人创建委托", code="delegation_forbidden")
        if effective_delegator.lower() == delegation_payload.delegate.lower():
            raise WorkflowBadRequest("不能把审批权限委托给自己", code="self_delegation_forbidden")
        delegator_user = (
            db.query(User)
            .filter(User.username == effective_delegator, User.is_active == True)  # noqa: E712
            .first()
        )
        delegate_user = (
            db.query(User)
            .filter(User.username == delegation_payload.delegate, User.is_active == True)  # noqa: E712
            .first()
        )
        if delegator_user is None or delegate_user is None:
            raise WorkflowForbidden("委托人或受托人不存在或已停用", code="delegation_actor_unavailable")
        if not role_at_least(delegator_user.role, "operator") or not role_at_least(delegate_user.role, "operator"):
            raise WorkflowForbidden("委托人及受托人均需具备 operator 及以上角色", code="delegation_role_forbidden")
        if delegation_payload.enabled and _overlapping_path_exists(
            db,
            delegator=effective_delegator,
            delegate=delegation_payload.delegate,
            workflow_key=delegation_payload.workflow_key,
            starts_at=delegation_payload.starts_at,
            ends_at=delegation_payload.ends_at,
        ):
            raise WorkflowConflict("检测到重叠时间窗内的循环委托", code="circular_delegation_forbidden")
        now_value = _now(now)
        target = f"delegation:{effective_delegator}->{delegation_payload.delegate}"
        row = WorkflowDelegation(
            delegator=effective_delegator,
            delegate=delegation_payload.delegate,
            workflow_key=delegation_payload.workflow_key,
            starts_at=delegation_payload.starts_at,
            ends_at=delegation_payload.ends_at,
            enabled=bool(delegation_payload.enabled),
            reason=delegation_payload.reason,
            created_by=user.username,
            created_at=now_value,
            updated_at=now_value,
        )
        db.add(row)
        db.flush()
        record_audit(
            db,
            username=user.username,
            module="WORKFLOW",
            action="WORKFLOW_DELEGATION_CREATED",
            target=target,
            detail=_audit_detail(
                delegation_id=row.id,
                workflow_key=row.workflow_key,
                starts_at=row.starts_at,
                ends_at=row.ends_at,
                enabled=bool(row.enabled),
            ),
            correlation_id=corr,
            commit=False,
        )
        db.commit()
        return row
    except Exception as exc:
        raise _handle_write_error(
            db,
            exc,
            actor=actor,
            action=action,
            target=target,
            correlation_id=corr,
            conflict_detail="委托与现有约束冲突",
        ) from exc


def create_instance_delegation(
    db: Session,
    *,
    actor: User | str,
    instance_id: int,
    delegate: str,
    starts_at: datetime | str,
    ends_at: datetime | str,
    enabled: bool = True,
    reason: str = "",
    delegator: str | None = None,
    correlation_id: str | None = None,
    now: datetime | None = None,
) -> WorkflowDelegation:
    """Instance-scoped convenience: scope is fixed to the instance definition key."""
    instance = get_instance(db, instance_id)
    # Public delegation creation performs its own single commit; the read above
    # has no pending writes and does not alter the transaction boundary.
    return create_delegation(
        db,
        actor=actor,
        delegate=delegate,
        starts_at=starts_at,
        ends_at=ends_at,
        workflow_key=instance.definition_key,
        enabled=enabled,
        reason=reason,
        delegator=delegator,
        correlation_id=correlation_id,
        now=now,
    )


def list_delegations(
    db: Session,
    *,
    delegator: str | None = None,
    delegate: str | None = None,
    workflow_key: str | None = None,
    active_only: bool = False,
    now: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[WorkflowDelegation], int]:
    if limit < 1 or limit > 1000 or offset < 0:
        raise WorkflowBadRequest("分页参数不合法", code="invalid_pagination")
    query = db.query(WorkflowDelegation)
    if delegator:
        query = query.filter(WorkflowDelegation.delegator == delegator)
    if delegate:
        query = query.filter(WorkflowDelegation.delegate == delegate)
    if workflow_key:
        query = query.filter(WorkflowDelegation.workflow_key == workflow_key)
    if active_only:
        effective_now = _now(now)
        query = query.filter(
            WorkflowDelegation.enabled == True,  # noqa: E712
            WorkflowDelegation.starts_at <= effective_now,
            WorkflowDelegation.ends_at > effective_now,
        )
    total = query.count()
    rows = query.order_by(WorkflowDelegation.id.desc()).offset(offset).limit(limit).all()
    return rows, total


def list_due_stages(
    db: Session,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> list[WorkflowInstanceStage]:
    if limit < 1 or limit > 1000:
        raise WorkflowBadRequest("扫描条数不合法", code="invalid_limit")
    effective_now = _now(now)
    return (
        db.query(WorkflowInstanceStage)
        .join(WorkflowInstance, WorkflowInstance.id == WorkflowInstanceStage.instance_id)
        .filter(
            WorkflowInstanceStage.status == "active",
            WorkflowInstanceStage.due_at.is_not(None),
            WorkflowInstanceStage.due_at <= effective_now,
            WorkflowInstance.status == "running",
        )
        .order_by(WorkflowInstanceStage.due_at.asc(), WorkflowInstanceStage.id.asc())
        .limit(limit)
        .all()
    )


def sweep_due_stages(
    db: Session,
    *,
    now: datetime | None = None,
    limit: int = 100,
    correlation_id: str | None = None,
) -> list[WorkflowInstance]:
    """Atomically time out due active stages and mark outcomes ``unknown``.

    Returns the instances transitioned by this sweep.  Repeating a sweep (or
    racing another sweep) changes nothing and emits no duplicate event.
    """
    corr = _correlation(correlation_id)
    effective_now = _now(now)
    if limit < 1 or limit > 1000:
        raise WorkflowBadRequest("扫描条数不合法", code="invalid_limit")
    action = "WORKFLOW_STAGE_TIMEOUT"
    target = "due-stages"
    try:
        due = list_due_stages(db, now=effective_now, limit=limit)
        if not due:
            return []
        timed_out: list[WorkflowInstance] = []
        for candidate in due:
            instance = db.get(WorkflowInstance, candidate.instance_id)
            if instance is None:
                continue
            target = f"instance:{instance.instance_no}/{candidate.stage_key}"
            spec = _stage_spec_for(db, instance, candidate.stage_key)
            escalation_target = spec.escalation_target or UNNAMED_STAGE_TARGET
            timeout_claim = (
                update(WorkflowInstanceStage)
                .where(
                    WorkflowInstanceStage.id == candidate.id,
                    WorkflowInstanceStage.status == "active",
                    WorkflowInstanceStage.due_at.is_not(None),
                    WorkflowInstanceStage.due_at <= effective_now,
                )
                .values(
                    status="timed_out",
                    escalated_at=effective_now,
                    escalation_target=escalation_target,
                    completed_at=effective_now,
                    updated_at=effective_now,
                )
                .execution_options(synchronize_session=False)
            )
            if _rowcount(db.execute(timeout_claim)) != 1:
                # Another scanner or transition already won this stage.
                continue
            timeout_instance = (
                update(WorkflowInstance)
                .where(WorkflowInstance.id == instance.id, WorkflowInstance.status == "running")
                .values(
                    status="timed_out",
                    outcome="unknown",
                    current_stage=None,
                    completed_at=effective_now,
                    updated_at=effective_now,
                )
                .execution_options(synchronize_session=False)
            )
            if _rowcount(db.execute(timeout_instance)) != 1:
                raise WorkflowConflict("实例已不在运行中，到期迁移已回滚", code="timeout_race_lost")
            db.execute(
                update(WorkflowInstanceStage)
                .where(
                    WorkflowInstanceStage.instance_id == instance.id,
                    WorkflowInstanceStage.status == "pending",
                )
                .values(status="skipped", updated_at=effective_now)
                .execution_options(synchronize_session=False)
            )
            _refresh(db, candidate)
            _refresh(db, instance)
            payload = _instance_payload(
                instance,
                effective_now,
                stage_key=candidate.stage_key,
                stage_status="timed_out",
                escalation_target=escalation_target,
                due_at=utc_iso_z(candidate.due_at),
            )
            _emit_transition_event(
                db,
                instance=instance,
                stage=candidate,
                event_type="workflow.timed_out",
                payload=payload,
                event_idempotency_key=f"workflow:timed_out:{candidate.id}",
                correlation_id=corr,
                now=effective_now,
            )
            record_audit(
                db,
                username="system",
                module="WORKFLOW",
                action="WORKFLOW_STAGE_TIMED_OUT",
                target=target,
                detail=_audit_detail(
                    instance_id=instance.id,
                    stage_key=candidate.stage_key,
                    status=instance.status,
                    outcome=instance.outcome,
                    escalation_target=escalation_target,
                ),
                correlation_id=corr,
                commit=False,
            )
            timed_out.append(instance)
        if timed_out:
            db.commit()
        else:
            _safe_rollback(db)
        return timed_out
    except Exception as exc:
        raise _handle_write_error(
            db,
            exc,
            actor="system",
            action=action,
            target=target,
            correlation_id=corr,
        ) from exc


# Friendly alias for scheduler/due-query callers.
due_stages = list_due_stages
