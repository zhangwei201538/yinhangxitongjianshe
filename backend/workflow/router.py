"""HTTP surface for the versioned workflow engine (prefix ``/workflow``).

Routes only validate transport DTOs, delegate to the transactional service and
map domain errors.  They never execute business side effects.
"""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.workflow.schemas import (
    WorkflowDecisionCreate,
    WorkflowDecisionResultOut,
    WorkflowDefinitionCreate,
    WorkflowDefinitionItemOut,
    WorkflowDefinitionListOut,
    WorkflowDelegationCreate,
    WorkflowDelegationItemOut,
    WorkflowDelegationListOut,
    WorkflowInstanceCreate,
    WorkflowInstanceDelegationCreate,
    WorkflowInstanceItemOut,
    WorkflowInstanceListOut,
    decision_out,
    definition_out,
    delegation_out,
    instance_out,
    instance_summary_out,
)
from backend.workflow.service import (
    WorkflowError,
    create_delegation,
    create_instance_delegation,
    decide_stage,
    get_definition,
    get_instance_view,
    list_definitions,
    list_delegations,
    list_instances,
    register_definition,
    start_instance,
)

router = APIRouter(prefix="/workflow", tags=["workflow"])


def _http_error(exc: WorkflowError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail=exc.detail,
        headers={"X-Workflow-Error-Code": exc.code},
    )


@router.post("/definitions", response_model=WorkflowDefinitionItemOut, status_code=status.HTTP_201_CREATED)
def create_definition_route(
    payload: WorkflowDefinitionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = register_definition(
            db,
            actor=user,
            key=payload.key,
            version=payload.version,
            name=payload.name,
            description=payload.description,
            stages=payload.stages,
        )
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDefinitionItemOut(item=definition_out(row))


@router.get("/definitions", response_model=WorkflowDefinitionListOut)
def list_definitions_route(
    key: Optional[str] = Query(default=None, max_length=128),
    definition_status: Optional[Literal["active", "retired"]] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        rows, total = list_definitions(db, key=key, status=definition_status, limit=limit, offset=offset)
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDefinitionListOut(items=[definition_out(row) for row in rows], total=total)


@router.get("/definitions/{key}", response_model=WorkflowDefinitionItemOut)
def get_definition_route(
    key: str,
    version: Optional[int] = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        row = get_definition(db, key, version)
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDefinitionItemOut(item=definition_out(row))


@router.post("/instances", response_model=WorkflowInstanceItemOut, status_code=status.HTTP_201_CREATED)
def start_instance_route(
    payload: WorkflowInstanceCreate,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        row = start_instance(
            db,
            actor=user,
            definition_key=payload.definition_key,
            business_type=payload.business_type,
            business_id=payload.business_id,
            title=payload.title,
            context=payload.context,
            idempotency_key=payload.idempotency_key or idempotency_key_header,
        )
        view = get_instance_view(db, row.id)
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowInstanceItemOut(item=instance_out(view.instance, view.stages, view.decisions, view.events))


@router.get("/instances", response_model=WorkflowInstanceListOut)
def list_instances_route(
    instance_status: Optional[Literal["running", "approved", "rejected", "timed_out", "cancelled"]] = Query(
        default=None, alias="status"
    ),
    outcome: Optional[Literal["pending", "approved", "rejected", "unknown"]] = Query(default=None),
    definition_key: Optional[str] = Query(default=None, max_length=128),
    business_type: Optional[str] = Query(default=None, max_length=64),
    business_id: Optional[str] = Query(default=None, max_length=128),
    created_by: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        rows, total = list_instances(
            db,
            status=instance_status,
            outcome=outcome,
            definition_key=definition_key,
            business_type=business_type,
            business_id=business_id,
            created_by=created_by,
            limit=limit,
            offset=offset,
        )
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowInstanceListOut(items=[instance_summary_out(row) for row in rows], total=total)


@router.get("/instances/{instance_id}", response_model=WorkflowInstanceItemOut)
def get_instance_route(
    instance_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        view = get_instance_view(db, instance_id)
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowInstanceItemOut(item=instance_out(view.instance, view.stages, view.decisions, view.events))


@router.post(
    "/instances/{instance_id}/stages/{stage_key}/decisions",
    response_model=WorkflowDecisionResultOut,
    status_code=status.HTTP_201_CREATED,
)
def decide_stage_route(
    instance_id: int,
    stage_key: str,
    payload: WorkflowDecisionCreate,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        decision = decide_stage(
            db,
            actor=user,
            instance_id=instance_id,
            stage_key=stage_key,
            decision=payload.decision,
            comment=payload.comment,
            evidence=payload.evidence,
            idempotency_key=idempotency_key_header,
        )
        view = get_instance_view(db, instance_id)
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDecisionResultOut(
        item=decision_out(decision),
        instance=instance_out(view.instance, view.stages, view.decisions, view.events),
    )


@router.post(
    "/instances/{instance_id}/delegate",
    response_model=WorkflowDelegationItemOut,
    status_code=status.HTTP_201_CREATED,
)
def delegate_instance_route(
    instance_id: int,
    payload: WorkflowInstanceDelegationCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        row = create_instance_delegation(
            db,
            actor=user,
            instance_id=instance_id,
            delegate=payload.delegate,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            enabled=payload.enabled,
            reason=payload.reason,
            delegator=payload.delegator,
        )
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDelegationItemOut(item=delegation_out(row, now=utc_now()))


@router.post("/delegations", response_model=WorkflowDelegationItemOut, status_code=status.HTTP_201_CREATED)
def create_delegation_route(
    payload: WorkflowDelegationCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        row = create_delegation(
            db,
            actor=user,
            delegate=payload.delegate,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            workflow_key=payload.workflow_key,
            enabled=payload.enabled,
            reason=payload.reason,
            delegator=payload.delegator,
        )
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDelegationItemOut(item=delegation_out(row, now=utc_now()))


@router.get("/delegations", response_model=WorkflowDelegationListOut)
def list_delegations_route(
    delegator: Optional[str] = Query(default=None, max_length=64),
    delegate: Optional[str] = Query(default=None, max_length=64),
    workflow_key: Optional[str] = Query(default=None, max_length=128),
    active_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        now = utc_now()
        rows, total = list_delegations(
            db,
            delegator=delegator,
            delegate=delegate,
            workflow_key=workflow_key,
            active_only=active_only,
            now=now,
            limit=limit,
            offset=offset,
        )
    except WorkflowError as exc:
        raise _http_error(exc) from exc
    return WorkflowDelegationListOut(items=[delegation_out(row, now=now) for row in rows], total=total)
