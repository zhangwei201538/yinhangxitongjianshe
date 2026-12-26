"""Business calendars, SLA policies and deterministic tracker commands."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_now
from backend.itsm_hub import mvp_service as service
from backend.itsm_hub import sla as sla_core
from backend.itsm_hub.mvp_routes.http import request_correlation_id
from backend.itsm_hub.mvp_routes.schemas import (
    SlaCalendarCreate,
    SlaEvaluateIn,
    SlaPauseIn,
    SlaPolicyCreate,
    SlaResumeIn,
    SlaTrackerStartIn,
)
from backend.models.models import User

router = APIRouter(
    prefix="",
    tags=["ITSM SLA"],
    dependencies=[Depends(get_current_user)],
)


def _clock(value: Optional[datetime]) -> datetime:
    return sla_core.utc_naive(value) if value is not None else utc_now()


@router.get("/sla/calendars")
def list_sla_calendars(
    enabled: Optional[bool] = Query(None),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = service.list_sla_calendars(db, enabled=enabled, limit=limit, offset=offset)
    return {"items": [service.calendar_to_dict(row) for row in rows], "total": total}


@router.post("/sla/calendars", status_code=201)
def create_sla_calendar(
    payload: SlaCalendarCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_sla_calendar(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
    )
    return {"item": service.calendar_to_dict(row)}


@router.get("/sla/calendars/{calendar_id}")
def get_sla_calendar(calendar_id: int, db: Session = Depends(get_db)):
    return {"item": service.calendar_to_dict(service.get_sla_calendar(db, calendar_id))}


@router.get("/sla/policies")
def list_sla_policies(
    enabled: Optional[bool] = Query(None),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = service.list_sla_policies(db, enabled=enabled, limit=limit, offset=offset)
    return {"items": [service.policy_to_dict(row) for row in rows], "total": total}


@router.post("/sla/policies", status_code=201)
def create_sla_policy(
    payload: SlaPolicyCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_sla_policy(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
    )
    return {"item": service.policy_to_dict(row)}


@router.get("/sla/policies/{policy_id}")
def get_sla_policy(policy_id: int, db: Session = Depends(get_db)):
    return {"item": service.policy_to_dict(service.get_sla_policy(db, policy_id))}


@router.post("/sla/trackers", status_code=201)
@router.post("/sla/trackers/start", status_code=201, include_in_schema=False)
def start_sla_tracker(
    payload: SlaTrackerStartIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    clock = _clock(payload.now)
    row = service.start_sla_tracker(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        now=clock,
    )
    return {"item": service.describe_tracker(db, row, now=clock)}


@router.get("/sla/trackers")
def list_sla_trackers(
    policy_id: Optional[int] = Query(None, ge=1),
    subject_type: Optional[str] = Query(None, max_length=16),
    subject_id: Optional[int] = Query(None, ge=1),
    at: Optional[datetime] = Query(None, alias="now"),
    db: Session = Depends(get_db),
):
    clock = _clock(at)
    items = service.list_sla_trackers(
        db,
        policy_id=policy_id,
        subject_type=subject_type,
        subject_id=subject_id,
        now=clock,
    )
    return {"items": items, "total": len(items)}


@router.get("/sla/trackers/{tracker_id}")
def get_sla_tracker(
    tracker_id: int,
    at: Optional[datetime] = Query(None, alias="now"),
    db: Session = Depends(get_db),
):
    return {"item": service.get_sla_tracker(db, tracker_id, now=at)}


@router.post("/sla/trackers/{tracker_id}/pause")
def pause_sla_tracker(
    tracker_id: int,
    payload: SlaPauseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    clock = _clock(payload.now)
    row = service.pause_sla_tracker(
        db,
        tracker_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        now=clock,
    )
    return {"item": service.describe_tracker(db, row, now=clock)}


@router.post("/sla/trackers/{tracker_id}/resume")
def resume_sla_tracker(
    tracker_id: int,
    request: Request,
    payload: Optional[SlaResumeIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    clock = _clock(payload.now if payload is not None else None)
    row = service.resume_sla_tracker(
        db,
        tracker_id,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        now=clock,
    )
    return {"item": service.describe_tracker(db, row, now=clock)}


@router.post("/sla/trackers/{tracker_id}/evaluate")
def evaluate_sla_tracker(
    tracker_id: int,
    request: Request,
    payload: Optional[SlaEvaluateIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    clock = _clock(payload.now if payload is not None else None)
    row, evaluated = service.evaluate_sla_tracker(
        db,
        tracker_id,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        now=clock,
    )
    policy, calendar = service._tracker_context(db, row)
    item = service.sla_result_to_dict(
        row,
        policy,
        calendar,
        evaluated,
        clock,
        include_new_escalations=True,
    )
    return {"item": item}
