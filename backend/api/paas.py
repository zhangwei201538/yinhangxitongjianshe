"""PaaS / GitOps 统一控制面 API（Gitea + Gitea Actions + Coolify + Traefik）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.permissions import assert_app_role, get_user_authorized_app_ids
from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator, require_role
from backend.models.bank_platform import Application
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services import paas_integration_service as svc

router = APIRouter(prefix="/paas", tags=["PaaS / GitOps 一体化交付 (Gitea + Coolify + Traefik)"])


class PaasConfigUpdateBody(BaseModel):
    gitea_url: Optional[str] = Field(None, max_length=512)
    gitea_token: Optional[str] = Field(None, max_length=512)
    coolify_url: Optional[str] = Field(None, max_length=512)
    coolify_token: Optional[str] = Field(None, max_length=512)
    traefik_api_url: Optional[str] = Field(None, max_length=512)
    enabled: Optional[bool] = None


class GiteaActionDispatchBody(BaseModel):
    workflow: str = Field("deploy.yml", min_length=1, max_length=128)
    ref: str = Field("main", min_length=1, max_length=128)


class CoolifyDeployBody(BaseModel):
    force_rebuild: bool = False


def _enforce_bound_app_permission(
    db: Session,
    user: User,
    *,
    coolify_uuid: Optional[str] = None,
    gitea_repo: Optional[str] = None,
    allowed_roles: Optional[set[str]] = None,
) -> None:
    """若底层 PaaS 资源已绑定平台 Application，则非 admin 用户必须具备对应应用权限。"""
    if user.role == "admin":
        return
    app_obj: Optional[Application] = None
    if coolify_uuid:
        app_obj = db.query(Application).filter(Application.coolify_app_uuid == coolify_uuid).first()
    elif gitea_repo:
        app_obj = db.query(Application).filter(Application.gitea_repo == gitea_repo).first()
    if app_obj is not None:
        assert_app_role(db, user, app_obj.id, allowed_roles=allowed_roles)


@router.get("/config")
def get_paas_config(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    return svc.get_public_paas_config(db)


@router.put("/config")
def update_paas_config(
    body: PaasConfigUpdateBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    updated = svc.save_paas_config(db, body.model_dump(exclude_unset=True), actor=current_user.username)
    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="paas",
        action="PAAS_CONFIG_UPDATE",
        target="paas_integration",
        detail=f"更新 PaaS 集成配置 (gitea={updated['gitea_url']}, coolify={updated['coolify_url']})",
        client_ip=client_ip,
    )
    return updated


@router.post("/test")
def test_paas_config(
    db: Session = Depends(get_db),
    _: User = Depends(require_operator),
):
    res = svc.test_paas_connectivity(db)
    db.commit()
    return res


@router.get("/overview")
def paas_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = None if current_user.role == "admin" else get_user_authorized_app_ids(db, current_user)
    return svc.get_paas_overview(db, allowed_app_ids=allowed)


@router.get("/gitea/repos/{owner}/{repo}/actions")
def get_gitea_actions(
    owner: str,
    repo: str,
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _enforce_bound_app_permission(db, current_user, gitea_repo=f"{owner}/{repo}")
    return {"items": svc.list_gitea_actions(db, owner, repo, limit=limit)}


@router.post("/gitea/repos/{owner}/{repo}/actions/dispatch")
def dispatch_gitea_action(
    owner: str,
    repo: str,
    body: GiteaActionDispatchBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    full_repo = f"{owner}/{repo}"
    _enforce_bound_app_permission(db, current_user, gitea_repo=full_repo, allowed_roles={"ops"})
    result = svc.dispatch_gitea_action(db, owner, repo, workflow=body.workflow, ref=body.ref)
    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="paas",
        action="PAAS_GITEA_ACTION_DISPATCH",
        target=full_repo,
        detail=f"触发 Gitea Actions: {full_repo} workflow={body.workflow} ref={body.ref}",
        client_ip=client_ip,
    )
    return result


@router.get("/coolify/apps/{app_uuid}/deployments")
def get_coolify_deployments(
    app_uuid: str,
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _enforce_bound_app_permission(db, current_user, coolify_uuid=app_uuid)
    return {"items": svc.list_coolify_deployments(db, app_uuid, limit=limit)}


@router.post("/coolify/apps/{app_uuid}/deploy")
def deploy_coolify_app(
    app_uuid: str,
    request: Request,
    body: Optional[CoolifyDeployBody] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    _enforce_bound_app_permission(db, current_user, coolify_uuid=app_uuid, allowed_roles={"ops"})
    force = bool(body.force_rebuild) if body else False
    result = svc.trigger_coolify_deploy(db, app_uuid, force_rebuild=force)
    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="paas",
        action="PAAS_COOLIFY_DEPLOY",
        target=app_uuid,
        detail=f"触发 Coolify 部署 app={app_uuid} deployment={result.get('deployment_uuid', '')}",
        client_ip=client_ip,
    )
    return result


@router.post("/coolify/apps/{app_uuid}/restart")
def restart_coolify_app(
    app_uuid: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    _enforce_bound_app_permission(db, current_user, coolify_uuid=app_uuid, allowed_roles={"ops"})
    result = svc.restart_coolify_app(db, app_uuid)
    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="paas",
        action="PAAS_COOLIFY_RESTART",
        target=app_uuid,
        detail=f"触发 Coolify 重启 app={app_uuid}",
        client_ip=client_ip,
    )
    return result
