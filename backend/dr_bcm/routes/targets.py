"""DR target routes for the DR/BCM router."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget
from backend.dr_bcm.routes.common import (
    _audit,
    _finite,
    _get_target_or_404,
    _normalize_tier,
    _require_text,
    _resolve_code,
)
from backend.dr_bcm.routes.schemas import TargetCreate, TargetUpdate
from backend.dr_bcm.service import (
    serialize_target,
)
from backend.models.models import User

router = APIRouter()


# ---------------------------------------------------------------------------
# DR targets CRUD
# ---------------------------------------------------------------------------


@router.get("/targets")
def list_targets(
    tier: Optional[str] = Query(None, max_length=8),
    application: Optional[str] = Query(None, max_length=128),
    last_drill_status: Optional[str] = Query(None, max_length=24),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrSystemTarget)
    if tier:
        query = query.filter(DrSystemTarget.system_tier == _normalize_tier(tier))
    if application and application.strip():
        query = query.filter(DrSystemTarget.application == application.strip())
    if last_drill_status:
        query = query.filter(DrSystemTarget.last_drill_status == last_drill_status.strip().lower())
    rows = query.order_by(DrSystemTarget.id.asc()).all()
    return {"items": [serialize_target(r) for r in rows], "total": len(rows)}


@router.post("/targets", status_code=status.HTTP_201_CREATED)
def create_target(
    payload: TargetCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    code = _resolve_code(db, DrSystemTarget, payload.code, "DRT")
    application = _require_text(payload.application, "应用标识")
    tier = _normalize_tier(payload.system_tier)
    rto = _finite(payload.rto_seconds, "RTO")
    rpo = _finite(payload.rpo_seconds, "RPO")
    assert rto is not None and rpo is not None
    now = utc_now()
    row = DrSystemTarget(
        code=code,
        application=application[:128],
        application_name=(payload.application_name or "").strip()[:160],
        system_tier=tier,
        rto_seconds=rto,
        rpo_seconds=rpo,
        owner=(payload.owner or "").strip()[:128],
        primary_datacenter=(payload.primary_datacenter or "").strip()[:128],
        standby_datacenter=(payload.standby_datacenter or "").strip()[:128],
        primary_cluster=(payload.primary_cluster or "").strip()[:128],
        standby_cluster=(payload.standby_cluster or "").strip()[:128],
        topology_json=json.dumps(payload.topology, ensure_ascii=False, default=str)[:16000],
        description=(payload.description or "").strip(),
        last_drill_status="untested",
        last_drill_passed=None,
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
        "DR_TARGET_CREATED",
        row.code,
        f"新建灾备目标 {row.application}（等级 {row.system_tier}），RTO<={row.rto_seconds}s，RPO<={row.rpo_seconds}s",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_target(row)}


@router.get("/targets/{target_id}")
def get_target(
    target_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_target(_get_target_or_404(db, target_id))}


@router.put("/targets/{target_id}")
def update_target(
    target_id: int,
    payload: TargetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_target_or_404(db, target_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        new_code = data.pop("code").strip()
        conflict = (
            db.query(DrSystemTarget)
            .filter(DrSystemTarget.code == new_code, DrSystemTarget.id != row.id)
            .first()
        )
        if conflict is not None:
            raise HTTPException(status_code=409, detail=f"编码 {new_code} 已存在")
        row.code = new_code
    if "application" in data and data["application"] is not None:
        row.application = _require_text(str(data.pop("application")), "应用标识")[:128]
    else:
        data.pop("application", None)
    if "system_tier" in data and data["system_tier"] is not None:
        row.system_tier = _normalize_tier(str(data.pop("system_tier")))
    else:
        data.pop("system_tier", None)
    for metric_key in ("rto_seconds", "rpo_seconds"):
        if metric_key in data and data[metric_key] is not None:
            value = _finite(float(data.pop(metric_key)), metric_key.upper())
            assert value is not None
            setattr(row, metric_key, value)
        else:
            data.pop(metric_key, None)
    if "topology" in data and data["topology"] is not None:
        row.topology_json = json.dumps(data.pop("topology"), ensure_ascii=False, default=str)[:16000]
    else:
        data.pop("topology", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    now = utc_now()
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_TARGET_UPDATED",
        row.code,
        f"更新灾备目标 {row.application}：等级={row.system_tier}，RTO<={row.rto_seconds}s，RPO<={row.rpo_seconds}s",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_target(row)}


@router.delete("/targets/{target_id}")
def delete_target(
    target_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_target_or_404(db, target_id)
    if db.query(DrRunbook).filter(DrRunbook.target_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该灾备目标存在关联 Runbook，禁止删除")
    if db.query(DrDrillExecution).filter(DrDrillExecution.target_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该灾备目标存在关联演练记录，禁止删除")
    code = row.code
    application = row.application
    db.delete(row)
    db.flush()
    _audit(db, user, request, "DR_TARGET_DELETED", code, f"删除灾备目标 {application}")
    db.commit()
    return {"ok": True}
