"""Shared ITSM route models, constants, serializers and audit helpers."""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any, Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import (
    ChangeApproval,
    ChangeExecution,
    ChangePostReview,
    ChangeRequest,
    EmergencyExemption,
    MajorIncidentReport,
)
from backend.models.bank_platform import Application
from backend.models.infra_ops import ChangeWindow
from backend.models.models import User
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import record_audit

logger = logging.getLogger("backend.itsm_hub.router")


CHANGE_TYPES = {"standard", "major", "emergency"}
CHANGE_STATUSES = {
    "draft", "pending_cab", "approved", "executing", "pvt_pending",
    "closed", "rolled_back", "rejected", "failed",
}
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
        "reviewer": row.approver or "",
        "level": row.level,
        "stage": row.stage or str(row.level or 1),
        "required_role": row.required_role or "admin",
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
        "approval_mode": row.approval_mode or "legacy",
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


def _serialize_execution(row: ChangeExecution) -> dict[str, Any]:
    return {
        "id": row.id,
        "change_id": row.change_id,
        "ticket_id": row.change_id,
        "executor": row.executor,
        "center": row.center,
        "external_run_ref": row.external_run_ref,
        "result": row.result,
        "evidence_digest": row.evidence_digest or "",
        "created_at": utc_iso_z(row.created_at),
    }


def _serialize_post_review(row: ChangePostReview) -> dict[str, Any]:
    return {
        "id": row.id,
        "change_id": row.change_id,
        "ticket_id": row.change_id,
        "outcome": row.outcome,
        "incident_ref": row.incident_ref or "",
        "lesson": row.lesson or "",
        "action_items": _loads(row.action_items_json, []),
        "reviewed_by": row.reviewed_by,
        "reviewed_at": utc_iso_z(row.reviewed_at),
        "created_at": utc_iso_z(row.created_at),
    }


def _effective_exemption_status(row: EmergencyExemption, now: Optional[datetime] = None) -> str:
    current = now or utc_now()
    if row.status == "active" and row.expires_at is not None and row.expires_at <= current:
        return "expired"
    return row.status


def _serialize_exemption(row: EmergencyExemption, now: Optional[datetime] = None) -> dict[str, Any]:
    current = now or utc_now()
    status = _effective_exemption_status(row, current)
    return {
        "id": row.id,
        "exemption_no": row.exemption_no,
        "ticket_id": row.ticket_id,
        "change_id": row.ticket_id,
        "reason": row.reason,
        "expires_at": utc_iso_z(row.expires_at),
        "reviewer": row.reviewer,
        "status": status,
        "active": status == "active",
        "post_review_id": row.post_review_id,
        "reviewed_at": utc_iso_z(row.reviewed_at),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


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


def _post_review_exists(db: Session, change_id: int) -> bool:
    return db.query(ChangePostReview.id).filter(ChangePostReview.change_id == change_id).first() is not None


def _approval_gate_satisfied(db: Session, row: ChangeRequest) -> bool:
    """Staged changes need every stage approved; legacy changes need the required count."""
    decisions = [
        decision
        for (decision,) in db.query(ChangeApproval.decision)
        .filter(ChangeApproval.change_id == row.id)
        .all()
    ]
    if (row.approval_mode or "legacy") == "staged":
        return bool(decisions) and all(decision == "approved" for decision in decisions)
    return sum(1 for decision in decisions if decision == "approved") >= int(row.required_approvals or 1)


def _change_requires_post_review(db: Session, row: ChangeRequest) -> bool:
    """Whether closure needs a post-review: explicit failure, failed execution, or break-glass."""
    if row.status in {"failed", "rolled_back"} or row.pvt_result == "rolled_back":
        return True
    if row.status == "closed" and row.pvt_result == "failed":
        return True
    if (
        db.query(ChangeExecution.id)
        .filter(ChangeExecution.change_id == row.id, ChangeExecution.result.in_({"failed", "rolled_back"}))
        .first()
        is not None
    ):
        return True
    return db.query(EmergencyExemption.id).filter(EmergencyExemption.ticket_id == row.id).first() is not None


def _get_incident(db: Session, incident_id: int) -> MajorIncidentReport:
    row = db.get(MajorIncidentReport, incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="重大故障报告不存在")
    return row


def _is_frozen(db: Session, now: datetime) -> bool:
    legacy = (
        db.query(ChangeWindow)
        .filter(ChangeWindow.enabled == True, ChangeWindow.starts_at <= now, ChangeWindow.ends_at > now)  # noqa: E712
        .first()
    )
    if legacy is not None:
        return True
    return (
        db.query(ChangeFreezeWindow)
        .filter(
            ChangeFreezeWindow.enabled == True,  # noqa: E712
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at > now,
        )
        .first()
        is not None
    )


class _StrictRequest(BaseModel):
    """Reject unknown request fields instead of silently dropping them."""

    model_config = ConfigDict(extra="forbid")


def _transition(
    db: Session, row: ChangeRequest, from_statuses: set[str], to_status: str
) -> None:
    if row.status not in from_statuses:
        raise HTTPException(status_code=409, detail=f"当前状态 {row.status} 不允许流转到 {to_status}")
    row.status = to_status
    row.updated_at = utc_now()
