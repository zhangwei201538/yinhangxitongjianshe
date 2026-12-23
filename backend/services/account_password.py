"""Self-service password change shared by /auth/change-password and /users/me/change-password."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.aam_portal.service import change_user_password
from backend.core.security import verify_password
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions


def self_change_password(db: Session, user: User, *, old_password: str, new_password: str, client_ip: str) -> None:
    if not verify_password(old_password, user.password_hash):
        record_audit(
            db,
            username=user.username,
            module="AUTH",
            action="CHANGE_PASSWORD_FAILED",
            target=user.username,
            detail="原密码校验失败",
            client_ip=client_ip,
            status="failed",
        )
        raise HTTPException(status_code=400, detail="原密码错误")
    changed, error = change_user_password(
        db,
        user,
        new_password,
        actor=user.username,
        ip_address=client_ip,
    )
    if not changed:
        record_audit(
            db,
            username=user.username,
            module="AUTH",
            action="CHANGE_PASSWORD_FAILED",
            target=user.username,
            detail=f"新口令校验失败: {error}",
            client_ip=client_ip,
            status="failed",
        )
        raise HTTPException(status_code=400, detail=error or "新口令不符合口令策略")
    db.commit()
    record_audit(
        db,
        username=user.username,
        module="AUTH",
        action="CHANGE_PASSWORD",
        target=user.username,
        detail="用户修改自己的密码",
        client_ip=client_ip,
    )
    invalidate_user_sessions(user.username, "用户修改了密码")
