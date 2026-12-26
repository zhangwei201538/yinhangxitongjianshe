"""AAM RBAC matrix, security policies, password lifecycle, triad roles, and delegations."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.governance import (
    TRIAD_EXCLUSIVE_ROLES,
    TRIAD_ROLE_LABELS,
    assign_triad_role,
    create_delegation,
    get_governance_policy,
    list_delegations,
    map_legacy_to_triad_role,
    revoke_delegation,
    update_governance_policy,
)
from backend.aam_portal.models import AamPolicyConfig, AamRbacMatrix, AamUserProfile
from backend.aam_portal.routes.common import ensure_seeded
from backend.aam_portal.service import (
    change_user_password,
    get_or_create_password_state,
    record_aam_audit,
)
from backend.core.database import get_db
from backend.core.security import (
    get_current_user,
    login_ip_limiter,
    login_limiter,
    require_role,
    verify_password,
)
from backend.core.time_utils import utc_iso_z
from backend.models.models import User

router = APIRouter()


class RbacMatrixItemIn(BaseModel):
    role_code: str
    role_name: str
    app_code: str = "global"
    permissions: List[str] = Field(default_factory=list)
    sod_conflicts: List[str] = Field(default_factory=list)
    description: str = ""


class RbacMatrixSaveIn(BaseModel):
    items: List[RbacMatrixItemIn]


class PolicyUpdateIn(BaseModel):
    mfa_required: bool = True
    mfa_methods: List[str] = Field(default_factory=lambda: ["totp"])
    pkce_s256_required: bool = True
    session_timeout_minutes: int = Field(30, ge=5, le=1440)
    idle_lock_minutes: int = Field(15, ge=1, le=240)
    max_concurrent_sessions: int = Field(3, ge=1, le=20)
    password_rotation_days: int = Field(90, ge=15, le=365)
    mfa_enforce_dual_control: Optional[bool] = None
    mfa_enforce_high_risk_login: Optional[bool] = None


class PasswordChangeIn(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=1)


class RequirePasswordChangeIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    must_change: bool = True


class TriadRoleAssignIn(BaseModel):
    triad_role: str = Field(..., min_length=2, max_length=32)
    department: str = Field("", max_length=128)
    business_line: str = Field("", max_length=128)
    held_roles: Optional[List[str]] = None


class DelegationCreateIn(BaseModel):
    delegator: Optional[str] = Field(None, max_length=64)
    delegatee: str = Field(..., min_length=1, max_length=64)
    scopes: List[str] = Field(default_factory=lambda: ["change_approval"])
    starts_at: datetime
    ends_at: datetime
    reason: str = Field("", max_length=500)


@router.get("/rbac")
def get_rbac_matrix(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    ensure_seeded(db)
    rows = db.query(AamRbacMatrix).order_by(AamRbacMatrix.id.asc()).all()
    return {
        # The reference matrix still takes no part in runtime authorization, and nothing
        # calls the SoD engine automatically yet; report what is actually in effect.
        "enforced": False,
        "enforcement_note": (
            "参考模型，不参与运行时鉴权（运行时使用 users.role：viewer/operator/admin）；"
            "SoD 互斥与四眼规则可经 POST /api/v1/aam/sod/check 校验并写入审计链，目前尚无运行时拦截点自动调用"
        ),
        "sod_check_available": True,
        "items": [
            {
                "id": r.id,
                "role_code": r.role_code,
                "role_name": r.role_name,
                "app_code": r.app_code,
                "permissions": r.permissions or [],
                "sod_conflicts": r.sod_conflicts or [],
                "description": r.description,
                "updated_by": r.updated_by,
                "updated_at": utc_iso_z(r.updated_at),
            }
            for r in rows
        ],
    }


@router.put("/rbac")
def save_rbac_matrix(
    body: RbacMatrixSaveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    ensure_seeded(db)
    role_codes = {item.role_code for item in body.items}
    existing_rows = (
        db.query(AamRbacMatrix).filter(AamRbacMatrix.role_code.in_(role_codes)).all()
        if role_codes
        else []
    )
    existing_by_key = {(row.role_code, row.app_code): row for row in existing_rows}
    for item in body.items:
        key = (item.role_code, item.app_code)
        row = existing_by_key.get(key)
        if row is None:
            row = AamRbacMatrix(
                role_code=item.role_code,
                role_name=item.role_name,
                app_code=item.app_code,
                permissions=item.permissions,
                sod_conflicts=item.sod_conflicts,
                description=item.description,
                updated_by=current_user.username,
            )
            db.add(row)
            existing_by_key[key] = row
        else:
            row.role_name = item.role_name
            row.permissions = item.permissions
            row.sod_conflicts = item.sod_conflicts
            row.description = item.description
            row.updated_by = current_user.username
    record_aam_audit(
        db,
        event_type="RBAC_MATRIX_SAVED",
        actor=current_user.username,
        detail=f"保存 RBAC 角色权限矩阵（{len(body.items)} 条角色规则）",
    )
    db.commit()
    return get_rbac_matrix(db=db, _user=current_user)


@router.get("/policies")
def get_policies(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    ensure_seeded(db)
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    gov = get_governance_policy(db)
    return {
        "mfa_required": p.mfa_required,
        "mfa_methods": p.mfa_methods or [],
        "supported_mfa_methods": ["totp"],
        "pkce_s256_required": p.pkce_s256_required,
        "session_timeout_minutes": p.session_timeout_minutes,
        "idle_lock_minutes": p.idle_lock_minutes,
        "max_concurrent_sessions": p.max_concurrent_sessions,
        "password_rotation_days": p.password_rotation_days,
        "password_rotation_enforced": True,
        "mfa_enforce_dual_control": bool(gov.mfa_enforce_dual_control),
        "mfa_enforce_high_risk_login": bool(gov.mfa_enforce_high_risk_login),
        "updated_by": p.updated_by,
        "updated_at": utc_iso_z(p.updated_at),
    }


@router.put("/policies")
def update_policies(
    body: PolicyUpdateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    ensure_seeded(db)
    unsupported = [m for m in body.mfa_methods if m not in {"totp"}]
    if unsupported:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 MFA 方式: {', '.join(unsupported)}（当前仅支持 totp）",
        )
    p = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    for field in (
        "mfa_required",
        "mfa_methods",
        "pkce_s256_required",
        "session_timeout_minutes",
        "idle_lock_minutes",
        "max_concurrent_sessions",
        "password_rotation_days",
    ):
        setattr(p, field, getattr(body, field))
    p.updated_by = current_user.username
    if body.mfa_enforce_dual_control is not None or body.mfa_enforce_high_risk_login is not None:
        update_governance_policy(
            db,
            mfa_enforce_dual_control=body.mfa_enforce_dual_control,
            mfa_enforce_high_risk_login=body.mfa_enforce_high_risk_login,
            actor=current_user.username,
        )
    record_aam_audit(
        db,
        event_type="POLICY_UPDATED",
        actor=current_user.username,
        detail=(
            f"更新 MFA 与会话策略（MFA={body.mfa_required}, 超时={body.session_timeout_minutes}m, "
            f"双人复核强制MFA={body.mfa_enforce_dual_control}, 高危登录强制MFA={body.mfa_enforce_high_risk_login}）"
        ),
    )
    db.commit()
    return get_policies(db=db, _user=current_user)


@router.post("/password/change")
def api_change_password(
    request: Request,
    body: PasswordChangeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ip = request.client.host if request.client else "127.0.0.1"
    # Re-authenticating with the current password is a password oracle: throttle it.
    limiter_key = f"{ip}|aam|{current_user.username}"
    if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip):
        raise HTTPException(status_code=429, detail="登录失败次数过多，请稍后再试")
    if not verify_password(body.current_password, current_user.password_hash):
        login_limiter.record_failure(limiter_key)
        login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="PASSWORD_CHANGE_FAILED",
            actor=current_user.username,
            subject=current_user.username,
            client_id="aam-portal",
            ip_address=ip,
            status="failed",
            detail="控制台改密前当前口令验证失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="当前口令错误")
    ok, err = change_user_password(db, current_user, body.new_password, actor=current_user.username, ip_address=ip)
    if not ok:
        raise HTTPException(status_code=400, detail=err or "新口令不符合安全策略")
    login_limiter.reset(limiter_key)
    db.commit()
    return {"ok": True, "username": current_user.username}


@router.post("/password/require-change")
def api_require_password_change(
    body: RequirePasswordChangeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    target = db.query(User).filter(User.username == body.username.strip()).first()
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    state = get_or_create_password_state(db, target)
    state.must_change_password = bool(body.must_change)
    record_aam_audit(
        db,
        event_type="PASSWORD_FORCE_CHANGE_FLAGGED",
        actor=current_user.username,
        subject=target.username,
        client_id="aam-portal",
        status="success",
        detail=f"设置用户 {target.username} 下次登录强制修改口令={state.must_change_password}",
    )
    db.commit()
    return {"ok": True, "username": target.username, "must_change_password": state.must_change_password}


@router.get("/triad-roles")
def list_triad_roles(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    users = db.query(User).order_by(User.id.asc()).all()
    profiles = {p.username: p for p in db.query(AamUserProfile).all()}
    items = []
    for u in users:
        prof = profiles.get(u.username)
        triad_role = prof.triad_role if prof else map_legacy_to_triad_role(u.role)
        items.append(
            {
                "username": u.username,
                "full_name": u.full_name,
                "legacy_role": u.role,
                "triad_role": triad_role,
                "triad_role_label": TRIAD_ROLE_LABELS.get(triad_role, triad_role),
                "department": prof.department if prof else "",
                "business_line": prof.business_line if prof else "",
                "is_active": bool(u.is_active),
                "assigned_by": prof.assigned_by if prof else "legacy-map",
                "updated_at": utc_iso_z(prof.updated_at) if prof else None,
            }
        )
    return {
        "exclusive_roles": sorted(TRIAD_EXCLUSIVE_ROLES),
        "role_labels": TRIAD_ROLE_LABELS,
        "items": items,
    }


@router.put("/triad-roles/{username}")
def update_triad_role_endpoint(
    username: str,
    request: Request,
    body: TriadRoleAssignIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    ensure_seeded(db)
    target = db.query(User).filter(User.username == username.strip()).first()
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = assign_triad_role(
        db,
        username=target.username,
        triad_role=body.triad_role,
        department=body.department,
        business_line=body.business_line,
        held_roles=body.held_roles,
        actor=current_user.username,
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)


@router.get("/delegations")
def get_delegations_endpoint(
    username: Optional[str] = Query(None),
    include_inactive: bool = Query(True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    filter_user = username.strip() if username else None
    if current_user.role != "admin" and filter_user and filter_user.lower() != current_user.username.lower():
        raise HTTPException(status_code=403, detail="仅管理员可查询他人的审批代理记录")
    effective_user = filter_user if current_user.role == "admin" else current_user.username
    return {
        "items": list_delegations(
            db,
            username=effective_user,
            include_inactive=include_inactive,
        )
    }


@router.post("/delegations", status_code=status.HTTP_201_CREATED)
def create_delegation_endpoint(
    request: Request,
    body: DelegationCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    ensure_seeded(db)
    delegator = (body.delegator or current_user.username).strip()
    if delegator.lower() != current_user.username.lower() and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可代他人设置审批代理")
    if db.query(User).filter(User.username == body.delegatee.strip()).first() is None:
        raise HTTPException(status_code=404, detail="指定的代理人账号不存在")
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = create_delegation(
        db,
        delegator=delegator,
        delegatee=body.delegatee,
        scopes=body.scopes,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        reason=body.reason,
        actor=current_user.username,
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)


@router.delete("/delegations/{delegation_id}")
def delete_delegation_endpoint(
    delegation_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = revoke_delegation(
        db,
        delegation_id=delegation_id,
        actor=current_user.username,
        is_admin=current_user.role == "admin",
        ip_address=ip,
    )
    return JSONResponse(status_code=status_code, content=payload)
