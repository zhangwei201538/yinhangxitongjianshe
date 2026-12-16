from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer

from backend.api.permissions import (
    APP_ENVS,
    assert_app_role,
    get_user_active_permissions,
    get_user_authorized_app_ids,
    to_naive_utc,
)
from backend.core.config import DATA_DIR
from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import (
    AppAnnouncement,
    AppPermission,
    AppServer,
    Application,
)
from backend.models.models import ServerAsset, User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/apps", tags=["应用档案与 CMDB 纳管 (Applications)"])

ARCH_UPLOAD_DIR = DATA_DIR / "uploads" / "architecture"
ALLOWED_ARCH_EXTENSIONS = {".png", ".svg", ".jpg", ".jpeg"}
MAX_ARCH_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


# ---- Schemas ---------------------------------------------------------------------------------

class AppServerBindItem(BaseModel):
    server_id: int
    env: str = "prod"
    role_label: str = ""


class ApplicationCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    department: str = Field("", max_length=128)
    tier: str = Field("tier2", max_length=32)
    owner_user_id: Optional[int] = None
    description: str = Field("", max_length=2000)
    dev_registry: str = Field("", max_length=256)
    preprod_registry: str = Field("", max_length=256)
    prod_registry: str = Field("", max_length=256)
    gitea_repo: str = Field("", max_length=256)
    coolify_app_uuid: str = Field("", max_length=128)
    traefik_domain: str = Field("", max_length=256)
    server_ids: Optional[List[int]] = None
    servers: Optional[List[AppServerBindItem]] = None


class ApplicationUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    department: Optional[str] = Field(None, max_length=128)
    tier: Optional[str] = Field(None, max_length=32)
    owner_user_id: Optional[int] = None
    description: Optional[str] = Field(None, max_length=2000)
    dev_registry: Optional[str] = Field(None, max_length=256)
    preprod_registry: Optional[str] = Field(None, max_length=256)
    prod_registry: Optional[str] = Field(None, max_length=256)
    gitea_repo: Optional[str] = Field(None, max_length=256)
    coolify_app_uuid: Optional[str] = Field(None, max_length=128)
    traefik_domain: Optional[str] = Field(None, max_length=256)
    status: Optional[str] = Field(None, max_length=32)


class BindServersBody(BaseModel):
    server_ids: Optional[List[int]] = None
    servers: Optional[List[AppServerBindItem]] = None
    env: str = "prod"
    replace: bool = False


class ArchitectureUpdate(BaseModel):
    architecture_type: str = Field("mermaid", max_length=32)
    architecture_mermaid: Optional[str] = None
    mermaid: Optional[str] = None  # convenience alias


class AnnouncementCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field("", max_length=4000)
    planned_update_time: Optional[datetime] = None
    env: str = Field("prod", max_length=32)
    severity: str = Field("info", max_length=32)
    is_pinned: bool = False


# ---- Helpers ---------------------------------------------------------------------------------

def _serialize_app_basic(app_obj: Application) -> dict:
    return {
        "id": app_obj.id,
        "code": app_obj.code,
        "name": app_obj.name,
        "department": app_obj.department or "",
        "tier": app_obj.tier or "tier2",
        "owner_user_id": app_obj.owner_user_id,
        "owner_username": app_obj.owner_username or "",
        "status": app_obj.status or "active",
    }


def _serialize_app_detail(
    app_obj: Application,
    *,
    servers: Optional[List[dict]] = None,
    my_roles: Optional[List[str]] = None,
    my_envs: Optional[List[str]] = None,
) -> dict:
    data = {
        **_serialize_app_basic(app_obj),
        "description": app_obj.description or "",
        "dev_registry": app_obj.dev_registry or "",
        "preprod_registry": app_obj.preprod_registry or "",
        "prod_registry": app_obj.prod_registry or "",
        "gitea_repo": app_obj.gitea_repo or "",
        "coolify_app_uuid": app_obj.coolify_app_uuid or "",
        "traefik_domain": app_obj.traefik_domain or "",
        "architecture_type": app_obj.architecture_type or "mermaid",
        "architecture_mermaid": app_obj.architecture_mermaid or "",
        "architecture_image_url": app_obj.architecture_image_url or "",
        "created_by": app_obj.created_by or "",
        "created_at": utc_iso_z(app_obj.created_at),
        "updated_at": utc_iso_z(app_obj.updated_at),
    }
    if servers is not None:
        data["servers"] = servers
    if my_roles is not None:
        data["my_roles"] = my_roles
    if my_envs is not None:
        data["my_envs"] = my_envs
    return data


def _serialize_announcement(item: AppAnnouncement) -> dict:
    return {
        "id": item.id,
        "app_id": item.app_id,
        "title": item.title,
        "content": item.content or "",
        "planned_update_time": utc_iso_z(item.planned_update_time),
        "env": item.env or "prod",
        "severity": item.severity or "info",
        "is_pinned": bool(item.is_pinned),
        "created_by": item.created_by or "",
        "created_at": utc_iso_z(item.created_at),
    }


def _list_bound_servers(db: Session, app_id: int) -> List[dict]:
    bindings = (
        db.query(AppServer)
        .filter(AppServer.app_id == app_id)
        .order_by(AppServer.id.asc())
        .all()
    )
    if not bindings:
        return []
    srv_ids = [b.server_id for b in bindings]
    assets = (
        db.query(ServerAsset)
        .options(defer(ServerAsset.ssh_password), defer(ServerAsset.ssh_key))
        .filter(ServerAsset.id.in_(srv_ids))
        .all()
    )
    asset_map = {a.id: a for a in assets}
    out: List[dict] = []
    for b in bindings:
        a = asset_map.get(b.server_id)
        if not a:
            continue
        out.append(
            {
                "binding_id": b.id,
                "app_id": b.app_id,
                "server_id": a.id,
                "hostname": a.hostname,
                "ip": a.ip,
                "port": a.port,
                "group_name": a.group_name,
                "region": a.region,
                "status": a.status,
                "env": b.env,
                "role_label": b.role_label or "",
                "cpu_usage": a.cpu_usage,
                "mem_usage": a.mem_usage,
                "disk_usage": a.disk_usage,
                "created_at": utc_iso_z(b.created_at),
            }
        )
    return out


def _normalize_server_items(
    server_ids: Optional[List[int]],
    servers: Optional[List[AppServerBindItem]],
    default_env: str = "prod",
) -> List[AppServerBindItem]:
    items: List[AppServerBindItem] = []
    seen: set[tuple[int, str]] = set()
    if servers:
        for item in servers:
            env = (item.env or default_env).strip().lower()
            if env not in APP_ENVS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"不支持的环境标识: {item.env}，允许值: dev, preprod, prod",
                )
            key = (item.server_id, env)
            if key not in seen:
                seen.add(key)
                items.append(
                    AppServerBindItem(
                        server_id=item.server_id,
                        env=env,
                        role_label=(item.role_label or "").strip(),
                    )
                )
    if server_ids:
        env = default_env.strip().lower()
        if env not in APP_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {default_env}",
            )
        for sid in server_ids:
            key = (sid, env)
            if key not in seen:
                seen.add(key)
                items.append(AppServerBindItem(server_id=sid, env=env, role_label=""))
    return items


def _bind_servers_to_app(
    db: Session,
    app_id: int,
    items: List[AppServerBindItem],
    *,
    replace: bool = False,
) -> None:
    if items:
        requested_ids = {item.server_id for item in items}
        existing_ids = {
            row[0]
            for row in db.query(ServerAsset.id).filter(ServerAsset.id.in_(requested_ids)).all()
        }
        missing = sorted(requested_ids - existing_ids)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"CMDB 服务器资产不存在: {missing}",
            )

    if replace:
        db.query(AppServer).filter(AppServer.app_id == app_id).delete()

    existing_pairs = {
        (b.server_id, b.env): b
        for b in db.query(AppServer).filter(AppServer.app_id == app_id).all()
    }
    for item in items:
        key = (item.server_id, item.env)
        if key in existing_pairs:
            existing_pairs[key].role_label = item.role_label
        else:
            db.add(
                AppServer(
                    app_id=app_id,
                    server_id=item.server_id,
                    env=item.env,
                    role_label=item.role_label,
                    created_at=utc_now(),
                )
            )


def _get_app_or_404(db: Session, app_id: int) -> Application:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用不存在")
    return app_obj


# ---- Endpoints -------------------------------------------------------------------------------

@router.get("")
def list_applications(
    scope: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(Application).filter(Application.status != "deleted")
    if keyword:
        pattern = f"%{keyword.strip()}%"
        q = q.filter(
            or_(
                Application.code.ilike(pattern),
                Application.name.ilike(pattern),
                Application.department.ilike(pattern),
            )
        )

    if scope == "all":
        rows = q.order_by(Application.id.asc()).all()
        return [_serialize_app_basic(a) for a in rows]

    allowed_ids = get_user_authorized_app_ids(db, current_user)
    if allowed_ids is not None:
        if not allowed_ids:
            return []
        q = q.filter(Application.id.in_(allowed_ids))

    rows = q.order_by(Application.id.asc()).all()
    return [_serialize_app_detail(a) for a in rows]


@router.get("/my")
def list_my_applications(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role == "admin":
        apps = (
            db.query(Application)
            .filter(Application.status != "deleted")
            .order_by(Application.id.asc())
            .all()
        )
        return [
            _serialize_app_detail(
                a,
                my_roles=["admin"],
                my_envs=["dev", "preprod", "prod"],
            )
            for a in apps
        ]

    perms = get_user_active_permissions(db, current_user.id)
    if not perms:
        return []

    by_app: Dict[int, List[AppPermission]] = {}
    for p in perms:
        by_app.setdefault(p.app_id, []).append(p)

    apps = (
        db.query(Application)
        .filter(Application.id.in_(by_app.keys()), Application.status != "deleted")
        .order_by(Application.id.asc())
        .all()
    )
    result = []
    for a in apps:
        app_perms = by_app.get(a.id, [])
        roles = sorted({p.role for p in app_perms})
        envs = sorted(
            {
                e.strip().lower()
                for p in app_perms
                for e in (p.envs or "").split(",")
                if e.strip()
            }
        )
        result.append(_serialize_app_detail(a, my_roles=roles, my_envs=envs))
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
def create_application(
    payload: ApplicationCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_operator),
):
    code = payload.code.strip()
    name = payload.name.strip()
    if db.query(Application).filter(Application.code == code).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"应用编码 {code} 已存在",
        )

    owner_user_id = payload.owner_user_id
    owner_username = ""
    if owner_user_id is not None:
        owner = db.query(User).filter(User.id == owner_user_id).first()
        if not owner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的负责人用户不存在")
        owner_username = owner.username
    else:
        owner_user_id = current_user.id
        owner_username = current_user.username

    server_items = _normalize_server_items(payload.server_ids, payload.servers)

    now = utc_now()
    app_obj = Application(
        code=code,
        name=name,
        department=(payload.department or "").strip(),
        tier=(payload.tier or "tier2").strip(),
        owner_user_id=owner_user_id,
        owner_username=owner_username,
        description=(payload.description or "").strip(),
        dev_registry=(payload.dev_registry or "").strip(),
        preprod_registry=(payload.preprod_registry or "").strip(),
        prod_registry=(payload.prod_registry or "").strip(),
        gitea_repo=(payload.gitea_repo or "").strip(),
        coolify_app_uuid=(payload.coolify_app_uuid or "").strip(),
        traefik_domain=(payload.traefik_domain or "").strip(),
        created_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(app_obj)
    db.flush()

    if server_items:
        _bind_servers_to_app(db, app_obj.id, server_items, replace=False)

    # Non-admin operator who creates an app receives ops permission on it automatically.
    if current_user.role != "admin":
        db.add(
            AppPermission(
                app_id=app_obj.id,
                user_id=current_user.id,
                role="ops",
                envs="dev,preprod,prod",
                granted_by=current_user.username,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )

    db.commit()
    db.refresh(app_obj)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="create_app",
        target=f"app:{app_obj.code}",
        detail=f"name={app_obj.name}, servers={len(server_items)}",
        client_ip=client_ip,
    )
    return _serialize_app_detail(app_obj, servers=_list_bound_servers(db, app_obj.id))


@router.get("/{app_id}")
def get_application_detail(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    app_obj = _get_app_or_404(db, app_id)
    if current_user.role == "admin":
        my_roles = ["admin"]
        my_envs = ["dev", "preprod", "prod"]
    else:
        perms = get_user_active_permissions(db, current_user.id, app_id=app_id)
        my_roles = sorted({p.role for p in perms})
        my_envs = sorted(
            {e.strip().lower() for p in perms for e in (p.envs or "").split(",") if e.strip()}
        )
    return _serialize_app_detail(
        app_obj,
        servers=_list_bound_servers(db, app_id),
        my_roles=my_roles,
        my_envs=my_envs,
    )


@router.put("/{app_id}")
def update_application(
    app_id: int,
    payload: ApplicationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"ops"})
    app_obj = _get_app_or_404(db, app_id)

    data = payload.model_dump(exclude_unset=True)
    updated_fields = sorted(data.keys())
    if "owner_user_id" in data and data["owner_user_id"] is not None:
        owner = db.query(User).filter(User.id == data["owner_user_id"]).first()
        if not owner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="指定的负责人用户不存在")
        app_obj.owner_user_id = owner.id
        app_obj.owner_username = owner.username
        data.pop("owner_user_id")

    for field, value in data.items():
        if value is not None:
            setattr(app_obj, field, value.strip() if isinstance(value, str) else value)

    app_obj.updated_at = utc_now()
    db.commit()
    db.refresh(app_obj)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="update_app",
        target=f"app:{app_obj.code}",
        detail=f"updated_fields={updated_fields}",
        client_ip=client_ip,
    )
    return _serialize_app_detail(app_obj, servers=_list_bound_servers(db, app_id))


@router.get("/{app_id}/servers")
def list_application_servers(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    _get_app_or_404(db, app_id)
    return _list_bound_servers(db, app_id)


@router.post("/{app_id}/servers")
def bind_application_servers(
    app_id: int,
    payload: BindServersBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"ops"})
    app_obj = _get_app_or_404(db, app_id)

    items = _normalize_server_items(payload.server_ids, payload.servers, default_env=payload.env)
    _bind_servers_to_app(db, app_id, items, replace=payload.replace)
    app_obj.updated_at = utc_now()
    db.commit()

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="bind_app_servers",
        target=f"app:{app_obj.code}",
        detail=f"count={len(items)}, replace={payload.replace}",
        client_ip=client_ip,
    )
    return _list_bound_servers(db, app_id)


@router.put("/{app_id}/architecture")
def update_application_architecture(
    app_id: int,
    payload: ArchitectureUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"dev", "ops"})
    app_obj = _get_app_or_404(db, app_id)

    arch_type = (payload.architecture_type or "mermaid").strip().lower()
    if arch_type not in {"mermaid", "image"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="architecture_type 仅支持 mermaid 或 image",
        )
    mermaid_text = (
        payload.architecture_mermaid
        if payload.architecture_mermaid is not None
        else (payload.mermaid or "")
    )
    app_obj.architecture_type = arch_type
    if arch_type == "mermaid":
        app_obj.architecture_mermaid = mermaid_text
    app_obj.updated_at = utc_now()
    db.commit()
    db.refresh(app_obj)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="update_architecture",
        target=f"app:{app_obj.code}",
        detail=f"type={arch_type}, length={len(app_obj.architecture_mermaid or '')}",
        client_ip=client_ip,
    )
    return {
        "app_id": app_obj.id,
        "architecture_type": app_obj.architecture_type,
        "architecture_mermaid": app_obj.architecture_mermaid or "",
        "architecture_image_url": app_obj.architecture_image_url or "",
        "updated_at": utc_iso_z(app_obj.updated_at),
    }


@router.post("/{app_id}/architecture/upload")
async def upload_application_architecture_image(
    app_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"dev", "ops"})
    app_obj = _get_app_or_404(db, app_id)

    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_ARCH_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的架构图格式: {ext or '(无扩展名)'}，仅支持 PNG/SVG/JPG",
        )

    content = await file.read(MAX_ARCH_UPLOAD_BYTES + 1)
    if len(content) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件为空")
    if len(content) > MAX_ARCH_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="架构图文件过大，最大支持 10MB",
        )

    ARCH_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"app_{app_id}_{uuid.uuid4().hex}{ext}"
    dest_path = (ARCH_UPLOAD_DIR / stored_name).resolve()
    if not dest_path.is_relative_to(ARCH_UPLOAD_DIR.resolve()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法文件路径")
    dest_path.write_bytes(content)

    app_obj.architecture_type = "image"
    app_obj.architecture_image_path = str(dest_path)
    app_obj.architecture_image_url = f"/api/v1/apps/{app_id}/architecture/image"
    app_obj.updated_at = utc_now()
    db.commit()
    db.refresh(app_obj)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="upload_architecture",
        target=f"app:{app_obj.code}",
        detail=f"filename={stored_name}, size={len(content)}",
        client_ip=client_ip,
    )
    return {
        "app_id": app_obj.id,
        "architecture_type": app_obj.architecture_type,
        "architecture_image_url": app_obj.architecture_image_url,
        "size_bytes": len(content),
        "updated_at": utc_iso_z(app_obj.updated_at),
    }


@router.get("/{app_id}/architecture/image")
def get_application_architecture_image(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    app_obj = _get_app_or_404(db, app_id)
    if not app_obj.architecture_image_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该应用尚未上传架构图片")
    target = Path(app_obj.architecture_image_path).resolve()
    if not target.is_file() or not target.is_relative_to(ARCH_UPLOAD_DIR.resolve()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="架构图片文件不存在")
    headers = {"Content-Security-Policy": "sandbox"} if target.suffix.lower() == ".svg" else None
    return FileResponse(str(target), headers=headers)


@router.get("/{app_id}/announcements")
def list_application_announcements(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    _get_app_or_404(db, app_id)
    rows = (
        db.query(AppAnnouncement)
        .filter(AppAnnouncement.app_id == app_id)
        .order_by(AppAnnouncement.is_pinned.desc(), AppAnnouncement.created_at.desc(), AppAnnouncement.id.desc())
        .all()
    )
    return [_serialize_announcement(item) for item in rows]


@router.post("/{app_id}/announcements", status_code=status.HTTP_201_CREATED)
def create_application_announcement(
    app_id: int,
    payload: AnnouncementCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles={"dev", "ops"})
    app_obj = _get_app_or_404(db, app_id)

    env = (payload.env or "prod").strip().lower()
    if env not in (APP_ENVS | {"all"}):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的环境标识: {payload.env}",
        )
    severity = (payload.severity or "info").strip().lower()
    if severity not in {"info", "warning", "critical"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="severity 仅支持 info / warning / critical",
        )

    item = AppAnnouncement(
        app_id=app_id,
        title=payload.title.strip(),
        content=(payload.content or "").strip(),
        planned_update_time=to_naive_utc(payload.planned_update_time),
        env=env,
        severity=severity,
        is_pinned=bool(payload.is_pinned),
        created_by=current_user.username,
        created_at=utc_now(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="create_announcement",
        target=f"app:{app_obj.code}",
        detail=f"title={item.title}, planned_update_time={utc_iso_z(item.planned_update_time)}",
        client_ip=client_ip,
    )
    return _serialize_announcement(item)
