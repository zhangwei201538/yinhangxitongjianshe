"""D-36 on-call shift handover: model, aggregation, tamper-evident audit chain, REST API.

Model import path for ``init_db``: ``backend.obs_collab.handover.ShiftHandover``
(companion audit model: ``backend.obs_collab.handover.ShiftHandoverAuditEvent``).
Router: ``backend.obs_collab.handover.router`` (prefix ``/obs-collab``; mount under the
same API prefix as the other obs-collab router).
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, date, datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, Session, mapped_column

from backend.core.database import Base, get_db
from backend.core.redaction import redact_sensitive_text
from backend.core.security import get_current_user, require_operator, role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import ChangeRequest
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import ObsIncident
from backend.services.audit_service import GENESIS_HASH, record_audit

router = APIRouter(prefix="/obs-collab", tags=["值班交接班 (D-36)"])

SHIFT_HANDOVER_STATUSES = ("pending_ack", "acknowledged")
UNRESOLVED_ALERT_STATUSES = ("firing", "acknowledged")
OPEN_INCIDENT_STATUSES = ("open", "investigating")
IN_PROGRESS_CHANGE_STATUSES = ("executing", "pvt_pending")


class ShiftHandover(Base):
    """Frozen snapshot of unresolved work at shift change, awaiting successor sign-off."""

    __tablename__ = "obs_shift_handovers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    handover_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    shift_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)  # YYYY-MM-DD
    outgoing_operator: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    outgoing_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    incoming_operator: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    incoming_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_ack", index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    alerts_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incidents_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    changes_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ack_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acknowledged_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    audit_head_hash: Mapped[str] = mapped_column(String(64), nullable=False, default=GENESIS_HASH)
    audit_event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ShiftHandoverAuditEvent(Base):
    """Append-only per-handover hash chain (in addition to the global AuditLog chain)."""

    __tablename__ = "obs_shift_handover_audits"
    __table_args__ = (UniqueConstraint("handover_id", "seq", name="uq_obs_handover_audit_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    handover_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("obs_shift_handovers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False, index=True)


# ---------------------------------------------------------------------------
# Serialization / hash chain
# ---------------------------------------------------------------------------


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _loads_json(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _clean_text(value: Optional[str], limit: int = 2000) -> str:
    return redact_sensitive_text(str(value or "")).strip()[:limit]


def _summary_snapshot_hash(summary_json: str) -> str:
    return hashlib.sha256(str(summary_json or "").encode("utf-8")).hexdigest()


def _handover_event_digest(
    *,
    prev_hash: str,
    handover_id: int,
    seq: int,
    action: str,
    actor_username: str,
    actor_role: str,
    detail: str,
    snapshot_hash: str,
    created_at: datetime,
) -> str:
    payload = {
        "version": 1,
        "prev_hash": prev_hash,
        "handover_id": handover_id,
        "seq": seq,
        "action": action,
        "actor_username": actor_username,
        "actor_role": actor_role,
        "detail": detail,
        "snapshot_hash": snapshot_hash,
        "created_at": created_at.isoformat(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _serialize_audit_event(event: ShiftHandoverAuditEvent) -> dict[str, Any]:
    return {
        "id": int(event.id),
        "seq": int(event.seq),
        "action": event.action,
        "actor_username": event.actor_username,
        "actor_role": event.actor_role or "",
        "detail": event.detail or "",
        "snapshot_hash": event.snapshot_hash or "",
        "prev_hash": event.prev_hash,
        "entry_hash": event.entry_hash,
        "created_at": utc_iso_z(event.created_at),
    }


def _append_audit_event(
    db: Session,
    row: ShiftHandover,
    *,
    action: str,
    actor: User,
    detail: str,
    snapshot_hash: str = "",
) -> ShiftHandoverAuditEvent:
    seq = int(row.audit_event_count or 0) + 1
    prev_hash = row.audit_head_hash or GENESIS_HASH
    now = utc_now()
    clean_detail = _clean_text(detail, 2000)
    digest = _handover_event_digest(
        prev_hash=prev_hash,
        handover_id=int(row.id),
        seq=seq,
        action=action,
        actor_username=actor.username,
        actor_role=actor.role or "",
        detail=clean_detail,
        snapshot_hash=snapshot_hash,
        created_at=now,
    )
    event = ShiftHandoverAuditEvent(
        handover_id=int(row.id),
        seq=seq,
        action=action,
        actor_username=actor.username,
        actor_role=actor.role or "",
        detail=clean_detail,
        snapshot_hash=snapshot_hash,
        prev_hash=prev_hash,
        entry_hash=digest,
        created_at=now,
    )
    db.add(event)
    db.flush()
    row.audit_head_hash = digest
    row.audit_event_count = seq
    db.flush()
    return event


def verify_handover_audit_chain(db: Session, row: ShiftHandover) -> dict[str, Any]:
    """Recompute the per-handover chain and check the frozen summary digest."""
    events = (
        db.query(ShiftHandoverAuditEvent)
        .filter(ShiftHandoverAuditEvent.handover_id == int(row.id))
        .order_by(ShiftHandoverAuditEvent.seq.asc(), ShiftHandoverAuditEvent.id.asc())
        .all()
    )
    expected_prev = GENESIS_HASH
    expected_seq = 1
    first_break: Optional[dict[str, Any]] = None
    actual_summary_hash = _summary_snapshot_hash(row.summary_json or "")
    for event in events:
        created_at = _naive_utc(event.created_at)
        digest_ok = False
        if created_at is not None:
            digest_ok = (
                _handover_event_digest(
                    prev_hash=event.prev_hash or "",
                    handover_id=int(event.handover_id),
                    seq=int(event.seq),
                    action=event.action,
                    actor_username=event.actor_username,
                    actor_role=event.actor_role or "",
                    detail=event.detail or "",
                    snapshot_hash=event.snapshot_hash or "",
                    created_at=created_at,
                )
                == event.entry_hash
            )
        snapshot_ok = event.action != "CREATED" or (event.snapshot_hash or "") == actual_summary_hash
        failed = (
            int(event.seq) != expected_seq
            or (event.prev_hash or "") != expected_prev
            or not digest_ok
            or not snapshot_ok
        )
        if failed:
            first_break = {
                "id": int(event.id),
                "seq": int(event.seq),
                "expected_seq": expected_seq,
                "snapshot_ok": snapshot_ok,
            }
            break
        expected_prev = event.entry_hash
        expected_seq += 1
    counters_ok = (
        int(row.audit_event_count or 0) == len(events)
        and (row.audit_head_hash or GENESIS_HASH) == expected_prev
    )
    if first_break is None and not counters_ok:
        first_break = {"id": None, "seq": expected_seq, "expected_seq": expected_seq, "snapshot_ok": True}
    return {
        "ok": first_break is None,
        "checked": len(events),
        "first_break": first_break,
        "head_hash": expected_prev,
        "counters_ok": counters_ok,
        "snapshot_hash": actual_summary_hash,
        "events": [_serialize_audit_event(event) for event in events],
    }


# ---------------------------------------------------------------------------
# Automatic current-work aggregation
# ---------------------------------------------------------------------------


def collect_handover_summary(db: Session, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Snapshot unresolved alerts, open incidents, and executing change requests."""
    moment = now or utc_now()
    alerts = (
        db.query(AlertEvent)
        .filter(AlertEvent.status.in_(UNRESOLVED_ALERT_STATUSES))
        .order_by(AlertEvent.fired_at.desc(), AlertEvent.id.desc())
        .all()
    )
    incidents = (
        db.query(ObsIncident)
        .filter(ObsIncident.status.in_(OPEN_INCIDENT_STATUSES))
        .order_by(ObsIncident.created_at.desc(), ObsIncident.id.desc())
        .all()
    )
    changes = (
        db.query(ChangeRequest)
        .filter(ChangeRequest.status.in_(IN_PROGRESS_CHANGE_STATUSES))
        .order_by(ChangeRequest.created_at.desc(), ChangeRequest.id.desc())
        .all()
    )
    alert_items = [
        {
            "id": int(item.id),
            "rule_id": int(item.rule_id) if item.rule_id is not None else None,
            "rule_name": item.rule_name,
            "asset_id": int(item.asset_id) if item.asset_id is not None else None,
            "hostname": item.hostname or "",
            "severity": item.severity,
            "metric": item.metric or "",
            "current_value": item.current_value,
            "threshold": item.threshold,
            "message": item.message,
            "status": item.status,
            "fired_at": utc_iso_z(item.fired_at),
            "acknowledged_by": item.acknowledged_by,
        }
        for item in alerts
    ]
    incident_items = [
        {
            "id": int(item.id),
            "code": item.code,
            "title": item.title,
            "severity": item.severity,
            "status": item.status,
            "summary": item.summary or "",
            "commander": item.commander or "",
            "owner": item.owner or "",
            "impact": _loads_json(item.impact_json, []),
            "systems": _loads_json(item.systems_json, []),
            "created_at": utc_iso_z(item.created_at),
            "updated_at": utc_iso_z(item.updated_at),
        }
        for item in incidents
    ]
    change_items = [
        {
            "id": int(item.id),
            "change_no": item.change_no,
            "title": item.title,
            "change_type": item.change_type,
            "application_id": int(item.application_id) if item.application_id is not None else None,
            "application": item.application or "",
            "system_tier": item.system_tier,
            "status": item.status,
            "impact_scope": item.impact_scope or "",
            "rollback_plan": item.rollback_plan or "",
            "planned_start": utc_iso_z(item.planned_start),
            "planned_end": utc_iso_z(item.planned_end),
            "applicant": item.applicant or "",
            "submitted_at": utc_iso_z(item.submitted_at),
            "created_at": utc_iso_z(item.created_at),
            "updated_at": utc_iso_z(item.updated_at),
        }
        for item in changes
    ]
    return {
        "generated_at": utc_iso_z(moment),
        "as_of": utc_iso_z(moment),
        "unresolved_alerts": {"count": len(alert_items), "items": alert_items},
        "open_incidents": {"count": len(incident_items), "items": incident_items},
        "in_progress_changes": {"count": len(change_items), "items": change_items},
        "counts": {
            "unresolved_alerts": len(alert_items),
            "open_incidents": len(incident_items),
            "in_progress_changes": len(change_items),
            "total": len(alert_items) + len(incident_items) + len(change_items),
        },
        "criteria": {
            "unresolved_alert_statuses": list(UNRESOLVED_ALERT_STATUSES),
            "open_incident_statuses": list(OPEN_INCIDENT_STATUSES),
            "in_progress_change_statuses": list(IN_PROGRESS_CHANGE_STATUSES),
        },
    }


def serialize_handover(db: Session, row: ShiftHandover, *, include_audit: bool = False) -> dict[str, Any]:
    summary = _loads_json(row.summary_json, {})
    data: dict[str, Any] = {
        "id": int(row.id),
        "handover_no": row.handover_no,
        "shift_date": row.shift_date,
        "outgoing_operator": row.outgoing_operator,
        "outgoing_role": row.outgoing_role or "",
        "incoming_operator": row.incoming_operator,
        "incoming_role": row.incoming_role or "",
        "status": row.status,
        "notes": row.notes or "",
        "summary": summary,
        "counts": {
            "unresolved_alerts": int(row.alerts_count or 0),
            "open_incidents": int(row.incidents_count or 0),
            "in_progress_changes": int(row.changes_count or 0),
            "total": int(row.alerts_count or 0) + int(row.incidents_count or 0) + int(row.changes_count or 0),
        },
        "ack_comment": row.ack_comment or "",
        "acknowledged_by": row.acknowledged_by or "",
        "acknowledged_at": utc_iso_z(row.acknowledged_at),
        "audit_event_count": int(row.audit_event_count or 0),
        "audit_head_hash": row.audit_head_hash or GENESIS_HASH,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
    if include_audit:
        verification = verify_handover_audit_chain(db, row)
        data["audit_chain"] = verification["events"]
        data["audit_chain_valid"] = bool(verification["ok"])
        data["audit_chain_checked"] = int(verification["checked"])
    return data


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def generate_shift_handover(
    db: Session,
    *,
    incoming_operator: str,
    notes: str,
    user: User,
    shift_date: Optional[date] = None,
    client_ip: str = "127.0.0.1",
) -> ShiftHandover:
    now = utc_now()
    incoming_name = incoming_operator.strip()
    incoming = db.query(User).filter(User.username == incoming_name, User.is_active.is_(True)).first()
    if incoming is None:
        raise HTTPException(status_code=404, detail=f"接班人账号 {incoming_name!r} 不存在或已停用")
    if not role_at_least(incoming.role, "operator"):
        raise HTTPException(status_code=400, detail="接班人必须具有 operator 及以上角色，才能签收交接班记录")
    if incoming.username == user.username:
        raise HTTPException(status_code=409, detail="接班人与交班人不能为同一账号")
    summary = collect_handover_summary(db, now=now)
    summary_json = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    counts = summary["counts"]
    clean_notes = _clean_text(notes, 4000)
    row = ShiftHandover(
        handover_no=f"HO-{now:%Y%m%d}-{now:%H%M%S}-{secrets.token_hex(2).upper()}",
        shift_date=(shift_date or now.date()).isoformat(),
        outgoing_operator=user.username,
        outgoing_role=user.role or "",
        incoming_operator=incoming.username,
        incoming_role=incoming.role or "",
        status="pending_ack",
        notes=clean_notes,
        summary_json=summary_json,
        alerts_count=int(counts["unresolved_alerts"]),
        incidents_count=int(counts["open_incidents"]),
        changes_count=int(counts["in_progress_changes"]),
        audit_head_hash=GENESIS_HASH,
        audit_event_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _append_audit_event(
        db,
        row,
        action="CREATED",
        actor=user,
        detail=(
            f"生成交接班记录：交班 {user.username} -> 接班 {incoming.username}；"
            f"未闭环告警 {counts['unresolved_alerts']}，未闭环故障 {counts['open_incidents']}，"
            f"进行中变更 {counts['in_progress_changes']}"
        ),
        snapshot_hash=_summary_snapshot_hash(summary_json),
    )
    record_audit(
        db,
        username=user.username,
        module="OBSERVABILITY",
        action="SHIFT_HANDOVER_CREATE",
        target=row.handover_no,
        detail=(
            f"生成值班交接班记录，接班人={incoming.username}，"
            f"alerts={counts['unresolved_alerts']}, incidents={counts['open_incidents']}, "
            f"changes={counts['in_progress_changes']}"
        ),
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


def acknowledge_shift_handover(
    db: Session,
    *,
    handover_id: int,
    comment: str,
    user: User,
    client_ip: str = "127.0.0.1",
) -> ShiftHandover:
    row = (
        db.query(ShiftHandover)
        .filter(ShiftHandover.id == handover_id)
        .with_for_update()
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="交接班记录不存在")
    if row.incoming_operator != user.username:
        raise HTTPException(status_code=403, detail="仅该交接班记录指定的接班人可确认签收")
    if row.status == "acknowledged":
        raise HTTPException(status_code=409, detail="交接班记录已签收，不能重复签收")
    if row.status != "pending_ack":
        raise HTTPException(status_code=409, detail=f"交接班记录状态 {row.status} 不允许签收")
    now = utc_now()
    clean_comment = _clean_text(comment, 2000)
    row.status = "acknowledged"
    row.ack_comment = clean_comment
    row.acknowledged_by = user.username
    row.acknowledged_at = now
    row.updated_at = now
    db.flush()
    _append_audit_event(
        db,
        row,
        action="ACKNOWLEDGED",
        actor=user,
        detail=(
            f"接班人确认签收：{user.username}；签收意见：{clean_comment or '无'}；"
            "交接内容以创建时冻结快照为准"
        ),
    )
    record_audit(
        db,
        username=user.username,
        module="OBSERVABILITY",
        action="SHIFT_HANDOVER_ACKNOWLEDGE",
        target=row.handover_no,
        detail=f"接班人 {user.username} 确认签收交接班记录；意见={clean_comment or '-'}",
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# FastAPI schemas and routes
# ---------------------------------------------------------------------------


class HandoverCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    incoming_operator: str = Field(
        ...,
        min_length=1,
        max_length=64,
        validation_alias=AliasChoices("incoming_operator", "incoming_username", "successor_username"),
    )
    notes: str = Field("", max_length=4000)
    shift_date: Optional[date] = None

    @field_validator("shift_date", mode="before")
    @classmethod
    def _normalize_shift_date(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class HandoverAckIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    comment: str = Field(
        "",
        max_length=2000,
        validation_alias=AliasChoices("comment", "ack_comment", "remark"),
    )


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


@router.post("/handovers", status_code=status.HTTP_201_CREATED)
def create_handover(
    payload: HandoverCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    row = generate_shift_handover(
        db,
        incoming_operator=payload.incoming_operator,
        notes=payload.notes,
        shift_date=payload.shift_date,
        user=user,
        client_ip=_client_ip(request),
    )
    return serialize_handover(db, row, include_audit=True)


@router.get("/handovers")
def list_handovers(
    status_filter: Optional[Literal["pending_ack", "acknowledged"]] = Query(None, alias="status"),
    shift_date: Optional[date] = Query(None),
    incoming_operator: Optional[str] = Query(None, max_length=64),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    query = db.query(ShiftHandover)
    if status_filter:
        query = query.filter(ShiftHandover.status == status_filter)
    if shift_date is not None:
        query = query.filter(ShiftHandover.shift_date == shift_date.isoformat())
    if incoming_operator:
        query = query.filter(ShiftHandover.incoming_operator == incoming_operator.strip())
    total = query.count()
    rows = (
        query.order_by(ShiftHandover.created_at.desc(), ShiftHandover.id.desc()).limit(limit).all()
    )
    return {"items": [serialize_handover(db, row) for row in rows], "total": total}


@router.get("/handovers/{handover_id}")
def get_handover(
    handover_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(ShiftHandover, handover_id)
    if row is None:
        raise HTTPException(status_code=404, detail="交接班记录不存在")
    return serialize_handover(db, row, include_audit=True)


def _ack_response(
    handover_id: int, payload: Optional[HandoverAckIn], request: Request, db: Session, user: User
) -> dict[str, Any]:
    row = acknowledge_shift_handover(
        db,
        handover_id=handover_id,
        comment=payload.comment if payload is not None else "",
        user=user,
        client_ip=_client_ip(request),
    )
    return serialize_handover(db, row, include_audit=True)


@router.post("/handovers/{handover_id}/ack")
def acknowledge_handover_api(
    handover_id: int,
    request: Request,
    payload: Optional[HandoverAckIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    return _ack_response(handover_id, payload, request, db, user)


@router.post("/handovers/{handover_id}/acknowledge")
def acknowledge_handover_alias_api(
    handover_id: int,
    request: Request,
    payload: Optional[HandoverAckIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
) -> dict[str, Any]:
    return _ack_response(handover_id, payload, request, db, user)


@router.get("/handovers/{handover_id}/audit-chain")
def get_handover_audit_chain(
    handover_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    row = db.get(ShiftHandover, handover_id)
    if row is None:
        raise HTTPException(status_code=404, detail="交接班记录不存在")
    verification = verify_handover_audit_chain(db, row)
    return {
        "handover_id": int(row.id),
        "handover_no": row.handover_no,
        "valid": bool(verification["ok"]),
        "checked": int(verification["checked"]),
        "first_break": verification["first_break"],
        "head_hash": verification["head_hash"],
        "snapshot_hash": verification["snapshot_hash"],
        "audit_chain": verification["events"],
    }
