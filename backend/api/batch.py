import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy.orm import Session, defer

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.redaction import redact_sensitive_text
from backend.core.security import get_current_user, require_operator, role_at_least
from backend.core.time_utils import utc_iso_z, utc_now
from backend.infra_ops.change_control import ChangeControlError, enforce_change_control
from backend.models.models import BatchJob, ServerAsset, User
from backend.schemas.schemas import BatchJobCreate
from backend.services.audit_service import record_audit
from backend.services.batch_service import (
    BatchDispatchError,
    dispatch_batch_job,
    mark_batch_job_failed,
    release_batch_slot,
    reserve_batch_slot,
)
from backend.services.command_guard import assess_command
from backend.services.dual_control import DualControlError, verify_dual_control
from backend.services.prod_gate import ProdGateError, evaluate_prod_gate

router = APIRouter(prefix="/batch", tags=["批量运维与自动化 (Batch Ops)"])


class BatchJobCreateWithChange(BatchJobCreate):
    """Backward-compatible batch request plus an optional CR exemption ticket."""

    change_ticket: Optional[str] = Field(None, max_length=64)
    # Optional connector to AAM's two-person verification; checked only for high-risk commands.
    dual_control_token: Optional[str] = Field(None, max_length=512)


def _serialize_job(job: BatchJob, include_results: bool = False) -> dict:
    data = {
        "id": job.id,
        "name": job.name,
        "execution_type": job.execution_type,
        "command": redact_sensitive_text(job.command),
        "target_asset_ids": json.loads(job.target_asset_ids or "[]"),
        "status": job.status,
        "total_targets": job.total_targets,
        "success_count": job.success_count,
        "failed_count": job.failed_count,
        "operator": job.operator,
        "duration_ms": job.duration_ms,
        "created_at": utc_iso_z(job.created_at),
        "finished_at": utc_iso_z(job.finished_at),
    }
    if include_results:
        data["results"] = [
            {
                "id": r.id,
                "asset_id": r.asset_id,
                "hostname": r.hostname,
                "ip": r.ip,
                "status": r.status,
                "exit_code": r.exit_code,
                "stdout": redact_sensitive_text(r.stdout),
                "stderr": redact_sensitive_text(r.stderr),
                "duration_ms": r.duration_ms,
                "executed_at": utc_iso_z(r.executed_at),
            }
            for r in job.results
        ]
    return data


@router.get("/jobs")
def list_jobs(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    q = db.query(BatchJob).order_by(BatchJob.created_at.desc(), BatchJob.id.desc())
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_job(j, include_results=False) for j in rows], current_page, size, total)
    rows = q.limit(limit).all()
    return [_serialize_job(j, include_results=False) for j in rows]


@router.get("/jobs/{job_id}")
def get_job_detail(
    job_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return _serialize_job(job, include_results=True)


@router.post("/jobs")
def create_and_run_job(
    req: BatchJobCreateWithChange,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    unique_ids = list(dict.fromkeys(req.target_asset_ids))
    assets = (
        db.query(ServerAsset)
        .options(defer(ServerAsset.ssh_password), defer(ServerAsset.ssh_key))
        .filter(ServerAsset.id.in_(unique_ids))
        .all()
    )
    asset_map = {a.id: a for a in assets}
    missing_ids = [aid for aid in unique_ids if aid not in asset_map]
    if missing_ids:
        raise HTTPException(
            status_code=400,
            detail=f"以下目标服务器节点不存在: {missing_ids}",
        )
    assets = [asset_map[aid] for aid in unique_ids]

    # Commands on the control-plane host itself (auth_type=local) are admin-only.
    if any(a.auth_type == "local" for a in assets):
        if not settings.ALLOW_LOCAL_EXEC:
            record_audit(
                db,
                username=current_user.username,
                module="BATCH",
                action="LOCAL_EXEC_DENIED",
                target=f"{len(assets)} 台服务器",
                detail="本机批量执行已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)",
                client_ip=request.client.host if request.client else "127.0.0.1",
                status="failed",
            )
            raise HTTPException(status_code=403, detail="管控节点本机执行已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)")
        if not role_at_least(current_user.role, "admin"):
            record_audit(
                db,
                username=current_user.username,
                module="BATCH",
                action="LOCAL_EXEC_DENIED",
                target=f"{len(assets)} 台服务器",
                detail="在管控节点本机执行命令需要 admin 角色",
                client_ip=request.client.host if request.client else "127.0.0.1",
                status="failed",
            )
            raise HTTPException(status_code=403, detail="在管控节点本机执行命令需要 admin 角色")

    # Command guard: catastrophic commands are refused for everyone; dangerous ones need confirm=true.
    level, reasons = assess_command(req.command)
    stored_command = redact_sensitive_text(req.command)
    if level != "ok":
        ip = request.client.host if request.client else "127.0.0.1"
        why = "；".join(reasons)
        if level == "block":
            record_audit(
                db,
                username=current_user.username,
                module="BATCH",
                action="BATCH_BLOCKED",
                target=f"{len(assets)} 台服务器",
                detail=f"高危命令被拦截 ({why}): {stored_command[:200]}",
                client_ip=ip,
                status="failed",
            )
            raise HTTPException(status_code=400, detail=f"命令被安全策略拦截：{why}")

    ip = request.client.host if request.client else "127.0.0.1"
    try:
        gate = evaluate_prod_gate(
            db,
            username=current_user.username,
            operation="batch.execute",
            change_ticket=req.change_ticket,
            asset_ids=[asset.id for asset in assets],
            target_label=f"batch:{req.name[:80]}:{len(assets)} targets",
            client_ip=ip,
        )
    except ProdGateError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc
    used_ticket: Optional[str] = gate.change_no if gate.evaluated else None
    if not gate.evaluated:
        try:
            used_ticket = enforce_change_control(
                db,
                username=current_user.username,
                client_ip=ip,
                operation="batch.execute",
                scope="batch",
                ticket_no=req.change_ticket,
            )
        except ChangeControlError as exc:
            raise HTTPException(
                status_code=exc.http_status,
                detail={"code": exc.code, "message": exc.message},
            ) from exc

    if level == "confirm" and not req.confirm:
        raise HTTPException(status_code=409, detail=f"需要二次确认：{why}")

    dual_decision: dict = {"skipped": True}
    if level == "confirm":
        try:
            dual_decision = verify_dual_control(
                req.dual_control_token,
                username=current_user.username,
                operation="batch.execute.high_risk",
                target=",".join(a.hostname for a in assets),
            )
        except DualControlError as exc:
            record_audit(
                db,
                username=current_user.username,
                module="BATCH",
                action="BATCH_DUAL_CONTROL_DENIED",
                target=f"{len(assets)} 台服务器",
                detail=f"{exc.code}: {exc}",
                client_ip=ip,
                status="failed",
            )
            raise HTTPException(
                status_code=exc.http_status, detail={"code": exc.code, "message": str(exc)}
            ) from exc

    # Reserve for every runner; Celery releases the local reservation after broker acceptance.
    slot_reserved = False
    if not reserve_batch_slot():
        ip = request.client.host if request.client else "127.0.0.1"
        limit = settings.BATCH_MAX_QUEUED_JOBS
        record_audit(
            db,
            username=current_user.username,
            module="BATCH",
            action="BATCH_REJECTED",
            target=f"{len(assets)} 台服务器",
            detail=f"批量任务队列已满（上限 {limit} 个排队/运行中任务），已拒绝: {req.name}",
            client_ip=ip,
            status="failed",
        )
        raise HTTPException(
            status_code=503,
            detail=f"批量任务队列已满（上限 {limit} 个排队/运行中任务），请稍后重试",
        )
    slot_reserved = True

    job = BatchJob(
        name=req.name,
        execution_type=req.execution_type,
        command=stored_command,
        target_asset_ids=json.dumps([a.id for a in assets]),
        status="pending",
        total_targets=len(assets),
        operator=current_user.username,
        created_at=utc_now(),
    )
    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except Exception:
        db.rollback()
        if slot_reserved:
            release_batch_slot()
        raise

    dual_ticket = str(dual_decision.get("ticket_id") or "")
    dual_note = f"；双人复核={dual_ticket}" if not dual_decision.get("skipped", True) else ""
    try:
        record_audit(
            db,
            username=current_user.username,
            module="BATCH",
            action="BATCH_DISPATCH",
            target=f"Job#{job.id} ({job.name})",
            detail=(
                f"下发 {req.execution_type} 至 {len(assets)} 台服务器"
                f"{'（已二次确认高危命令）' if level == 'confirm' else ''}"
                f"{dual_note}"
                f"{f'；CR={used_ticket}' if used_ticket else ''}: {stored_command[:200]}"
            ),
            client_ip=request.client.host if request.client else "127.0.0.1",
        )
        runner = dispatch_batch_job(job.id, slot_reserved=slot_reserved)
    except BatchDispatchError as exc:
        db.rollback()
        if slot_reserved:
            release_batch_slot()
        mark_batch_job_failed(job.id, f"任务下发失败: {exc}")
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        if slot_reserved:
            release_batch_slot()
        mark_batch_job_failed(job.id, f"任务下发失败: {exc}")
        raise
    out = _serialize_job(job, include_results=False)
    out["runner"] = runner
    return out
