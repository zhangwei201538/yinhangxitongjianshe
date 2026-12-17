"""Idempotent startup account hardening.

Rules (all modes):
  * the initial administrator password must come from ``OPS_ADMIN_PASS``;
  * no fixed demo operator account or hard-coded password is ever seeded;
  * a pre-existing admin still using a known default password is rotated to the
    configured password, or startup is refused when no strong one is configured;
  * the legacy shared demo operator account is disabled outside explicit demo mode;
  * production additionally rejects weak/placeholder bootstrap passwords.

``OPS_SEED_DEMO=true`` only enables demonstration business fixtures; accounts still
come from environment configuration. Every change is audited without recording a password.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.config import KNOWN_WEAK_PASSWORDS, password_is_strong, settings
from backend.core.security import hash_password, verify_password
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions

logger = logging.getLogger("uvicorn.error")

LEGACY_ADMIN_PASSWORDS = tuple(
    value for value in ("admin123", "admin@123") if value in KNOWN_WEAK_PASSWORDS
)
LEGACY_DEMO_OPERATOR_USERNAME = "sre_ops"


class AccountBootstrapError(RuntimeError):
    """Raised when startup cannot establish or verify a safe admin credential."""


@dataclass
class AccountBootstrapResult:
    admin_created: bool = False
    admin_rotated: bool = False
    operator_disabled: bool = False


def effective_admin_password() -> Optional[str]:
    """The bootstrap admin password strictly comes from OPS_ADMIN_PASS."""
    configured = (settings.DEFAULT_ADMIN_PASS or "").strip()
    return configured or None


def _audit(db: Session, action: str, target: str, detail: str) -> None:
    record_audit(
        db,
        username="system",
        module="AUTH",
        action=action,
        target=target,
        detail=detail,
        client_ip="127.0.0.1",
        status="success",
    )


def _validate_bootstrap_password(password: str, username: str) -> None:
    if settings.is_production() and not password_is_strong(password):
        raise AccountBootstrapError(
            "启动被拒绝：生产模式 OPS_ADMIN_PASS 必须是至少 12 位、包含大小写/数字/符号中"
            "至少三类的强密码，且不得为公开占位值或常见弱口令。"
        )
    if not password and not settings.SEED_DEMO:
        raise AccountBootstrapError(
            f"启动被拒绝：未设置 OPS_ADMIN_PASS，无法创建管理员 {username}。"
        )


def bootstrap_account_security(db: Session) -> AccountBootstrapResult:
    result = AccountBootstrapResult()
    admin_username = settings.DEFAULT_ADMIN_USER
    admin = db.query(User).filter(User.username == admin_username).first()
    password = effective_admin_password()

    if admin is None:
        if not password:
            raise AccountBootstrapError(
                f"启动被拒绝：未设置 OPS_ADMIN_PASS，且数据库中不存在管理员账号 {admin_username}。"
                "管理员初始密码必须来自环境变量 OPS_ADMIN_PASS。"
            )
        _validate_bootstrap_password(password, admin_username)
        admin = User(
            username=admin_username,
            password_hash=hash_password(password),
            full_name="系统管理员",
            role="admin",
            email="admin@aether-ops.io",
        )
        db.add(admin)
        db.commit()
        result.admin_created = True
        logger.info("[SECURITY] 已使用 OPS_ADMIN_PASS 创建管理员 %s", admin_username)
    else:
        admin_uses_known_default = any(
            verify_password(candidate, admin.password_hash) for candidate in LEGACY_ADMIN_PASSWORDS
        )
        if admin_uses_known_default:
            if not password:
                raise AccountBootstrapError(
                    f"启动被拒绝：管理员 {admin_username} 仍使用已知弱口令，"
                    "请设置强 OPS_ADMIN_PASS 以自动轮换。"
                )
            _validate_bootstrap_password(password, admin_username)
            if not verify_password(password, admin.password_hash):
                admin.password_hash = hash_password(password)
                admin.token_version = int(admin.token_version or 0) + 1
                db.commit()
                _audit(
                    db,
                    action="SECURITY_ROTATE_DEFAULT_ADMIN_PASSWORD",
                    target=admin_username,
                    detail="检测到已知默认口令，已按 OPS_ADMIN_PASS 自动轮换；旧凭据已失效",
                )
                result.admin_rotated = True
                invalidate_user_sessions(admin_username, "启动时轮换默认管理员口令")
        elif password and settings.is_production():
            # Even an existing admin must not be left with a weak configured bootstrap password.
            _validate_bootstrap_password(password, admin_username)

    # The legacy shared demo operator was provisioned with one publicly known password.
    # It is no longer created; outside explicit demo mode an existing account is disabled
    # so old installations cannot retain an unmodified shared credential. Admin can reset
    # the password and re-enable it intentionally.
    if not settings.SEED_DEMO:
        operator = db.query(User).filter(User.username == LEGACY_DEMO_OPERATOR_USERNAME).first()
        if operator is not None and operator.is_active:
            operator.is_active = False
            operator.token_version = int(operator.token_version or 0) + 1
            db.commit()
            _audit(
                db,
                action="SECURITY_DISABLE_LEGACY_DEMO_OPERATOR",
                target=LEGACY_DEMO_OPERATOR_USERNAME,
                detail="禁用旧版固定演示运维账号；管理员重置密码后可显式重新启用",
            )
            result.operator_disabled = True
            invalidate_user_sessions(
                LEGACY_DEMO_OPERATOR_USERNAME, "启动时禁用旧版固定演示账号"
            )
            logger.warning(
                "[SECURITY] 非演示模式：已禁用旧版固定演示账号 %s，请改用 OPS_ADMIN_PASS 管理的账号",
                LEGACY_DEMO_OPERATOR_USERNAME,
            )
    return result
