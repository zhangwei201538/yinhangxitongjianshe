"""REST API for the merged release-audit module.

All endpoints use the unified AETHER-OPS login, JWT and RBAC stack.
Viewers read, operators write, and destructive/settings operations require admin.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.models.models import User
from backend.qa_gate.gate import QualityGateBlockedError
from backend.release_audit.auditor import ReleaseAuditAgent
from backend.release_audit.db import (
    ASSET_CATEGORIES,
    ReleaseAuditConflictError,
    ReleaseAuditDatabase,
    validate_release_date,
)
from backend.release_audit.delivery import (
    ApprovalRequiredError,
    ApprovalSodError,
    DeliveryNotFoundError,
    ReleaseDeliveryService,
)
from backend.release_audit.freeze import (
    ChangeFreezeError,
    create_freeze_window,
    disable_freeze_window,
    find_active_freeze_window,
    freeze_window_to_dict,
    list_freeze_windows,
)
from backend.release_audit.rag import HybridRAGEngine
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/release-audit", tags=["发布审核 (Release Audit)"])

_SAMPLE_DIR = Path(__file__).resolve().parent.parent / "release_audit" / "sample_docs"


class ReleaseAssetIn(BaseModel):
    id: Optional[int] = Field(default=None, ge=1)
    category: str = Field(..., max_length=32)
    service_name: str = Field(..., max_length=128)
    item_key: str = Field(..., max_length=256)
    item_value: str = Field(..., max_length=4096)
    status: str = Field("healthy", max_length=32)
    release_date: str = Field("", max_length=10)


class ReleasePipelineIn(BaseModel):
    commit_id: str = Field("", max_length=64)
    branch: str = Field("release/v2.4.0", max_length=128)
    author: str = Field("zhangwei", max_length=128)
    service_name: str = Field("payment-core", max_length=128)
    release_date: str = Field("", max_length=10)
    commit_msg: str = Field("update config", max_length=500)
    git_diff: str = Field("", max_length=200_000)


class ReleaseKnowledgeIn(BaseModel):
    title: str = Field(..., max_length=200)
    category: str = Field("通用规范", max_length=64)
    content: str = Field(..., max_length=20_000)


class ReleaseAuditIn(BaseModel):
    service_name: str = Field(..., max_length=128)
    deploy_doc: str = Field("", max_length=300_000)
    param_doc: str = Field("", max_length=300_000)
    pipeline_id: Optional[int] = Field(default=None, ge=1)
    release_date: str = Field("", max_length=10)


class ReleaseSettingsIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    llm_mode: Optional[str] = Field(default=None, max_length=32)
    llm_base_url: Optional[str] = Field(default=None, max_length=2048)
    llm_api_key: Optional[str] = Field(default=None, max_length=512)
    llm_model: Optional[str] = Field(default=None, max_length=128)
    llm_temperature: Optional[Any] = None
    llm_timeout: Optional[Any] = None
    llm_max_steps: Optional[Any] = None
    clear_llm_api_key: Optional[bool] = None


class StandardStageIn(BaseModel):
    key: str = Field("", max_length=48)
    name: str = Field(..., max_length=80)
    description: str = Field("", max_length=300)
    duration_ms: int = Field(300, ge=50, le=5000)


class StandardPipelineIn(BaseModel):
    name: str = Field(..., max_length=160)
    pipeline_type: str = Field(..., max_length=24)
    description: str = Field("", max_length=1000)
    stages: list[StandardStageIn] = Field(..., min_length=1, max_length=12)
    requires_approval: Optional[bool] = None


class PipelineDeployIn(BaseModel):
    application: str = Field(..., max_length=128)
    release_date: str = Field(..., max_length=10)
    version: str = Field("", max_length=128)
    image_digest: str = Field("", max_length=160)
    note: str = Field("", max_length=2000)


class ProductionApprovalIn(BaseModel):
    application: str = Field(..., max_length=128)
    release_date: str = Field(..., max_length=10)
    title: str = Field(..., max_length=200)
    document_content: str = Field(..., max_length=100_000)


class ApprovalReviewIn(BaseModel):
    decision: str = Field(..., max_length=16)
    comment: str = Field("", max_length=2000)


class FreezeWindowIn(BaseModel):
    name: str = Field(..., max_length=160)
    reason: str = Field("", max_length=2000)
    application: Optional[str] = Field(None, max_length=128)
    starts_at: datetime
    ends_at: datetime


class BatchDeployIn(BaseModel):
    application: str = Field(..., max_length=128)
    release_date: str = Field(..., max_length=10)
    version: str = Field("", max_length=128)
    image_digest: str = Field("", max_length=160)
    environment: str = Field(..., max_length=24)
    asset_ids: list[int] = Field(default_factory=list, max_length=200)
    hostnames: list[str] = Field(default_factory=list, max_length=200)
    note: str = Field("", max_length=2000)


def _db(actor: str = "system") -> ReleaseAuditDatabase:
    return ReleaseAuditDatabase(actor=actor)


def _delivery(actor: str = "system") -> ReleaseDeliveryService:
    return ReleaseDeliveryService(actor=actor)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(
    db: Session,
    request: Request,
    user: User,
    action: str,
    target: str,
    detail: str,
    status: str = "success",
) -> None:
    record_audit(
        db,
        username=user.username,
        module="RELEASE",
        action=action,
        target=target[:256],
        detail=detail[:2000],
        client_ip=_client_ip(request),
        status=status,
    )


@router.get("/summary")
def release_summary(_: User = Depends(get_current_user)):
    store = _db()
    return {
        "assets": store.count_assets(),
        "pipelines": store.count_pipelines(),
        "knowledge": store.count_knowledge(),
        "audits": store.count_audits(),
    }


@router.get("/assets")
def list_release_assets(
    category: Optional[str] = Query(None),
    service_name: Optional[str] = Query(None, max_length=128),
    release_date: Optional[str] = Query(None, max_length=10),
    _: User = Depends(get_current_user),
):
    if category and category not in ASSET_CATEGORIES:
        raise HTTPException(status_code=400, detail="资产分类不合法")
    if release_date:
        try:
            release_date = validate_release_date(release_date)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"items": _db().list_assets(category=category, service_name=service_name, release_date=release_date)}


@router.post("/assets")
def save_release_asset(
    req: ReleaseAssetIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    store = _db(user.username)
    try:
        if req.id is not None:
            item = store.update_asset(
                asset_id=req.id,
                category=req.category,
                service_name=req.service_name,
                item_key=req.item_key,
                item_value=req.item_value,
                status=req.status,
                release_date=req.release_date,
            )
            if item is None:
                raise HTTPException(status_code=404, detail="资产记录不存在")
        else:
            item = store.upsert_asset(
                category=req.category,
                service_name=req.service_name,
                item_key=req.item_key,
                item_value=req.item_value,
                status=req.status,
                release_date=req.release_date,
            )
    except ReleaseAuditConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    target = f"{item['service_name']}/{item.get('release_date') or '未指定'}/{item['category']}/{item['item_key']}"
    _audit(
        db,
        request,
        user,
        "RELEASE_ASSET_SAVE",
        target,
        f"保存发布环境资产，状态={item['status']}",
    )
    return {"item": item}


@router.delete("/assets/{asset_id}")
def delete_release_asset(
    asset_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    store = _db(user.username)
    existing = store.get_asset(asset_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="资产记录不存在")
    store.delete_asset(asset_id)
    _audit(
        db,
        request,
        user,
        "RELEASE_ASSET_DELETE",
        f"{existing['service_name']}/{existing.get('release_date') or '未指定'}/{existing['category']}/{existing['item_key']}",
        "删除发布环境资产",
    )
    return {"deleted": True}


@router.get("/pipelines")
def list_release_pipelines(_: User = Depends(get_current_user)):
    return {"items": _db().list_pipelines()}


@router.post("/pipelines")
def create_release_pipeline(
    req: ReleasePipelineIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    values = {k: (v.strip() if isinstance(v, str) else v) for k, v in req.model_dump().items()}
    for field in ("branch", "author", "service_name", "commit_msg"):
        if not values.get(field):
            raise HTTPException(status_code=400, detail=f"{field} 不能为空")
    if not values.get("commit_id"):
        import uuid

        values["commit_id"] = uuid.uuid4().hex[:7]
    if values["commit_id"] and len(values["commit_id"]) > 64:
        raise HTTPException(status_code=400, detail="commit_id 过长")
    try:
        item = _db(user.username).create_pipeline(
            commit_id=values["commit_id"],
            branch=values["branch"],
            author=values["author"],
            service_name=values["service_name"],
            release_date=values.get("release_date", ""),
            commit_msg=values["commit_msg"],
            git_diff=values.get("git_diff", ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_PIPELINE_CREATE",
        f"{item['service_name']}/{item.get('release_date') or '未指定'}/{item['commit_id']}",
        "记录模拟 Git/PaaS 流水线",
    )
    return {"item": item}


@router.get("/knowledge")
def list_release_knowledge(_: User = Depends(get_current_user)):
    return {"items": _db().list_knowledge()}


@router.post("/knowledge")
def add_release_knowledge(
    req: ReleaseKnowledgeIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    values = {k: v.strip() for k, v in req.model_dump().items()}
    if not values["title"] or not values["category"] or not values["content"]:
        raise HTTPException(status_code=400, detail="标题、分类和规范内容均不能为空")
    item = _db(user.username).add_knowledge(
        title=values["title"], category=values["category"], content=values["content"]
    )
    _audit(db, request, user, "RELEASE_KNOWLEDGE_ADD", item["title"], "新增发布审核规范")
    return {"item": item}


@router.delete("/knowledge/{doc_id}")
def delete_release_knowledge(
    doc_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    store = _db(user.username)
    rows = store.list_knowledge()
    existing = next((row for row in rows if row["id"] == doc_id), None)
    if existing is None or not store.delete_knowledge(doc_id):
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _audit(db, request, user, "RELEASE_KNOWLEDGE_DELETE", existing["title"], "删除发布审核规范")
    return {"deleted": True}


@router.get("/rag/search")
def search_release_knowledge(
    q: str = Query("", max_length=2000),
    _: User = Depends(get_current_user),
):
    return {"hits": HybridRAGEngine(_db()).search(q, top_k=4)}


@router.get("/audits")
def list_release_audits(
    limit: int = Query(100, ge=1, le=200),
    _: User = Depends(get_current_user),
):
    store = _db()
    return {"items": store.list_audit_runs(include_details=False, limit=limit), "total": store.count_audits()}


@router.get("/audits/{run_id}")
def get_release_audit(run_id: int, _: User = Depends(get_current_user)):
    run = _db().get_audit_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="审核记录不存在")
    return {"run": run}


@router.post("/audit")
def run_release_audit(
    req: ReleaseAuditIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    store = _db(user.username)
    agent = ReleaseAuditAgent(store, HybridRAGEngine(store))
    try:
        run = agent.run_audit(
            service_name=req.service_name,
            deploy_doc=req.deploy_doc,
            param_doc=req.param_doc,
            pipeline_id=req.pipeline_id,
            release_date=req.release_date,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_AUDIT_RUN",
        f"{run['service_name']}/{run.get('release_date') or '未指定'}#{run['id']}",
        f"执行发布审核，结论={run['verdict']}：{run['summary']}",
    )
    return {"run": run}


@router.get("/release-dates")
def list_release_dates(
    service_name: Optional[str] = Query(None, max_length=128),
    _: User = Depends(get_current_user),
):
    return {"items": _db().list_release_dates(service_name=service_name)}


@router.get("/standard-pipelines")
def list_standard_pipelines(
    pipeline_type: Optional[str] = Query(None, max_length=24),
    _: User = Depends(get_current_user),
):
    try:
        return {"items": _delivery().list_pipelines(pipeline_type=pipeline_type)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/standard-pipelines")
def create_standard_pipeline(
    req: StandardPipelineIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        item = _delivery(user.username).create_pipeline(
            name=req.name,
            pipeline_type=req.pipeline_type,
            description=req.description,
            stages=[stage.model_dump() for stage in req.stages],
            requires_approval=req.requires_approval,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_STANDARD_PIPELINE_CREATE",
        item["name"],
        f"新增标准流水线，类型={item['pipeline_type']}",
    )
    return {"item": item}


@router.post("/standard-pipelines/{pipeline_id}/deploy")
def deploy_standard_pipeline(
    pipeline_id: int,
    req: PipelineDeployIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        run = _delivery(user.username).deploy_pipeline(
            pipeline_id,
            application=req.application,
            release_date=req.release_date,
            version=req.version,
            image_digest=req.image_digest,
            note=req.note,
        )
    except DeliveryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChangeFreezeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ApprovalRequiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except QualityGateBlockedError as exc:
        _audit(
            db,
            request,
            user,
            "RELEASE_QA_GATE_BLOCKED",
            f"{req.application}/{req.release_date}/{pipeline_id}",
            str(exc)[:2000],
            status="failed",
        )
        raise HTTPException(
            status_code=409, detail={"code": "QA_GATE_BLOCKED", "message": str(exc), "result": exc.result}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_PIPELINE_DEPLOY",
        f"{run['application']}/{run['release_date']}/{run['pipeline_name']}",
        f"手动触发标准流水线部署 #{run['id']}，类型={run['pipeline_type']}",
    )
    return {"run": run}


@router.get("/deployment-runs")
def list_deployment_runs(
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(get_current_user),
):
    return {"items": _delivery().list_deployments(limit=limit)}


@router.get("/deployment-runs/{run_id}")
def get_deployment_run(run_id: int, _: User = Depends(get_current_user)):
    run = _delivery().get_deployment(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="部署记录不存在")
    return {"run": run}


@router.get("/approvals")
def list_release_approvals(
    application: Optional[str] = Query(None, max_length=128),
    release_date: Optional[str] = Query(None, max_length=10),
    status: Optional[str] = Query(None, max_length=24),
    _: User = Depends(get_current_user),
):
    try:
        return {"items": _delivery().list_approvals(application=application, release_date=release_date, status=status)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/approvals")
def create_release_approval(
    req: ProductionApprovalIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        item = _delivery(user.username).create_approval(
            application=req.application,
            release_date=req.release_date,
            title=req.title,
            document_content=req.document_content,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_APPROVAL_SUBMIT",
        f"{item['application']}/{item['release_date']}#{item['id']}",
        f"提交投产文档审批：{item['title']}",
    )
    return {"item": item}


@router.post("/approvals/{approval_id}/review")
def review_release_approval(
    approval_id: int,
    req: ApprovalReviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        item = _delivery(user.username).review_approval(
            approval_id,
            decision=req.decision,
            comment=req.comment,
            reviewer=user.username,
        )
    except ApprovalSodError as exc:
        _audit(
            db,
            request,
            user,
            "RELEASE_APPROVAL_SOD_DENIED",
            f"approval#{approval_id}",
            f"拒绝自提自批：{exc}",
            status="failure",
        )
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="投产文档审批不存在")
    _audit(
        db,
        request,
        user,
        "RELEASE_APPROVAL_REVIEW",
        f"{item['application']}/{item['release_date']}#{item['id']}",
        f"审批投产文档：{item['status']}，意见={item['review_comment']}",
    )
    return {"item": item}


@router.get("/freeze-windows")
def list_release_freeze_windows(
    application: Optional[str] = Query(None, max_length=128),
    active_only: bool = Query(False),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    rows = list_freeze_windows(db, application=application, active_only=active_only)
    return {"items": [freeze_window_to_dict(row) for row in rows]}


@router.get("/freeze-windows/current")
def current_release_freeze_window(
    application: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    row = find_active_freeze_window(db, application=application)
    return {"frozen": row is not None, "window": freeze_window_to_dict(row) if row is not None else None}


@router.post("/freeze-windows", status_code=201)
def create_release_freeze_window(
    req: FreezeWindowIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        row = create_freeze_window(
            db,
            name=req.name,
            reason=req.reason,
            application=req.application,
            starts_at=req.starts_at,
            ends_at=req.ends_at,
            created_by=user.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = freeze_window_to_dict(row)
    _audit(
        db,
        request,
        user,
        "RELEASE_FREEZE_WINDOW_CREATE",
        f"{item['name']}#{item['id']}",
        f"创建变更封板窗口：{item['starts_at']} → {item['ends_at']}，应用={item['application'] or '全局'}",
    )
    return {"item": item}


@router.post("/freeze-windows/{window_id}/disable")
def disable_release_freeze_window(
    window_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = disable_freeze_window(db, window_id)
    if row is None:
        raise HTTPException(status_code=404, detail="变更封板窗口不存在")
    item = freeze_window_to_dict(row)
    _audit(
        db,
        request,
        user,
        "RELEASE_FREEZE_WINDOW_DISABLE",
        f"{item['name']}#{item['id']}",
        "提前解除变更封板窗口",
    )
    return {"item": item}


@router.get("/batch-deployments")
def list_batch_deployments(
    limit: int = Query(50, ge=1, le=100),
    _: User = Depends(get_current_user),
):
    return {"items": _delivery().list_batch_deployments(limit=limit)}


@router.get("/batch-deployments/{run_id}")
def get_batch_deployment(run_id: int, _: User = Depends(get_current_user)):
    run = _delivery().get_batch_deployment(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="批量部署记录不存在")
    return {"run": run}


@router.post("/batch-deployments")
def create_batch_deployment(
    req: BatchDeployIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    try:
        run = _delivery(user.username).create_batch_deployment(
            application=req.application,
            release_date=req.release_date,
            environment=req.environment,
            asset_ids=req.asset_ids,
            hostnames=req.hostnames,
            version=req.version,
            image_digest=req.image_digest,
            note=req.note,
        )
    except ApprovalRequiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ChangeFreezeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except QualityGateBlockedError as exc:
        _audit(
            db,
            request,
            user,
            "RELEASE_QA_GATE_BLOCKED",
            f"{req.application}/{req.release_date}/batch",
            str(exc)[:2000],
            status="failed",
        )
        raise HTTPException(
            status_code=409, detail={"code": "QA_GATE_BLOCKED", "message": str(exc), "result": exc.result}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(
        db,
        request,
        user,
        "RELEASE_BATCH_DEPLOY",
        f"{run['application']}/{run['release_date']}/{run['environment']}#{run['id']}",
        f"批量机部署：{run['total_hosts']} 台主机",
    )
    return {"run": run}


@router.get("/settings")
def get_release_settings(_: User = Depends(require_admin)):
    return {"settings": _db().get_public_settings()}


@router.post("/settings")
def update_release_settings(
    req: ReleaseSettingsIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        _db(user.username).update_settings(req.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _audit(db, request, user, "RELEASE_SETTINGS_UPDATE", "llm", "更新发布审核 LLM 配置")
    return {"settings": _db().get_public_settings()}


@router.get("/sample-docs")
def get_release_sample_docs(_: User = Depends(get_current_user)):
    try:
        deploy_doc = (_SAMPLE_DIR / "deploy_doc.md").read_text(encoding="utf-8")
        param_doc = (_SAMPLE_DIR / "param_doc.md").read_text(encoding="utf-8")
    except OSError as exc:
        raise HTTPException(status_code=500, detail="示例文档不可用") from exc
    return {"deploy_doc": deploy_doc, "param_doc": param_doc}
