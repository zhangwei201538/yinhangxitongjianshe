"""Lightweight change-freeze (封网) and CR ticket enforcement for high-impact writes."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.infra_ops import ChangeTicket, ChangeWindow
from backend.release_audit.freeze import find_effective_infra_freeze
from backend.services.audit_service import record_audit

CHANGE_SCOPES = {"all", "batch", "infra"}
_TICKET_NO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,63}$")


class ChangeControlError(Exception):
    """A freeze window, required-CR switch or invalid ticket denied a write."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 409,
        window_id: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.window_id = window_id


def naive_utc(value: datetime) -> datetime:
    """Normalize API datetimes to the naive-UTC convention used by SQLite/PostgreSQL columns."""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _clean_text(value: object, field: str, max_length: int) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field} 不能为空")
    if len(text) > max_length:
        raise ValueError(f"{field} 长度不能超过 {max_length}")
    return text


def window_to_dict(row: ChangeWindow, *, now: Optional[datetime] = None) -> dict:
    current = now or utc_now()
    active = bool(row.enabled) and row.starts_at <= current < row.ends_at
    return {
        "id": row.id,
        "name": row.name,
        "reason": row.reason or "",
        "scope": row.scope or "all",
        "starts_at": utc_iso_z(row.starts_at),
        "ends_at": utc_iso_z(row.ends_at),
        "enabled": bool(row.enabled),
        "active": active,
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
    }


def ticket_to_dict(row: ChangeTicket) -> dict:
    return {
        "id": row.id,
        "ticket_no": row.ticket_no,
        "title": row.title,
        "scope": row.scope or "all",
        "status": row.status,
        "valid_from": utc_iso_z(row.valid_from),
        "valid_until": utc_iso_z(row.valid_until),
        "note": row.note or "",
        "created_by": row.created_by or "",
        "revoked_by": row.revoked_by or "",
        "revoked_at": utc_iso_z(row.revoked_at),
        "created_at": utc_iso_z(row.created_at),
    }


def find_active_freeze_window(
    db: Session, *, scope: str, now: Optional[datetime] = None
) -> Optional[ChangeWindow]:
    current = now or utc_now()
    return (
        db.query(ChangeWindow)
        .filter(
            ChangeWindow.enabled == True,  # noqa: E712
            ChangeWindow.scope.in_(["all", scope]),
            ChangeWindow.starts_at <= current,
            ChangeWindow.ends_at > current,
        )
        .order_by(ChangeWindow.id.desc())
        .first()
    )


def _audit_denied(
    db: Session,
    *,
    username: str,
    client_ip: str,
    action: str,
    target: str,
    detail: str,
) -> None:
    record_audit(
        db,
        username=username,
        module="CHANGE_CONTROL",
        action=action,
        target=target[:256],
        detail=detail[:2000],
        client_ip=client_ip,
        status="failed",
    )


def enforce_change_control(
    db: Session,
    *,
    username: str,
    client_ip: str,
    operation: str,
    scope: str,
    ticket_no: Optional[str] = None,
    require_ticket: Optional[bool] = None,
    now: Optional[datetime] = None,
) -> Optional[str]:
    """Enforce freeze windows and the optional mandatory-CR switch before a write.

    Returns the normalized ticket number when a valid exemption was applied, otherwise
    ``None``. Denials are audited with operation/rule/window/ticket metadata only — never
    the command line or request body. Callers must enforce before mutating domain rows.
    """
    current = now or utc_now()
    normalized_ticket = (ticket_no or "").strip().upper()[:64] or None
    active_window = find_effective_infra_freeze(db, scope=scope, at=current)
    target = f"{operation}:{scope}"

    if normalized_ticket:
        ticket = db.query(ChangeTicket).filter(ChangeTicket.ticket_no == normalized_ticket).first()
        reason_code = ""
        reason_text = ""
        if ticket is None:
            reason_code, reason_text = "CHANGE_TICKET_UNKNOWN", "CR 变更单不存在"
        elif ticket.status != "approved":
            reason_code, reason_text = "CHANGE_TICKET_NOT_ACTIVE", f"CR 变更单状态为 {ticket.status}，不可豁免"
        elif (ticket.scope or "all") not in {"all", scope}:
            reason_code, reason_text = "CHANGE_TICKET_SCOPE_MISMATCH", "CR 变更单作用域与本次操作不匹配"
        elif current < ticket.valid_from:
            reason_code, reason_text = "CHANGE_TICKET_NOT_YET_VALID", "CR 变更单尚未生效"
        elif current > ticket.valid_until:
            reason_code, reason_text = "CHANGE_TICKET_EXPIRED", "CR 变更单已过期"
        if reason_code:
            window_part = f" window=#{active_window.id}" if active_window is not None else ""
            _audit_denied(
                db,
                username=username,
                client_ip=client_ip,
                action="CHANGE_TICKET_REJECTED",
                target=target,
                detail=(
                    f"CR 变更单校验失败 code={reason_code} ticket={normalized_ticket} "
                    f"operation={operation}{window_part}"
                ),
            )
            raise ChangeControlError(reason_code, reason_text)
        record_audit(
            db,
            username=username,
            module="CHANGE_CONTROL",
            action="CHANGE_CONTROL_ALLOWED",
            target=target,
            detail=(
                f"CR 变更单校验通过 ticket={normalized_ticket} operation={operation} scope={scope}"
                + (f" window=#{active_window.id}" if active_window is not None else "")
            ),
            client_ip=client_ip,
            status="success",
        )
        return normalized_ticket

    if active_window is not None:
        _audit_denied(
            db,
            username=username,
            client_ip=client_ip,
            action="CHANGE_FREEZE_BLOCKED",
            target=target,
            detail=(
                f"冻结窗口 #{active_window.id} ({active_window.name}) 生效中，"
                f"operation={operation} scope={scope} 未提供豁免 CR 变更单"
            ),
        )
        raise ChangeControlError(
            "CHANGE_FREEZE_ACTIVE",
            f"当前处于封网冻结窗口 #{active_window.id}（{active_window.name}），未提供有效 CR 变更单",
            window_id=active_window.id,
        )

    required = bool(settings.REQUIRE_CHANGE_TICKET) if require_ticket is None else bool(require_ticket)
    if required:
        _audit_denied(
            db,
            username=username,
            client_ip=client_ip,
            action="CHANGE_TICKET_REQUIRED",
            target=target,
            detail=f"已启用 OPS_REQUIRE_CHANGE_TICKET，operation={operation} scope={scope} 必须提供有效 CR 变更单",
        )
        raise ChangeControlError(
            "CHANGE_TICKET_REQUIRED",
            "已启用强制变更单校验 (OPS_REQUIRE_CHANGE_TICKET)，请提供经审批且有效的 CR 变更单号",
        )
    return None


def create_change_window(
    db: Session,
    *,
    name: str,
    reason: str,
    scope: str,
    starts_at: datetime,
    ends_at: datetime,
    created_by: str,
) -> ChangeWindow:
    clean_name = _clean_text(name, "name", 160)
    if scope not in CHANGE_SCOPES:
        raise ValueError("scope 只能是 all、batch 或 infra")
    start, end = naive_utc(starts_at), naive_utc(ends_at)
    if end <= start:
        raise ValueError("ends_at 必须晚于 starts_at")
    row = ChangeWindow(
        name=clean_name,
        reason=str(reason or "").strip()[:2000],
        scope=scope,
        starts_at=start,
        ends_at=end,
        enabled=True,
        created_by=(created_by or "")[:64],
        created_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def disable_change_window(db: Session, window_id: int) -> Optional[ChangeWindow]:
    row = db.get(ChangeWindow, window_id)
    if row is None:
        return None
    row.enabled = False
    db.commit()
    db.refresh(row)
    return row


def list_change_windows(
    db: Session, *, scope: Optional[str] = None, active_only: bool = False, now: Optional[datetime] = None
) -> list[ChangeWindow]:
    current = now or utc_now()
    query = db.query(ChangeWindow)
    if scope:
        query = query.filter(ChangeWindow.scope.in_(["all", scope]))
    if active_only:
        query = query.filter(
            ChangeWindow.enabled == True,  # noqa: E712
            ChangeWindow.starts_at <= current,
            ChangeWindow.ends_at > current,
        )
    return query.order_by(ChangeWindow.starts_at.desc(), ChangeWindow.id.desc()).all()


def create_change_ticket(
    db: Session,
    *,
    ticket_no: str,
    title: str,
    scope: str,
    valid_from: datetime,
    valid_until: datetime,
    note: str,
    created_by: str,
) -> ChangeTicket:
    clean_no = _clean_text(ticket_no, "ticket_no", 64).upper()
    if not _TICKET_NO_RE.fullmatch(clean_no):
        raise ValueError("ticket_no 仅允许字母、数字、点、下划线和短横线（长度 2-64）")
    if scope not in CHANGE_SCOPES:
        raise ValueError("scope 只能是 all、batch 或 infra")
    start, end = naive_utc(valid_from), naive_utc(valid_until)
    if end <= start:
        raise ValueError("valid_until 必须晚于 valid_from")
    if db.query(ChangeTicket).filter(ChangeTicket.ticket_no == clean_no).first() is not None:
        raise ValueError("CR 变更单号已存在")
    row = ChangeTicket(
        ticket_no=clean_no,
        title=_clean_text(title, "title", 200),
        scope=scope,
        status="approved",
        valid_from=start,
        valid_until=end,
        note=str(note or "").strip()[:1000],
        created_by=(created_by or "")[:64],
        created_at=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_change_tickets(
    db: Session, *, scope: Optional[str] = None, status: Optional[str] = None
) -> list[ChangeTicket]:
    query = db.query(ChangeTicket)
    if scope:
        query = query.filter(ChangeTicket.scope.in_(["all", scope]))
    if status:
        query = query.filter(ChangeTicket.status == status)
    return query.order_by(ChangeTicket.created_at.desc(), ChangeTicket.id.desc()).all()


def revoke_change_ticket(db: Session, ticket_id: int, *, revoked_by: str) -> Optional[ChangeTicket]:
    row = db.get(ChangeTicket, ticket_id)
    if row is None:
        return None
    row.status = "revoked"
    row.revoked_by = (revoked_by or "")[:64]
    row.revoked_at = utc_now()
    db.commit()
    db.refresh(row)
    return row
