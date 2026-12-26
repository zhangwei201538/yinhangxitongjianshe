"""Password lifecycle, complexity, history reuse, and rotation enforcement (A-8)."""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.aam_portal.models import AamPasswordPolicyState
from backend.aam_portal.services.crypto_audit import record_aam_audit
from backend.aam_portal.services.mfa_sessions import get_default_policy, revoke_user_aam_sessions
from backend.core.security import hash_password, verify_password
from backend.core.time_utils import utc_now

PASSWORD_HISTORY_DEPTH = 5


def validate_password_complexity(password: str) -> Optional[str]:
    """Enforce bank-grade password complexity; returns error message or None if valid."""
    pwd = password or ""
    if len(pwd) < 12:
        return "新口令长度至少需要 12 位"
    if not any(ch.isupper() for ch in pwd):
        return "新口令必须包含至少一个大写字母"
    if not any(ch.islower() for ch in pwd):
        return "新口令必须包含至少一个小写字母"
    if not any(ch.isdigit() for ch in pwd):
        return "新口令必须包含至少一个数字"
    if not any(not ch.isalnum() for ch in pwd):
        return "新口令必须包含至少一个特殊字符"
    return None


def get_or_create_password_state(db: Session, user: Any) -> AamPasswordPolicyState:
    state = (
        db.query(AamPasswordPolicyState)
        .filter(AamPasswordPolicyState.username == user.username)
        .first()
    )
    if state is None:
        state = AamPasswordPolicyState(
            username=user.username,
            password_changed_at=getattr(user, "created_at", None) or utc_now(),
            must_change_password=False,
            history_hashes=[],
        )
        db.add(state)
        db.flush()
    return state


def check_password_change_required(db: Session, user: Any) -> tuple[bool, Optional[str]]:
    """Return (required, reason) when first-login forced change or rotation expiry triggers."""
    state = get_or_create_password_state(db, user)
    if state.must_change_password:
        return True, "首次登录或管理员要求修改口令，请立即更新口令后继续"
    policy = get_default_policy(db)
    rotation_days = (
        max(1, int(policy.password_rotation_days))
        if policy and policy.password_rotation_days
        else 90
    )
    changed_at = state.password_changed_at or utc_now()
    if utc_now() - changed_at >= timedelta(days=rotation_days):
        return True, f"口令已超过 {rotation_days} 天轮换周期，请先修改口令后继续"
    return False, None


def change_user_password(
    db: Session,
    user: Any,
    new_password: str,
    *,
    actor: Optional[str] = None,
    ip_address: str = "127.0.0.1",
    history_depth: int = PASSWORD_HISTORY_DEPTH,
) -> tuple[bool, Optional[str]]:
    """Validate complexity & history reuse, then update user password hash and lifecycle state."""
    err = validate_password_complexity(new_password)
    if err:
        return False, err

    if verify_password(new_password, user.password_hash):
        return False, "新口令不能与当前口令相同"

    state = get_or_create_password_state(db, user)
    recent_hashes = list(state.history_hashes or [])[-history_depth:]
    for old_hash in recent_hashes:
        if isinstance(old_hash, str) and verify_password(new_password, old_hash):
            return False, f"新口令不能与最近 {history_depth} 次历史口令重复"

    # Keep only PBKDF2 hashes of prior passwords; never store plaintext.
    updated_history = (recent_hashes + [user.password_hash])[-history_depth:]
    user.password_hash = hash_password(new_password)
    if hasattr(user, "token_version"):
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    state.history_hashes = updated_history
    state.password_changed_at = utc_now()
    state.must_change_password = False

    revoke_user_aam_sessions(
        db,
        user.username,
        reason="password_changed",
        actor=actor or user.username,
        ip_address=ip_address,
    )

    record_aam_audit(
        db,
        event_type="PASSWORD_CHANGED",
        actor=actor or user.username,
        subject=user.username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"用户 {user.username} 完成口令更新（已校验复杂度与最近 {history_depth} 次历史口令）",
    )
    db.flush()
    return True, None
