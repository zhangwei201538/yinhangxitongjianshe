from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, hash_password, require_admin, verify_password
from backend.models.models import User
from backend.schemas.schemas import UserOut
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions

router = APIRouter(prefix="/users", tags=["用户与权限管理"])

VALID_ROLES = ("viewer", "operator", "admin")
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


@router.get("", response_model=List[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return [UserOut.model_validate(u) for u in db.query(User).order_by(User.id).all()]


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
        raise HTTPException(status_code=400, detail="用户名已存在")
    _check_password_policy(req.password, req.username)
    user = User(
        username=req.username,
        password_hash=hash_password(req.password),
        full_name=req.full_name or req.username,
        email=req.email or f"{req.username}@aether-ops.local",
        role=req.role,
    )
    db.add(user)
    db.commit()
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
    _check_password_policy(req.new_password, current.username)
    current.password_hash = hash_password(req.new_password)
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
