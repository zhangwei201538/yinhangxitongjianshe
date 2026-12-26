from __future__ import annotations

import json
from typing import TYPE_CHECKING, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.bank_platform import (
    Application,
    PipelineRun,
    PipelineStepRun,
    VisualPipeline,
)
from backend.models.models import User
from backend.services.executors import not_configured_outcome
from backend.services.executors.base import manual_output
from backend.services.pipeline.records import (
    _append_log,
    _fail_step,
    _finish_step,
    _safe_json_loads,
    _stage_step_config_map,
    load_run_steps,
)
from backend.services.pipeline.support import (
    PipelineLeaseUnavailable,
    app_role_member_ids,
    assert_live_lease,
    logger,
    notify_users,
    run_link_path,
)

if TYPE_CHECKING:
    from backend.services.pipeline.runtime import PipelineLeaseGuard

def _execute_single_step(
    db: Session,
    *,
    run: PipelineRun,
    step: PipelineStepRun,
    step_config: dict,
    app_obj: Application,
    actor: User,
    ctx: dict,
    lease_guard: Optional[PipelineLeaseGuard] = None,
) -> None:
    """Run one non-gate step through its executor and record exactly what happened, nothing more.

    Raises when the step fails (after recording it) so the engine can fail the run.
    """
    from backend.services import visual_pipeline_service as facade

    assert_live_lease(run, lease_guard)
    step.status = "running"
    step.actor_user_id = actor.id
    step.started_at = step.started_at or utc_now()
    # Commit before executing: the step is visibly in progress, and no write lock is held while
    # an executor runs, so a cancel can be recorded while the step is still going.
    db.commit()

    mode = run.execution_mode or "simulation"
    executor = facade.get_executor(step.step_type, mode)
    if executor is None:
        # Nothing can run this step here. Say so and fail it; never invent a success.
        outcome = not_configured_outcome(step.step_type, mode)
    else:
        try:
            ctx["_lease_guard"] = lease_guard
            ctx["_pipeline_step"] = step
            outcome = executor(db, run=run, step_config=step_config, app_obj=app_obj, actor=actor, ctx=ctx)
        except PipelineLeaseUnavailable:
            raise
        except HTTPException as exc:
            _fail_step(step, f"[ERROR] {exc.detail}")
            raise
        except Exception as exc:  # noqa: BLE001
            _fail_step(step, f"[ERROR] {exc}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"流水线步骤 {step.step_name} 执行失败: {exc}",
            ) from exc

    assert_live_lease(run, lease_guard)
    step.logs = (step.logs + "\n" if step.logs else "") + outcome.logs
    step.output_json = json.dumps(outcome.output, ensure_ascii=False)
    if outcome.status != "succeeded":
        _finish_step(step, "failed")
        db.commit()
        raise HTTPException(
            status_code=outcome.failure_status,
            detail=outcome.failure_detail or outcome.logs.splitlines()[-1],
        )
    _finish_step(step, "succeeded")
    # One transaction per step: progress and logs are readable as the run goes along.
    db.commit()


def _advance_pipeline_steps(
    db: Session,
    *,
    run: PipelineRun,
    pipeline: VisualPipeline,
    app_obj: Application,
    actor: User,
    ctx: dict,
    lease_guard: Optional[PipelineLeaseGuard] = None,
) -> PipelineRun:
    """Execute the run's remaining steps until a gate, the end, a failure or a stop request."""
    from backend.services import visual_pipeline_service as facade

    stages = _safe_json_loads(pipeline.stages_json, [])
    cfg_map = _stage_step_config_map(stages)
    steps = load_run_steps(db, run.id)

    for step in steps:
        if lease_guard is not None and not lease_guard.is_valid:
            # Fencing: once ownership is lost, never execute another side effect.
            logger.warning("[PIPELINE] 租约已失效，当前 Worker 停止推进 run_id=%s", run.id)
            return run
        # Re-read what another session may have changed: a cancel while a step was executing.
        db.refresh(run)
        if run.status != "running":
            return run
        db.refresh(step)
        if step.status in {"succeeded", "skipped"}:
            continue

        if step.step_type == "qa_verify_and_freeze":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            existing_out = _safe_json_loads(step.output_json, {})
            if ctx.get("package_media") and "pending_package_media" not in existing_out:
                existing_out["pending_package_media"] = ctx["package_media"]
            step.output_json = json.dumps(manual_output(existing_out), ensure_ascii=False)
            _append_log(step, "[GATE] 等待测试角色 (QA) 执行文档二次比对、签核并冻结发布包（强制 SoD）")
            run.status = "waiting_qa"
            notify_users(
                db,
                user_ids=app_role_member_ids(db, run.app_id, "qa", exclude={run.submitted_by}),
                title=f"发布单待测试签核：{app_obj.code} {run.version_ref}",
                content=f"流水线运行 #{run.id} 已通过前置步骤，等待测试签核并冻结发布包",
                link_path=run_link_path(run.id),
            )
            db.commit()
            db.refresh(run)
            return run

        if step.step_type == "ops_approval":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            step.output_json = json.dumps(manual_output(_safe_json_loads(step.output_json, {})), ensure_ascii=False)
            _append_log(step, "[GATE] 等待运维角色 (Ops) 审批冻结发布包并触发生产部署（强制 SoD）")
            run.status = "waiting_approval"
            notify_users(
                db,
                user_ids=app_role_member_ids(
                    db, run.app_id, "ops", exclude={run.submitted_by, run.qa_signed_by}
                ),
                title=f"发布单待运维审批：{app_obj.code} {run.version_ref}",
                content=f"流水线运行 #{run.id} 已完成测试签核并冻结发布包，等待运维审批后执行生产部署",
                link_path=run_link_path(run.id),
            )
            db.commit()
            db.refresh(run)
            return run

        if lease_guard is not None and not lease_guard.is_valid:
            logger.warning("[PIPELINE] 租约在步骤执行前失效，当前 Worker 停止推进 run_id=%s", run.id)
            return run
        step_cfg = cfg_map.get((step.stage_index, step.step_index), {})
        try:
            facade._execute_single_step(
                db,
                run=run,
                step=step,
                step_config=step_cfg,
                app_obj=app_obj,
                actor=actor,
                ctx=ctx,
                lease_guard=lease_guard,
            )
        except PipelineLeaseUnavailable:
            _append_log(step, "[PAUSED] 共享 Redis 租约不可用；运行保持可恢复，未推进后续副作用")
            notify_users(
                db,
                user_ids=[run.submitted_by],
                title=f"流水线等待恢复：运行 #{run.id}",
                content="执行租约不可用；运行保持进行中，将从首个未完成项恢复。",
                link_path=run_link_path(run.id),
            )
            db.commit()
            return run
        except HTTPException as exc:
            facade._fail_run(
                db, run=run, actor_name=actor.username, app_id=run.app_id, step=step, error_line=f"[ERROR] {exc.detail}"
            )
            raise
        except Exception as exc:  # noqa: BLE001
            facade._fail_run(
                db,
                run=run,
                actor_name=actor.username,
                app_id=run.app_id,
                step=step,
                error_line=f"[ERROR] {exc}",
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"流水线步骤 {step.step_name} 执行失败: {exc}",
            ) from exc

    db.refresh(run)
    if lease_guard is not None and not lease_guard.is_valid:
        logger.warning("[PIPELINE] 租约在终态提交前失效，由新 owner 接管 run_id=%s", run.id)
        return run
    if run.status != "running":
        # Stopped after its last step finished; the recorded state stands.
        return run
    run.status = "succeeded"
    run.finished_at = utc_now()
    notify_users(
        db,
        user_ids=[run.submitted_by],
        title=f"发布完成：{app_obj.code} {run.version_ref}",
        content=f"流水线运行 #{run.id} 已成功完成，可在运行详情查看步骤结果与发布包",
        link_path=run_link_path(run.id),
    )
    db.commit()
    db.refresh(run)
    return run
