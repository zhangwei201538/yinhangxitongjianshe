from __future__ import annotations

import json
from typing import List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.bank_platform import (
    Application,
    ImageRecord,
    PipelineRun,
    PipelineStepRun,
    VisualPipeline,
)
from backend.models.models import User
from backend.services.executors import build_runtime_context
from backend.services.executors.base import manual_output
from backend.services.pipeline.records import (
    _append_log,
    _fail_run,
    _safe_json_loads,
    load_run_steps,
)
from backend.services.pipeline.support import (
    IMAGE_PRODUCING_STEP_TYPES,
    UNFINISHED_STEP_STATUSES,
    _app_code,
    notify_users,
    run_link_path,
)
from backend.services.release_bundle_service import freeze_release_bundle, run_qa_secondary_diff

# ---- SoD Enforcement (Review Focus #2) -------------------------------------------------------

def enforce_sod_for_qa(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人绝对不可兼任测试签核人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行测试签核（即使拥有全局 admin 或多角色权限）",
        )


def enforce_sod_for_ops(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人与测试签核人均不可兼任生产审批发布人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行生产审批发布"
                "（即使拥有全局 admin 或多角色权限）"
            ),
        )
    if run.qa_signed_by is not None and actor.id == run.qa_signed_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：测试签核人不可对同一发布单执行生产审批发布（即使拥有全局 admin 或多角色权限）",
        )


# ---- Public Service Functions ----------------------------------------------------------------

def create_pipeline_run(
    db: Session,
    *,
    pipeline: VisualPipeline,
    version_ref: str,
    change_summary: str,
    change_doc: str,
    actor: User,
    image_tag: Optional[str] = None,
    git_commit: Optional[str] = None,
    package_media: Optional[List[dict]] = None,
    preprod_image_id: Optional[int] = None,
) -> tuple[PipelineRun, dict]:
    """Put a new run and its step rows on record. Nothing is executed here.

    A pipeline that neither builds nor promotes an image must be given one that already exists in
    preprod (built outside the pipeline); the QA gate then verifies and freezes that artifact.
    """
    ver_norm = (version_ref or "").strip()
    if not ver_norm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="version_ref 不能为空")

    app_obj = db.query(Application).filter(Application.id == pipeline.app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    stages = _safe_json_loads(pipeline.stages_json, [])
    if not stages:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="流水线未配置任何执行阶段")

    step_types = {step.get("step_type") for stage in stages for step in stage.get("steps", [])}
    produces_image = bool(step_types & IMAGE_PRODUCING_STEP_TYPES)
    attached_image: Optional[ImageRecord] = None
    if preprod_image_id is not None:
        if produces_image:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="该流水线会自行构建或晋级镜像，运行以它自己的镜像为准，触发时不可指定 preprod_image_id",
            )
        attached_image = db.query(ImageRecord).filter(
            ImageRecord.id == preprod_image_id,
            ImageRecord.app_id == pipeline.app_id,
            ImageRecord.env == "preprod",
        ).first()
        if attached_image is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="preprod_image_id 必须是本应用已登记在准生产 (preprod) 的镜像记录",
            )
    elif not produces_image and (pipeline.execution_mode or "simulation") == "live":
        # A real deployment has nothing to deploy otherwise; refuse now instead of at the gate.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该流水线没有构建或晋级镜像的步骤，触发真实执行时必须指定 preprod_image_id",
        )

    now = utc_now()
    run = PipelineRun(
        pipeline_id=pipeline.id,
        app_id=pipeline.app_id,
        version_ref=ver_norm,
        change_summary=(change_summary or "").strip(),
        change_doc=change_doc or "",
        status="running",
        execution_mode=pipeline.execution_mode or "simulation",
        submitted_by=actor.id,
        started_at=now,
        preprod_image_id=attached_image.id if attached_image else None,
    )
    db.add(run)
    db.flush()

    for s_idx, stage in enumerate(stages):
        for st_idx, step_def in enumerate(stage.get("steps", [])):
            step_run = PipelineStepRun(
                run_id=run.id,
                stage_index=s_idx,
                step_index=st_idx,
                step_type=step_def["step_type"],
                step_name=step_def["step_name"],
                status="pending",
                logs="",
                output_json="{}",
            )
            db.add(step_run)
    db.flush()

    ctx = {
        "app_code": app_obj.code,
        "image_name": attached_image.image_name if attached_image else app_obj.code,
        "image_tag": (image_tag or ver_norm).strip(),
        "git_commit": (
            git_commit
            or (attached_image.git_commit if attached_image else None)
            or f"sim-{run.id:04d}"
        ).strip(),
        "image_digest": attached_image.image_digest if attached_image else "",
        "package_media": package_media or [],
    }
    # Nothing has executed yet: the run is on record as ``running`` and the caller hands it to
    # the background executor with ``dispatch_pipeline_run(run.id, actor.id, ctx)``.
    db.commit()
    db.refresh(run)
    return run, ctx


def qa_signoff_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
    change_doc_override: Optional[str] = None,
    package_media_override: Optional[List[dict]] = None,
) -> tuple[PipelineRun, dict]:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_qa(run, actor)

    if run.status != "waiting_qa":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待测试签核 (waiting_qa) 阶段",
        )
    if run.preprod_image_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="发布单缺少准生产 (preprod) 镜像记录，无法执行测试签核与冻结",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = load_run_steps(db, run.id)
    qa_step = next((s for s in steps if s.step_type == "qa_verify_and_freeze" and s.status == "waiting"), None)
    if qa_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待签核的测试门禁步骤")

    ctx = build_runtime_context(run, app_obj, steps)
    effective_doc = change_doc_override if change_doc_override is not None else (run.change_doc or "")
    effective_media = (
        package_media_override
        if package_media_override is not None
        else ctx.get("package_media")
    )

    # 1. Execute QA secondary diff directly against platform variables & CMDB assets
    diff_report = run_qa_secondary_diff(
        db,
        app_id=run.app_id,
        change_doc=effective_doc,
        version_ref=run.version_ref,
        target_env="preprod",
    )
    if diff_report["verdict"] == "BLOCK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="测试文档二次比对结论为 BLOCK（存在参数不一致、缺失或冲突），请修正后再签核",
        )

    # 2. Freeze immutable ReleaseBundle with 3 mandatory sections
    bundle = freeze_release_bundle(
        db,
        app_id=run.app_id,
        version_ref=run.version_ref,
        image_record_id=run.preprod_image_id,
        change_summary=run.change_summary or "",
        change_doc=effective_doc,
        qa_user=actor,
        package_media=effective_media,
    )

    run.bundle_id = bundle.id
    run.qa_signed_by = actor.id
    qa_step.status = "succeeded"
    qa_step.actor_user_id = actor.id
    qa_step.finished_at = utc_now()
    qa_step.logs = (
        (qa_step.logs + "\n" if qa_step.logs else "")
        + f"[QA-SIGNOFF] 测试人 {actor.username} 签核通过，二次比对结论={diff_report['verdict']}\n"
        + f"[QA-SIGNOFF] 已冻结发布包 bundle_id={bundle.id}, bundle_sha256={bundle.bundle_sha256}\n"
        + (f"[QA-SIGNOFF] 签核备注：{comment.strip()}" if comment and comment.strip() else "")
    ).strip()
    qa_step.output_json = json.dumps(
        manual_output(
            {
                "bundle_id": bundle.id,
                "bundle_sha256": bundle.bundle_sha256,
                "qa_diff_verdict": diff_report["verdict"],
                "qa_signed_by": actor.username,
                "comment": (comment or "").strip(),
            }
        ),
        ensure_ascii=False,
    )

    # The gate is done; the rest of the run executes in the background.
    run.status = "running"
    db.commit()
    db.refresh(run)
    return run, ctx


def ops_approve_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
) -> tuple[PipelineRun, dict]:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_ops(run, actor)

    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待运维审批 (waiting_approval) 阶段",
        )
    if run.bundle_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="缺少经测试签核的冻结发布包，禁止运维审批与生产发布",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = load_run_steps(db, run.id)
    ops_step = next((s for s in steps if s.step_type == "ops_approval" and s.status == "waiting"), None)
    if ops_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待审批的运维门禁步骤")

    ctx = build_runtime_context(run, app_obj, steps)
    run.ops_approved_by = actor.id
    ops_step.status = "succeeded"
    ops_step.actor_user_id = actor.id
    ops_step.finished_at = utc_now()
    ops_step.logs = (
        (ops_step.logs + "\n" if ops_step.logs else "")
        + f"[OPS-APPROVE] 运维人 {actor.username} 审批通过（SoD 三权分立校验通过），开始执行生产晋级与部署"
        + (f"\n[OPS-APPROVE] 审批意见：{comment.strip()}" if comment and comment.strip() else "")
    )
    ops_step.output_json = json.dumps(
        manual_output(
            {
                "ops_approved_by": actor.username,
                "bundle_id": run.bundle_id,
                "comment": (comment or "").strip(),
            }
        ),
        ensure_ascii=False,
    )

    # Production promotion and deployment execute in the background.
    run.status = "running"
    db.commit()
    db.refresh(run)
    return run, ctx


def abandon_pipeline_run(db: Session, *, run: PipelineRun, actor_name: str, reason: str) -> None:
    """Fail a run that is on record as ``running`` but could not be handed to the executor."""
    if run.status != "running":
        return
    _fail_run(db, run=run, actor_name=actor_name, app_id=run.app_id, step=None, error_line=f"[ERROR] {reason}")


def _skip_unfinished_steps(steps: List[PipelineStepRun], now) -> None:
    for st in steps:
        if st.status in UNFINISHED_STEP_STATUSES:
            st.status = "skipped"
            st.finished_at = now


def rollback_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    reason: str = "",
) -> PipelineRun:
    if run.status == "rolled_back":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该发布单已处于回滚 (rolled_back) 状态",
        )
    now = utc_now()
    run.status = "rolled_back"
    run.finished_at = now

    # Mark any pending/waiting steps as skipped and annotate rollback log on last active step
    steps = load_run_steps(db, run.id)
    _skip_unfinished_steps(steps, now)
    if steps:
        tail = steps[-1]
        tail.logs = (
            (tail.logs + "\n" if tail.logs else "")
            + f"[ROLLBACK] 运维 {actor.username} 执行回滚，原因：{(reason or '人工触发应急回滚').strip()}"
        )
    db.commit()
    db.refresh(run)
    return run


def cancel_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    reason: str = "",
) -> PipelineRun:
    """Stop a run that is still executing.

    Steps that have not started are skipped. A step in flight is left to finish on its host
    (its effect cannot be undone from here); the run stops after it.
    """
    if run.status != "running":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前发布单状态为 {run.status}，仅进行中 (running) 的发布单可取消",
        )
    now = utc_now()
    run.status = "cancelled"
    run.finished_at = now

    steps = load_run_steps(db, run.id)
    step_in_flight = any(st.status == "running" for st in steps)
    for st in steps:
        if st.status in {"pending", "waiting"}:
            st.status = "skipped"
            st.finished_at = now
    # Note the cancel on a step nobody else is writing to: the engine appends to the step in flight.
    note = f"[CANCEL] {actor.username} 取消运行，原因：{(reason or '').strip() or '未填写'}"
    if step_in_flight:
        note += "；正在执行的步骤结束后停止，其后步骤不再执行"
    target = next((st for st in reversed(steps) if st.status != "running"), None)
    if target is not None:
        _append_log(target, note)
    notify_users(
        db,
        user_ids=[run.submitted_by],
        title=f"发布已取消：{_app_code(db, run.app_id)} {run.version_ref}",
        content=f"{actor.username} 取消了流水线运行 #{run.id}，原因：{(reason or '').strip() or '未填写'}",
        link_path=run_link_path(run.id),
    )
    db.commit()
    db.refresh(run)
    return run
