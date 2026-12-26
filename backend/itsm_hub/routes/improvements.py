"""Improvement-action CRUD and local post-review/major-incident derivation."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.itsm_hub import mvp_service as service
from backend.itsm_hub.mvp_routes.http import request_client_ip, request_correlation_id
from backend.itsm_hub.mvp_routes.schemas import (
    ImprovementActionCreate,
    ImprovementActionFromEvent,
    ImprovementActionPatch,
)
from backend.models.models import User

router = APIRouter(
    prefix="",
    tags=["ITSM 改进项"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/improvement-actions")
def list_improvement_actions(
    source_type: Optional[str] = Query(None, max_length=24),
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = Query(None, max_length=16),
    owner: Optional[str] = Query(None, max_length=64),
    problem_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = service.list_improvement_actions(
        db,
        source_type=source_type,
        status=status_filter,
        priority=priority,
        owner=owner,
        problem_id=problem_id,
        limit=limit,
        offset=offset,
    )
    return {"items": [service.improvement_to_dict(row) for row in rows], "total": total}


@router.post("/improvement-actions", status_code=201)
def create_improvement_action(
    payload: ImprovementActionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_improvement_action(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.improvement_to_dict(row)}


@router.post("/improvement-actions/from-event", status_code=201)
def create_improvement_from_event(
    payload: ImprovementActionFromEvent,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_improvement_from_event(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.improvement_to_dict(row)}


@router.get("/improvement-actions/{action_id}")
def get_improvement_action(action_id: int, db: Session = Depends(get_db)):
    return {"item": service.improvement_to_dict(service.get_improvement_action(db, action_id))}


@router.patch("/improvement-actions/{action_id}")
def patch_improvement_action(
    action_id: int,
    payload: ImprovementActionPatch,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.patch_improvement_action(
        db,
        action_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.improvement_to_dict(row)}
