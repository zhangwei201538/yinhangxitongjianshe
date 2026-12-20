"""Application server bindings and active-member listing endpoints."""

from typing import Dict, Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.api.permissions import (
    _perm_env_set,
    assert_app_role,
    get_app_owner_roles,
    is_permission_active,
    to_naive_utc,
)
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppPermission
from backend.models.models import User
from backend.services.audit_service import record_audit

from .common import (
    _bind_servers_to_app,
    _get_app_or_404,
    _list_bound_servers,
    _normalize_server_items,
)
from .schemas import BindServersBody

router = APIRouter()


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
