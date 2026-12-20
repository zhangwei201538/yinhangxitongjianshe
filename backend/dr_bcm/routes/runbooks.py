"""Runbook routes for the DR/BCM router."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook
from backend.dr_bcm.routes.common import (
    _audit,
    _get_runbook_or_404,
    _get_target_or_404,
    _normalize_runbook_mode,
    _require_text,
    _resolve_code,
)
from backend.dr_bcm.routes.schemas import (
    RunbookCreate,
    RunbookUpdate,
    _normalize_steps,
)
from backend.dr_bcm.service import (
    loads_json,
    serialize_runbook,
)
from backend.models.models import User

router = APIRouter()


# ---------------------------------------------------------------------------
# Runbooks CRUD
# ---------------------------------------------------------------------------


@router.get("/runbooks")
def list_runbooks(
    target_id: Optional[int] = Query(None, ge=1),
    mode: Optional[str] = Query(None, max_length=24),
    keyword: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrRunbook)
    if target_id is not None:
        query = query.filter(DrRunbook.target_id == target_id)
    if mode:
        query = query.filter(DrRunbook.mode == _normalize_runbook_mode(mode))
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        query = query.filter(DrRunbook.name.ilike(like) | DrRunbook.code.ilike(like))
    rows = query.order_by(DrRunbook.id.asc()).all()
    return {"items": [serialize_runbook(r) for r in rows], "total": len(rows)}


@router.post("/runbooks", status_code=status.HTTP_201_CREATED)
def create_runbook(
    payload: RunbookCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    code = _resolve_code(db, DrRunbook, payload.code, "DRB")
    name = _require_text(payload.name, "Runbook 名称")
    if payload.target_id is not None:
        _get_target_or_404(db, payload.target_id)
    mode = _normalize_runbook_mode(payload.mode)
    steps = _normalize_steps(payload.steps)
    now = utc_now()
    row = DrRunbook(
        code=code,
        name=name[:160],
        target_id=payload.target_id,
        mode=mode,
        version=(payload.version or "").strip()[:32] or "1.0",
        description=(payload.description or "").strip(),
        steps_json=json.dumps(steps, ensure_ascii=False),
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_RUNBOOK_CREATED",
        row.code,
        f"新建 Runbook《{row.name}》模式={row.mode}，共 {len(steps)} 个有序步骤",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_runbook(row)}


@router.get("/runbooks/{runbook_id}")
def get_runbook(
    runbook_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_runbook(_get_runbook_or_404(db, runbook_id))}


@router.put("/runbooks/{runbook_id}")
def update_runbook(
    runbook_id: int,
    payload: RunbookUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_runbook_or_404(db, runbook_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        new_code = data.pop("code").strip()
        conflict = (
            db.query(DrRunbook).filter(DrRunbook.code == new_code, DrRunbook.id != row.id).first()
        )
        if conflict is not None:
            raise HTTPException(status_code=409, detail=f"编码 {new_code} 已存在")
        row.code = new_code
    if "name" in data and data["name"] is not None:
        row.name = _require_text(str(data.pop("name")), "Runbook 名称")[:160]
    else:
        data.pop("name", None)
    if "target_id" in data:
        target_id = data.pop("target_id")
        if target_id is not None:
            _get_target_or_404(db, int(target_id))
        row.target_id = target_id
    if "mode" in data and data["mode"] is not None:
        row.mode = _normalize_runbook_mode(str(data.pop("mode")))
    else:
        data.pop("mode", None)
    if "steps" in data and data["steps"] is not None:
        raw_steps = payload.steps or []
        row.steps_json = json.dumps(_normalize_steps(raw_steps), ensure_ascii=False)
    data.pop("steps", None)
    if "version" in data and data["version"] is not None:
        row.version = str(data.pop("version")).strip()[:32] or "1.0"
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    now = utc_now()
    row.updated_at = now
    db.flush()
    steps_count = len(loads_json(row.steps_json, []))
    _audit(
        db,
        user,
        request,
        "DR_RUNBOOK_UPDATED",
        row.code,
        f"更新 Runbook《{row.name}》模式={row.mode}，共 {steps_count} 个步骤",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_runbook(row)}


@router.delete("/runbooks/{runbook_id}")
def delete_runbook(
    runbook_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_runbook_or_404(db, runbook_id)
    if db.query(DrDrillExecution).filter(DrDrillExecution.runbook_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该 Runbook 已被演练执行引用，禁止删除")
    code = row.code
    name = row.name
    db.delete(row)
    db.flush()
    _audit(db, user, request, "DR_RUNBOOK_DELETED", code, f"删除 Runbook《{name}》")
    db.commit()
    return {"ok": True}
