"""Change freeze window and CR ticket endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin
from backend.core.time_utils import utc_now
from backend.infra_ops.change_control import (
    create_change_ticket,
    create_change_window,
    disable_change_window,
    list_change_tickets,
    list_change_windows,
    revoke_change_ticket,
    ticket_to_dict,
    window_to_dict,
)
from backend.models.models import User

from .common import _audit
from .schemas import ChangeTicketCreate, ChangeWindowCreate

router = APIRouter()


@router.get("/change-windows")
def list_change_window_rows(
    scope: Optional[str] = Query(None, pattern=r"^(all|batch|infra)$"),
    active_only: bool = Query(False),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    now = utc_now()
    rows = list_change_windows(db, scope=scope, active_only=active_only, now=now)
    return {"items": [window_to_dict(row, now=now) for row in rows]}


@router.post("/change-windows", status_code=status.HTTP_201_CREATED)
def create_change_window_row(
    payload: ChangeWindowCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = create_change_window(
            db,
            name=payload.name,
            reason=payload.reason,
            scope=payload.scope,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            created_by=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = window_to_dict(row)
    _audit(
        db,
        user,
        request,
        "CREATE_CHANGE_WINDOW",
        f"{item['name']}#{item['id']}",
        f"创建封网冻结窗口 scope={item['scope']} {item['starts_at']} → {item['ends_at']}",
    )
    return {"item": item}


@router.post("/change-windows/{window_id}/disable")
def disable_change_window_row(
    window_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = disable_change_window(db, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="封网冻结窗口不存在")
    item = window_to_dict(row)
    _audit(db, user, request, "DISABLE_CHANGE_WINDOW", f"{item['name']}#{window_id}", "解除封网冻结窗口")
    return {"item": item}


@router.get("/change-tickets")
def list_change_ticket_rows(
    scope: Optional[str] = Query(None, pattern=r"^(all|batch|infra)$"),
    status_filter: Optional[str] = Query(None, alias="status", pattern=r"^(approved|revoked|closed)$"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    rows = list_change_tickets(db, scope=scope, status=status_filter)
    return {"items": [ticket_to_dict(row) for row in rows]}


@router.post("/change-tickets", status_code=status.HTTP_201_CREATED)
def create_change_ticket_row(
    payload: ChangeTicketCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = create_change_ticket(
            db,
            ticket_no=payload.ticket_no,
            title=payload.title,
            scope=payload.scope,
            valid_from=payload.valid_from,
            valid_until=payload.valid_until,
            note=payload.note,
            created_by=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = ticket_to_dict(row)
    _audit(
        db,
        user,
        request,
        "CREATE_CHANGE_TICKET",
        item["ticket_no"],
        f"登记经审批 CR 变更单 scope={item['scope']} 有效期 {item['valid_from']} → {item['valid_until']}",
    )
    return {"item": item}


@router.post("/change-tickets/{ticket_id}/revoke")
def revoke_change_ticket_row(
    ticket_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = revoke_change_ticket(db, ticket_id, revoked_by=user.username)
    if row is None:
        raise HTTPException(status_code=404, detail="CR 变更单不存在")
    item = ticket_to_dict(row)
    _audit(db, user, request, "REVOKE_CHANGE_TICKET", item["ticket_no"], "撤销 CR 变更单豁免资格")
    return {"item": item}
