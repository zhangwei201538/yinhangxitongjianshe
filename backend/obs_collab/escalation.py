"""Timeout-driven alert escalation from primary on-call to secondary and duty manager."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Notification
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import (
    ObsAlertEscalationEvent,
    ObsAlertEscalationPolicy,
    ObsIncident,
    ObsIncidentResponder,
    ObsIncidentTimeline,
    ObsOncallShift,
)


def serialize_escalation_event(row: ObsAlertEscalationEvent) -> dict[str, Any]:
    return {
        "id": row.id,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "policy_id": row.policy_id,
        "stage": row.stage,
        "notified_to": row.notified_to,
        "channel": row.channel,
        "detail": row.detail,
        "created_at": utc_iso_z(row.created_at),
    }


def serialize_policy(row: ObsAlertEscalationPolicy) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "severity": row.severity,
        "ack_timeout_seconds": int(row.ack_timeout_seconds or 0),
        "notify_secondary": bool(row.notify_secondary),
        "notify_manager": bool(row.notify_manager),
        "secondary_target": row.secondary_target or "",
        "manager_target": row.manager_target or "",
        "enabled": bool(row.enabled),
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _severity_key(raw: str) -> str:
    value = str(raw or "").strip().lower()
    return {"p1": "critical", "p2": "warning", "p3": "info", "p4": "info"}.get(value, value)


def _current_roster(db: Session, now: datetime) -> Optional[ObsOncallShift]:
    return (
        db.query(ObsOncallShift)
        .filter(ObsOncallShift.shift_date <= now.strftime("%Y-%m-%d"))
        .order_by(ObsOncallShift.shift_date.desc())
        .first()
    )


def _notify(
    db: Session,
    *,
    target: str,
    title: str,
    content: str,
    link_path: str,
) -> str:
    user = db.query(User).filter(User.username == target, User.is_active == True).first()  # noqa: E712
    if user is None:
        # Roster names are not necessarily local accounts; keep the target explicit for an external pager adapter.
        return "oncall_roster"
    db.add(
        Notification(
            user_id=user.id,
            category="alert_escalation",
            title=title[:200],
            content=content[:1000],
            link_path=link_path[:256],
            is_read=False,
            created_at=utc_now(),
        )
    )
    return "in_app"


def evaluate_alert_escalations(db: Optional[Session] = None, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Create idempotent secondary/manager notices for overdue unacknowledged alerts/incidents."""
    owns = db is None
    session = db or SessionLocal()
    current = now or utc_now()
    created_rows: list[ObsAlertEscalationEvent] = []
    try:
        policies = (
            session.query(ObsAlertEscalationPolicy)
            .filter(ObsAlertEscalationPolicy.enabled == True)  # noqa: E712
            .order_by(ObsAlertEscalationPolicy.id.asc())
            .all()
        )
        if not policies:
            return {"items": [], "new": 0, "checked_at": utc_iso_z(current)}
        roster = _current_roster(session, current)
        alerts = (
            session.query(AlertEvent)
            .filter(AlertEvent.status == "firing", AlertEvent.acknowledged_by.is_(None))
            .order_by(AlertEvent.id.asc())
            .all()
        )
        incidents = (
            session.query(ObsIncident)
            .filter(ObsIncident.status.in_(["open", "investigating"]))
            .order_by(ObsIncident.id.asc())
            .all()
        )
        source_filters = []
        if alerts:
            source_filters.append(
                (ObsAlertEscalationEvent.source_type == "alert")
                & ObsAlertEscalationEvent.source_id.in_([int(alert.id) for alert in alerts])
            )
        if incidents:
            source_filters.append(
                (ObsAlertEscalationEvent.source_type == "incident")
                & ObsAlertEscalationEvent.source_id.in_([int(incident.id) for incident in incidents])
            )
        existing_event_keys: set[tuple[str, int, int, str]] = set()
        if source_filters:
            existing_events = (
                session.query(ObsAlertEscalationEvent)
                .filter(
                    ObsAlertEscalationEvent.policy_id.in_([int(policy.id) for policy in policies]),
                    or_(*source_filters),
                )
                .all()
            )
            existing_event_keys = {
                (row.source_type, int(row.source_id), int(row.policy_id), row.stage) for row in existing_events
            }
        for policy in policies:
            timeout = max(1, int(policy.ack_timeout_seconds or 300))
            secondary = (policy.secondary_target or (roster.secondary_name if roster else "") or "").strip()
            manager = (policy.manager_target or (roster.manager_name if roster else "") or "").strip()
            targets = []
            if policy.notify_secondary and secondary:
                targets.append(("secondary", secondary))
            if policy.notify_manager and manager:
                targets.append(("manager", manager))
            if not targets:
                continue
            policy_severity = _severity_key(policy.severity)

            for alert in alerts:
                if _severity_key(alert.severity) != policy_severity:
                    continue
                fired_at = alert.fired_at
                if fired_at is None or (current - fired_at).total_seconds() < timeout:
                    continue
                for stage, target in targets:
                    event_key = ("alert", int(alert.id), int(policy.id), stage)
                    if event_key in existing_event_keys:
                        continue
                    title = f"告警超时未确认升级[{stage}]: {alert.rule_name}"
                    content = f"{alert.message}；主机={alert.hostname or '全局'}；主值班未在 {timeout}s 内 ACK"
                    channel = _notify(
                        session, target=target, title=title, content=content, link_path=f"/obs?alert={alert.id}"
                    )
                    row = ObsAlertEscalationEvent(
                        source_type="alert",
                        source_id=alert.id,
                        policy_id=policy.id,
                        stage=stage,
                        notified_to=target[:128],
                        channel=channel,
                        detail=(
                            f"unacked for >= {timeout}s; severity={policy_severity}; "
                            f"primary={roster.primary_name if roster else 'unassigned'}"
                        ),
                        created_at=current,
                    )
                    session.add(row)
                    existing_event_keys.add(event_key)
                    created_rows.append(row)

            for incident in incidents:
                if _severity_key(incident.severity) != policy_severity:
                    continue
                started = incident.created_at
                if started is None or (current - started).total_seconds() < timeout:
                    continue
                pending = (
                    session.query(ObsIncidentResponder)
                    .filter(ObsIncidentResponder.incident_id == incident.id, ObsIncidentResponder.state == "pending")
                    .order_by(ObsIncidentResponder.id.asc())
                    .first()
                )
                if pending is None:
                    continue
                for stage, target in targets:
                    event_key = ("incident", int(incident.id), int(policy.id), stage)
                    if event_key in existing_event_keys:
                        continue
                    title = f"故障响应超时升级[{stage}]: {incident.title}"
                    content = f"{incident.code} 的待确认处置人 {pending.name} 超过 {timeout}s 未 ACK"
                    channel = _notify(
                        session, target=target, title=title, content=content, link_path=f"/obs?incident={incident.id}"
                    )
                    row = ObsAlertEscalationEvent(
                        source_type="incident",
                        source_id=incident.id,
                        policy_id=policy.id,
                        stage=stage,
                        notified_to=target[:128],
                        channel=channel,
                        detail=f"pending responder={pending.name}; unacked for >= {timeout}s",
                        created_at=current,
                    )
                    session.add(row)
                    session.add(
                        ObsIncidentTimeline(
                            incident_id=incident.id,
                            kind="notify",
                            actor="system:escalation",
                            text=f"主值班超时未 ACK，自动升级通知 {stage}={target}",
                            created_at=current,
                        )
                    )
                    created_rows.append(row)
                    existing_event_keys.add(event_key)
        session.flush()
        session.commit()
        for row in created_rows:
            session.refresh(row)
        return {
            "items": [serialize_escalation_event(row) for row in created_rows],
            "new": len(created_rows),
            "checked_at": utc_iso_z(current),
        }
    except Exception:
        session.rollback()
        raise
    finally:
        if owns:
            session.close()
