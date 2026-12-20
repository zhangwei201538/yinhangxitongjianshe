"""Fault injection and recovery routes for the DR/BCM router."""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.routes.common import _audit, _get_execution_or_404
from backend.dr_bcm.routes.schemas import (
    FaultInjectionIn,
    FaultRecoverIn,
    _build_fault,
)
from backend.dr_bcm.service import (
    loads_json,
    serialize_execution,
)
from backend.models.models import User

router = APIRouter()


@router.post("/executions/{execution_id}/faults", status_code=status.HTTP_201_CREATED)
@router.post("/drills/{execution_id}/faults", status_code=status.HTTP_201_CREATED, include_in_schema=False)
def inject_fault(
    execution_id: int,
    payload: FaultInjectionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可注入故障（需 running / switched / verifying）",
        )
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    next_id = max([int(item.get("id") or 0) for item in faults] + [0]) + 1
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    record = _build_fault(next_id, payload, username=str(user.username), now_iso=now_iso)
    faults.append(record)
    row.fault_injections_json = json.dumps(faults, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_FAULT_INJECTED",
        row.code,
        (
            f"注入故障 #{next_id}：type={record['fault_type']}，component={record['component'] or '-'}，"
            f"description={record['description']}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "fault": record}


@router.post("/executions/{execution_id}/faults/{fault_id}/recover")
@router.post("/drills/{execution_id}/faults/{fault_id}/recover", include_in_schema=False)
def recover_fault(
    execution_id: int,
    request: Request,
    fault_id: int = Path(..., ge=1),
    payload: Optional[FaultRecoverIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可恢复故障（需 running / switched / verifying）",
        )
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    target_index = next(
        (idx for idx, item in enumerate(faults) if int(item.get("id") or 0) == fault_id), None
    )
    if target_index is None:
        raise HTTPException(status_code=404, detail="故障注入记录不存在")
    fault = faults[target_index]
    if fault.get("status") == "recovered":
        raise HTTPException(status_code=409, detail="该故障注入记录已恢复")
    now = utc_now()
    fault = {
        **fault,
        "status": "recovered",
        "recovered_at": utc_iso_z(now),
        "recovered_by": user.username,
        "recovery_note": (payload.note.strip() if payload is not None else "")[:2000],
    }
    faults[target_index] = fault
    row.fault_injections_json = json.dumps(faults, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_FAULT_RECOVERED",
        row.code,
        f"恢复故障 #{fault_id}：type={fault['fault_type']}，note={fault['recovery_note']}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "fault": fault}
