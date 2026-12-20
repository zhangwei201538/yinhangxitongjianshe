import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.aam_portal.service import change_user_password
from backend.core.config import KNOWN_WEAK_PASSWORDS, password_is_strong, settings
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import (
    VALID_ROLES as _VALID_ROLES,
)
from backend.core.security import (
    get_current_user,
    hash_password,
    require_admin,
    verify_password,
)
from backend.models.models import User
from backend.schemas.schemas import UserOut
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions

router = APIRouter(prefix="/users", tags=["用户与权限管理"])

VALID_ROLES = tuple(sorted(_VALID_ROLES))
MIN_PASSWORD_LEN = 8


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(max_length=256)
    full_name: str = Field("", max_length=128)
    email: str = Field("", max_length=128)
    role: str = "viewer"


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, max_length=128)
    email: Optional[str] = Field(None, max_length=128)
    role: Optional[str] = None
    is_active: Optional[bool] = None


class PasswordReset(BaseModel):
    new_password: str = Field(max_length=256)


class PasswordChange(BaseModel):
    old_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _check_password_policy(pw: str, username: str = "") -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise HTTPException(status_code=400, detail=f"密码长度至少 {MIN_PASSWORD_LEN} 位")
    if (
        pw.strip().lower() in KNOWN_WEAK_PASSWORDS
        or re.fullmatch(r"ops\d{6}", pw.strip().lower())
        or pw.lower().startswith("replace-with")
    ):
        raise HTTPException(status_code=400, detail="密码过于常见或仍为占位值，请使用强随机密码")
    if settings.is_production() and not password_is_strong(pw):
        raise HTTPException(
            status_code=400,
            detail="生产模式密码至少 12 位，并包含大小写字母、数字、符号中的至少三类",
        )
    if username and username.lower() in pw.lower():
        raise HTTPException(status_code=400, detail="密码不能包含用户名")
    if pw.isdigit() or pw.isalpha():
        raise HTTPException(status_code=400, detail="密码需同时包含字母与数字/符号")


def _active_admin_count(db: Session) -> int:
    return db.query(User).filter(User.role == "admin", User.is_active == True).count()  # noqa: E712


def _get_user(db: Session, user_id: int) -> User:
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="用户不存在")
    return u


@router.get("")
def list_users(
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    limit: int = Query(500, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    q = db.query(User).order_by(User.id)
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([UserOut.model_validate(u) for u in rows], current_page, size, total)
    return [UserOut.model_validate(u) for u in q.limit(limit).all()]


@router.post("", response_model=UserOut)
def create_user(
    req: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    if req.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"角色必须是 {VALID_ROLES} 之一")
    if db.query(User).filter(User.username == req.username).first():
        raise HTTPException(status_code=409, detail="用户名已存在")
    _check_password_policy(req.password, req.username)
    user = User(
        username=req.username,
        password_hash=hash_password(req.password),
        full_name=req.full_name or req.username,
        email=req.email or f"{req.username}@aether-ops.local",
        role=req.role,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="用户名已存在") from None
    db.refresh(user)
    record_audit(
        db,
        username=admin.username,
        module="AUTH",
        action="CREATE_USER",
        target=user.username,
        detail=f"创建用户, role={user.role}",
        client_ip=_ip(request),
    )
    return UserOut.model_validate(user)


@router.put("/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    req: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = _get_user(db, user_id)
    data = req.model_dump(exclude_unset=True)

    if "role" in data and data["role"] not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"角色必须是 {VALID_ROLES} 之一")

    # Lockout protection: never remove the last active admin, never self-demote/disable.
    demoting = user.role == "admin" and data.get("role", "admin") != "admin"
    disabling = user.is_active and data.get("is_active") is False
    if user.id == admin.id and (demoting or disabling):
        raise HTTPException(status_code=400, detail="不能降级或禁用自己的账号")
    if user.role == "admin" and (demoting or disabling) and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="不能移除最后一个可用的管理员")

    security_changed = (
        ("role" in data and data["role"] != user.role)
        or ("is_active" in data and data["is_active"] != user.is_active)
    )
    if security_changed:
        user.token_version = int(user.token_version or 0) + 1
    for k, v in data.items():
        setattr(user, k, v)
    db.commit()
    db.refresh(user)
    record_audit(
        db,
        username=admin.username,
        module="AUTH",
        action="UPDATE_USER",
        target=user.username,
        detail=f"更新用户字段: {list(data.keys())}",
        client_ip=_ip(request),
    )
    if security_changed:
        invalidate_user_sessions(user.username, "管理员更新了账号安全状态（角色或启用状态）")
    return UserOut.model_validate(user)


@router.post("/{user_id}/reset-password")
def reset_password(
    user_id: int,
    req: PasswordReset,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = _get_user(db, user_id)
    _check_password_policy(req.new_password, user.username)
    user.password_hash = hash_password(req.new_password)
    user.token_version = int(user.token_version or 0) + 1
    db.commit()
    record_audit(
        db,
        username=admin.username,
        module="AUTH",
        action="RESET_PASSWORD",
        target=user.username,
        detail="管理员重置用户密码",
        client_ip=_ip(request),
    )
    invalidate_user_sessions(user.username, "管理员重置了密码")
    return {"status": "ok"}


@router.post("/me/change-password")
def change_own_password(
    req: PasswordChange,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    if not verify_password(req.old_password, current.password_hash):
        record_audit(
            db,
            username=current.username,
            module="AUTH",
            action="CHANGE_PASSWORD_FAILED",
            target=current.username,
            detail="原密码校验失败",
            client_ip=_ip(request),
            status="failed",
        )
        raise HTTPException(status_code=400, detail="原密码错误")
    changed, error = change_user_password(
        db,
        current,
        req.new_password,
        actor=current.username,
        ip_address=_ip(request),
    )
    if not changed:
        record_audit(
            db,
            username=current.username,
            module="AUTH",
            action="CHANGE_PASSWORD_FAILED",
            target=current.username,
            detail=f"新口令校验失败: {error}",
            client_ip=_ip(request),
            status="failed",
        )
        raise HTTPException(status_code=400, detail=error or "新口令不符合口令策略")
    db.commit()
    record_audit(
        db,
        username=current.username,
        module="AUTH",
        action="CHANGE_PASSWORD",
        target=current.username,
        detail="用户修改自己的密码",
        client_ip=_ip(request),
    )
    invalidate_user_sessions(current.username, "用户修改了密码")
    return {"status": "ok"}


@router.delete("/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = _get_user(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="不能删除自己的账号")
    if user.role == "admin" and user.is_active and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="不能删除最后一个可用的管理员")
    target = user.username
    db.delete(user)
    db.commit()
    record_audit(
        db,
        username=admin.username,
        module="AUTH",
        action="DELETE_USER",
        target=target,
        detail="管理员删除用户；已签发令牌将因用户不存在而失效",
        client_ip=_ip(request),
    )
    invalidate_user_sessions(target, "管理员删除了账号")
    return {"status": "deleted", "username": target}
