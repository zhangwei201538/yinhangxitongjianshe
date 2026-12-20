"""Switchover, verification, rollback, abort and archive routes for the DR/BCM router."""

from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.models import DrSystemTarget
from backend.dr_bcm.routes.common import (
    _audit,
    _finite,
    _get_execution_or_404,
    _hook_context,
    _transition_or_409,
)
from backend.dr_bcm.routes.schemas import (
    AbortIn,
    ArchiveIn,
    RollbackIn,
    SwitchIn,
    VerifyIn,
)
from backend.dr_bcm.service import (
    TERMINAL_STATUSES,
    can_transition,
    evaluate_hook,
    evaluate_rto_rpo,
    loads_json,
    refresh_target_last_drill,
    serialize_execution,
)
from backend.models.models import User

router = APIRouter()


@router.post("/executions/{execution_id}/switch")
@router.post("/drills/{execution_id}/switch", include_in_schema=False)
def switch_execution(
    execution_id: int,
    request: Request,
    payload: Optional[SwitchIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    _transition_or_409(row, "switched", "执行切换")
    body = payload or SwitchIn.model_construct()
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    unfinished = [item for item in steps if item.get("status") != "passed"]
    if unfinished:
        first = unfinished[0]
        raise HTTPException(
            status_code=409,
            detail=(
                f"仍有 {len(unfinished)} 个 Runbook 步骤未通过（首个：步骤 {first.get('step_no', '?')} "
                f"《{first.get('name', '')}》状态 {first.get('status', 'pending')}），无法切换"
            ),
        )
    now = utc_now()
    if body.actual_rto_seconds is not None:
        actual_rto = _finite(body.actual_rto_seconds, "实际 RTO")
    else:
        started = row.started_at or row.created_at or now
        actual_rto = round(max(0.0, (now - started).total_seconds()), 3)
    assert actual_rto is not None
    actual_rpo = (
        _finite(body.actual_rpo_seconds, "实际 RPO")
        if body.actual_rpo_seconds is not None
        else row.actual_rpo_seconds
    )
    evaluation = evaluate_rto_rpo(
        actual_rto, actual_rpo, row.target_rto_seconds, row.target_rpo_seconds
    )
    row.actual_rto_seconds = actual_rto
    row.actual_rpo_seconds = actual_rpo
    row.rto_met = evaluation["rto_met"]
    row.rpo_met = evaluation["rpo_met"]
    row.overall_passed = None
    row.switched_at = now
    row.status = "switched"
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_SWITCHED",
        row.code,
        (
            f"演练切流完成 running → switched：actual_rto={actual_rto}s/target={row.target_rto_seconds}s，"
            f"actual_rpo={actual_rpo}s/target={row.target_rpo_seconds}s，备注={body.note.strip()}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/verify")
@router.post("/drills/{execution_id}/verify", include_in_schema=False)
def verify_execution(
    execution_id: int,
    request: Request,
    payload: Optional[VerifyIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"switched", "verifying"}:
        raise HTTPException(
            status_code=409, detail=f"当前状态 {row.status} 不可执行校验（需 switched 或 verifying）"
        )
    body = payload or VerifyIn.model_construct()
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    if body.actual_rto_seconds is not None:
        row.actual_rto_seconds = _finite(body.actual_rto_seconds, "实际 RTO")
    if body.actual_rpo_seconds is not None:
        row.actual_rpo_seconds = _finite(body.actual_rpo_seconds, "实际 RPO")
    if row.status == "switched":
        _transition_or_409(row, "verifying", "进入校验")
        row.status = "verifying"
        row.verifying_at = now
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    evaluation = evaluate_rto_rpo(
        row.actual_rto_seconds, row.actual_rpo_seconds, row.target_rto_seconds, row.target_rpo_seconds
    )
    row.rto_met = evaluation["rto_met"]
    row.rpo_met = evaluation["rpo_met"]
    blockers: list[str] = []
    for item in steps:
        if item.get("status") != "passed":
            blockers.append(f"步骤 {item.get('step_no', '?')} 未通过（当前 {item.get('status', 'pending')}）")
    for fault in faults:
        if fault.get("status") != "recovered":
            blockers.append(f"故障注入 #{fault.get('id', '?')}（{fault.get('fault_type', '')}）尚未恢复")
    if row.actual_rto_seconds is None:
        blockers.append("缺少实际 RTO 测量值 actual_rto_seconds")
    if row.actual_rpo_seconds is None:
        blockers.append("缺少实际 RPO 测量值 actual_rpo_seconds")
    checks: list[dict[str, Any]] = []
    for index, item in enumerate(steps):
        hook = str(item.get("auto_check_hook") or "")
        if not hook:
            continue
        result = evaluate_hook(
            hook,
            _hook_context(
                row,
                steps=steps,
                manual_confirmed=(item.get("status") == "passed"),
                checked_at=now_iso,
            ),
        )
        result["checked_by"] = user.username
        result["step_no"] = item.get("step_no", index + 1)
        checks.append(result)
        steps[index] = {**item, "check_result": result}
    checks_passed = all(check.get("status") == "passed" for check in checks) if checks else True
    hard_gates_passed = not blockers
    overall: Optional[bool] = None
    if hard_gates_passed:
        overall = bool(evaluation["metrics_met"] and checks_passed)
    run_record = {
        "checked_at": now_iso,
        "checked_by": user.username,
        "hard_gates_passed": hard_gates_passed,
        "blockers": blockers,
        "checks": checks,
        "checks_passed": checks_passed,
        "rto_met": evaluation["rto_met"],
        "rpo_met": evaluation["rpo_met"],
        "metrics_met": evaluation["metrics_met"],
        "overall_passed": overall,
        "note": body.note.strip(),
    }
    history: list[dict[str, Any]] = loads_json(row.check_results_json, [])
    history.append(run_record)
    row.check_results_json = json.dumps(history, ensure_ascii=False)
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now

    if not hard_gates_passed:
        row.status = "verifying"
        row.overall_passed = None
        if row.verifying_at is None:
            row.verifying_at = now
        db.flush()
        _audit(
            db,
            user,
            request,
            "DR_DRILL_VERIFY_BLOCKED",
            row.code,
            f"演练校验未完成（保持 verifying）：{'；'.join(blockers)}",
            status="failed",
        )
        db.commit()
        db.refresh(row)
        return {
            "item": serialize_execution(row),
            "verification": run_record,
            "completed": False,
        }

    _transition_or_409(row, "completed", "完成校验")
    row.status = "completed"
    row.overall_passed = overall
    row.finished_at = now
    row.conclusion = "passed" if overall else "failed"
    row.conclusion_note = body.note.strip() or (
        f"RTO 实测 {row.actual_rto_seconds}s / 目标 {row.target_rto_seconds}s；"
        f"RPO 实测 {row.actual_rpo_seconds}s / 目标 {row.target_rpo_seconds}s；"
        f"自动检查{'全部通过' if checks_passed else '存在未通过或未配置项'}"
    )[:4000]
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_COMPLETED",
        row.code,
        (
            f"演练校验完成 verifying → completed：overall_passed={overall}，conclusion={row.conclusion}，"
            f"actual_rto={row.actual_rto_seconds}s/target={row.target_rto_seconds}s（met={row.rto_met}），"
            f"actual_rpo={row.actual_rpo_seconds}s/target={row.target_rpo_seconds}s（met={row.rpo_met}），"
            f"checks_passed={checks_passed}，备注={body.note.strip()}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "verification": run_record, "completed": True}


@router.post("/executions/{execution_id}/rollback")
@router.post("/drills/{execution_id}/rollback", include_in_schema=False)
def rollback_execution(
    execution_id: int,
    request: Request,
    payload: Optional[RollbackIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可一键回切（仅 switched / verifying 可回切）",
        )
    _transition_or_409(row, "rolled_back", "一键回切")
    body = payload or RollbackIn.model_construct()
    reason = body.reason.strip()
    now = utc_now()
    row.status = "rolled_back"
    row.overall_passed = False
    row.conclusion = "rolled_back"
    row.conclusion_note = reason[:4000] or "已执行一键回切"
    row.finished_at = now
    row.updated_at = now
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ROLLBACK",
        row.code,
        f"一键回切完成 → rolled_back：{row.application_snapshot}，原因={reason}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/abort")
@router.post("/drills/{execution_id}/abort", include_in_schema=False)
def abort_execution(
    execution_id: int,
    request: Request,
    payload: Optional[AbortIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if not can_transition(row.status, "aborted"):
        raise HTTPException(
            status_code=409, detail=f"非法状态转换：中止演练不允许 {row.status} → aborted"
        )
    body = payload or AbortIn.model_construct()
    reason = body.reason.strip()
    now = utc_now()
    row.status = "aborted"
    row.overall_passed = None
    row.conclusion = "aborted"
    row.conclusion_note = reason[:4000] or "演练已中止"
    row.finished_at = now
    row.updated_at = now
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ABORTED",
        row.code,
        f"演练中止 → aborted：{row.application_snapshot}，原因={reason}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/archive")
@router.post("/drills/{execution_id}/archive", include_in_schema=False)
def archive_execution(
    execution_id: int,
    request: Request,
    payload: Optional[ArchiveIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409, detail=f"演练尚未结束（当前 {row.status}），无法归档结论"
        )
    if row.archived:
        return {"item": serialize_execution(row), "archived": True, "already_archived": True}
    body = payload or ArchiveIn.model_construct()
    summary = body.summary.strip()[:8000]
    now = utc_now()
    row.archived = True
    row.archived_at = now
    row.archived_by = user.username
    if summary:
        row.archive_summary = summary
    elif not row.archive_summary:
        row.archive_summary = (row.conclusion_note or row.conclusion or row.status)[:8000]
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ARCHIVED",
        row.code,
        (
            f"归档演练结论：{row.code} status={row.status}，conclusion={row.conclusion}，"
            f"overall_passed={row.overall_passed}，"
            f"RTO={row.actual_rto_seconds}/{row.target_rto_seconds}s，"
            f"RPO={row.actual_rpo_seconds}/{row.target_rpo_seconds}s，摘要={summary}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "archived": True, "already_archived": False}
