"""Startup account hardening.

Rules (OPS_DEMO_MODE=false, the default):
  * never create the demo operator `sre_ops`;
  * create the configured admin only when OPS_ADMIN_PASS is explicitly set;
  * rotate an existing admin whose stored hash still verifies the well-known
    default `admin123` to OPS_ADMIN_PASS (never touch a manually changed password);
  * disable an existing `sre_ops` that still verifies the demo password `ops123456`
    (never touch a manually changed password);
  * refuse startup when a safe admin password cannot be established.

Rules (OPS_DEMO_MODE=true): seed demo admin + `sre_ops` on an empty database exactly
as before; fixed demo credentials are allowed but logged loudly.

Every action is idempotent: repeated starts do not rewrite hashes, re-disable accounts,
or append duplicate audit rows.
"""
import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.security import hash_password, verify_password
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.session_control import invalidate_user_sessions

logger = logging.getLogger("uvicorn.error")

KNOWN_DEFAULT_ADMIN_PASSWORD = "admin123"
DEMO_OPERATOR_USERNAME = "sre_ops"
DEMO_OPERATOR_PASSWORD = "ops123456"


class AccountBootstrapError(RuntimeError):
    """Raised when non-demo startup cannot establish a safe admin credential."""


@dataclass
class AccountBootstrapResult:
    admin_created: bool = False
    admin_rotated: bool = False
    operator_disabled: bool = False


def effective_admin_password() -> Optional[str]:
    """Return the bootstrap admin password, or None when non-demo mode has no configured one."""
    configured = settings.DEFAULT_ADMIN_PASS
    if configured:
        return configured
    if settings.DEMO_MODE:
        return KNOWN_DEFAULT_ADMIN_PASSWORD
    return None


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


def bootstrap_account_security(db: Session) -> AccountBootstrapResult:
    result = AccountBootstrapResult()
    was_empty = db.query(User).count() == 0
    admin_username = settings.DEFAULT_ADMIN_USER
    admin = db.query(User).filter(User.username == admin_username).first()
    password = effective_admin_password()

    if settings.DEMO_MODE:
        logger.warning(
            "[SECURITY] OPS_DEMO_MODE=true：演示模式已启用，admin/%s 使用固定演示口令，切勿用于生产！",
            DEMO_OPERATOR_USERNAME,
        )
        if admin is None:
            if not password:
                raise AccountBootstrapError("演示模式未能解析 admin 初始口令")
            admin = User(
                username=admin_username,
                password_hash=hash_password(password),
                full_name="首席架构师 (Admin)",
                role="admin",
                email="admin@aether-ops.io",
            )
            db.add(admin)
            db.commit()
            result.admin_created = True
        # Preserve legacy demo seeding: only when the database originally had no users.
        if was_empty:
            operator = db.query(User).filter(User.username == DEMO_OPERATOR_USERNAME).first()
            if operator is None:
                db.add(
                    User(
                        username=DEMO_OPERATOR_USERNAME,
                        password_hash=hash_password(DEMO_OPERATOR_PASSWORD),
                        full_name="值班运维工程师",
                        role="operator",
                        email="sre@aether-ops.io",
                    )
                )
                db.commit()
        return result

    # ---- non-demo mode ------------------------------------------------------------------
    if admin is None:
        if not password:
            raise AccountBootstrapError(
                f"非演示模式启动被拒绝：未设置 OPS_ADMIN_PASS，且数据库中不存在管理员账号 {admin_username}。"
                "请设置强随机 OPS_ADMIN_PASS，或显式设置 OPS_DEMO_MODE=true 进入演示模式。"
            )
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
        if password == KNOWN_DEFAULT_ADMIN_PASSWORD:
            logger.warning(
                "[SECURITY] 非演示模式下 OPS_ADMIN_PASS 为众所周知默认口令 admin123；请立即修改"
            )
    else:
        admin_is_default = verify_password(KNOWN_DEFAULT_ADMIN_PASSWORD, admin.password_hash)
        if admin_is_default:
            if not password:
                raise AccountBootstrapError(
                    f"非演示模式启动被拒绝：管理员 {admin_username} 仍使用众所周知默认口令 admin123。"
                    "请设置 OPS_ADMIN_PASS 以自动轮换，或显式设置 OPS_DEMO_MODE=true 进入演示模式。"
                )
            if verify_password(password, admin.password_hash):
                # Explicitly configured to the same known default: no state/audit change,
                # but never let this pass silently.
                logger.warning(
                    "[SECURITY] 管理员 %s 仍使用默认口令 admin123（OPS_ADMIN_PASS 亦为默认值）；请立即修改",
                    admin_username,
                )
            else:
                admin.password_hash = hash_password(password)
                db.commit()
                _audit(
                    db,
                    action="SECURITY_ROTATE_DEFAULT_ADMIN_PASSWORD",
                    target=admin_username,
                    detail="检测到默认口令 admin123，已按 OPS_ADMIN_PASS 自动轮换；旧会话因密码指纹变化失效",
                )
                result.admin_rotated = True
                invalidate_user_sessions(admin_username, "启动时轮换默认管理员口令")
                logger.warning(
                    "[SECURITY] 管理员 %s 的默认口令 admin123 已自动轮换为 OPS_ADMIN_PASS；请确认并妥善保管",
                    admin_username,
                )

    operator = db.query(User).filter(User.username == DEMO_OPERATOR_USERNAME).first()
    if operator is not None and verify_password(DEMO_OPERATOR_PASSWORD, operator.password_hash):
        if operator.is_active:
            operator.is_active = False
            db.commit()
            _audit(
                db,
                action="SECURITY_DISABLE_DEMO_OPERATOR",
                target=DEMO_OPERATOR_USERNAME,
                detail="检测到演示口令 ops123456，已禁用该账号；如为真实账号请人工改密后重新启用",
            )
            result.operator_disabled = True
            invalidate_user_sessions(DEMO_OPERATOR_USERNAME, "启动时禁用演示口令账号")
            logger.warning(
                "[SECURITY] 非演示模式：已禁用仍使用演示口令 %s 的账号 %s",
                DEMO_OPERATOR_PASSWORD,
                DEMO_OPERATOR_USERNAME,
            )
        else:
            logger.info("[SECURITY] 演示账号 %s 已处于禁用状态，保持不动", DEMO_OPERATOR_USERNAME)

    return result
