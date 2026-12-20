"""Shared constants, validation helpers and serializers for the applications API."""

import re
from typing import Dict, List, Optional

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session, defer

from backend.api.permissions import APP_ENVS
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppAnnouncement, Application, AppServer
from backend.models.models import ServerAsset, User

from .schemas import AppServerBindItem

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
