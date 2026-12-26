"""Triad roles (three-powers separation), org-scope claims, governance MFA flags, and approval delegation."""
from __future__ import annotations

import secrets
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamApprovalDelegation,
    AamGovernancePolicy,
    AamUserProfile,
)
from backend.aam_portal.service import record_aam_audit, revoke_user_aam_sessions
from backend.core.time_utils import utc_iso_z, utc_now

# Bank three-powers separation (三权分立): strictly mutually exclusive roles.
TRIAD_EXCLUSIVE_ROLES = frozenset({"sys_admin", "sec_admin", "auditor"})
SUPPORTED_TRIAD_ROLES = frozenset({"sys_admin", "sec_admin", "auditor", "operator", "viewer"})
HIGH_RISK_LOGIN_ROLES = frozenset({"admin", "sys_admin", "sec_admin", "auditor"})

LEGACY_TO_TRIAD_ROLE: Dict[str, str] = {
    "admin": "sys_admin",
    "operator": "operator",
    "viewer": "viewer",
    "sys_admin": "sys_admin",
    "sec_admin": "sec_admin",
    "auditor": "auditor",
}

TRIAD_ROLE_LABELS: Dict[str, str] = {
    "sys_admin": "系统管理员",
    "sec_admin": "安全保密员",
    "auditor": "安全审计员",
    "operator": "运维操作员",
    "viewer": "只读观察员",
}

ALLOWED_DELEGATION_SCOPES = frozenset(
    {"change_approval", "dual_control", "permission_request", "release_approval", "*"}
)

MAX_DELEGATION_DAYS = 90


def _naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def map_legacy_to_triad_role(role: Optional[str]) -> str:
    norm = (role or "").strip().lower()
    return LEGACY_TO_TRIAD_ROLE.get(norm, "viewer")


def get_governance_policy(db: Session) -> AamGovernancePolicy:
    row = (
        db.query(AamGovernancePolicy)
        .filter(AamGovernancePolicy.policy_key == "default")
        .first()
    )
    if row is None:
        row = AamGovernancePolicy(
            policy_key="default",
            mfa_enforce_dual_control=False,
            mfa_enforce_high_risk_login=False,
            updated_by="sec_admin",
        )
        db.add(row)
        db.flush()
    return row


def update_governance_policy(
    db: Session,
    *,
    mfa_enforce_dual_control: Optional[bool] = None,
    mfa_enforce_high_risk_login: Optional[bool] = None,
    actor: str,
) -> AamGovernancePolicy:
    row = get_governance_policy(db)
    if mfa_enforce_dual_control is not None:
        row.mfa_enforce_dual_control = bool(mfa_enforce_dual_control)
    if mfa_enforce_high_risk_login is not None:
        row.mfa_enforce_high_risk_login = bool(mfa_enforce_high_risk_login)
    row.updated_by = actor
    db.flush()
    return row


def get_user_identity_claims(
    db: Session,
    username: str,
    legacy_role: str,
) -> Dict[str, Any]:
    """Return triad_role, department, and business_line claims for OIDC tokens and UserInfo."""
    profile = db.query(AamUserProfile).filter(AamUserProfile.username == username).first()
    triad_role = (
        profile.triad_role
        if profile and profile.triad_role in SUPPORTED_TRIAD_ROLES
        else map_legacy_to_triad_role(legacy_role)
    )
    return {
        "triad_role": triad_role,
        "department": (profile.department if profile else "") or "",
        "business_line": (profile.business_line if profile else "") or "",
    }


def check_triad_role_mutex(
    target_role: str,
    held_roles: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """Reject assigning a triad role that conflicts with any already held exclusive role."""
    norm_target = (target_role or "").strip().lower()
    if norm_target not in TRIAD_EXCLUSIVE_ROLES:
        return None
    for existing in held_roles or []:
        norm_existing = (existing or "").strip().lower()
        if norm_existing in TRIAD_EXCLUSIVE_ROLES and norm_existing != norm_target:
            existing_lbl = TRIAD_ROLE_LABELS.get(norm_existing, norm_existing)
            target_lbl = TRIAD_ROLE_LABELS.get(norm_target, norm_target)
            return (
                f"违反三权分立原则：用户已持有 '{norm_existing}'（{existing_lbl}），"
                f"禁止兼任 '{norm_target}'（{target_lbl}）"
            )
    return None


def assign_triad_role(
    db: Session,
    *,
    username: str,
    triad_role: str,
    department: str = "",
    business_line: str = "",
    held_roles: Optional[Sequence[str]] = None,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> tuple[int, Dict[str, Any]]:
    """Assign a triad role and org scope, enforcing three-powers mutual exclusion."""
    norm_role = (triad_role or "").strip().lower()
    if norm_role not in SUPPORTED_TRIAD_ROLES:
        return 400, {
            "error": "invalid_triad_role",
            "detail": f"不支持的角色标识: {triad_role}，允许值: {', '.join(sorted(SUPPORTED_TRIAD_ROLES))}",
        }

    # Check explicit held_roles for mutual exclusion (e.g. caller testing combined binding).
    mutex_err = check_triad_role_mutex(norm_role, held_roles)
    if mutex_err:
        record_aam_audit(
            db,
            event_type="TRIAD_ROLE_MUTEX_BLOCKED",
            actor=actor,
            subject=username,
            client_id="aam-triad-rbac",
            ip_address=ip_address,
            status="blocked",
            detail=mutex_err,
        )
        db.commit()
        return 409, {"error": "triad_role_conflict", "detail": mutex_err}

    profile = db.query(AamUserProfile).filter(AamUserProfile.username == username).first()
    previous_triad_role = profile.triad_role if profile is not None else None
    if profile is None:
        profile = AamUserProfile(
            username=username,
            triad_role=norm_role,
            department=(department or "").strip(),
            business_line=(business_line or "").strip(),
            assigned_by=actor,
        )
        db.add(profile)
    else:
        profile.triad_role = norm_role
        profile.department = (department or "").strip()
        profile.business_line = (business_line or "").strip()
        profile.assigned_by = actor
    db.flush()

    from backend.models.models import User

    target_user = db.query(User).filter(User.username == username).first()
    effective_prev = (
        previous_triad_role
        if previous_triad_role is not None
        else (map_legacy_to_triad_role(target_user.role) if target_user is not None else None)
    )
    if target_user is not None and effective_prev != norm_role:
        target_user.token_version = int(getattr(target_user, "token_version", 0) or 0) + 1
        revoke_user_aam_sessions(
            db,
            username,
            reason="triad_role_changed",
            actor=actor,
            ip_address=ip_address,
        )

    record_aam_audit(
        db,
        event_type="TRIAD_ROLE_ASSIGNED",
        actor=actor,
        subject=username,
        client_id="aam-triad-rbac",
        ip_address=ip_address,
        status="success",
        detail=(
            f"分配三权分立角色 username={username} triad_role={norm_role} "
            f"dept={profile.department or '-'} biz={profile.business_line or '-'}"
        ),
    )
    db.commit()
    db.refresh(profile)
    return 200, serialize_user_profile(profile)


def serialize_user_profile(profile: AamUserProfile) -> Dict[str, Any]:
    return {
        "username": profile.username,
        "triad_role": profile.triad_role,
        "triad_role_label": TRIAD_ROLE_LABELS.get(profile.triad_role, profile.triad_role),
        "department": profile.department,
        "business_line": profile.business_line,
        "assigned_by": profile.assigned_by,
        "updated_at": utc_iso_z(profile.updated_at),
    }


def _windows_overlap(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and start_b < end_a


def _has_delegation_cycle(
    db: Session,
    *,
    delegator: str,
    delegatee: str,
    starts_at: datetime,
    ends_at: datetime,
    now: datetime,
) -> bool:
    """Detect whether adding delegator -> delegatee creates a cycle among active overlapping delegations."""
    active_rows = (
        db.query(AamApprovalDelegation)
        .filter(
            AamApprovalDelegation.status == "active",
            AamApprovalDelegation.ends_at > now,
        )
        .all()
    )
    adjacency: Dict[str, List[str]] = {}
    for row in active_rows:
        if _windows_overlap(_naive_utc(row.starts_at), _naive_utc(row.ends_at), starts_at, ends_at):
            adjacency.setdefault(row.delegator.lower(), []).append(row.delegatee.lower())

    target = delegator.lower()
    queue: deque[str] = deque([delegatee.lower()])
    visited = {delegatee.lower()}
    while queue:
        current = queue.popleft()
        if current == target:
            return True
        for nxt in adjacency.get(current, []):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return False


def create_delegation(
    db: Session,
    *,
    delegator: str,
    delegatee: str,
    scopes: Sequence[str],
    starts_at: datetime,
    ends_at: datetime,
    reason: str,
    actor: str,
    ip_address: str = "127.0.0.1",
) -> tuple[int, Dict[str, Any]]:
    norm_delegator = (delegator or "").strip()
    norm_delegatee = (delegatee or "").strip()
    now = utc_now()
    s_at = _naive_utc(starts_at)
    e_at = _naive_utc(ends_at)

    if not norm_delegator or not norm_delegatee:
        return 400, {"error": "invalid_participants", "detail": "委托人与代理人不能为空"}

    if norm_delegator.lower() == norm_delegatee.lower():
        record_aam_audit(
            db,
            event_type="DELEGATION_SELF_BLOCKED",
            actor=actor,
            subject=norm_delegator,
            client_id="aam-delegation",
            ip_address=ip_address,
            status="blocked",
            detail=f"拦截自代理申请：{norm_delegator} -> {norm_delegatee}",
        )
        db.commit()
        return 400, {"error": "self_delegation_forbidden", "detail": "禁止将审批权限代理给自己"}

    if e_at <= s_at:
        return 400, {"error": "invalid_time_window", "detail": "代理结束时间必须晚于开始时间"}

    if e_at <= now:
        return 400, {"error": "expired_time_window", "detail": "代理结束时间必须晚于当前时间"}

    if e_at - s_at > timedelta(days=MAX_DELEGATION_DAYS):
        return 400, {"error": "window_too_long", "detail": f"单次审批代理时长不得超过 {MAX_DELEGATION_DAYS} 天"}

    normalized_scopes = sorted({str(s).strip() for s in scopes if str(s).strip()}) or ["change_approval"]
    unsupported = [s for s in normalized_scopes if s not in ALLOWED_DELEGATION_SCOPES]
    if unsupported:
        return 400, {"error": "invalid_scope", "detail": f"不支持的代理范围: {', '.join(unsupported)}"}

    if _has_delegation_cycle(
        db,
        delegator=norm_delegator,
        delegatee=norm_delegatee,
        starts_at=s_at,
        ends_at=e_at,
        now=now,
    ):
        record_aam_audit(
            db,
            event_type="DELEGATION_CYCLE_BLOCKED",
            actor=actor,
            subject=f"{norm_delegator}->{norm_delegatee}",
            client_id="aam-delegation",
            ip_address=ip_address,
            status="blocked",
            detail=f"拦截循环审批代理链：{norm_delegator} -> {norm_delegatee}",
        )
        db.commit()
        return 409, {
            "error": "circular_delegation_forbidden",
            "detail": f"检测到循环代理链（{norm_delegator} ↔ {norm_delegatee}），禁止创建",
        }

    delegation_id = f"dlg_{secrets.token_hex(8)}"
    row = AamApprovalDelegation(
        delegation_id=delegation_id,
        delegator=norm_delegator,
        delegatee=norm_delegatee,
        scopes=normalized_scopes,
        reason=(reason or "").strip(),
        starts_at=s_at,
        ends_at=e_at,
        status="active",
        created_by=actor,
        created_at=now,
    )
    db.add(row)
    record_aam_audit(
        db,
        event_type="DELEGATION_CREATED",
        actor=actor,
        subject=f"{norm_delegator}->{norm_delegatee}",
        client_id=delegation_id,
        ip_address=ip_address,
        status="success",
        detail=(
            f"创建审批代理 {norm_delegator} -> {norm_delegatee} "
            f"scopes={','.join(normalized_scopes)} window={s_at.isoformat()}~{e_at.isoformat()}"
        ),
    )
    db.commit()
    db.refresh(row)
    return 201, serialize_delegation(row, now=now)


def serialize_delegation(row: AamApprovalDelegation, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    ref_now = now or utc_now()
    eff_status = row.status
    if eff_status == "active" and _naive_utc(row.ends_at) <= ref_now:
        eff_status = "expired"
    return {
        "delegation_id": row.delegation_id,
        "delegator": row.delegator,
        "delegatee": row.delegatee,
        "scopes": list(row.scopes or []),
        "reason": row.reason,
        "starts_at": utc_iso_z(row.starts_at),
        "ends_at": utc_iso_z(row.ends_at),
        "status": eff_status,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "revoked_at": utc_iso_z(row.revoked_at),
        "revoked_by": row.revoked_by,
    }


def list_delegations(
    db: Session,
    *,
    username: Optional[str] = None,
    include_inactive: bool = True,
) -> List[Dict[str, Any]]:
    now = utc_now()
    # Persist expired status lazily so DB audits and queries stay consistent.
    active_expired = (
        db.query(AamApprovalDelegation)
        .filter(AamApprovalDelegation.status == "active", AamApprovalDelegation.ends_at <= now)
        .all()
    )
    if active_expired:
        for row in active_expired:
            row.status = "expired"
        db.commit()

    q = db.query(AamApprovalDelegation)
    if username:
        q = q.filter(
            (AamApprovalDelegation.delegator == username)
            | (AamApprovalDelegation.delegatee == username)
        )
    if not include_inactive:
        q = q.filter(AamApprovalDelegation.status == "active")
    rows = q.order_by(AamApprovalDelegation.id.desc()).all()
    return [serialize_delegation(r, now=now) for r in rows]


def revoke_delegation(
    db: Session,
    *,
    delegation_id: str,
    actor: str,
    is_admin: bool,
    ip_address: str = "127.0.0.1",
) -> tuple[int, Dict[str, Any]]:
    row = (
        db.query(AamApprovalDelegation)
        .filter(AamApprovalDelegation.delegation_id == delegation_id)
        .first()
    )
    if row is None:
        return 404, {"error": "not_found", "detail": "审批代理记录不存在"}
    if not is_admin and row.delegator.lower() != actor.lower():
        return 403, {"error": "forbidden", "detail": "仅委托人本人或管理员可撤销该审批代理"}
    if row.status == "revoked":
        return 200, serialize_delegation(row)
    row.status = "revoked"
    row.revoked_at = utc_now()
    row.revoked_by = actor
    record_aam_audit(
        db,
        event_type="DELEGATION_REVOKED",
        actor=actor,
        subject=f"{row.delegator}->{row.delegatee}",
        client_id=row.delegation_id,
        ip_address=ip_address,
        status="success",
        detail=f"撤销审批代理 {row.delegator} -> {row.delegatee}",
    )
    db.commit()
    db.refresh(row)
    return 200, serialize_delegation(row)


def resolve_active_delegatees(
    db: Session,
    *,
    delegator: str,
    scope: str,
    at_time: Optional[datetime] = None,
) -> List[str]:
    """Return currently active, non-expired delegatees authorized for `scope`."""
    ref = _naive_utc(at_time) if at_time else utc_now()
    rows = (
        db.query(AamApprovalDelegation)
        .filter(
            AamApprovalDelegation.delegator == delegator,
            AamApprovalDelegation.status == "active",
            AamApprovalDelegation.starts_at <= ref,
            AamApprovalDelegation.ends_at > ref,
        )
        .all()
    )
    result: List[str] = []
    for row in rows:
        scopes = set(row.scopes or [])
        if "*" in scopes or scope in scopes:
            if row.delegatee not in result:
                result.append(row.delegatee)
    return result
