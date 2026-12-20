"""Postmortem knowledge-base routes for the observability and collaboration router."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.models.obs_collab import (
    ObsIncident,
    ObsWikiDoc,
)
from backend.obs_collab.routes.common import WIKI_CATEGORIES, _audit
from backend.obs_collab.routes.schemas import WikiCreate, WikiUpdate
from backend.obs_collab.routes.serializers import _serialize_wiki

router = APIRouter()


# ---------------------------------------------------------------------------
# Wiki docs
# ---------------------------------------------------------------------------


def _validate_wiki_fields(data: dict) -> None:
    if "category" in data and data["category"] is not None and data["category"] not in WIKI_CATEGORIES:
        raise HTTPException(status_code=400, detail="Wiki 分类只能是 sop / runbook / postmortem / faq")
    if "tags" in data and data["tags"] is not None:
        data["tags"] = [str(t).strip()[:32] for t in data["tags"] if str(t).strip()][:12]


@router.get("/wiki")
def list_wiki(
    query: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    q = db.query(ObsWikiDoc)
    if category:
        q = q.filter(ObsWikiDoc.category == category)
    if query and query.strip():
        like = f"%{query.strip()}%"
        q = q.filter(
            or_(ObsWikiDoc.title.ilike(like), ObsWikiDoc.summary.ilike(like), ObsWikiDoc.content_md.ilike(like))
        )
    rows = q.order_by(ObsWikiDoc.updated_at.desc(), ObsWikiDoc.id.desc()).all()
    return [_serialize_wiki(r) for r in rows]


@router.get("/wiki/{doc_id}")
def get_wiki(doc_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    return _serialize_wiki(row)


@router.post("/wiki", status_code=status.HTTP_201_CREATED)
def create_wiki(
    payload: WikiCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    data = payload.model_dump()
    _validate_wiki_fields(data)
    tags = data.pop("tags")
    row = ObsWikiDoc(**data, tags_json=json.dumps(tags, ensure_ascii=False), created_by=user.username)
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "CREATE_OBS_WIKI", row.title, f"新增知识文档 #{row.id} 分类={row.category}")
    return _serialize_wiki(row)


@router.put("/wiki/{doc_id}")
def update_wiki(
    doc_id: int,
    payload: WikiUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    data = payload.model_dump(exclude_unset=True)
    _validate_wiki_fields(data)
    tags = data.pop("tags", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value)
    if tags is not None:
        row.tags_json = json.dumps(tags, ensure_ascii=False)
    row.updated_at = utc_now()
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "UPDATE_OBS_WIKI", row.title, f"更新知识文档 #{row.id}")
    return _serialize_wiki(row)


@router.delete("/wiki/{doc_id}")
def delete_wiki(
    doc_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(ObsWikiDoc, doc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    title = row.title
    db.query(ObsIncident).filter(ObsIncident.promoted_wiki_id == doc_id).update({ObsIncident.promoted_wiki_id: None})
    db.delete(row)
    db.commit()
    _audit(db, user, request, "DELETE_OBS_WIKI", title, "删除知识文档")
    return {"ok": True}
