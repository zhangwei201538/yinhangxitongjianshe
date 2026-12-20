import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.permissions import (
    assert_app_role,
    get_user_authorized_app_ids,
    get_user_role_env_grants,
)
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, PipelineRun, VisualPipeline
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.prod_gate import ProdGateError, evaluate_prod_gate
from backend.services.visual_pipeline_service import (
    ROLLBACKABLE_RUN_STATUSES,
    VALID_EXECUTION_MODES,
    abandon_pipeline_run,
    cancel_pipeline_run,
    create_pipeline_run,
    dispatch_pipeline_run,
    enforce_sod_for_ops,
    enforce_sod_for_qa,
    list_pipeline_templates,
    load_run_steps,
    ops_approve_pipeline_run,
    pipeline_live_enabled,
    qa_signoff_pipeline_run,
    release_run_slot,
    reserve_run_slot,
    resolve_stages_from_input,
    rollback_pipeline_run,
    run_queue_limit,
    serialize_pipeline,
    serialize_pipeline_run,
    serialize_step_run,
    validate_and_normalize_stages,
)

router = APIRouter(prefix="/pipelines", tags=["可视化流水线与发布执行引擎 (Visual Pipelines)"])

# 查看运行详情的角色。门禁动作（签核、审批、回滚、取消）另有各自的角色与环境要求。
RUN_VIEWER_ROLES = {"dev", "qa", "ops", "viewer"}
# 可以取消运行的角色与环境：与触发运行相同。
RUN_CANCEL_ROLES = {"dev", "ops"}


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
    # For pipelines that neither build nor promote an image: the preprod image to release.
    preprod_image_id: Optional[int] = Field(None, ge=1)
    # Production-change hard gate inputs (used for live execution on prod / when globally enabled).
    change_ticket: Optional[str] = Field(None, max_length=64)
    asset_ids: Optional[List[int]] = None


class QASignoffBody(BaseModel):
    comment: str = Field("", max_length=2000)
    change_doc: Optional[str] = None
    package_media: Optional[List[dict]] = None


class OpsApproveBody(BaseModel):
    comment: str = Field("", max_length=2000)


class RollbackBody(BaseModel):
    reason: str = Field(..., min_length=1, max_length=2000)


class CancelBody(BaseModel):
    reason: str = Field("", max_length=2000)


# ---- Helpers ---------------------------------------------------------------------------------

def _load_app_map(db: Session, app_ids: List[int]) -> dict[int, Application]:
    ids = list(set(app_ids))
    if not ids:
        return {}
    rows = db.query(Application).filter(Application.id.in_(ids)).all()
    return {r.id: r for r in rows}


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _load_run(db: Session, run_id: int) -> PipelineRun:
    run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="流水线运行实例不存在")
    return run


def _validate_execution_mode(mode: str, actor: User) -> str:
    norm = (mode or "simulation").strip().lower()
    if norm not in VALID_EXECUTION_MODES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的执行模式: {mode}，允许值: simulation, live",
        )
    if norm == "live":
        # 真实执行会改动外部系统：平台开关默认关闭，打开后也只有全局管理员可以使用。
        if not pipeline_live_enabled():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="平台未开启真实执行模式（PIPELINE_LIVE_ENABLED=false），流水线只能以演练模式运行",
            )
        if actor.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="真实执行模式仅全局管理员可设置",
            )
    return norm


def _record_denial(
    db: Session,
    request: Request,
    *,
    actor: User,
    action: str,
    target: str,
    reason: str,
    app_id: Optional[int] = None,
) -> None:
    """Leave a trace when a release control refuses an action (SoD conflict, wrong state...)."""
    record_audit(
        db,
        username=actor.username,
        module="PIPELINE",
        action=action,
        target=target,
        detail=reason,
        client_ip=_client_ip(request),
        status="failed",
        app_id=app_id,
    )


def _record_gate_denial(
    db: Session,
    request: Request,
    *,
    actor: User,
    action: str,
    run: PipelineRun,
    reason: str,
) -> None:
    _record_denial(
        db,
        request,
        actor=actor,
        action=action,
        target=f"app:{run.app_id}/run:{run.id}",
        reason=reason,
        app_id=run.app_id,
    )


def _deploy_commands(stages: Optional[List[dict]]) -> List[str]:
    """Deploy commands carried by a stages definition (read from the raw request or stored JSON)."""
    commands: List[str] = []
    for stage in stages or []:
        if not isinstance(stage, dict):
            continue
        for step in stage.get("steps", []) or []:
            if isinstance(step, dict) and step.get("step_type") == "paas_or_batch_deploy":
                command = (step.get("config") or {}).get("deploy_command")
                if isinstance(command, str) and command.strip():
                    commands.append(command.strip())
    return commands


def _collect_stage_asset_ids(value: object) -> set[int]:
    found: set[int] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"asset_id", "target_asset_id"}:
                try:
                    parsed = int(item)
                except (TypeError, ValueError):
                    parsed = 0
                if parsed > 0:
                    found.add(parsed)
            elif key in {"asset_ids", "target_asset_ids"} and isinstance(item, (list, tuple)):
                for entry in item:
                    try:
                        parsed_entry = int(entry)
                    except (TypeError, ValueError):
                        parsed_entry = 0
                    if parsed_entry > 0:
                        found.add(parsed_entry)
            found.update(_collect_stage_asset_ids(item))
    elif isinstance(value, (list, tuple)):
        for entry in value:
            found.update(_collect_stage_asset_ids(entry))
    return found


def _guard_deploy_commands(
    db: Session,
    request: Request,
    *,
    actor: User,
    app_id: int,
    new_commands: List[str],
    stored_commands: List[str],
) -> None:
    """Only a global admin may introduce or change a deploy command: it runs on real hosts.

    Everyone else may keep the commands already configured (reorder steps, drop some) but cannot
    add or alter one.
    """
    if actor.role == "admin" or sorted(new_commands) == sorted(stored_commands):
        return
    reason = "部署命令只能由全局管理员配置：应用级角色不得新增或修改 deploy_command"
    _record_denial(
        db,
        request,
        actor=actor,
        action="deploy_command_denied",
        target=f"app:{app_id}",
        reason=reason,
        app_id=app_id,
    )
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=reason)


def _resolve_execution_mode(
    mode: str, actor: User, *, db: Session, request: Request, target: str, app_id: Optional[int] = None
) -> str:
    try:
        return _validate_execution_mode(mode, actor)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_403_FORBIDDEN:
            _record_denial(
                db, request, actor=actor, action="live_mode_denied", target=target, reason=str(exc.detail), app_id=app_id
            )
        raise


def compute_allowed_actions(db: Session, run: PipelineRun, actor: User) -> List[str]:
    """What this caller may do with the run right now.

    Same roles, environments and separation-of-duties rules as the endpoints below, so a button
    the frontend shows from this list is a request the backend will accept.
    """
    grants = get_user_role_env_grants(db, actor, run.app_id)

    def holds(role: str, env: str) -> bool:
        return grants is None or (role, env) in grants

    actions: List[str] = []
    if run.status == "running" and (holds("dev", "dev") or holds("ops", "dev")):
        actions.append("cancel")
    if run.status == "waiting_qa" and actor.id != run.submitted_by and holds("qa", "preprod"):
        actions.append("qa_signoff")
    if (
        run.status == "waiting_approval"
        and actor.id not in (run.submitted_by, run.qa_signed_by)
        and holds("ops", "prod")
    ):
        actions.append("ops_approve")
    if run.status in ROLLBACKABLE_RUN_STATUSES and holds("ops", "prod"):
        actions.append("rollback")
    return actions


def run_visibility(db: Session, run: PipelineRun, actor: User) -> tuple[bool, bool]:
    """(bundle_visible, prod_targets_visible) for this caller on this run.

    The frozen bundle needs preprod access; which production hosts a deployment touched needs
    prod access. Global admin sees everything.
    """
    grants = get_user_role_env_grants(db, actor, run.app_id)
    if grants is None:
        return True, True
    envs = {env for _role, env in grants}
    return ("preprod" in envs), ("prod" in envs)


def _serialize_run(
    db: Session,
    run: PipelineRun,
    actor: User,
    *,
    include_steps: bool = True,
    include_bundle: bool = True,
) -> dict:
    bundle_visible, prod_targets_visible = run_visibility(db, run, actor)
    return serialize_pipeline_run(
        db,
        run,
        include_steps=include_steps,
        include_bundle=include_bundle,
        allowed_actions=compute_allowed_actions(db, run, actor),
        bundle_visible=bundle_visible,
        prod_targets_visible=prod_targets_visible,
    )


def _dispatch_run(db: Session, run: PipelineRun, actor: User, ctx: dict, *, slot_reserved: bool) -> dict:
    """Return the run as committed (``running``), then hand the rest of it to the background.

    The payload is built first on purpose: once the executor starts, the run may reach its next
    gate before the response is written, and the response must still describe what this request did.
    """
    payload = _serialize_run(db, run, actor, include_steps=True, include_bundle=True)
    try:
        dispatch_pipeline_run(run.id, actor.id, ctx, slot_reserved=slot_reserved)
    except Exception as exc:  # noqa: BLE001
        if slot_reserved:
            release_run_slot()
        abandon_pipeline_run(db, run=run, actor_name=actor.username, reason=f"后台执行器不可用: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="流水线后台执行器不可用，请稍后重试",
        ) from exc
    return payload


# ---- Templates & Catalog ---------------------------------------------------------------------

@router.get("/templates")
def get_pipeline_templates(
    _current_user: User = Depends(get_current_user),
):
    """返回预置 3 套标准银行流水线模板及可点选积木步骤目录（含每个步骤允许的配置键）。"""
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
        assert_app_role(db, current_user, app_id, allowed_roles=RUN_VIEWER_ROLES)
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
    return [
        _serialize_run(db, r, current_user, include_steps=False, include_bundle=False) for r in rows
    ]


@router.get("/runs/{run_id}")
def get_pipeline_run_detail(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _load_run(db, run_id)
    assert_app_role(db, current_user, run.app_id, allowed_roles=RUN_VIEWER_ROLES)
    return _serialize_run(db, run, current_user, include_steps=True, include_bundle=True)


@router.get("/runs/{run_id}/steps")
def list_pipeline_run_steps(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Steps of a run in execution order, with logs: the frontend polls this while a run executes."""
    run = _load_run(db, run_id)
    assert_app_role(db, current_user, run.app_id, allowed_roles=RUN_VIEWER_ROLES)
    _bundle_visible, prod_targets_visible = run_visibility(db, run, current_user)
    steps = load_run_steps(db, run.id)
    actor_ids = {s.actor_user_id for s in steps if s.actor_user_id is not None}
    user_map = (
        {u.id: u.username for u in db.query(User).filter(User.id.in_(list(actor_ids))).all()}
        if actor_ids
        else {}
    )
    return [serialize_step_run(s, user_map, mask_targets=not prod_targets_visible) for s in steps]


@router.post("/runs/{run_id}/cancel")
def cancel_run_endpoint(
    run_id: int,
    payload: CancelBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _load_run(db, run_id)
    assert_app_role(db, current_user, run.app_id, allowed_roles=RUN_CANCEL_ROLES, env="dev")

    if run.status != "running":
        reason = f"状态为 {run.status} 的发布单不可取消，仅进行中 (running) 的发布单可取消"
        _record_gate_denial(db, request, actor=current_user, action="cancel_denied", run=run, reason=reason)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)

    updated = cancel_pipeline_run(
        db,
        run=run,
        actor=current_user,
        reason=payload.reason,
    )

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="cancel_pipeline_run",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=f"version={updated.version_ref}, reason={(payload.reason or '').strip()}",
        client_ip=_client_ip(request),
        app_id=updated.app_id,
    )
    return _serialize_run(db, updated, current_user, include_steps=True, include_bundle=True)


def _enforce_sod_and_role_with_audit(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    request: Request,
    stage: str,
) -> None:
    """Enforce SoD and app-level role, recording any 403 block into the immutable audit log.

    Records the documented PIPELINE/{qa_signoff_denied|ops_approve_denied} denial (status=failed)
    and the SOD_GATE/{qa_blocked|ops_blocked} entry shown by the subsystem compliance view.
    """
    action = "qa_signoff_denied" if stage == "qa" else "ops_approve_denied"
    try:
        if stage == "qa":
            enforce_sod_for_qa(run, actor)
            assert_app_role(db, actor, run.app_id, allowed_roles={"qa"}, env="preprod")
        else:
            enforce_sod_for_ops(run, actor)
            assert_app_role(db, actor, run.app_id, allowed_roles={"ops"}, env="prod")
    except HTTPException as exc:
        _record_gate_denial(db, request, actor=actor, action=action, run=run, reason=str(exc.detail))
        record_audit(
            db,
            username=actor.username,
            module="SOD_GATE",
            action=f"{stage}_blocked",
            target=f"app:{run.app_id}/run:{run.id}",
            detail=f"status={exc.status_code}, reason={exc.detail}",
            client_ip=_client_ip(request),
            status="failed",
        )
        raise


@router.post("/runs/{run_id}/qa-signoff")
def qa_signoff_endpoint(
    run_id: int,
    payload: QASignoffBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _load_run(db, run_id)

    # Review Focus #2: Hard SoD check BEFORE/REGARDLESS of global admin role + audit any block
    _enforce_sod_and_role_with_audit(db, run=run, actor=current_user, request=request, stage="qa")

    # 运行已携带变更文档时，签核环节不得替换它：冻结包必须与被审核的文档一致。
    if payload.change_doc is not None and (run.change_doc or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该发布单已有变更文档，测试签核时不可替换；如需修改请重新发起发布",
        )

    updated, ctx = qa_signoff_pipeline_run(
        db,
        run=run,
        actor=current_user,
        comment=payload.comment,
        change_doc_override=payload.change_doc,
        package_media_override=payload.package_media,
    )

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="qa_signoff",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=f"version={updated.version_ref}, bundle_id={updated.bundle_id}, status={updated.status}",
        client_ip=_client_ip(request),
        app_id=updated.app_id,
    )
    return _dispatch_run(db, updated, current_user, ctx, slot_reserved=False)


@router.post("/runs/{run_id}/ops-approve")
def ops_approve_endpoint(
    run_id: int,
    payload: OpsApproveBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _load_run(db, run_id)

    # Review Focus #2: Hard SoD check BEFORE/REGARDLESS of global admin role + audit any block
    _enforce_sod_and_role_with_audit(db, run=run, actor=current_user, request=request, stage="ops")

    updated, ctx = ops_approve_pipeline_run(
        db,
        run=run,
        actor=current_user,
        comment=payload.comment,
    )

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="ops_approve_and_deploy",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=(
            f"version={updated.version_ref}, bundle_id={updated.bundle_id}, "
            f"status={updated.status}（生产晋级与部署转入后台执行）"
        ),
        client_ip=_client_ip(request),
        app_id=updated.app_id,
    )
    return _dispatch_run(db, updated, current_user, ctx, slot_reserved=False)


@router.post("/runs/{run_id}/rollback")
def rollback_run_endpoint(
    run_id: int,
    payload: RollbackBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _load_run(db, run_id)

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

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="rollback_pipeline_run",
        target=f"app:{updated.app_id}/run:{updated.id}",
        detail=f"version={updated.version_ref}, reason={reason}",
        client_ip=_client_ip(request),
        app_id=updated.app_id,
    )
    return _serialize_run(db, updated, current_user, include_steps=True, include_bundle=True)


# ---- Pipeline CRUD & Trigger -----------------------------------------------------------------

@router.get("")
@router.get("/")
def list_pipelines(
    app_id: Optional[int] = Query(None, ge=1),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    paging = wants_paging(page, page_size)
    current_page = page or 1
    size = page_size or 20
    q = db.query(VisualPipeline)
    if app_id is not None:
        assert_app_role(db, current_user, app_id, allowed_roles=RUN_VIEWER_ROLES)
        q = q.filter(VisualPipeline.app_id == app_id)
    else:
        auth_ids = get_user_authorized_app_ids(db, current_user)
        if auth_ids is not None:
            if not auth_ids:
                return paged_envelope([], current_page, size, 0) if paging else []
            q = q.filter(VisualPipeline.app_id.in_(list(auth_ids)))

    q = q.order_by(VisualPipeline.created_at.desc(), VisualPipeline.id.desc())
    if paging:
        rows, total = paginate_query(q, current_page, size)
        app_map = _load_app_map(db, [r.app_id for r in rows])
        return paged_envelope(
            [serialize_pipeline(r, app_map.get(r.app_id)) for r in rows], current_page, size, total
        )
    rows = q.all()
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

    mode = _resolve_execution_mode(
        payload.execution_mode,
        current_user,
        db=db,
        request=request,
        target=f"app:{payload.app_id}/pipeline:{payload.name.strip()}",
        app_id=payload.app_id,
    )
    _guard_deploy_commands(
        db,
        request,
        actor=current_user,
        app_id=payload.app_id,
        new_commands=_deploy_commands(payload.stages),
        stored_commands=[],
    )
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

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="create_pipeline",
        target=f"app:{app_obj.code}/pipeline:{pipeline.id}",
        detail=f"name={pipeline.name}, template={tpl_key}, mode={mode}",
        client_ip=_client_ip(request),
        app_id=payload.app_id,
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
    assert_app_role(db, current_user, pipeline.app_id, allowed_roles=RUN_VIEWER_ROLES)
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
        pipeline.execution_mode = _resolve_execution_mode(
            payload.execution_mode,
            current_user,
            db=db,
            request=request,
            target=f"app:{pipeline.app_id}/pipeline:{pipeline.id}",
            app_id=pipeline.app_id,
        )
    if payload.stages is not None:
        _guard_deploy_commands(
            db,
            request,
            actor=current_user,
            app_id=pipeline.app_id,
            new_commands=_deploy_commands(payload.stages),
            stored_commands=_deploy_commands(json.loads(pipeline.stages_json or "[]")),
        )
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
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="update_pipeline",
        target=f"app:{pipeline.app_id}/pipeline:{pipeline.id}",
        detail=f"name={pipeline.name}, mode={pipeline.execution_mode}",
        client_ip=_client_ip(request),
        app_id=pipeline.app_id,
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

    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="delete_pipeline",
        target=f"app:{app_id}/pipeline:{pipeline_id}",
        detail=f"name={name}",
        client_ip=_client_ip(request),
        app_id=app_id,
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

    # 开关可能在流水线建成之后被关闭：真实执行流水线届时也不可触发。
    if (pipeline.execution_mode or "simulation") == "live" and not pipeline_live_enabled():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="平台未开启真实执行模式（PIPELINE_LIVE_ENABLED=false），真实执行流水线不可触发",
        )

    # Production-change hard gate: enforced on explicitly prod assets or when
    # OPS_REQUIRE_CHANGE_TICKET is enabled; simulation pipelines are untouched.
    if (pipeline.execution_mode or "simulation") == "live":
        try:
            stages_obj = json.loads(pipeline.stages_json or "[]")
        except (TypeError, ValueError):
            stages_obj = []
        target_ids = _collect_stage_asset_ids(stages_obj)
        if payload.asset_ids:
            target_ids.update(int(aid) for aid in payload.asset_ids if int(aid) > 0)
        app_obj = db.get(Application, pipeline.app_id)
        try:
            evaluate_prod_gate(
                db,
                username=current_user.username,
                operation="pipeline.live",
                change_ticket=payload.change_ticket,
                asset_ids=target_ids,
                application=app_obj.code if app_obj is not None else "",
                target_label=f"app:{pipeline.app_id}/pipeline:{pipeline.id}",
                client_ip=_client_ip(request),
                require_any_grant=not target_ids,
            )
        except ProdGateError as exc:
            raise HTTPException(
                status_code=exc.http_status,
                detail={"code": exc.code, "message": exc.message, **exc.details},
            ) from exc

    # Queue bound: refuse before creating anything that would wait.
    if not reserve_run_slot():
        reason = f"流水线执行队列已满（上限 {run_queue_limit()} 个排队/执行中的运行）"
        _record_denial(
            db,
            request,
            actor=current_user,
            action="trigger_denied",
            target=f"app:{pipeline.app_id}/pipeline:{pipeline.id}",
            reason=reason,
            app_id=pipeline.app_id,
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"{reason}，请稍后重试")
    try:
        run, ctx = create_pipeline_run(
            db,
            pipeline=pipeline,
            version_ref=payload.version_ref,
            change_summary=payload.change_summary,
            change_doc=payload.change_doc,
            actor=current_user,
            image_tag=payload.image_tag,
            git_commit=payload.git_commit,
            package_media=payload.package_media,
            preprod_image_id=payload.preprod_image_id,
        )
    except Exception:
        release_run_slot()
        raise

    # What happens next (build, audit, promotion...) runs in the background; poll the run and
    # its steps for progress, and use allowed_actions to know what can still be done with it.
    result = _dispatch_run(db, run, current_user, ctx, slot_reserved=True)
    record_audit(
        db,
        username=current_user.username,
        module="PIPELINE",
        action="trigger_pipeline_run",
        target=f"app:{result['app_id']}/pipeline:{pipeline.id}/run:{result['id']}",
        detail=(
            f"version={result['version_ref']}, mode={result['execution_mode']}, status={result['status']}"
            + (f", preprod_image_id={payload.preprod_image_id}" if payload.preprod_image_id else "")
        ),
        client_ip=_client_ip(request),
        app_id=result["app_id"],
    )
    return result
