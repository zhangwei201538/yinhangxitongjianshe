"""Application lifecycle endpoints: list, create, detail and update."""

from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.api.permissions import (
    assert_app_role,
    get_user_active_permissions,
    get_user_authorized_app_ids,
)
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, AppPermission
from backend.models.models import User
from backend.services.audit_service import record_audit

from .common import (
    ADMIN_ONLY_APP_FIELDS,
    _apply_role_owners,
    _bind_servers_to_app,
    _client_ip,
    _get_app_or_404,
    _list_bound_servers,
    _normalize_server_items,
    _serialize_app_basic,
    _serialize_app_detail,
    _validate_app_code,
    _validate_registry_url,
    _validate_status,
    _validate_tier,
)
from .schemas import ApplicationCreate, ApplicationUpdate

router = APIRouter()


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
