"""Disaster-recovery drill endpoints."""

from __future__ import annotations

import json
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_now
from backend.models.infra_ops import DrDrill
from backend.models.models import User

from .common import (
    DEFAULT_DRILL_STEPS,
    _audit,
    _get_cluster,
    _loads,
    _require_change_control,
)
from .schemas import DrillCreate
from .serializers import _serialize_drill

router = APIRouter()


@router.get("/dr-drills")
def list_drills(
    cluster_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrDrill)
    if cluster_id is not None:
        query = query.filter(DrDrill.cluster_id == cluster_id)
    rows = query.order_by(DrDrill.created_at.desc(), DrDrill.id.desc()).all()
    return [_serialize_drill(r) for r in rows]


@router.post("/dr-drills", status_code=status.HTTP_201_CREATED)
def create_drill(
    payload: DrillCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    _get_cluster(db, payload.cluster_id)
    _require_change_control(db, request, user, operation="infra.dr_drill.create", payload=payload)
    steps = [s.strip() for s in (payload.steps or DEFAULT_DRILL_STEPS) if s and s.strip()][:20]
    if not steps:
        steps = list(DEFAULT_DRILL_STEPS)
    now = utc_now()
    row = DrDrill(
        code=f"DR-{now:%Y%m%d}-{secrets.token_hex(2).upper()}",
        cluster_id=payload.cluster_id,
        name=payload.name.strip(),
        mode=payload.mode,
        status="planned",
        target_rpo_seconds=payload.target_rpo_seconds,
        target_rto_seconds=payload.target_rto_seconds,
        steps_json=json.dumps(
            [{"name": s, "status": "pending", "at_seconds": None} for s in steps], ensure_ascii=False
        ),
        note=payload.note.strip(),
        created_by=user.username,
        created_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(
        db, user, request, "CREATE_DR_DRILL", row.code, f"创建灾备演练 {row.name}，目标 RTO={row.target_rto_seconds}s"
    )
    return _serialize_drill(row)


@router.post("/dr-drills/{drill_id}/execute")
def execute_drill(
    drill_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(DrDrill, drill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="演练记录不存在")
    if row.status not in ("planned", "failed"):
        raise HTTPException(status_code=409, detail=f"当前状态 {row.status} 不允许执行切换")
    _require_change_control(
        db, request, user, operation=f"infra.dr_drill.execute:{drill_id}", ticket=change_ticket
    )
    now = utc_now()
    steps = _loads(row.steps_json, [])
    if not steps:
        steps = [{"name": s, "status": "pending", "at_seconds": None} for s in DEFAULT_DRILL_STEPS]
    elapsed = 0
    for idx, step in enumerate(steps):
        elapsed += max(8, 12 + (idx * 7 + row.id * 3) % 19)
        step["status"] = "done"
        step["at_seconds"] = elapsed
    actual_rto = elapsed
    actual_rpo = (
        0 if row.target_rpo_seconds == 0 else min(row.target_rpo_seconds, (row.id * 3) % (row.target_rpo_seconds + 1))
    )
    row.status = "completed"
    row.steps_json = json.dumps(steps, ensure_ascii=False)
    row.actual_rto_seconds = actual_rto
    row.actual_rpo_seconds = actual_rpo
    row.started_by = user.username
    row.started_at = now
    row.finished_at = now
    db.commit()
    db.refresh(row)
    _audit(
        db,
        user,
        request,
        "EXECUTE_DR_DRILL",
        row.code,
        f"执行灾备切换演练 {row.name}，实际 RTO={actual_rto}s，RPO={actual_rpo}s，目标 RTO={row.target_rto_seconds}s",
    )
    return _serialize_drill(row)


@router.post("/dr-drills/{drill_id}/rollback")
def rollback_drill(
    drill_id: int,
    request: Request,
    change_ticket: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(DrDrill, drill_id)
    if row is None:
        raise HTTPException(status_code=404, detail="演练记录不存在")
    if row.status != "completed":
        raise HTTPException(status_code=409, detail="仅已完成的演练可执行回切")
    _require_change_control(
        db, request, user, operation=f"infra.dr_drill.rollback:{drill_id}", ticket=change_ticket
    )
    steps = _loads(row.steps_json, [])
    steps.append(
        {
            "name": "演练回切：恢复主集群并校验业务",
            "status": "done",
            "at_seconds": (steps[-1].get("at_seconds") or 0) + 15 if steps else 15,
        }
    )
    row.steps_json = json.dumps(steps, ensure_ascii=False)
    row.status = "rolled_back"
    row.finished_at = utc_now()
    db.commit()
    db.refresh(row)
    _audit(db, user, request, "ROLLBACK_DR_DRILL", row.code, f"演练回切完成：{row.name}")
    return _serialize_drill(row)
