"""Problem lifecycle, cross-domain incident references and change references."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.itsm_hub import mvp_service as service
from backend.itsm_hub.mvp_routes.http import request_client_ip, request_correlation_id
from backend.itsm_hub.mvp_routes.schemas import (
    ChangeReferenceIn,
    ProblemCreate,
    ProblemIncidentLinkIn,
    ProblemReopenIn,
    ProblemTransitionIn,
)
from backend.models.models import User

router = APIRouter(
    prefix="",
    tags=["ITSM 问题管理"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/problems")
def list_problems(
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None, max_length=24),
    owner: Optional[str] = Query(None, max_length=64),
    assigned_to: Optional[str] = Query(None, max_length=64),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = service.list_problems(
        db,
        status=status_filter,
        severity=severity,
        owner=owner,
        assigned_to=assigned_to,
        limit=limit,
        offset=offset,
    )
    return {"items": [service.problem_to_dict(row) for row in rows], "total": total}


@router.post("/problems", status_code=201)
def create_problem(
    payload: ProblemCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_problem(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.problem_to_dict(row)}


@router.get("/problems/{problem_id}")
def get_problem(problem_id: int, db: Session = Depends(get_db)):
    return {"item": service.problem_to_dict(service.get_problem(db, problem_id))}


@router.post("/problems/{problem_id}/transition")
def transition_problem(
    problem_id: int,
    payload: ProblemTransitionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.transition_problem(
        db,
        problem_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.problem_to_dict(row)}


@router.post("/problems/{problem_id}/reopen")
def reopen_problem(
    problem_id: int,
    payload: ProblemReopenIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.reopen_problem(
        db,
        problem_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.problem_to_dict(row)}


@router.get("/problems/{problem_id}/incidents")
def list_problem_incidents(problem_id: int, db: Session = Depends(get_db)):
    rows = service.list_problem_incidents(db, problem_id)
    return {"items": [service.incident_link_to_dict(row) for row in rows], "total": len(rows)}


@router.post("/problems/{problem_id}/incidents", status_code=201)
def link_problem_incident(
    problem_id: int,
    payload: ProblemIncidentLinkIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.link_problem_incident(
        db,
        problem_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.incident_link_to_dict(row)}


@router.post("/problems/{problem_id}/change-reference")
def set_problem_change_reference(
    problem_id: int,
    payload: ChangeReferenceIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.set_problem_change_reference(
        db,
        problem_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        client_ip=request_client_ip(request),
    )
    return {"item": service.problem_to_dict(row)}
