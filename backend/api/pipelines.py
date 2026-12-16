import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.permissions import assert_app_role, get_user_authorized_app_ids
from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, PipelineRun, VisualPipeline
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.visual_pipeline_service import (
    ROLLBACKABLE_RUN_STATUSES,
    VALID_EXECUTION_MODES,
    enforce_sod_for_ops,
    enforce_sod_for_qa,
    list_pipeline_templates,
    ops_approve_pipeline_run,
    qa_signoff_pipeline_run,
    resolve_stages_from_input,
    rollback_pipeline_run,
    serialize_pipeline,
    serialize_pipeline_run,
    trigger_pipeline_run,
    validate_and_normalize_stages,
)

router = APIRouter(prefix="/pipelines", tags=["可视化流水线与发布执行引擎 (Visual Pipelines)"])


# ---- Schemas ---------------------------------------------------------------------------------

class PipelineCreateBody(BaseModel):
    app_id: int
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field("", max_length=2000)
    template_key: Optional[str] = Field(None, max_length=64)
    stages: Optional[List[dict]] = None
    execution_mode: str = Field("simulation", min_length=4, max_length=32)


class PipelineUpdateBody(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    description: Optional[str] = Field(None, max_length=2000)
    template_key: Optional[str] = Field(None, max_length=64)
    stages: Optional[List[dict]] = None
    execution_mode: Optional[str] = Field(None, min_length=4, max_length=32)


class PipelineTriggerBody(BaseModel):
    version_ref: str = Field(..., min_length=1, max_length=128)
    change_summary: str = Field("", max_length=4000)
    change_doc: str = ""
    image_tag: Optional[str] = Field(None, max_length=128)
    git_commit: Optional[str] = Field(None, max_length=64)
    package_media: Optional[List[dict]] = None


class QASignoffBody(BaseModel):
    comment: str = Field("", max_length=2000)
    change_doc: Optional[str] = None
    package_media: Optional[List[dict]] = None


class OpsApproveBody(BaseModel):
    comment: str = Field("", max_length=2000)


class RollbackBody(BaseModel):
    reason: str = Field(..., min_length=1, max_length=2000)


# ---- Helpers ---------------------------------------------------------------------------------

def _load_app_map(db: Session, app_ids: List[int]) -> dict[int, Application]:
    ids = list(set(app_ids))
    if not ids:
        return {}
    rows = db.query(Application).filter(Application.id.in_(ids)).all()
    return {r.id: r for r in rows}


def _validate_execution_mode(mode: str) -> str:
    norm = (mode or "simulation").strip().lower()
    if norm not in VALID_EXECUTION_MODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的执行模式: {mode}，允许值: simulation, live",
        )
    return norm


def _record_gate_denial(
    db: Session,
    request: Request,
    *,
    actor: User,
    action: str,
    run: PipelineRun,
    reason: str,
) -> None:
    """Leave a trace when a release gate refuses an action (SoD conflict, wrong state...)."""
    record_audit(
        db,
        username=actor.username,
        module="PIPELINE",
        action=action,
        target=f"app:{run.app_id}/run:{run.id}",
        detail=reason,
        client_ip=request.client.host if request.client else "127.0.0.1",
        status="failed",
    )


# ---- Templates & Catalog ---------------------------------------------------------------------

@router.get("/templates")
def get_pipeline_templates(
    _current_user: User = Depends(get_current_user),
):
    """返回预置 3 套标准银行流水线模板及可点选积木步骤目录。"""
    return list_pipeline_templates()


# ---- Pipeline Runs (registered before /{pipeline_id}) ----------------------------------------

@router.get("/runs")
def list_pipeline_runs(
    app_id: Optional[int] = Query(None, ge=1),
    pipeline_id: Optional[int] = Query(None, ge=1),
    run_status: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(PipelineRun)
    if app_id is not None:
        assert_app_role(db, current_user, app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
        q = q.filter(PipelineRun.app_id == app_id)
    else:
        auth_ids = get_user_authorized_app_ids(db, current_user)
        if auth_ids is not None:
            if not auth_ids:
                return []
            q = q.filter(PipelineRun.app_id.in_(list(auth_ids)))

    if pipeline_id is not None:
        q = q.filter(PipelineRun.pipeline_id == pipeline_id)
    if run_status is not None and run_status.strip():
        q = q.filter(PipelineRun.status == run_status.strip().lower())

    rows = q.order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc()).limit(limit).all()
    return [serialize_pipeline_run(db, r, include_steps=False, include_bundle=False) for r in rows]


@router.get("/runs/{run_id}")
def get_pipeline_run_detail(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="流水线运行实例不存在")
    assert_app_role(db, current_user, run.app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    return serialize_pipeline_run(db, run, include_steps=True, include_bundle=True)


@router.post("/runs/{run_id}/qa-signoff")
def qa_signoff_endpoint(
    run_id: int,
    payload: QASignoffBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="流水线运行实例不存在")

    # Review Focus #2: Hard SoD check BEFORE/REGARDLESS of global admin role
    try:
        enforce_sod_for_qa(run, current_user)
    except HTTPException as exc:
        _record_gate_denial(
            db, request, actor=current_user, action="qa_signoff_denied", run=run, reason=str(exc.detail)
        )
        raise
    assert_app_role(db, current_user, run.app_id, allowed_roles={"qa"}, env="preprod")

    # 运行已携带变更文档时，签核环节不得替换它：冻结包必须与被审核的文档一致。
    if payload.change_doc is not None and (run.change_doc or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该发布单已有变更文档，测试签核时不可替换；如需修改请重新发起发布",
        )

    updated = qa_signoff_pipeline_run(
        db,
        run=run,
        actor=current_user,
        comment=payload.comment,
        change_doc_override=payload.change_doc,
        package_media_override=payload.package_media,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="qa_signoff",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=f"version={updated.version_ref}, bundle_id={updated.bundle_id}, status={updated.status}",
        client_ip=client_ip,
    )
    return serialize_pipeline_run(db, updated, include_steps=True, include_bundle=True)


@router.post("/runs/{run_id}/ops-approve")
def ops_approve_endpoint(
    run_id: int,
    payload: OpsApproveBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="流水线运行实例不存在")

    # Review Focus #2: Hard SoD check BEFORE/REGARDLESS of global admin role
    try:
        enforce_sod_for_ops(run, current_user)
    except HTTPException as exc:
        _record_gate_denial(
            db, request, actor=current_user, action="ops_approve_denied", run=run, reason=str(exc.detail)
        )
        raise
    assert_app_role(db, current_user, run.app_id, allowed_roles={"ops"}, env="prod")

    updated = ops_approve_pipeline_run(
        db,
        run=run,
        actor=current_user,
        comment=payload.comment,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="ops_approve_and_deploy",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=(
            f"version={updated.version_ref}, prod_image_id={updated.prod_image_id}, "
            f"bundle_id={updated.bundle_id}, announcement_id={updated.announcement_id}, status={updated.status}"
        ),
        client_ip=client_ip,
    )
    return serialize_pipeline_run(db, updated, include_steps=True, include_bundle=True)


@router.post("/runs/{run_id}/rollback")
def rollback_run_endpoint(
    run_id: int,
    payload: RollbackBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="流水线运行实例不存在")

    assert_app_role(db, current_user, run.app_id, allowed_roles={"ops"}, env="prod")

    reason = (payload.reason or "").strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="回滚必须填写原因",
        )
    if run.status not in ROLLBACKABLE_RUN_STATUSES:
        _record_gate_denial(
            db,
            request,
            actor=current_user,
            action="rollback_denied",
            run=run,
            reason=f"状态为 {run.status} 的发布单不可回滚，仅已结束（succeeded/failed）的发布单可回滚",
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前发布单状态为 {run.status}，仅已结束（succeeded/failed）的发布单可回滚",
        )

    updated = rollback_pipeline_run(
        db,
        run=run,
        actor=current_user,
        reason=reason,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="rollback_pipeline_run",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=f"version={updated.version_ref}, reason={reason}",
        client_ip=client_ip,
    )
    return serialize_pipeline_run(db, updated, include_steps=True, include_bundle=True)


# ---- Pipeline CRUD & Trigger -----------------------------------------------------------------

@router.get("")
@router.get("/")
def list_pipelines(
    app_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(VisualPipeline)
    if app_id is not None:
        assert_app_role(db, current_user, app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
        q = q.filter(VisualPipeline.app_id == app_id)
    else:
        auth_ids = get_user_authorized_app_ids(db, current_user)
        if auth_ids is not None:
            if not auth_ids:
                return []
            q = q.filter(VisualPipeline.app_id.in_(list(auth_ids)))

    rows = q.order_by(VisualPipeline.created_at.desc(), VisualPipeline.id.desc()).all()
    app_map = _load_app_map(db, [r.app_id for r in rows])
    return [serialize_pipeline(r, app_map.get(r.app_id)) for r in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED)
def create_pipeline(
    payload: PipelineCreateBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, payload.app_id, allowed_roles={"dev", "ops"})

    app_obj = db.query(Application).filter(Application.id == payload.app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    mode = _validate_execution_mode(payload.execution_mode)
    tpl_key, stages = resolve_stages_from_input(
        template_key=payload.template_key,
        stages=payload.stages,
    )

    now = utc_now()
    pipeline = VisualPipeline(
        app_id=payload.app_id,
        name=payload.name.strip(),
        description=(payload.description or "").strip(),
        template_key=tpl_key,
        stages_json=json.dumps(stages, ensure_ascii=False),
        execution_mode=mode,
        created_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(pipeline)
    db.commit()
    db.refresh(pipeline)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="create_pipeline",
        target=f"app:{app_obj.code}/pipeline:{pipeline.id}",
        detail=f"name={pipeline.name}, template={tpl_key}, mode={mode}",
        client_ip=client_ip,
    )
    return serialize_pipeline(pipeline, app_obj)


@router.get("/{pipeline_id}")
def get_pipeline(
    pipeline_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == pipeline_id).first()
    if pipeline is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="可视化流水线不存在")
    assert_app_role(db, current_user, pipeline.app_id, allowed_roles={"dev", "qa", "ops", "viewer"})
    app_obj = db.query(Application).filter(Application.id == pipeline.app_id).first()
    return serialize_pipeline(pipeline, app_obj)


@router.put("/{pipeline_id}")
def update_pipeline(
    pipeline_id: int,
    payload: PipelineUpdateBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == pipeline_id).first()
    if pipeline is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="可视化流水线不存在")
    assert_app_role(db, current_user, pipeline.app_id, allowed_roles={"dev", "ops"})

    if payload.name is not None:
        pipeline.name = payload.name.strip()
    if payload.description is not None:
        pipeline.description = payload.description.strip()
    if payload.execution_mode is not None:
        pipeline.execution_mode = _validate_execution_mode(payload.execution_mode)
    if payload.stages is not None:
        norm_stages = validate_and_normalize_stages(payload.stages)
        pipeline.stages_json = json.dumps(norm_stages, ensure_ascii=False)
        if payload.template_key is not None:
            pipeline.template_key = payload.template_key.strip()
    elif payload.template_key is not None:
        tpl_key, stages = resolve_stages_from_input(template_key=payload.template_key, stages=None)
        pipeline.template_key = tpl_key
        pipeline.stages_json = json.dumps(stages, ensure_ascii=False)

    pipeline.updated_at = utc_now()
    db.commit()
    db.refresh(pipeline)

    app_obj = db.query(Application).filter(Application.id == pipeline.app_id).first()
    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="update_pipeline",
        target=f"app:{pipeline.app_id}/pipeline:{pipeline.id}",
        detail=f"name={pipeline.name}, mode={pipeline.execution_mode}",
        client_ip=client_ip,
    )
    return serialize_pipeline(pipeline, app_obj)


@router.delete("/{pipeline_id}", status_code=status.HTTP_200_OK)
def delete_pipeline(
    pipeline_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == pipeline_id).first()
    if pipeline is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="可视化流水线不存在")
    assert_app_role(db, current_user, pipeline.app_id, allowed_roles={"dev", "ops"})

    # 运行记录是发布审计链的一部分；删除流水线不得连带抹掉历史。
    if db.query(PipelineRun.id).filter(PipelineRun.pipeline_id == pipeline_id).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该流水线已有运行记录，不可删除（运行历史属于发布审计记录）；如需停用请将执行模式保持不变并停止触发",
        )

    app_id = pipeline.app_id
    name = pipeline.name
    db.delete(pipeline)
    db.commit()

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="delete_pipeline",
        target=f"app:{app_id}/pipeline:{pipeline_id}",
        detail=f"name={name}",
        client_ip=client_ip,
    )
    return {"deleted": True, "id": pipeline_id}


@router.post("/{pipeline_id}/runs", status_code=status.HTTP_201_CREATED)
def trigger_pipeline_run_endpoint(
    pipeline_id: int,
    payload: PipelineTriggerBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == pipeline_id).first()
    if pipeline is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="可视化流水线不存在")
    assert_app_role(db, current_user, pipeline.app_id, allowed_roles={"dev", "ops"}, env="dev")

    run = trigger_pipeline_run(
        db,
        pipeline=pipeline,
        version_ref=payload.version_ref,
        change_summary=payload.change_summary,
        change_doc=payload.change_doc,
        actor=current_user,
        image_tag=payload.image_tag,
        git_commit=payload.git_commit,
        package_media=payload.package_media,
    )

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="trigger_pipeline_run",
        target=f"app:{run.app_id}/pipeline:{pipeline.id}/run:{run.id}",
        detail=f"version={run.version_ref}, mode={run.execution_mode}, status={run.status}",
        client_ip=client_ip,
    )
    return serialize_pipeline_run(db, run, include_steps=True, include_bundle=True)
