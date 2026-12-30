"""Domain services for the D-89 ITSM MVP.

Every mutating function owns its transaction: domain changes and the tamper-evident
audit row (with the normalized correlation id) commit together.  No function in this
module executes production commands or touches another bounded context's tables.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub import sla as sla_core
from backend.itsm_hub.models import ChangePostReview, ChangeRequest, MajorIncidentReport
from backend.itsm_hub.mvp_models import (
    ItsmBusinessCalendar,
    ItsmImprovementAction,
    ItsmKnowledgeArticle,
    ItsmKnownError,
    ItsmProblem,
    ItsmProblemIncidentLink,
    ItsmSlaPolicy,
    ItsmSlaTracker,
)
from backend.itsm_hub.mvp_routes.schemas import (
    ChangeReferenceIn,
    ImprovementActionCreate,
    ImprovementActionFromEvent,
    ImprovementActionPatch,
    KnowledgeCreate,
    KnownErrorCreate,
    ProblemCreate,
    ProblemIncidentLinkIn,
    ProblemReopenIn,
    ProblemTransitionIn,
    SlaCalendarCreate,
    SlaPauseIn,
    SlaPolicyCreate,
    SlaTrackerStartIn,
)
from backend.models.bank_platform import Application
from backend.services.audit_service import record_audit

PROBLEM_STATUSES = (
    "new", "assessing", "root_cause_known", "change_in_progress", "resolved", "closed",
)
PROBLEM_NEXT = {
    "new": "assessing",
    "assessing": "root_cause_known",
    "root_cause_known": "change_in_progress",
    "change_in_progress": "resolved",
    "resolved": "closed",
}
CONTENT_STATUSES = ("draft", "in_review", "published", "retired")
IMPROVEMENT_STATUSES = ("open", "in_progress", "completed", "cancelled")
IMPROVEMENT_PRIORITIES = ("low", "medium", "high", "critical")
IMPROVEMENT_SOURCES = ("post_review", "incident", "problem", "known_error")
INCIDENT_SOURCES = ("major_incident_report", "obs_incident", "external")
TRACKER_SUBJECT_TYPES = ("problem", "improvement", "knowledge")


def resolve_correlation_id(raw: Optional[str] = None) -> str:
    candidate = raw if raw is not None else get_correlation_id()
    return normalize_correlation_id(candidate or "")


def _coerce_now(now: Optional[datetime]) -> datetime:
    if now is None:
        return utc_now()
    return sla_core.utc_naive(now)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return utc_iso_z(sla_core.utc_naive(value))


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _audit_commit(
    db: Session,
    *,
    actor: str,
    action: str,
    target: str,
    detail: str,
    correlation_id: Optional[str],
    client_ip: str = "127.0.0.1",
    app_id: Optional[int] = None,
) -> str:
    corr = resolve_correlation_id(correlation_id)
    try:
        record_audit(
            db,
            username=actor or "system",
            module="ITSM",
            action=action,
            target=target,
            detail=detail,
            client_ip=client_ip,
            status="success",
            app_id=app_id,
            correlation_id=corr,
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return corr


def _conflict_on_integrity(db: Session, exc: IntegrityError, detail: str) -> None:
    db.rollback()
    raise HTTPException(status_code=409, detail=detail) from exc


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=404, detail=detail)


def _invalid(detail: str) -> HTTPException:
    return HTTPException(status_code=422, detail=detail)


def _rowcount(result: Any) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


def _token(prefix: str, now: datetime) -> str:
    return f"{prefix}-{now:%Y%m%d}-{secrets.token_hex(4).upper()}"


# ---------------------------------------------------------------------------
# Serializers (explicit allow-lists; never dump ORM internals)
# ---------------------------------------------------------------------------


def problem_to_dict(row: ItsmProblem) -> dict[str, Any]:
    return {
        "id": row.id,
        "problem_no": row.problem_no,
        "title": row.title,
        "description": row.description,
        "severity": row.severity,
        "status": row.status,
        "application_id": row.application_id,
        "service_id": row.service_id,
        "owner": row.owner,
        "assigned_to": row.assigned_to,
        "root_cause": row.root_cause,
        "workaround": row.workaround,
        "evidence": _loads(row.evidence_json, []),
        "change_ref": row.change_ref,
        "execution_ref": row.execution_ref,
        "execution_evidence_digest": row.execution_evidence_digest,
        "resolution_summary": row.resolution_summary,
        "reopen_reason": row.reopen_reason,
        "reopen_count": int(row.reopen_count or 0),
        "workflow_instance_id": row.workflow_instance_id,
        "correlation_id": row.correlation_id,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "resolved_at": _iso(row.resolved_at),
        "closed_at": _iso(row.closed_at),
    }


def incident_link_to_dict(row: ItsmProblemIncidentLink) -> dict[str, Any]:
    return {
        "id": row.id,
        "problem_id": row.problem_id,
        "incident_source": row.incident_source,
        "incident_id": row.incident_id,
        "incident_ref": row.incident_ref,
        "evidence_digest": row.evidence_digest,
        "linked_by": row.linked_by,
        "created_at": _iso(row.created_at),
    }


def known_error_to_dict(row: ItsmKnownError) -> dict[str, Any]:
    return {
        "id": row.id,
        "known_error_no": row.known_error_no,
        "problem_id": row.problem_id,
        "title": row.title,
        "symptom": row.symptom,
        "root_cause": row.root_cause,
        "workaround": row.workaround,
        "status": row.status,
        "workflow_instance_id": row.workflow_instance_id,
        "created_by": row.created_by,
        "reviewed_by": row.reviewed_by,
        "published_at": _iso(row.published_at),
        "retired_at": _iso(row.retired_at),
        "retire_reason": row.retire_reason,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def knowledge_to_dict(row: ItsmKnowledgeArticle) -> dict[str, Any]:
    return {
        "id": row.id,
        "article_no": row.article_no,
        "title": row.title,
        "summary": row.summary,
        "content": row.content,
        "category": row.category,
        "status": row.status,
        "workflow_instance_id": row.workflow_instance_id,
        "author": row.author,
        "reviewer": row.reviewer,
        "published_at": _iso(row.published_at),
        "retired_at": _iso(row.retired_at),
        "retire_reason": row.retire_reason,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def improvement_to_dict(row: ItsmImprovementAction) -> dict[str, Any]:
    return {
        "id": row.id,
        "action_no": row.action_no,
        "title": row.title,
        "description": row.description,
        "source_type": row.source_type,
        "source_ref": row.source_ref,
        "problem_id": row.problem_id,
        "owner": row.owner,
        "priority": row.priority,
        "status": row.status,
        "due_at": _iso(row.due_at),
        "completed_at": _iso(row.completed_at),
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def calendar_to_dict(row: ItsmBusinessCalendar) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "timezone": row.timezone,
        "weekly_schedule": sla_core.normalized_weekly_schedule(row.weekly_schedule_json),
        "holidays": sla_core.normalized_holidays(row.holidays_json),
        "enabled": bool(row.enabled),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def policy_to_dict(row: ItsmSlaPolicy) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "description": row.description,
        "service_id": row.service_id,
        "severity": row.severity,
        "response_minutes": int(row.response_minutes),
        "resolution_minutes": int(row.resolution_minutes),
        "calendar_id": row.calendar_id,
        "pause_statuses": list(sla_core.parse_pause_statuses(row.pause_statuses_json)),
        "escalation_rules": [
            rule.as_dict() for rule in sla_core.parse_escalation_rules(row.escalation_rules_json)
        ],
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def sla_result_to_dict(
    tracker: ItsmSlaTracker,
    policy: ItsmSlaPolicy,
    calendar: ItsmBusinessCalendar,
    result: sla_core.EvaluationResult,
    now: datetime,
    *,
    include_new_escalations: bool,
) -> dict[str, Any]:
    return {
        "id": tracker.id,
        "tracker_id": tracker.id,
        "policy_id": policy.id,
        "policy_code": policy.code,
        "calendar_id": calendar.id,
        "subject_type": tracker.subject_type,
        "subject_id": tracker.subject_id,
        "started_at": _iso(tracker.started_at),
        "paused_at": _iso(tracker.paused_at),
        "pause_reason": tracker.pause_reason,
        "paused": result.paused,
        "state": result.state,
        "last_state": tracker.last_state,
        "paused_seconds_total": int(tracker.paused_seconds_total or 0),
        "paused_business_seconds_now": result.paused_business_seconds_now,
        "elapsed_seconds": result.elapsed_seconds,
        "response_target_seconds": result.response_target_seconds,
        "resolution_target_seconds": result.resolution_target_seconds,
        "response_remaining_seconds": result.response_remaining_seconds,
        "resolution_remaining_seconds": result.resolution_remaining_seconds,
        "remaining_seconds": result.remaining_seconds,
        "response_breached": result.response_breached,
        "resolution_breached": result.resolution_breached,
        "breached": result.breached,
        "escalated": result.escalated,
        "escalation_level": result.escalation_level,
        "consumed_percent": result.consumed_percent,
        "next_escalation": result.next_escalation,
        "new_escalations": list(result.new_escalations) if include_new_escalations else [],
        "projected_due_at": _iso(result.projected_due_at),
        "projected_response_due_at": _iso(result.projected_response_due_at),
        "projected_resolution_due_at": _iso(result.projected_resolution_due_at),
        "last_evaluated_at": _iso(tracker.last_evaluated_at),
        "evaluated_at": _iso(now),
        "created_at": _iso(tracker.created_at),
        "updated_at": _iso(tracker.updated_at),
    }


# ---------------------------------------------------------------------------
# Problem / incident link / change reference
# ---------------------------------------------------------------------------


def _get_problem(db: Session, problem_id: int) -> ItsmProblem:
    row = db.get(ItsmProblem, problem_id)
    if row is None:
        raise _not_found("问题单不存在")
    return row


def _validate_service_ref(db: Session, service_id: Optional[int]) -> None:
    if service_id is None:
        return
    try:
        from backend.master_data.models import MasterServiceCatalog
    except ImportError as exc:
        raise _invalid("服务目录模型不可用") from exc
    if db.get(MasterServiceCatalog, service_id) is None:
        raise _invalid("关联服务目录不存在")


def create_problem(
    db: Session,
    payload: ProblemCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmProblem:
    clock = _coerce_now(now)
    corr = resolve_correlation_id(correlation_id)
    if payload.application_id is not None and db.get(Application, payload.application_id) is None:
        raise _invalid("关联应用不存在")
    _validate_service_ref(db, payload.service_id)
    row = ItsmProblem(
        problem_no=_token("PRB", clock),
        title=payload.title,
        description=payload.description,
        severity=payload.severity,
        status="new",
        application_id=payload.application_id,
        service_id=payload.service_id,
        owner=payload.owner or actor,
        assigned_to=payload.assigned_to,
        root_cause=payload.root_cause,
        workaround=payload.workaround,
        evidence_json=_dumps(payload.evidence),
        change_ref=None,
        execution_ref=None,
        execution_evidence_digest=None,
        resolution_summary="",
        reopen_reason=None,
        reopen_count=0,
        workflow_instance_id=None,
        correlation_id=corr,
        created_by=actor,
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="PROBLEM_CREATE",
            target=row.problem_no,
            detail=f"创建问题单：{row.title}",
            correlation_id=corr,
            client_ip=client_ip,
            app_id=row.application_id,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "问题单编号或业务键冲突")
    db.refresh(row)
    return row


def list_problems(
    db: Session,
    *,
    status: Optional[str] = None,
    severity: Optional[str] = None,
    owner: Optional[str] = None,
    assigned_to: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[ItsmProblem], int]:
    query = db.query(ItsmProblem)
    if status:
        if status not in PROBLEM_STATUSES:
            raise HTTPException(status_code=400, detail="问题状态不合法")
        query = query.filter(ItsmProblem.status == status)
    if severity:
        query = query.filter(ItsmProblem.severity == severity)
    if owner:
        query = query.filter(ItsmProblem.owner == owner)
    if assigned_to:
        query = query.filter(ItsmProblem.assigned_to == assigned_to)
    total = int(query.count())
    rows = query.order_by(ItsmProblem.id.desc()).offset(offset).limit(limit).all()
    return rows, total


def get_problem(db: Session, problem_id: int) -> ItsmProblem:
    return _get_problem(db, problem_id)


def _sync_problem_clocks(db: Session, problem_id: int, clock: datetime, *, reopen: bool) -> None:
    # Manual pauses always have a reason. A null reason marks a lifecycle pause.
    trackers = db.query(ItsmSlaTracker).filter_by(
        subject_type="problem", subject_id=problem_id
    ).with_for_update().all()
    for tracker in trackers:
        if not reopen:
            if tracker.paused_at is None:
                tracker.paused_at = max(clock, tracker.started_at)
                tracker.pause_reason = None
                tracker.last_state = "paused"
            continue
        if tracker.paused_at is None or tracker.pause_reason is not None:
            continue
        policy, calendar = _tracker_context(db, tracker)
        spec = sla_core.calendar_spec_from_model(calendar)
        at = max(clock, tracker.paused_at)
        tracker.paused_seconds_total += sla_core.business_seconds_between(spec, tracker.paused_at, at)
        tracker.paused_at = None
        tracker.last_state = sla_core.evaluate_tracker(
            tracker, policy, calendar, at, advance_escalation=False
        ).state


def transition_problem(
    db: Session,
    problem_id: int,
    payload: ProblemTransitionIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmProblem:
    row = _get_problem(db, problem_id)
    clock = _coerce_now(now)
    previous = row.status
    target = payload.status.strip().lower()
    if target not in PROBLEM_STATUSES:
        raise HTTPException(status_code=409, detail=f"未知问题状态 {payload.status!r}")
    if previous not in PROBLEM_STATUSES or PROBLEM_NEXT.get(previous) != target:
        raise HTTPException(
            status_code=409,
            detail=f"问题单只能相邻流转：{previous} 不允许流转到 {target}",
        )
    values: dict[str, Any] = {"status": target, "updated_at": clock}
    if payload.root_cause is not None:
        values["root_cause"] = payload.root_cause
    if payload.workaround is not None:
        values["workaround"] = payload.workaround
    if payload.evidence is not None:
        values["evidence_json"] = _dumps(payload.evidence)
    if payload.resolution_summary is not None:
        values["resolution_summary"] = payload.resolution_summary
    if target == "resolved":
        values["resolved_at"] = clock
    if target == "closed":
        values["closed_at"] = clock
    result = db.execute(
        update(ItsmProblem)
        .where(and_(ItsmProblem.id == problem_id, ItsmProblem.status == previous))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="问题状态已被并发修改，请刷新后重试")
    try:
        if target in {"resolved", "closed"}:
            _sync_problem_clocks(db, problem_id, clock, reopen=False)
        _audit_commit(
            db,
            actor=actor,
            action="PROBLEM_TRANSITION",
            target=row.problem_no,
            detail=f"问题状态 {previous} → {target}",
            correlation_id=correlation_id,
            client_ip=client_ip,
            app_id=row.application_id,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def reopen_problem(
    db: Session,
    problem_id: int,
    payload: ProblemReopenIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmProblem:
    row = _get_problem(db, problem_id)
    reason = payload.reason.strip()
    if not reason:
        raise _invalid("重开原因不能为空")
    previous = row.status
    if previous not in {"resolved", "closed"}:
        raise HTTPException(status_code=409, detail=f"只有 resolved/closed 可重开，当前为 {previous}")
    clock = _coerce_now(now)
    result = db.execute(
        update(ItsmProblem)
        .where(
            and_(
                ItsmProblem.id == problem_id,
                ItsmProblem.status == previous,
                ItsmProblem.reopen_count == row.reopen_count,
            )
        )
        .values(
            status="assessing",
            reopen_reason=reason,
            reopen_count=ItsmProblem.reopen_count + 1,
            resolved_at=None,
            closed_at=None,
            updated_at=clock,
        )
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="问题单已被并发重开，请刷新后重试")
    new_count = int(row.reopen_count or 0) + 1
    try:
        _sync_problem_clocks(db, problem_id, clock, reopen=True)
        _audit_commit(
            db,
            actor=actor,
            action="PROBLEM_REOPEN",
            target=row.problem_no,
            detail=f"问题重开 {previous} → assessing；原因={reason}；reopen_count={new_count}",
            correlation_id=correlation_id,
            client_ip=client_ip,
            app_id=row.application_id,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def _resolve_major_incident(
    db: Session, incident_id: Optional[int], incident_ref: str
) -> Optional[MajorIncidentReport]:
    if incident_id is not None:
        report = db.get(MajorIncidentReport, incident_id)
        if report is None:
            raise _not_found("关联重大故障报告不存在")
        return report
    ref = incident_ref.strip()
    if ref.isdigit():
        report = db.get(MajorIncidentReport, int(ref))
    else:
        report = (
            db.query(MajorIncidentReport)
            .filter(MajorIncidentReport.incident_no == ref)
            .first()
        )
    return report


def link_problem_incident(
    db: Session,
    problem_id: int,
    payload: ProblemIncidentLinkIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmProblemIncidentLink:
    problem = _get_problem(db, problem_id)
    if payload.incident_source not in INCIDENT_SOURCES:
        raise _invalid("事件来源不在白名单内")
    clock = _coerce_now(now)
    incident_id = payload.incident_id
    if payload.incident_source == "major_incident_report":
        report = _resolve_major_incident(db, incident_id, payload.incident_ref)
        if report is None:
            raise _invalid("incident_ref 未匹配到本地重大故障报告")
        incident_id = report.id
    # obs_incident and external are cross-domain: never query or copy their rows here.
    duplicate = (
        db.query(ItsmProblemIncidentLink.id)
        .filter(
            ItsmProblemIncidentLink.problem_id == problem_id,
            ItsmProblemIncidentLink.incident_source == payload.incident_source,
            ItsmProblemIncidentLink.incident_ref == payload.incident_ref,
        )
        .first()
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="该问题已关联同一来源事件")
    row = ItsmProblemIncidentLink(
        problem_id=problem_id,
        incident_source=payload.incident_source,
        incident_id=incident_id,
        incident_ref=payload.incident_ref,
        evidence_digest=payload.evidence_digest,
        linked_by=actor,
        created_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="PROBLEM_INCIDENT_LINK",
            target=problem.problem_no,
            detail=(
                f"关联事件 source={payload.incident_source} ref={payload.incident_ref} "
                f"digest={payload.evidence_digest}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
            app_id=problem.application_id,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "该问题已关联同一来源事件")
    db.refresh(row)
    return row


def list_problem_incidents(db: Session, problem_id: int) -> list[ItsmProblemIncidentLink]:
    _get_problem(db, problem_id)
    return (
        db.query(ItsmProblemIncidentLink)
        .filter(ItsmProblemIncidentLink.problem_id == problem_id)
        .order_by(ItsmProblemIncidentLink.id.asc())
        .all()
    )


def _resolve_change_ref_for_storage(db: Session, raw: str) -> ChangeRequest:
    ref = raw.strip()
    numeric: Optional[int] = None
    if ref.isdigit():
        numeric = int(ref)
    else:
        lowered = ref.lower()
        for prefix in ("change:", "itsm_change:", "itsm_change_request:"):
            if lowered.startswith(prefix) and ref[len(prefix):].isdigit():
                numeric = int(ref[len(prefix):])
                break
    row: Optional[ChangeRequest]
    if numeric is not None:
        row = db.get(ChangeRequest, numeric)
    else:
        row = db.query(ChangeRequest).filter(ChangeRequest.change_no == ref).first()
    if row is None:
        raise _invalid("change_ref 不对应已有 itsm_change_requests 记录")
    return row


def set_problem_change_reference(
    db: Session,
    problem_id: int,
    payload: ChangeReferenceIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmProblem:
    problem = _get_problem(db, problem_id)
    provided = payload.model_fields_set
    if not provided:
        raise _invalid("至少提供 change_ref、execution_ref、evidence_digest 中一项")
    if payload.execution_ref is not None and not payload.evidence_digest:
        raise _invalid("提供 execution_ref 时必须同时提供 evidence_digest")
    if payload.change_ref is not None:
        _resolve_change_ref_for_storage(db, payload.change_ref)
    values: dict[str, Any] = {"updated_at": _coerce_now(now)}
    if "change_ref" in provided and payload.change_ref is not None:
        values["change_ref"] = payload.change_ref
    if "execution_ref" in provided and payload.execution_ref is not None:
        values["execution_ref"] = payload.execution_ref
    if "evidence_digest" in provided and payload.evidence_digest is not None:
        values["execution_evidence_digest"] = payload.evidence_digest
    result = db.execute(
        update(ItsmProblem)
        .where(ItsmProblem.id == problem_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise _not_found("问题单不存在")
    try:
        _audit_commit(
            db,
            actor=actor,
            action="PROBLEM_CHANGE_REFERENCE",
            target=problem.problem_no,
            detail=(
                f"关联变更引用 change_ref={values.get('change_ref', problem.change_ref)} "
                f"execution_ref={values.get('execution_ref', problem.execution_ref)} "
                f"digest={values.get('execution_evidence_digest', problem.execution_evidence_digest)}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
            app_id=problem.application_id,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(problem)
    return problem


# ---------------------------------------------------------------------------
# Known errors / knowledge (creation + read; workflow commands live in adapter)
# ---------------------------------------------------------------------------


def create_known_error(
    db: Session,
    payload: KnownErrorCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmKnownError:
    clock = _coerce_now(now)
    if payload.problem_id is not None and db.get(ItsmProblem, payload.problem_id) is None:
        raise _invalid("关联问题单不存在")
    row = ItsmKnownError(
        known_error_no=_token("KE", clock),
        problem_id=payload.problem_id,
        title=payload.title,
        symptom=payload.symptom,
        root_cause=payload.root_cause,
        workaround=payload.workaround,
        status="draft",
        workflow_instance_id=None,
        created_by=actor,
        reviewed_by=None,
        published_at=None,
        retired_at=None,
        retire_reason=None,
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="KNOWN_ERROR_CREATE",
            target=row.known_error_no,
            detail=f"创建已知错误草稿：{row.title}",
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "已知错误编号冲突")
    db.refresh(row)
    return row


def _get_known_error(db: Session, known_error_id: int) -> ItsmKnownError:
    row = db.get(ItsmKnownError, known_error_id)
    if row is None:
        raise _not_found("已知错误不存在")
    return row


def get_known_error(db: Session, known_error_id: int) -> ItsmKnownError:
    return _get_known_error(db, known_error_id)


def list_known_errors(
    db: Session,
    *,
    status: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[ItsmKnownError], int]:
    query = db.query(ItsmKnownError)
    if status:
        if status not in CONTENT_STATUSES:
            raise HTTPException(status_code=400, detail="已知错误状态不合法")
        query = query.filter(ItsmKnownError.status == status)
    total = int(query.count())
    rows = query.order_by(ItsmKnownError.id.desc()).offset(offset).limit(limit).all()
    return rows, total


def create_knowledge(
    db: Session,
    payload: KnowledgeCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmKnowledgeArticle:
    clock = _coerce_now(now)
    if not payload.content.strip():
        raise _invalid("文章正文不能为空")
    row = ItsmKnowledgeArticle(
        article_no=_token("KB", clock),
        title=payload.title,
        summary=payload.summary,
        content=payload.content,
        category=payload.category,
        status="draft",
        workflow_instance_id=None,
        author=payload.author or actor,
        reviewer=None,
        published_at=None,
        retired_at=None,
        retire_reason=None,
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="KNOWLEDGE_CREATE",
            target=row.article_no,
            detail=f"创建知识文章草稿：{row.title}",
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "知识文章编号冲突")
    db.refresh(row)
    return row


def _get_knowledge(db: Session, article_id: int) -> ItsmKnowledgeArticle:
    row = db.get(ItsmKnowledgeArticle, article_id)
    if row is None:
        raise _not_found("知识文章不存在")
    return row


def get_knowledge(db: Session, article_id: int) -> ItsmKnowledgeArticle:
    return _get_knowledge(db, article_id)


def list_knowledge(
    db: Session,
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[ItsmKnowledgeArticle], int]:
    query = db.query(ItsmKnowledgeArticle)
    if status:
        if status not in CONTENT_STATUSES:
            raise HTTPException(status_code=400, detail="知识文章状态不合法")
        query = query.filter(ItsmKnowledgeArticle.status == status)
    if category:
        query = query.filter(ItsmKnowledgeArticle.category == category)
    total = int(query.count())
    rows = query.order_by(ItsmKnowledgeArticle.id.desc()).offset(offset).limit(limit).all()
    return rows, total


# ---------------------------------------------------------------------------
# SLA calendars, policies and trackers
# ---------------------------------------------------------------------------


def _get_calendar(db: Session, calendar_id: int) -> ItsmBusinessCalendar:
    row = db.get(ItsmBusinessCalendar, calendar_id)
    if row is None:
        raise _not_found("业务日历不存在")
    return row


def create_sla_calendar(
    db: Session,
    payload: SlaCalendarCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmBusinessCalendar:
    clock = _coerce_now(now)
    try:
        spec = sla_core.make_calendar_spec(payload.timezone, payload.weekly_schedule, payload.holidays)
    except sla_core.SlaValidationError as exc:
        raise _invalid(str(exc)) from exc
    if db.query(ItsmBusinessCalendar.id).filter(ItsmBusinessCalendar.code == payload.code).first():
        raise HTTPException(status_code=409, detail="业务日历 code 已存在")
    row = ItsmBusinessCalendar(
        code=payload.code,
        name=payload.name,
        timezone=spec.timezone_name,
        weekly_schedule_json=sla_core.weekly_schedule_json(payload.weekly_schedule),
        holidays_json=sla_core.holidays_json(payload.holidays),
        enabled=bool(payload.enabled),
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="SLA_CALENDAR_CREATE",
            target=row.code,
            detail=f"创建业务日历 {row.name} timezone={row.timezone}",
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "业务日历 code 已存在")
    db.refresh(row)
    return row


def list_sla_calendars(
    db: Session, *, enabled: Optional[bool] = None, limit: int = 100, offset: int = 0
) -> tuple[list[ItsmBusinessCalendar], int]:
    query = db.query(ItsmBusinessCalendar)
    if enabled is not None:
        query = query.filter(ItsmBusinessCalendar.enabled == enabled)
    total = int(query.count())
    rows = query.order_by(ItsmBusinessCalendar.id.asc()).offset(offset).limit(limit).all()
    return rows, total


def get_sla_calendar(db: Session, calendar_id: int) -> ItsmBusinessCalendar:
    return _get_calendar(db, calendar_id)


def _get_policy(db: Session, policy_id: int) -> ItsmSlaPolicy:
    row = db.get(ItsmSlaPolicy, policy_id)
    if row is None:
        raise _not_found("SLA 政策不存在")
    return row


def create_sla_policy(
    db: Session,
    payload: SlaPolicyCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmSlaPolicy:
    clock = _coerce_now(now)
    if payload.resolution_minutes < payload.response_minutes:
        raise _invalid("resolution_minutes 不能小于 response_minutes")
    calendar = db.get(ItsmBusinessCalendar, payload.calendar_id)
    if calendar is None or not calendar.enabled:
        raise _invalid("calendar_id 对应日历不存在或已停用")
    _validate_service_ref(db, payload.service_id)
    try:
        pause_statuses = sla_core.parse_pause_statuses(payload.pause_statuses)
        rules = sla_core.parse_escalation_rules([rule.model_dump() for rule in payload.escalation_rules])
    except sla_core.SlaValidationError as exc:
        raise _invalid(str(exc)) from exc
    if db.query(ItsmSlaPolicy.id).filter(ItsmSlaPolicy.code == payload.code).first():
        raise HTTPException(status_code=409, detail="SLA 政策 code 已存在")
    row = ItsmSlaPolicy(
        code=payload.code,
        name=payload.name,
        description=payload.description,
        service_id=payload.service_id,
        severity=payload.severity,
        response_minutes=payload.response_minutes,
        resolution_minutes=payload.resolution_minutes,
        calendar_id=payload.calendar_id,
        pause_statuses_json=sla_core.pause_statuses_json(pause_statuses),
        escalation_rules_json=sla_core.escalation_rules_json(rules),
        enabled=bool(payload.enabled),
        created_by=actor,
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="SLA_POLICY_CREATE",
            target=row.code,
            detail=(
                f"创建 SLA 政策 {row.name} response={row.response_minutes}m "
                f"resolution={row.resolution_minutes}m calendar={calendar.code}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "SLA 政策 code 已存在")
    db.refresh(row)
    return row


def list_sla_policies(
    db: Session, *, enabled: Optional[bool] = None, limit: int = 100, offset: int = 0
) -> tuple[list[ItsmSlaPolicy], int]:
    query = db.query(ItsmSlaPolicy)
    if enabled is not None:
        query = query.filter(ItsmSlaPolicy.enabled == enabled)
    total = int(query.count())
    rows = query.order_by(ItsmSlaPolicy.id.asc()).offset(offset).limit(limit).all()
    return rows, total


def get_sla_policy(db: Session, policy_id: int) -> ItsmSlaPolicy:
    return _get_policy(db, policy_id)


def _ensure_subject_exists(db: Session, subject_type: str, subject_id: int) -> None:
    model_by_type: dict[str, type[Any]] = {
        "problem": ItsmProblem,
        "improvement": ItsmImprovementAction,
        "knowledge": ItsmKnowledgeArticle,
    }
    detail_by_type = {
        "problem": "SLA 关联问题单不存在",
        "improvement": "SLA 关联改进项不存在",
        "knowledge": "SLA 关联知识文章不存在",
    }
    if subject_type not in model_by_type:
        raise _invalid("subject_type 只能是 problem / improvement / knowledge")
    row = db.get(model_by_type[subject_type], subject_id, with_for_update=True)
    if row is None:
        raise _not_found(detail_by_type[subject_type])
    if subject_type == "problem" and row.status in {"resolved", "closed"}:
        raise HTTPException(status_code=409, detail="问题单已解决或关闭，不能启动或恢复 SLA")


def _get_tracker(db: Session, tracker_id: int) -> ItsmSlaTracker:
    row = db.get(ItsmSlaTracker, tracker_id)
    if row is None:
        raise _not_found("SLA tracker 不存在")
    return row


def _tracker_context(
    db: Session, tracker: ItsmSlaTracker
) -> tuple[ItsmSlaPolicy, ItsmBusinessCalendar]:
    policy = db.get(ItsmSlaPolicy, tracker.policy_id)
    if policy is None:
        raise HTTPException(status_code=500, detail="SLA tracker 引用的政策缺失")
    calendar = db.get(ItsmBusinessCalendar, policy.calendar_id)
    if calendar is None:
        raise HTTPException(status_code=500, detail="SLA 政策引用的业务日历缺失")
    return policy, calendar


def start_sla_tracker(
    db: Session,
    payload: SlaTrackerStartIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmSlaTracker:
    clock = _coerce_now(payload.now if payload.now is not None else now)
    started = sla_core.utc_naive(payload.started_at) if payload.started_at is not None else clock
    if started > clock:
        raise _invalid("started_at 不能晚于当前时间")
    policy = db.get(ItsmSlaPolicy, payload.policy_id)
    if policy is None:
        raise _not_found("SLA 政策不存在")
    if not policy.enabled:
        raise _invalid("SLA 政策已停用")
    calendar = db.get(ItsmBusinessCalendar, policy.calendar_id)
    if calendar is None or not calendar.enabled:
        raise _invalid("SLA 政策引用的业务日历不存在或已停用")
    try:
        sla_core.calendar_spec_from_model(calendar)
        sla_core.parse_escalation_rules(policy.escalation_rules_json)
    except sla_core.SlaValidationError as exc:
        raise _invalid(f"SLA 政策或日历配置不合法: {exc}") from exc
    _ensure_subject_exists(db, payload.subject_type, payload.subject_id)
    existing = (
        db.query(ItsmSlaTracker.id)
        .filter(
            ItsmSlaTracker.policy_id == payload.policy_id,
            ItsmSlaTracker.subject_type == payload.subject_type,
            ItsmSlaTracker.subject_id == payload.subject_id,
        )
        .first()
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="该政策与对象的 SLA tracker 已存在")
    row = ItsmSlaTracker(
        policy_id=payload.policy_id,
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        started_at=started,
        paused_at=None,
        pause_reason=None,
        paused_seconds_total=0,
        last_state="active",
        escalation_level=0,
        last_evaluated_at=None,
        created_at=clock,
        updated_at=clock,
    )
    try:
        initial = sla_core.evaluate_tracker(
            row, policy, calendar, clock, advance_escalation=False
        )
        row.last_state = initial.state
    except sla_core.SlaValidationError as exc:
        raise _invalid(str(exc)) from exc
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="SLA_TRACKER_START",
            target=f"tracker:{row.id}",
            detail=(
                f"启动 SLA policy={policy.code} subject={row.subject_type}/{row.subject_id} "
                f"started_at={_iso(started)}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "该政策与对象的 SLA tracker 已存在")
    db.refresh(row)
    return row


def describe_tracker(
    db: Session,
    tracker: ItsmSlaTracker,
    *,
    now: Optional[datetime] = None,
    include_new_escalations: bool = False,
) -> dict[str, Any]:
    clock = _coerce_now(now)
    policy, calendar = _tracker_context(db, tracker)
    try:
        result = sla_core.evaluate_tracker(
            tracker, policy, calendar, clock, advance_escalation=False
        )
    except sla_core.SlaValidationError as exc:
        raise _invalid(str(exc)) from exc
    return sla_result_to_dict(
        tracker,
        policy,
        calendar,
        result,
        clock,
        include_new_escalations=include_new_escalations,
    )


def get_sla_tracker(
    db: Session, tracker_id: int, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    tracker = _get_tracker(db, tracker_id)
    return describe_tracker(db, tracker, now=now, include_new_escalations=False)


def list_sla_trackers(
    db: Session,
    *,
    policy_id: Optional[int] = None,
    subject_type: Optional[str] = None,
    subject_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    clock = _coerce_now(now)
    query = db.query(ItsmSlaTracker)
    if policy_id is not None:
        query = query.filter(ItsmSlaTracker.policy_id == policy_id)
    if subject_type is not None:
        if subject_type not in TRACKER_SUBJECT_TYPES:
            raise HTTPException(status_code=400, detail="subject_type 不合法")
        query = query.filter(ItsmSlaTracker.subject_type == subject_type)
    if subject_id is not None:
        query = query.filter(ItsmSlaTracker.subject_id == subject_id)
    rows = query.order_by(ItsmSlaTracker.id.asc()).all()
    return [
        describe_tracker(db, row, now=clock, include_new_escalations=False) for row in rows
    ]


def pause_sla_tracker(
    db: Session,
    tracker_id: int,
    payload: SlaPauseIn,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmSlaTracker:
    row = _get_tracker(db, tracker_id)
    if row.paused_at is not None:
        raise HTTPException(status_code=409, detail="SLA tracker 已处于暂停状态")
    clock = _coerce_now(payload.now if payload.now is not None else now)
    if clock < row.started_at:
        raise HTTPException(status_code=409, detail="暂停时间不能早于 SLA 开始时间")
    policy, calendar = _tracker_context(db, row)
    try:
        allowed = sla_core.parse_pause_statuses(policy.pause_statuses_json)
    except sla_core.SlaValidationError as exc:
        raise _invalid(str(exc)) from exc
    requested_status = payload.status.strip().lower()
    if allowed and requested_status not in {item.lower() for item in allowed}:
        raise HTTPException(
            status_code=409,
            detail=f"暂停条件 {requested_status!r} 不在政策允许列表 {list(allowed)!r} 内",
        )
    before = sla_core.evaluate_tracker(row, policy, calendar, clock, advance_escalation=False)
    if before.breached:
        raise HTTPException(status_code=409, detail="SLA 已违约，不能再暂停时钟")
    result = db.execute(
        update(ItsmSlaTracker)
        .where(and_(ItsmSlaTracker.id == tracker_id, ItsmSlaTracker.paused_at.is_(None)))
        .values(
            paused_at=clock,
            pause_reason=payload.reason,
            last_state="paused",
            updated_at=clock,
        )
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="SLA tracker 状态已被并发修改")
    try:
        _audit_commit(
            db,
            actor=actor,
            action="SLA_TRACKER_PAUSE",
            target=f"tracker:{tracker_id}",
            detail=f"SLA 暂停 reason={payload.reason} status={requested_status} at={_iso(clock)}",
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def resume_sla_tracker(
    db: Session,
    tracker_id: int,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmSlaTracker:
    row = _get_tracker(db, tracker_id)
    if row.paused_at is None:
        raise HTTPException(status_code=409, detail="SLA tracker 当前未暂停")
    if row.subject_type == "problem":
        _ensure_subject_exists(db, row.subject_type, row.subject_id)
    paused_at = row.paused_at
    clock = _coerce_now(now)
    if clock < paused_at:
        raise HTTPException(status_code=409, detail="恢复时间不能早于暂停时间")
    policy, calendar = _tracker_context(db, row)
    spec = sla_core.calendar_spec_from_model(calendar)
    paused_business = sla_core.business_seconds_between(spec, paused_at, clock)
    new_total = int(row.paused_seconds_total or 0) + paused_business
    values: dict[str, Any] = {
        "paused_at": None,
        "pause_reason": None,
        "paused_seconds_total": new_total,
        "updated_at": clock,
    }
    result = db.execute(
        update(ItsmSlaTracker)
        .where(
            and_(
                ItsmSlaTracker.id == tracker_id,
                ItsmSlaTracker.paused_at == paused_at,
                ItsmSlaTracker.paused_seconds_total == row.paused_seconds_total,
            )
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="SLA tracker 恢复被并发修改")
    try:
        _audit_commit(
            db,
            actor=actor,
            action="SLA_TRACKER_RESUME",
            target=f"tracker:{tracker_id}",
            detail=(
                f"SLA 恢复 paused_business_seconds={paused_business} "
                f"paused_seconds_total={new_total} at={_iso(clock)}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


def evaluate_sla_tracker(
    db: Session,
    tracker_id: int,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> tuple[ItsmSlaTracker, sla_core.EvaluationResult]:
    clock = _coerce_now(now)
    for _attempt in range(5):
        row = _get_tracker(db, tracker_id)
        policy, calendar = _tracker_context(db, row)
        try:
            evaluated = sla_core.evaluate_tracker(
                row, policy, calendar, clock, advance_escalation=True
            )
        except sla_core.SlaValidationError as exc:
            raise _invalid(str(exc)) from exc
        old_level = int(row.escalation_level or 0)
        conditions = [
            ItsmSlaTracker.id == tracker_id,
            ItsmSlaTracker.escalation_level == old_level,
            ItsmSlaTracker.paused_seconds_total == row.paused_seconds_total,
        ]
        if row.paused_at is None:
            conditions.append(ItsmSlaTracker.paused_at.is_(None))
        else:
            conditions.append(ItsmSlaTracker.paused_at == row.paused_at)
        update_result = db.execute(
            update(ItsmSlaTracker)
            .where(and_(*conditions))
            .values(
                escalation_level=evaluated.escalation_level,
                last_state=evaluated.state,
                last_evaluated_at=clock,
                updated_at=clock,
            )
            .execution_options(synchronize_session=False)
        )
        if _rowcount(update_result) != 1:
            db.rollback()
            continue
        levels = [event["level"] for event in evaluated.new_escalations]
        try:
            _audit_commit(
                db,
                actor=actor,
                action="SLA_TRACKER_EVALUATE",
                target=f"tracker:{tracker_id}",
                detail=(
                    f"SLA 评估 state={evaluated.state} elapsed={evaluated.elapsed_seconds}s "
                    f"level={old_level}->{evaluated.escalation_level} new_levels={levels}"
                ),
                correlation_id=correlation_id,
                client_ip=client_ip,
            )
        except Exception:
            db.rollback()
            raise
        db.refresh(row)
        return row, evaluated
    raise HTTPException(status_code=409, detail="SLA 评估并发冲突，请重试")


# ---------------------------------------------------------------------------
# Improvement actions
# ---------------------------------------------------------------------------


def _numeric_reference(raw: str, prefixes: tuple[str, ...]) -> Optional[int]:
    value = raw.strip()
    if value.isdigit():
        return int(value)
    lowered = value.lower()
    for prefix in prefixes:
        marker = prefix + ":"
        if lowered.startswith(marker):
            tail = value[len(marker):]
            if tail.isdigit():
                return int(tail)
    return None


def _resolve_post_review_ref(db: Session, raw: str) -> Optional[ChangePostReview]:
    ref = raw.strip()
    numeric = _numeric_reference(ref, ("post_review", "post-review", "review"))
    if numeric is not None:
        return db.get(ChangePostReview, numeric)
    tail = ref
    for prefix in ("change:", "change_no:", "itsm_change:"):
        if ref.lower().startswith(prefix):
            tail = ref[len(prefix):]
            break
    if tail.isdigit():
        return db.query(ChangePostReview).filter(ChangePostReview.change_id == int(tail)).first()
    return (
        db.query(ChangePostReview)
        .join(ChangeRequest, ChangePostReview.change_id == ChangeRequest.id)
        .filter(or_(ChangeRequest.change_no == tail, ChangeRequest.change_no == ref))
        .first()
    )


def _resolve_local_incident_ref(db: Session, raw: str) -> Optional[MajorIncidentReport]:
    ref = raw.strip()
    numeric = _numeric_reference(
        ref,
        ("major_incident_report", "major-incident-report", "major", "incident", "major_incident"),
    )
    if numeric is not None:
        return db.get(MajorIncidentReport, numeric)
    return db.query(MajorIncidentReport).filter(MajorIncidentReport.incident_no == ref).first()


def _resolve_problem_ref(db: Session, raw: str) -> Optional[ItsmProblem]:
    ref = raw.strip()
    numeric = _numeric_reference(ref, ("problem", "problem_no", "prb"))
    if numeric is not None:
        return db.get(ItsmProblem, numeric)
    return db.query(ItsmProblem).filter(ItsmProblem.problem_no == ref).first()


def _resolve_known_error_ref(db: Session, raw: str) -> Optional[ItsmKnownError]:
    ref = raw.strip()
    numeric = _numeric_reference(ref, ("known_error", "known-error", "known_error_no", "ke"))
    if numeric is not None:
        return db.get(ItsmKnownError, numeric)
    return db.query(ItsmKnownError).filter(ItsmKnownError.known_error_no == ref).first()


def _get_improvement(db: Session, action_id: int) -> ItsmImprovementAction:
    row = db.get(ItsmImprovementAction, action_id)
    if row is None:
        raise _not_found("改进项不存在")
    return row


def _validate_problem_id_for_improvement(
    db: Session, problem_id: Optional[int], expected: Optional[int]
) -> Optional[int]:
    if problem_id is not None and db.get(ItsmProblem, problem_id) is None:
        raise _invalid("关联问题单不存在")
    if expected is not None:
        if problem_id is not None and problem_id != expected:
            raise _invalid("problem_id 与来源引用指向的问题不一致")
        return expected
    return problem_id


def _resolve_improvement_source(
    db: Session, source_type: str, source_ref: str, *, strict: bool
) -> tuple[Optional[int], Optional[str], Optional[str]]:
    """Return ``(problem_id, default_title, default_description)`` for a source ref."""

    if source_type == "post_review":
        review = _resolve_post_review_ref(db, source_ref)
        if review is None:
            raise _invalid("source_ref 未匹配到本地变更复盘")
        lesson = (review.lesson or "").strip()
        title = f"复盘改进：{lesson or f'变更 {review.change_id} 复盘 #' + str(review.id)}"
        description = lesson or f"来源：变更复盘 #{review.id}（变更 ID {review.change_id}）"
        return None, title[:240], description[:16000]
    if source_type == "incident":
        report = _resolve_local_incident_ref(db, source_ref)
        lowered = source_ref.strip().lower()
        external_only = any(
            lowered.startswith(prefix)
            for prefix in ("obs:", "obs_incident:", "obs-incident:", "external:")
        )
        if report is None and (strict or not external_only):
            raise _invalid("source_ref 未匹配到本地重大故障报告或受支持的外部引用")
        if report is not None:
            title = f"事件改进：{report.title}"
            description = (report.rca or report.root_cause or report.summary or report.title).strip()
            return None, title[:240], description[:16000]
        return None, None, None
    if source_type == "problem":
        problem = _resolve_problem_ref(db, source_ref)
        if problem is None:
            raise _invalid("source_ref 未匹配到本地问题单")
        description = problem.resolution_summary or problem.root_cause or problem.title
        return problem.id, f"问题改进：{problem.title}", description[:16000]
    if source_type == "known_error":
        known = _resolve_known_error_ref(db, source_ref)
        if known is None:
            raise _invalid("source_ref 未匹配到本地已知错误")
        description = known.root_cause or known.workaround or known.symptom or known.title
        return known.problem_id, f"已知错误改进：{known.title}", description[:16000]
    raise _invalid("source_type 不合法")


def _create_improvement_row(
    db: Session,
    *,
    actor: str,
    title: str,
    description: str,
    source_type: str,
    source_ref: str,
    problem_id: Optional[int],
    owner: str,
    priority: str,
    status: str,
    due_at: Optional[datetime],
    correlation_id: Optional[str],
    clock: datetime,
    client_ip: str,
) -> ItsmImprovementAction:
    completed_at = clock if status == "completed" else None
    row = ItsmImprovementAction(
        action_no=_token("IMP", clock),
        title=title,
        description=description,
        source_type=source_type,
        source_ref=source_ref,
        problem_id=problem_id,
        owner=owner or actor,
        priority=priority,
        status=status,
        due_at=due_at,
        completed_at=completed_at,
        created_by=actor,
        created_at=clock,
        updated_at=clock,
    )
    db.add(row)
    try:
        db.flush()
        _audit_commit(
            db,
            actor=actor,
            action="IMPROVEMENT_CREATE",
            target=row.action_no,
            detail=(
                f"创建改进项：{row.title} source={source_type}:{source_ref} "
                f"priority={priority} status={status}"
            ),
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except IntegrityError as exc:
        _conflict_on_integrity(db, exc, "改进项编号冲突")
    db.refresh(row)
    return row


def create_improvement_action(
    db: Session,
    payload: ImprovementActionCreate,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmImprovementAction:
    if payload.source_type not in IMPROVEMENT_SOURCES:
        raise _invalid("source_type 不合法")
    if payload.priority not in IMPROVEMENT_PRIORITIES:
        raise _invalid("priority 不合法")
    if payload.status not in IMPROVEMENT_STATUSES:
        raise _invalid("status 不合法")
    clock = _coerce_now(now)
    expected_problem_id, _default_title, _default_description = _resolve_improvement_source(
        db, payload.source_type, payload.source_ref, strict=False
    )
    problem_id = _validate_problem_id_for_improvement(db, payload.problem_id, expected_problem_id)
    due_at = sla_core.utc_naive(payload.due_at) if payload.due_at is not None else None
    return _create_improvement_row(
        db,
        actor=actor,
        title=payload.title,
        description=payload.description,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        problem_id=problem_id,
        owner=payload.owner,
        priority=payload.priority,
        status=payload.status,
        due_at=due_at,
        correlation_id=correlation_id,
        clock=clock,
        client_ip=client_ip,
    )


def create_improvement_from_event(
    db: Session,
    payload: ImprovementActionFromEvent,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmImprovementAction:
    clock = _coerce_now(now)
    problem_id, default_title, default_description = _resolve_improvement_source(
        db, payload.source_type, payload.source_ref, strict=True
    )
    title = payload.title or default_title
    description = payload.description if payload.description is not None else (default_description or "")
    if not title:
        raise _invalid("无法从来源推导改进项标题，请显式提供 title")
    due_at = sla_core.utc_naive(payload.due_at) if payload.due_at is not None else None
    return _create_improvement_row(
        db,
        actor=actor,
        title=title,
        description=description,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        problem_id=problem_id,
        owner=payload.owner,
        priority=payload.priority,
        status="open",
        due_at=due_at,
        correlation_id=correlation_id,
        clock=clock,
        client_ip=client_ip,
    )


def list_improvement_actions(
    db: Session,
    *,
    source_type: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    owner: Optional[str] = None,
    problem_id: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[ItsmImprovementAction], int]:
    query = db.query(ItsmImprovementAction)
    if source_type:
        if source_type not in IMPROVEMENT_SOURCES:
            raise HTTPException(status_code=400, detail="source_type 不合法")
        query = query.filter(ItsmImprovementAction.source_type == source_type)
    if status:
        if status not in IMPROVEMENT_STATUSES:
            raise HTTPException(status_code=400, detail="改进项状态不合法")
        query = query.filter(ItsmImprovementAction.status == status)
    if priority:
        if priority not in IMPROVEMENT_PRIORITIES:
            raise HTTPException(status_code=400, detail="priority 不合法")
        query = query.filter(ItsmImprovementAction.priority == priority)
    if owner:
        query = query.filter(ItsmImprovementAction.owner == owner)
    if problem_id is not None:
        query = query.filter(ItsmImprovementAction.problem_id == problem_id)
    total = int(query.count())
    rows = query.order_by(ItsmImprovementAction.id.desc()).offset(offset).limit(limit).all()
    return rows, total


def get_improvement_action(db: Session, action_id: int) -> ItsmImprovementAction:
    return _get_improvement(db, action_id)


def patch_improvement_action(
    db: Session,
    action_id: int,
    payload: ImprovementActionPatch,
    *,
    actor: str,
    correlation_id: Optional[str] = None,
    now: Optional[datetime] = None,
    client_ip: str = "127.0.0.1",
) -> ItsmImprovementAction:
    row = _get_improvement(db, action_id)
    provided = payload.model_fields_set
    if not provided:
        raise _invalid("至少提供一个可修改字段")
    clock = _coerce_now(now)
    changes: list[str] = []
    values: dict[str, Any] = {"updated_at": clock}
    if "title" in provided:
        if payload.title is None:
            raise _invalid("title 不能设为 null")
        values["title"] = payload.title
        changes.append("title")
    if "description" in provided:
        if payload.description is None:
            raise _invalid("description 不能设为 null")
        values["description"] = payload.description
        changes.append("description")
    if "owner" in provided:
        if payload.owner is None:
            raise _invalid("owner 不能设为 null")
        values["owner"] = payload.owner or actor
        changes.append("owner")
    if "priority" in provided:
        if payload.priority is None or payload.priority not in IMPROVEMENT_PRIORITIES:
            raise _invalid("priority 不合法")
        values["priority"] = payload.priority
        changes.append("priority")
    if "status" in provided:
        if payload.status is None or payload.status not in IMPROVEMENT_STATUSES:
            raise _invalid("status 不合法")
        old_status = row.status
        values["status"] = payload.status
        if payload.status == "completed":
            if old_status != "completed" or row.completed_at is None:
                values["completed_at"] = clock
        else:
            values["completed_at"] = None
        changes.append(f"status:{old_status}->{payload.status}")
    if "due_at" in provided:
        values["due_at"] = sla_core.utc_naive(payload.due_at) if payload.due_at is not None else None
        changes.append("due_at")
    result = db.execute(
        update(ItsmImprovementAction)
        .where(ItsmImprovementAction.id == action_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if _rowcount(result) != 1:
        db.rollback()
        raise _not_found("改进项不存在")
    try:
        _audit_commit(
            db,
            actor=actor,
            action="IMPROVEMENT_PATCH",
            target=row.action_no,
            detail=f"更新改进项字段: {', '.join(changes)}",
            correlation_id=correlation_id,
            client_ip=client_ip,
        )
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row


__all__ = [
    "CONTENT_STATUSES",
    "IMPROVEMENT_PRIORITIES",
    "IMPROVEMENT_SOURCES",
    "IMPROVEMENT_STATUSES",
    "INCIDENT_SOURCES",
    "PROBLEM_NEXT",
    "PROBLEM_STATUSES",
    "TRACKER_SUBJECT_TYPES",
    "calendar_to_dict",
    "create_improvement_action",
    "create_improvement_from_event",
    "create_knowledge",
    "create_known_error",
    "create_problem",
    "create_sla_calendar",
    "create_sla_policy",
    "describe_tracker",
    "evaluate_sla_tracker",
    "get_improvement_action",
    "get_knowledge",
    "get_known_error",
    "get_problem",
    "get_sla_calendar",
    "get_sla_policy",
    "get_sla_tracker",
    "improvement_to_dict",
    "incident_link_to_dict",
    "knowledge_to_dict",
    "known_error_to_dict",
    "link_problem_incident",
    "list_improvement_actions",
    "list_knowledge",
    "list_known_errors",
    "list_problem_incidents",
    "list_problems",
    "list_sla_calendars",
    "list_sla_policies",
    "list_sla_trackers",
    "patch_improvement_action",
    "pause_sla_tracker",
    "policy_to_dict",
    "problem_to_dict",
    "reopen_problem",
    "resolve_correlation_id",
    "resume_sla_tracker",
    "set_problem_change_reference",
    "sla_result_to_dict",
    "start_sla_tracker",
    "transition_problem",
]
