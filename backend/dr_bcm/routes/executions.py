"""Drill execution creation, read, start and step routes for the DR/BCM router."""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import VALID_ROLES, get_current_user, require_operator, resolve_download_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.models import DrDrillExecution
from backend.dr_bcm.routes.common import (
    _audit,
    _finite,
    _generate_code,
    _get_execution_or_404,
    _get_runbook_or_404,
    _get_target_or_404,
    _hook_context,
    _normalize_execution_mode,
    _resolve_code,
    _transition_or_409,
)
from backend.dr_bcm.routes.schemas import (
    ActionNote,
    ExecutionCreate,
    StepAdvanceIn,
    _build_fault,
)
from backend.dr_bcm.service import (
    EXECUTION_STATUSES,
    build_execution_evidence,
    evaluate_hook,
    initial_step_logs,
    loads_json,
    serialize_execution,
)
from backend.models.models import User

router = APIRouter()


# ---------------------------------------------------------------------------
# Drill executions: create / read
# ---------------------------------------------------------------------------


@router.get("/executions")
@router.get("/drills", include_in_schema=False)
def list_executions(
    status_filter: Optional[str] = Query(None, alias="status", max_length=24),
    target_id: Optional[int] = Query(None, ge=1),
    runbook_id: Optional[int] = Query(None, ge=1),
    archived: Optional[bool] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrDrillExecution)
    if status_filter:
        key = status_filter.strip().lower()
        if key not in EXECUTION_STATUSES:
            raise HTTPException(status_code=400, detail="演练状态过滤值非法")
        query = query.filter(DrDrillExecution.status == key)
    if target_id is not None:
        query = query.filter(DrDrillExecution.target_id == target_id)
    if runbook_id is not None:
        query = query.filter(DrDrillExecution.runbook_id == runbook_id)
    if archived is not None:
        query = query.filter(DrDrillExecution.archived == archived)
    rows = query.order_by(DrDrillExecution.id.desc()).limit(limit).all()
    return {"items": [serialize_execution(r) for r in rows], "total": len(rows)}


@router.post("/executions", status_code=status.HTTP_201_CREATED)
@router.post("/drills", status_code=status.HTTP_201_CREATED, include_in_schema=False)
def create_execution(
    payload: ExecutionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    target = _get_target_or_404(db, payload.target_id)
    runbook = _get_runbook_or_404(db, payload.runbook_id)
    if runbook.target_id is not None and runbook.target_id != target.id:
        raise HTTPException(status_code=409, detail="所选 Runbook 未绑定该灾备目标")
    if payload.code is None or not payload.code.strip():
        code = _generate_code(db, DrDrillExecution, "DRE", date_stamp=True)
    else:
        code = _resolve_code(db, DrDrillExecution, payload.code, "DRE")
    mode = _normalize_execution_mode(payload.mode)
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    snapshot_steps: list[dict[str, Any]] = loads_json(runbook.steps_json, [])
    runbook_snapshot = {
        "id": runbook.id,
        "code": runbook.code,
        "name": runbook.name,
        "version": runbook.version or "",
        "mode": runbook.mode,
        "steps": snapshot_steps,
    }
    faults = [
        _build_fault(index, fault, username=str(user.username), now_iso=now_iso)
        for index, fault in enumerate(payload.fault_injections, start=1)
    ]
    name = payload.name.strip()[:200] or f"{target.application} 灾备演练 {now:%Y-%m-%d}"
    row = DrDrillExecution(
        code=code,
        name=name,
        target_id=target.id,
        runbook_id=runbook.id,
        mode=mode,
        status="planned",
        target_code_snapshot=target.code,
        application_snapshot=target.application,
        application_name_snapshot=target.application_name or "",
        system_tier_snapshot=target.system_tier,
        target_rto_seconds=float(target.rto_seconds),
        target_rpo_seconds=float(target.rpo_seconds),
        runbook_snapshot_json=json.dumps(runbook_snapshot, ensure_ascii=False),
        step_logs_json=json.dumps(initial_step_logs(snapshot_steps), ensure_ascii=False),
        fault_injections_json=json.dumps(faults, ensure_ascii=False),
        check_results_json="[]",
        notes=(payload.notes or "").strip(),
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
        "DR_DRILL_CREATED",
        row.code,
        (
            f"发起灾备演练计划：目标={target.application}（等级 {target.system_tier}），"
            f"Runbook={runbook.code}/{runbook.version}，模式={mode}，"
            f"RTO目标={row.target_rto_seconds}s，RPO目标={row.target_rpo_seconds}s"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.get("/executions/{execution_id}")
@router.get("/drills/{execution_id}", include_in_schema=False)
def get_execution(
    execution_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_execution(_get_execution_or_404(db, execution_id))}


@router.get("/executions/{execution_id}/report")
@router.get("/drills/{execution_id}/report", include_in_schema=False)
def get_execution_report(
    execution_id: int,
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    row = _get_execution_or_404(db, execution_id)
    return {"item": build_execution_evidence(row)}


# ---------------------------------------------------------------------------
# Drill workflow: start / steps / faults / switch / verify / rollback / abort
# ---------------------------------------------------------------------------


@router.post("/executions/{execution_id}/start")
@router.post("/drills/{execution_id}/start", include_in_schema=False)
def start_execution(
    execution_id: int,
    request: Request,
    payload: Optional[ActionNote] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    _transition_or_409(row, "running", "开始演练")
    now = utc_now()
    row.status = "running"
    row.started_by = user.username
    row.started_at = now
    row.updated_at = now
    if payload is not None and payload.note.strip():
        row.notes = (row.notes + "\n" + payload.note.strip()).strip()[-8000:]
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STARTED",
        row.code,
        f"演练开始：{row.application_snapshot}（等级 {row.system_tier_snapshot}），planned → running",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/steps/{step_index}/advance")
@router.post("/drills/{execution_id}/steps/{step_index}/advance", include_in_schema=False)
def advance_step(
    execution_id: int,
    request: Request,
    step_index: int = Path(..., ge=1),
    payload: Optional[StepAdvanceIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status != "running":
        raise HTTPException(
            status_code=409, detail=f"当前状态 {row.status} 不可推进步骤（仅 running 可推进）"
        )
    body = payload or StepAdvanceIn.model_construct()
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    if step_index < 1 or step_index > len(steps):
        raise HTTPException(status_code=404, detail=f"演练步骤 {step_index} 不存在")
    step = steps[step_index - 1]
    if step.get("status") == "passed":
        raise HTTPException(status_code=409, detail=f"步骤 {step_index} 已通过，不可重复执行")
    next_unfinished = next(
        (idx for idx, item in enumerate(steps, start=1) if item.get("status") != "passed"), None
    )
    if next_unfinished != step_index:
        raise HTTPException(
            status_code=409, detail=f"须按顺序推进步骤，请先执行步骤 {next_unfinished}"
        )
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    note = body.note.strip()[:2000]
    actual_seconds = _finite(body.actual_seconds, "步骤实际耗时")
    hook = str(step.get("auto_check_hook") or "")
    tentative_status = "passed" if body.passed else "failed"
    trial_step = {**step, "status": tentative_status}
    trial_steps = list(steps)
    trial_steps[step_index - 1] = trial_step
    check_result: Optional[dict[str, Any]] = None
    if hook:
        check_result = evaluate_hook(
            hook,
            _hook_context(row, steps=trial_steps, manual_confirmed=body.passed, checked_at=now_iso),
        )
        check_result["checked_by"] = user.username
        check_result["step_no"] = step_index
        if body.passed and check_result["status"] == "failed":
            tentative_status = "failed"
    attempts: list[dict[str, Any]] = list(step.get("attempts") or [])
    attempt = {
        "attempt": len(attempts) + 1,
        "executed_by": user.username,
        "executed_role": user.role,
        "passed": tentative_status == "passed",
        "note": note,
        "actual_seconds": actual_seconds,
        "recorded_at": now_iso,
        "check_result": check_result,
    }
    updated = {
        **step,
        "status": tentative_status,
        "executed_by": user.username,
        "executed_role": user.role,
        "started_at": step.get("started_at") or now_iso,
        "finished_at": now_iso,
        "duration_seconds": actual_seconds,
        "note": note,
        "check_result": check_result if check_result is not None else step.get("check_result"),
        "attempts": [*attempts, attempt],
    }
    steps[step_index - 1] = updated
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    hook_detail = f"，自动检查={check_result['status']}" if check_result is not None else ""
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STEP_ADVANCED",
        row.code,
        (
            f"步骤 {step_index}《{updated['name']}》推进结果={tentative_status}，"
            f"执行人={user.username}（角色 {user.role}，要求 {updated.get('executor_role') or '-'}）"
            f"{hook_detail}，实际耗时={actual_seconds}s，备注={note}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "step": updated, "check": check_result}


@router.post("/executions/{execution_id}/steps/{step_index}/check")
@router.post("/drills/{execution_id}/steps/{step_index}/check", include_in_schema=False)
def check_step(
    execution_id: int,
    request: Request,
    step_index: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可执行步骤自动校验（需 running / switched / verifying）",
        )
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    if step_index < 1 or step_index > len(steps):
        raise HTTPException(status_code=404, detail=f"演练步骤 {step_index} 不存在")
    step = steps[step_index - 1]
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    hook = str(step.get("auto_check_hook") or "")
    result = evaluate_hook(
        hook,
        _hook_context(
            row,
            steps=steps,
            manual_confirmed=(step.get("status") == "passed"),
            checked_at=now_iso,
        ),
    )
    result["checked_by"] = user.username
    result["step_no"] = step_index
    updated = {**step, "check_result": result}
    steps[step_index - 1] = updated
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STEP_CHECKED",
        row.code,
        f"步骤 {step_index} 自动校验 hook={hook or '-'}，结果={result['status']}：{result['detail']}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "step": updated, "check": result}
