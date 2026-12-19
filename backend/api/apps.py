import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
import re
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session, defer
from starlette.concurrency import run_in_threadpool

from backend.api.permissions import (
    APP_ENVS,
    _perm_env_set,
    assert_app_role,
    get_app_owner_roles,
    get_user_active_permissions,
    get_user_authorized_app_ids,
    is_permission_active,
    to_naive_utc,
)
from backend.core.config import DATA_DIR, settings
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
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

# Upload root comes from configuration (the platform's UPLOAD_DIR, falling back to the
# historical location); resolved at call time so a configured/testing directory always wins.
_LEGACY_ARCH_UPLOAD_DIR = DATA_DIR / "uploads" / "architecture"
ALLOWED_ARCH_EXTENSIONS = {".png", ".svg", ".jpg", ".jpeg"}
MAX_ARCH_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _arch_upload_dir() -> Path:
    root = getattr(settings, "UPLOAD_DIR", None) or (DATA_DIR / "uploads")
    return Path(root) / "architecture"


def _detect_arch_image_type(data: bytes):
    """Decide the image type from its bytes: (allowed extensions, canonical extension) or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return {".png"}, "png"
    if data.startswith(b"\xff\xd8\xff"):
        return {".jpg", ".jpeg"}, "jpg"
    head = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return {".svg"}, "svg"
    return None

# 规范 §7.1：负责人、三库地址、状态、等级仅全局 admin 可改；应用级 ops 只能改描述性字段。
ADMIN_ONLY_APP_FIELDS = (
    "owner_user_id",
    "dev_owner_user_id",
    "qa_owner_user_id",
    "ops_owner_user_id",
    "dev_registry",
    "preprod_registry",
    "prod_registry",
    "status",
    "tier",
)
ROLE_OWNER_FIELDS = (
    ("owner_user_id", "owner_username"),
    ("dev_owner_user_id", "dev_owner_username"),
    ("qa_owner_user_id", "qa_owner_username"),
    ("ops_owner_user_id", "ops_owner_username"),
)
APP_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$", re.IGNORECASE)
APP_TIERS = {"A", "B", "C", "tier1", "tier2", "tier3"}
APP_STATUSES = {"active", "archived"}
# 三库地址：host[:port][/project]，可带 http(s) 前缀；演练环境允许 sim:// 前缀。不接受其他协议。
_REGISTRY_URL_RE = re.compile(r"^((https?|sim)://)?[A-Za-z0-9.-]+(:\d{1,5})?(/[A-Za-z0-9._/-]*)?$")
# 架构图与公告由授权应用的 dev / qa / ops 维护（规范权限矩阵）。
APP_MAINTAIN_ROLES = {"dev", "qa", "ops"}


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
    dev_owner_user_id: Optional[int] = None
    qa_owner_user_id: Optional[int] = None
    ops_owner_user_id: Optional[int] = None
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
    dev_owner_user_id: Optional[int] = None
    qa_owner_user_id: Optional[int] = None
    ops_owner_user_id: Optional[int] = None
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


class AnnouncementUpdate(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    content: Optional[str] = Field(None, max_length=4000)
    planned_update_time: Optional[datetime] = None
    clear_planned_update_time: bool = False
    env: Optional[str] = Field(None, max_length=32)
    severity: Optional[str] = Field(None, max_length=32)
    is_pinned: Optional[bool] = None


# ---- Helpers ---------------------------------------------------------------------------------

def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _validate_app_code(raw_code: str) -> str:
    code = raw_code.strip()
    if not APP_CODE_RE.match(code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="应用编码须为 2-64 位字母、数字、下划线或中划线，且以字母或数字开头",
        )
    return code


def _validate_tier(raw_tier: Optional[str]) -> Optional[str]:
    if raw_tier is None:
        return None
    raw = raw_tier.strip()
    low = raw.lower()
    if low in {"a", "b", "c"}:
        return low.upper()
    if low not in APP_TIERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的应用等级: {raw_tier}，允许值: A/B/C（核心/重要/一般）或兼容别名 tier1/tier2/tier3",
        )
    return low


def _validate_status(raw_status: Optional[str]) -> Optional[str]:
    if raw_status is None:
        return None
    app_status = raw_status.strip().lower()
    if app_status not in APP_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的应用状态: {raw_status}，允许值: active, archived",
        )
    return app_status


def _validate_registry_url(field: str, raw_value: Optional[str]) -> Optional[str]:
    """Registry address: empty, or host[:port][/project] with an optional http(s) prefix."""
    if raw_value is None:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ch == "\x7f" for ch in raw_value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field} 不能包含空白或控制字符",
        )
    if not raw_value:
        return ""
    if len(raw_value) > 256 or not _REGISTRY_URL_RE.match(raw_value):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field} 格式无效，应为 host[:port][/project]，可带 http:// 、https:// 或演练用 sim:// 前缀",
        )
    return raw_value


def _resolve_owner_user(db: Session, field: str, user_id: Optional[int]) -> tuple[Optional[int], str]:
    if user_id is None:
        return None, ""
    owner = db.query(User).filter(User.id == user_id).first()
    if not owner:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"指定的负责人用户不存在 ({field}={user_id})",
        )
    return owner.id, owner.username


def _apply_role_owners(
    db: Session, app_obj: Application, data: Dict[str, object], *, allow_clear: bool = False
) -> List[str]:
    """Set whichever owner fields the payload carries; returns the applied field names.

    With allow_clear an explicit null clears the owner; otherwise null means "not provided".
    """
    applied: List[str] = []
    for id_field, username_field in ROLE_OWNER_FIELDS:
        if id_field not in data:
            continue
        owner_id, owner_username = _resolve_owner_user(db, id_field, data.get(id_field))
        if owner_id is None and not (allow_clear and data.get(id_field) is None):
            continue
        setattr(app_obj, id_field, owner_id)
        setattr(app_obj, username_field, owner_username)
        applied.append(id_field)
    return applied


def _serialize_app_basic(app_obj: Application) -> dict:
    """Minimal listing shape.

    `scope=all` is reachable by any authenticated user (it fills the permission-request
    dialog), so owner identities must never be part of this payload.
    """
    return {
        "id": app_obj.id,
        "code": app_obj.code,
        "name": app_obj.name,
        "department": app_obj.department or "",
        "tier": app_obj.tier or "tier2",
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
        "owner_user_id": app_obj.owner_user_id,
        "owner_username": app_obj.owner_username or "",
        "dev_owner_user_id": app_obj.dev_owner_user_id,
        "dev_owner_username": app_obj.dev_owner_username or "",
        "qa_owner_user_id": app_obj.qa_owner_user_id,
        "qa_owner_username": app_obj.qa_owner_username or "",
        "ops_owner_user_id": app_obj.ops_owner_user_id,
        "ops_owner_username": app_obj.ops_owner_username or "",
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
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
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
    q = q.order_by(Application.id.asc())

    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope(
            [_serialize_app_detail(a) for a in rows], current_page, size, total
        )

    rows = q.all()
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
    code = _validate_app_code(payload.code)
    name = payload.name.strip()
    tier = _validate_tier(payload.tier)
    registries = {
        field: _validate_registry_url(field, getattr(payload, field))
        for field in ("dev_registry", "preprod_registry", "prod_registry")
    }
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
        tier=tier or "tier2",
        owner_user_id=owner_user_id,
        owner_username=owner_username,
        description=(payload.description or "").strip(),
        dev_registry=registries["dev_registry"] or "",
        preprod_registry=registries["preprod_registry"] or "",
        prod_registry=registries["prod_registry"] or "",
        gitea_repo=(payload.gitea_repo or "").strip(),
        coolify_app_uuid=(payload.coolify_app_uuid or "").strip(),
        traefik_domain=(payload.traefik_domain or "").strip(),
        created_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(app_obj)
    db.flush()

    _apply_role_owners(db, app_obj, payload.model_dump(exclude_unset=True))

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
        app_id=app_obj.id,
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
    if current_user.role != "admin" and any(field in data for field in ADMIN_ONLY_APP_FIELDS):
        # Owners, registries, status and tier decide who approves permissions and where
        # release credentials are sent; an app-level ops user must not be able to change them.
        record_audit(
            db,
            username=current_user.username,
            module="APP",
            action="update_app_denied",
            target=f"app:{app_obj.code}",
            detail=f"fields={sorted(f for f in data if f in ADMIN_ONLY_APP_FIELDS)}",
            client_ip=_client_ip(request),
            status="failed",
            app_id=app_obj.id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="负责人、镜像库地址、状态与等级仅全局管理员可修改",
        )

    if "tier" in data:
        data["tier"] = _validate_tier(data["tier"])
    if "status" in data:
        data["status"] = _validate_status(data["status"])
    for field in ("dev_registry", "preprod_registry", "prod_registry"):
        if field in data:
            data[field] = _validate_registry_url(field, data[field])

    owner_fields_applied = _apply_role_owners(db, app_obj, data, allow_clear=True)
    for field in owner_fields_applied:
        data.pop(field, None)
    updated_fields = sorted(set(data.keys()) | set(owner_fields_applied))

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
        app_id=app_obj.id,
    )
    return _serialize_app_detail(app_obj, servers=_list_bound_servers(db, app_id))


@router.get("/{app_id}/servers")
def list_application_servers(
    app_id: int,
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    _get_app_or_404(db, app_id)
    servers = _list_bound_servers(db, app_id)
    if not wants_paging(page, page_size):
        return servers
    current_page = page or 1
    size = page_size or 20
    start = (current_page - 1) * size
    return paged_envelope(servers[start : start + size], current_page, size, len(servers))


@router.get("/{app_id}/members")
def list_application_members(
    app_id: int,
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Active members of an application: used for @-suggestions, assignment and owner pickers.

    Global admins bypass app RBAC and are intentionally not listed; callers handle the
    admin case separately.
    """
    assert_app_role(db, current_user, app_id)
    app_obj = _get_app_or_404(db, app_id)

    perms = (
        db.query(AppPermission)
        .filter(AppPermission.app_id == app_id, AppPermission.is_active == True)  # noqa: E712
        .order_by(AppPermission.user_id.asc(), AppPermission.role.asc())
        .all()
    )
    now = utc_now()
    user_ids = sorted({perm.user_id for perm in perms})
    user_map: Dict[int, User] = {}
    if user_ids:
        user_map = {row.id: row for row in db.query(User).filter(User.id.in_(user_ids)).all()}

    by_user: Dict[int, dict] = {}
    for perm in perms:
        if not is_permission_active(perm, now):
            continue
        entry = by_user.setdefault(
            perm.user_id,
            {
                "user_id": perm.user_id,
                "username": "",
                "full_name": "",
                "roles": [],
                "envs": [],
                "expires_at": None,
                "is_expired": False,
                "owner_roles": [],
                "is_global_admin": False,
            },
        )
        entry["roles"].append(perm.role)
        entry["envs"] = sorted(set(entry["envs"]) | _perm_env_set(perm.envs))
        perm_expiry = to_naive_utc(perm.expires_at)
        if perm_expiry is not None and (entry["expires_at"] is None or perm_expiry < entry["expires_at"]):
            entry["expires_at"] = perm_expiry
        user = user_map.get(perm.user_id)
        if user is not None:
            entry["username"] = user.username
            entry["full_name"] = user.full_name or ""
            entry["is_global_admin"] = user.role == "admin"

    result = []
    for user_id in sorted(by_user):
        entry = by_user[user_id]
        if not entry["username"]:
            # Grant whose user was deleted; do not expose a dangling id.
            continue
        entry["expires_at"] = utc_iso_z(entry["expires_at"])
        entry["owner_roles"] = get_app_owner_roles(app_obj, user_id)
        result.append(entry)
    if not wants_paging(page, page_size):
        return result
    current_page = page or 1
    size = page_size or 20
    start = (current_page - 1) * size
    return paged_envelope(result[start : start + size], current_page, size, len(result))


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
        app_id=app_obj.id,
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
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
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
        app_id=app_obj.id,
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
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)

    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_ARCH_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的架构图格式: {ext or '(无扩展名)'}，仅支持 PNG/SVG/JPG",
        )

    try:
        content = await file.read(MAX_ARCH_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if len(content) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件为空")
    if len(content) > MAX_ARCH_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="架构图文件过大，最大支持 10MB",
        )
    # The declared extension must match what the bytes really are.
    detected = _detect_arch_image_type(content)
    if detected is None or ext not in detected[0]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="文件内容与扩展名不符：架构图必须是真实的 PNG / JPG / SVG 文件",
        )
    canonical_ext = detected[1]

    upload_dir = _arch_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"app_{app_id}_{uuid.uuid4().hex}.{canonical_ext}"
    dest_path = (upload_dir / stored_name).resolve()
    if not dest_path.is_relative_to(upload_dir.resolve()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法文件路径")
    temp_path = dest_path.with_name(f".{dest_path.name}.{uuid.uuid4().hex}.part")

    def _write_architecture_image() -> None:
        try:
            with temp_path.open("wb") as out_f:
                out_f.write(content)
                out_f.flush()
                os.fsync(out_f.fileno())
            temp_path.replace(dest_path)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    await run_in_threadpool(_write_architecture_image)

    app_obj.architecture_type = "image"
    # Only the file name is stored: the directory is configuration, not data.
    app_obj.architecture_image_path = stored_name
    app_obj.architecture_image_url = f"/api/v1/apps/{app_id}/architecture/image"
    app_obj.updated_at = utc_now()
    try:
        db.commit()
        db.refresh(app_obj)
    except Exception:
        db.rollback()
        dest_path.unlink(missing_ok=True)
        raise

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="upload_architecture",
        target=f"app:{app_obj.code}",
        detail=f"filename={stored_name}, size={len(content)}",
        client_ip=client_ip,
        app_id=app_obj.id,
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
    stored = app_obj.architecture_image_path
    # New rows hold a plain file name; older rows hold an absolute path from the old scheme.
    target = Path(stored).resolve() if Path(stored).is_absolute() else (_arch_upload_dir() / stored).resolve()
    allowed_roots = {_arch_upload_dir().resolve(), _LEGACY_ARCH_UPLOAD_DIR.resolve()}
    if not target.is_file() or not any(target.is_relative_to(root) for root in allowed_roots):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="架构图片文件不存在")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"}
    if target.suffix.lower() == ".svg":
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(str(target), headers=headers)


@router.get("/{app_id}/announcements")
def list_application_announcements(
    app_id: int,
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    _get_app_or_404(db, app_id)
    q = (
        db.query(AppAnnouncement)
        .filter(AppAnnouncement.app_id == app_id)
        .order_by(AppAnnouncement.is_pinned.desc(), AppAnnouncement.created_at.desc(), AppAnnouncement.id.desc())
    )
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_announcement(item) for item in rows], current_page, size, total)
    rows = q.all()
    return [_serialize_announcement(item) for item in rows]


@router.post("/{app_id}/announcements", status_code=status.HTTP_201_CREATED)
def create_application_announcement(
    app_id: int,
    payload: AnnouncementCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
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
        app_id=app_obj.id,
    )
    return _serialize_announcement(item)


def _validate_announcement_fields(env: Optional[str], severity: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    env_norm = None
    if env is not None:
        env_norm = env.strip().lower()
        if env_norm not in (APP_ENVS | {"all"}):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {env}",
            )
    severity_norm = None
    if severity is not None:
        severity_norm = severity.strip().lower()
        if severity_norm not in {"info", "warning", "critical"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="severity 仅支持 info / warning / critical",
            )
    return env_norm, severity_norm


def _load_announcement(db: Session, app_id: int, ann_id: int) -> AppAnnouncement:
    item = (
        db.query(AppAnnouncement)
        .filter(AppAnnouncement.id == ann_id, AppAnnouncement.app_id == app_id)
        .first()
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="公告不存在")
    return item


@router.put("/{app_id}/announcements/{ann_id}")
def update_application_announcement(
    app_id: int,
    ann_id: int,
    payload: AnnouncementUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)
    item = _load_announcement(db, app_id, ann_id)

    env_norm, severity_norm = _validate_announcement_fields(payload.env, payload.severity)
    if payload.title is not None:
        item.title = payload.title.strip()
    if payload.content is not None:
        item.content = payload.content.strip()
    if payload.clear_planned_update_time:
        item.planned_update_time = None
    elif payload.planned_update_time is not None:
        item.planned_update_time = to_naive_utc(payload.planned_update_time)
    if env_norm is not None:
        item.env = env_norm
    if severity_norm is not None:
        item.severity = severity_norm
    if payload.is_pinned is not None:
        item.is_pinned = bool(payload.is_pinned)
    db.commit()
    db.refresh(item)

    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="update_announcement",
        target=f"app:{app_obj.code}/announcement:{item.id}",
        detail=f"title={item.title}, env={item.env}",
        client_ip=_client_ip(request),
        app_id=app_obj.id,
    )
    return _serialize_announcement(item)


@router.delete("/{app_id}/announcements/{ann_id}")
def delete_application_announcement(
    app_id: int,
    ann_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)
    item = _load_announcement(db, app_id, ann_id)

    title = item.title
    db.delete(item)
    db.commit()

    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="delete_announcement",
        target=f"app:{app_obj.code}/announcement:{ann_id}",
        detail=f"title={title}",
        client_ip=_client_ip(request),
        app_id=app_obj.id,
    )
    return {"deleted": True, "id": ann_id}
