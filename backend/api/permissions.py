from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Set, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppPermission, Application, Notification, PermissionRequest
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/permissions", tags=["应用级权限与审批 (App RBAC)"])

APP_ROLES = {"dev", "qa", "ops", "viewer"}
APP_ENVS = {"dev", "preprod", "prod"}


def to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize any datetime (aware or naive) to naive UTC matching DB columns."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def parse_envs(envs_raw: Union[str, Iterable[str], None], *, allow_wildcard: bool = False) -> List[str]:
    if envs_raw is None:
        return []
    if isinstance(envs_raw, str):
        tokens = [part.strip().lower() for part in envs_raw.split(",") if part.strip()]
    else:
        tokens = [str(part).strip().lower() for part in envs_raw if str(part).strip()]
    if not tokens:
        return []
    result: List[str] = []
    for tok in tokens:
        if allow_wildcard and tok in {"*", "all"}:
            return ["dev", "preprod", "prod"]
        if tok not in APP_ENVS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {tok}，允许值: dev, preprod, prod",
            )
        if tok not in result:
            result.append(tok)
    return result


def _perm_env_set(envs_str: Optional[str]) -> Set[str]:
    if not envs_str:
        return set()
    tokens = {part.strip().lower() for part in envs_str.split(",") if part.strip()}
    if "*" in tokens or "all" in tokens:
        return set(APP_ENVS)
    return tokens


def is_permission_active(perm: AppPermission, now: Optional[datetime] = None) -> bool:
    if not perm.is_active:
        return False
    if perm.expires_at is None:
        return True
    current = now or utc_now()
    return to_naive_utc(perm.expires_at) > current


def get_user_active_permissions(
    db: Session, user_id: int, app_id: Optional[int] = None
) -> List[AppPermission]:
    q = db.query(AppPermission).filter(
        AppPermission.user_id == user_id,
        AppPermission.is_active == True,  # noqa: E712
    )
    if app_id is not None:
        q = q.filter(AppPermission.app_id == app_id)
    now = utc_now()
    return [perm for perm in q.all() if is_permission_active(perm, now)]


def get_user_authorized_app_ids(db: Session, user: User) -> Optional[Set[int]]:
    """Return None for global admin (all apps), or the set of active authorized app IDs."""
    if user.role == "admin":
        return None
    perms = get_user_active_permissions(db, user.id)
    return {perm.app_id for perm in perms}


def get_user_role_env_grants(db: Session, user: User, app_id: int) -> Optional[Set[tuple]]:
    """(role, env) pairs the user currently holds on the app; None means global admin (everything).

    Derived from the same permissions ``assert_app_role`` checks, so callers that *show* an action
    as available cannot drift from the guard that *allows* it.
    """
    if user.role == "admin":
        return None
    grants: Set[tuple] = set()
    for perm in get_user_active_permissions(db, user.id, app_id=app_id):
        for env in _perm_env_set(perm.envs):
            grants.add((perm.role.strip().lower(), env))
    return grants


# 应用负责人：总负责人（兼容字段）与 dev / qa / ops 三角色负责人，均可审批本应用的权限申请。
ROLE_OWNER_FIELDS = (
    ("owner", "owner_user_id", "owner_username"),
    ("dev", "dev_owner_user_id", "dev_owner_username"),
    ("qa", "qa_owner_user_id", "qa_owner_username"),
    ("ops", "ops_owner_user_id", "ops_owner_username"),
)
_OWNER_ID_COLUMNS = tuple(getattr(Application, id_field) for _, id_field, _ in ROLE_OWNER_FIELDS)


def get_app_owner_ids(app_obj: Application) -> Set[int]:
    return {
        owner_id
        for _, id_field, _ in ROLE_OWNER_FIELDS
        if (owner_id := getattr(app_obj, id_field, None)) is not None
    }


def get_app_owner_roles(app_obj: Application, user_id: int) -> List[str]:
    return [role for role, id_field, _ in ROLE_OWNER_FIELDS if getattr(app_obj, id_field, None) == user_id]


def can_review_app(user: User, app_obj: Optional[Application]) -> bool:
    """Reviewer = global admin or one of the application's owners."""
    if user.role == "admin":
        return True
    return app_obj is not None and user.id in get_app_owner_ids(app_obj)


def assert_app_reviewer(db: Session, user: User, app_id: int) -> Application:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="应用不存在")
    if not can_review_app(user, app_obj):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅管理员或该应用负责人（开发/测试/运维负责人）可执行此操作",
        )
    return app_obj


def assert_app_role(
    db: Session,
    user: User,
    app_id: int,
    allowed_roles: Optional[Iterable[str]] = None,
    env: Optional[str] = None,
) -> Optional[AppPermission]:
    """Verify user holds an active, non-expired role (and optional env) on app_id.

    Global `admin` is always allowed (returns None). Other users are checked against
    `app_permissions`; raises 403 if no matching active permission exists.
    """
    if user.role == "admin":
        return None

    allowed_set = {r.strip().lower() for r in allowed_roles} if allowed_roles else set(APP_ROLES)
    target_env = env.strip().lower() if env else None

    perms = get_user_active_permissions(db, user.id, app_id=app_id)
    for perm in perms:
        if perm.role.lower() not in allowed_set:
            continue
        if target_env is not None:
            if target_env not in _perm_env_set(perm.envs):
                continue
        return perm

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="无权访问该应用或权限已过期，请通过右上角权限申请提交审批",
    )


def require_app_role(
    allowed_roles: Optional[Iterable[str]] = None,
    env: Optional[str] = None,
    app_id_param: str = "app_id",
):
    """FastAPI dependency factory enforcing app-scoped RBAC on path/query `app_id`."""

    def _dep(
        request: Request,
        db: Session = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> User:
        raw_app_id = request.path_params.get(app_id_param) or request.query_params.get(app_id_param)
        if raw_app_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"缺少应用标识参数: {app_id_param}",
            )
        try:
            app_id = int(raw_app_id)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"无效的应用标识: {raw_app_id}",
            ) from exc
        assert_app_role(db, user, app_id, allowed_roles=allowed_roles, env=env)
        return user

    return _dep


# ---- Schemas ---------------------------------------------------------------------------------

class PermissionRequestCreate(BaseModel):
    app_id: int
    role: str = Field(..., min_length=2, max_length=32)
    envs: Union[str, List[str]] = "dev"
    duration_days: Optional[int] = Field(None, ge=1, le=365)
    expires_at: Optional[datetime] = None
    reason: str = Field("", max_length=2000)


class PermissionReviewBody(BaseModel):
    action: str = Field(..., min_length=4, max_length=16)  # approve / reject
    comment: str = Field("", max_length=1000)
    duration_days: Optional[int] = Field(None, ge=1, le=365)
    expires_at: Optional[datetime] = None


class GrantRevokeBody(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


class SelfRevokeBody(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _serialize_request(req: PermissionRequest, app_map: dict[int, Application]) -> dict:
    app_obj = app_map.get(req.app_id)
    return {
        "id": req.id,
        "app_id": req.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "applicant_user_id": req.applicant_user_id,
        "applicant_username": req.applicant_username,
        "role": req.role,
        "envs": req.envs,
        "env_list": sorted(_perm_env_set(req.envs)),
        "duration_days": req.duration_days,
        "requested_expires_at": utc_iso_z(req.requested_expires_at),
        "reason": req.reason or "",
        "status": req.status,
        "reviewer_user_id": req.reviewer_user_id,
        "reviewer_username": req.reviewer_username or "",
        "review_comment": req.review_comment or "",
        "reviewed_at": utc_iso_z(req.reviewed_at),
        "created_at": utc_iso_z(req.created_at),
    }


def _serialize_permission(
    perm: AppPermission,
    app_map: dict[int, Application],
    user_map: Optional[Dict[int, User]] = None,
    *,
    now: Optional[datetime] = None,
) -> dict:
    app_obj = app_map.get(perm.app_id)
    user = user_map.get(perm.user_id) if user_map else None
    return {
        "id": perm.id,
        "app_id": perm.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "user_id": perm.user_id,
        "username": user.username if user else "",
        "role": perm.role,
        "envs": perm.envs,
        "env_list": sorted(_perm_env_set(perm.envs)),
        "granted_by": perm.granted_by or "",
        "expires_at": utc_iso_z(perm.expires_at),
        "is_active": perm.is_active,
        "is_expired": not is_permission_active(perm, now),
        "created_at": utc_iso_z(perm.created_at),
        "updated_at": utc_iso_z(perm.updated_at),
    }


def _load_app_map(db: Session, app_ids: Iterable[int]) -> dict[int, Application]:
    ids = list(set(app_ids))
    if not ids:
        return {}
    rows = db.query(Application).filter(Application.id.in_(ids)).all()
    return {row.id: row for row in rows}


# ---- Endpoints -------------------------------------------------------------------------------

@router.post("/requests", status_code=status.HTTP_201_CREATED)
def submit_permission_request(
    payload: PermissionRequestCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    role = payload.role.strip().lower()
    if role not in APP_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的应用角色: {payload.role}，允许值: dev, qa, ops, viewer",
        )
    env_list = parse_envs(payload.envs, allow_wildcard=True)
    if not env_list:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少选择一个环境范围 (dev/preprod/prod)",
        )

    app_obj = db.query(Application).filter(Application.id == payload.app_id).first()
    if not app_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    now = utc_now()
    requested_expires_at = to_naive_utc(payload.expires_at)
    if requested_expires_at is None and payload.duration_days is not None:
        requested_expires_at = now + timedelta(days=payload.duration_days)
    if requested_expires_at is not None and requested_expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="申请有效期必须晚于当前时间",
        )

    req = PermissionRequest(
        app_id=app_obj.id,
        applicant_user_id=current_user.id,
        applicant_username=current_user.username,
        role=role,
        envs=",".join(env_list),
        duration_days=payload.duration_days,
        requested_expires_at=requested_expires_at,
        reason=(payload.reason or "").strip(),
        status="pending",
        created_at=now,
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    # Tell the people who can approve it: the application's owners and global admins.
    reviewer_ids = set(get_app_owner_ids(app_obj))
    reviewer_ids.update(
        row[0]
        for row in db.query(User.id).filter(User.role == "admin", User.is_active == True).all()  # noqa: E712
    )
    reviewer_ids.discard(current_user.id)
    for reviewer_id in sorted(reviewer_ids):
        db.add(
            Notification(
                user_id=reviewer_id,
                category="permission",
                title=f"权限申请待审批：{current_user.username} 申请 {app_obj.code} 的 {role} 权限（{req.envs}）",
                content=req.reason or "",
                link_path="/governance?tab=approve",
                is_read=False,
                created_at=now,
            )
        )
    if reviewer_ids:
        db.commit()

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PERMISSION",
        action="request_permission",
        target=f"app:{app_obj.code}",
        detail=f"role={role}, envs={req.envs}, duration_days={req.duration_days}",
        client_ip=client_ip,
        app_id=app_obj.id,
    )
    return _serialize_request(req, {app_obj.id: app_obj})


@router.get("/requests/mine")
def list_my_permission_requests(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        db.query(PermissionRequest)
        .filter(PermissionRequest.applicant_user_id == current_user.id)
        .order_by(PermissionRequest.created_at.desc(), PermissionRequest.id.desc())
        .all()
    )
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        start = (current_page - 1) * size
        page_rows = rows[start : start + size]
        app_map = _load_app_map(db, [r.app_id for r in page_rows])
        return paged_envelope([_serialize_request(r, app_map) for r in page_rows], current_page, size, len(rows))
    app_map = _load_app_map(db, [r.app_id for r in rows])
    return [_serialize_request(r, app_map) for r in rows]


@router.get("/requests/pending")
def list_pending_permission_requests(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(PermissionRequest).filter(PermissionRequest.status == "pending")
    if current_user.role != "admin":
        # Owners of an application (legacy owner or dev/qa/ops role owner) review its requests.
        owner_clause = or_(*[column == current_user.id for column in _OWNER_ID_COLUMNS])
        owned_app_ids = [row[0] for row in db.query(Application.id).filter(owner_clause).all()]
        if not owned_app_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="仅管理员或应用负责人可查看待审批权限申请",
            )
        q = q.filter(PermissionRequest.app_id.in_(owned_app_ids))

    rows = q.order_by(PermissionRequest.created_at.desc(), PermissionRequest.id.desc()).all()
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        start = (current_page - 1) * size
        page_rows = rows[start : start + size]
        app_map = _load_app_map(db, [r.app_id for r in page_rows])
        return paged_envelope([_serialize_request(r, app_map) for r in page_rows], current_page, size, len(rows))
    app_map = _load_app_map(db, [r.app_id for r in rows])
    return [_serialize_request(r, app_map) for r in rows]


@router.post("/requests/{req_id}/review")
def review_permission_request(
    req_id: int,
    payload: PermissionReviewBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = db.query(PermissionRequest).filter(PermissionRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="权限申请单不存在")

    app_obj = db.query(Application).filter(Application.id == req.app_id).first()
    app_code = app_obj.code if app_obj else str(req.app_id)

    # 同单职责分离：申请人不得审批本人提交的申请，全局 admin 也不例外。
    if req.applicant_user_id == current_user.id:
        record_audit(
            db,
            username=current_user.username,
            module="PERMISSION",
            action="review_permission_denied",
            target=f"app:{app_code}/request:{req.id}",
            detail="申请人不得审批本人提交的权限申请",
            client_ip=_client_ip(request),
            status="failed",
            app_id=req.app_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="不得审批本人提交的权限申请，请交由应用负责人或其他管理员处理",
        )

    if not can_review_app(current_user, app_obj):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅管理员或该应用负责人可审批此权限申请",
        )

    if req.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"该申请单已处理（当前状态: {req.status}），不可重复审批",
        )

    action = payload.action.strip().lower()
    if action in {"approve", "approved"}:
        decision = "approved"
    elif action in {"reject", "rejected"}:
        decision = "rejected"
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无效审批动作，请使用 approve 或 reject",
        )

    now = utc_now()
    granted_perm: Optional[AppPermission] = None

    if decision == "approved":
        if payload.expires_at is not None:
            final_expires_at = to_naive_utc(payload.expires_at)
            if final_expires_at <= now:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="审批有效期必须晚于当前时间",
                )
        elif payload.duration_days is not None:
            final_expires_at = now + timedelta(days=payload.duration_days)
        else:
            final_expires_at = to_naive_utc(req.requested_expires_at)
            if final_expires_at is not None and final_expires_at <= now:
                if req.duration_days is not None:
                    final_expires_at = now + timedelta(days=req.duration_days)
                else:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="原申请有效期已过期，请在审批时指定新的有效期或天数",
                    )
            elif final_expires_at is None and req.duration_days is not None:
                final_expires_at = now + timedelta(days=req.duration_days)

        existing = (
            db.query(AppPermission)
            .filter(
                AppPermission.app_id == req.app_id,
                AppPermission.user_id == req.applicant_user_id,
                AppPermission.role == req.role,
            )
            .first()
        )
        if existing:
            req_envs = _perm_env_set(req.envs)
            if not is_permission_active(existing, now):
                # Never resurrect environments from an expired or revoked grant.
                existing.envs = ",".join(sorted(req_envs)) if req_envs else req.envs
            else:
                existing_envs = _perm_env_set(existing.envs)
                unrequested_envs = existing_envs - req_envs
                existing_exp = to_naive_utc(existing.expires_at)
                extends_expiry = existing_exp is not None and (
                    final_expires_at is None or final_expires_at > existing_exp
                )
                if unrequested_envs and extends_expiry:
                    # Do not silently extend unrequested envs (e.g. prod) beyond their previous expiry.
                    existing.envs = ",".join(sorted(req_envs)) if req_envs else req.envs
                else:
                    merged_envs = sorted(existing_envs | req_envs)
                    existing.envs = ",".join(merged_envs) if merged_envs else req.envs
            existing.expires_at = final_expires_at
            existing.is_active = True
            existing.granted_by = current_user.username
            existing.updated_at = now
            granted_perm = existing
        else:
            granted_perm = AppPermission(
                app_id=req.app_id,
                user_id=req.applicant_user_id,
                role=req.role,
                envs=req.envs,
                granted_by=current_user.username,
                expires_at=final_expires_at,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            db.add(granted_perm)

    req.status = decision
    req.reviewer_user_id = current_user.id
    req.reviewer_username = current_user.username
    req.review_comment = (payload.comment or "").strip()
    req.reviewed_at = now
    decision_word = "已通过" if decision == "approved" else "已驳回"
    db.add(
        Notification(
            user_id=req.applicant_user_id,
            category="permission",
            title=f"权限申请{decision_word}：{app_code} {req.role}（{req.envs}）",
            content=(
                f"审批人 {current_user.username}：{req.review_comment}"
                if req.review_comment
                else f"审批人 {current_user.username}"
            ),
            link_path="/dashboard?panel=permission-requests",
            is_read=False,
            created_at=now,
        )
    )
    db.commit()
    db.refresh(req)
    if granted_perm is not None:
        db.refresh(granted_perm)

    client_ip = _client_ip(request)
    record_audit(
        db,
        username=current_user.username,
        module="PERMISSION",
        action="approve_permission" if decision == "approved" else "reject_permission",
        target=f"app:{app_code}/user:{req.applicant_username}",
        detail=f"req_id={req.id}, role={req.role}, envs={req.envs}, comment={req.review_comment}",
        client_ip=client_ip,
        app_id=req.app_id,
    )

    app_map = {app_obj.id: app_obj} if app_obj else {}
    result = _serialize_request(req, app_map)
    if granted_perm is not None:
        result["permission"] = _serialize_permission(granted_perm, app_map)
    return result


@router.get("/my")
def list_my_active_permissions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    perms = get_user_active_permissions(db, current_user.id)
    app_map = _load_app_map(db, [p.app_id for p in perms])
    user_map = {current_user.id: current_user}
    return [_serialize_permission(p, app_map, user_map) for p in perms]


@router.post("/my/{perm_id}/revoke")
def self_revoke_my_permission(
    perm_id: int,
    request: Request,
    payload: Optional[SelfRevokeBody] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Grant holder withdraws their own app permission without needing a reviewer."""
    grant = db.query(AppPermission).filter(AppPermission.id == perm_id).first()
    # Missing and other users' rows collapse to the same 404 so existence is not disclosed.
    if grant is None or grant.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="授权记录不存在")
    if not grant.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该授权已被撤销，不可重复操作",
        )

    reason = ((payload.reason if payload else None) or "").strip() or "-"
    client_ip = _client_ip(request)
    app_obj = db.query(Application).filter(Application.id == grant.app_id).first()
    app_code = app_obj.code if app_obj else str(grant.app_id)
    role_label = grant.role
    envs_label = grant.envs

    grant.is_active = False
    grant.updated_at = utc_now()
    db.commit()

    record_audit(
        db,
        username=current_user.username,
        module="PERMISSION",
        action="self_revoke_permission",
        target=f"app:{app_code}/user:{current_user.username}",
        detail=(
            f"grant_id={grant.id}, role={role_label}, envs={envs_label}, "
            f"reason={reason}, client_ip={client_ip}, app_id={grant.app_id}"
        ),
        client_ip=client_ip,
        app_id=grant.app_id,
    )
    return {"revoked": True, "id": grant.id}


def _load_user_map(db: Session, user_ids: Iterable[Optional[int]]) -> Dict[int, User]:
    ids = list({uid for uid in user_ids if uid is not None})
    if not ids:
        return {}
    return {row.id: row for row in db.query(User).filter(User.id.in_(ids)).all()}


@router.get("/apps/{app_id}/grants")
def list_app_grants(
    app_id: int,
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List every still-active grant row of one application, so owners can audit and revoke."""
    app_obj = assert_app_reviewer(db, current_user, app_id)
    query = (
        db.query(AppPermission)
        .filter(AppPermission.app_id == app_id, AppPermission.is_active == True)  # noqa: E712
        .order_by(AppPermission.role.asc(), AppPermission.user_id.asc(), AppPermission.id.asc())
    )
    now = utc_now()
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(query, current_page, size)
    else:
        rows, total = query.all(), None

    app_map = {app_obj.id: app_obj}
    user_map = _load_user_map(db, [row.user_id for row in rows])
    items = [_serialize_permission(row, app_map, user_map, now=now) for row in rows]
    if total is None:
        return items
    return paged_envelope(items, current_page, size, total)


@router.post("/grants/{grant_id}/revoke")
def revoke_app_grant(
    grant_id: int,
    payload: GrantRevokeBody,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    grant = db.query(AppPermission).filter(AppPermission.id == grant_id).first()
    if grant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="授权记录不存在")

    app_obj = assert_app_reviewer(db, current_user, grant.app_id)
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="撤销授权必须填写原因")

    # Same separation as approval: an owner cannot revoke the grant they hold themselves.
    if grant.user_id == current_user.id and current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="负责人不得撤销本人持有的应用授权，请交由管理员处理",
        )
    if not grant.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该授权已被撤销，不可重复操作",
        )

    holder = db.query(User).filter(User.id == grant.user_id).first()
    holder_name = holder.username if holder else str(grant.user_id)
    role_label = grant.role
    envs_label = grant.envs

    grant.is_active = False
    grant.updated_at = utc_now()
    db.commit()

    record_audit(
        db,
        username=current_user.username,
        module="PERMISSION",
        action="revoke_permission",
        target=f"app:{app_obj.code}/user:{holder_name}",
        detail=f"grant_id={grant.id}, role={role_label}, envs={envs_label}, reason={reason}",
        client_ip=_client_ip(request),
        app_id=grant.app_id,
    )
    return {"revoked": True, "id": grant.id, "revoked_by": current_user.username}
