"""Knowledge-base draft creation and workflow-gated review/retirement commands."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.itsm_hub import mvp_service as service
from backend.itsm_hub import workflow_adapter
from backend.itsm_hub.mvp_routes.http import request_correlation_id
from backend.itsm_hub.mvp_routes.schemas import KnowledgeCreate, RetireIn, WorkflowSubmitIn
from backend.models.models import User

router = APIRouter(
    prefix="",
    tags=["ITSM 知识库"],
    dependencies=[Depends(get_current_user)],
)


@router.get("/knowledge")
def list_knowledge(
    status_filter: Optional[str] = Query(None, alias="status"),
    category: Optional[str] = Query(None, max_length=64),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = service.list_knowledge(
        db, status=status_filter, category=category, limit=limit, offset=offset
    )
    return {"items": [service.knowledge_to_dict(row) for row in rows], "total": total}


@router.post("/knowledge", status_code=201)
def create_knowledge(
    payload: KnowledgeCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = service.create_knowledge(
        db,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
    )
    return {"item": service.knowledge_to_dict(row)}


@router.get("/knowledge/{article_id}")
def get_knowledge(article_id: int, db: Session = Depends(get_db)):
    return {"item": service.knowledge_to_dict(service.get_knowledge(db, article_id))}


@router.post("/knowledge/{article_id}/submit-review")
def submit_knowledge_review(
    article_id: int,
    request: Request,
    payload: Optional[WorkflowSubmitIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = workflow_adapter.submit_knowledge_review(
        db,
        article_id,
        actor=user.username,
        correlation_id=request_correlation_id(request),
        now=payload.now if payload is not None else None,
    )
    return {"item": service.knowledge_to_dict(row)}


@router.post("/knowledge/{article_id}/retire")
def retire_knowledge(
    article_id: int,
    payload: RetireIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = workflow_adapter.retire_knowledge(
        db,
        article_id,
        payload,
        actor=user.username,
        correlation_id=request_correlation_id(request),
    )
    return {"item": service.knowledge_to_dict(row)}
