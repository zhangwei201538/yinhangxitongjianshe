"""Unified actionable inbox, dual-control aggregation and read-receipt routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamDualControlChallenge
from backend.core.database import get_db
from backend.core.security import require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import ChangeApproval, ChangeRequest, InboxReadReceipt
from backend.itsm_hub.routes.common import TIER_LABELS, _client_ip, logger
from backend.models.bank_platform import PermissionRequest
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import ObsIncident
from backend.models.release_audit import ReleaseProductionApproval
from backend.services.audit_service import record_audit

router = APIRouter()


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
