"""AAM Segregation-of-Duties (SoD) and dual-control approval token endpoints."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.governance import get_governance_policy
from backend.aam_portal.models import AamAuditLog, AamDualControlChallenge
from backend.aam_portal.routes.common import ensure_seeded
from backend.aam_portal.service import (
    check_sod_conflicts,
    create_dual_control_challenge,
    has_confirmed_totp,
    issue_dual_control_approval_token,
    list_sod_rules,
    record_aam_audit,
    verify_and_consume_dual_control_token,
    verify_user_totp,
)
from backend.core.database import get_db
from backend.core.security import (
    get_current_user,
    login_ip_limiter,
    login_limiter,
    require_role,
    verify_password,
)
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User

router = APIRouter()


class SodCheckIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    action_or_role: str = Field(..., min_length=1, max_length=64)
    target_resource: Optional[str] = Field(None, max_length=128)
    held_roles: Optional[List[str]] = None
    applicant: Optional[str] = Field(None, max_length=64)
    approver: Optional[str] = Field(None, max_length=64)
    executor: Optional[str] = Field(None, max_length=64)


class DualControlChallengeIn(BaseModel):
    action: str = Field(..., min_length=2, max_length=96)
    resource_id: str = Field(..., min_length=1, max_length=192)
    requester: Optional[str] = Field(None, max_length=64)
    change_request_id: str = Field("", max_length=64)
    reason: str = Field("", max_length=500)
    ttl_seconds: int = Field(300, ge=30, le=3600)


class DualControlApproveIn(BaseModel):
    challenge_id: str = Field(..., min_length=4, max_length=64)
    approver_username: Optional[str] = Field(None, max_length=64)
    approver_password: str = Field(..., min_length=1, max_length=256)
    otp: Optional[str] = Field(None, max_length=12)
    comment: str = Field("", max_length=500)
    action_or_role: Optional[str] = Field(None, max_length=64)
    held_roles: Optional[List[str]] = None
    token_ttl_seconds: int = Field(300, ge=30, le=600)


class DualControlVerifyIn(BaseModel):
    approval_token: str = Field(..., min_length=8, max_length=256)
    action: Optional[str] = Field(None, max_length=96)
    resource_id: Optional[str] = Field(None, max_length=192)
    requester: Optional[str] = Field(None, max_length=64)
    executor: Optional[str] = Field(None, max_length=64)
    # Aliases used by the cross-subsystem hard-gate verifier (backend.services.dual_control).
    operation: Optional[str] = Field(None, max_length=96)
    target: Optional[str] = Field(None, max_length=192)
    username: Optional[str] = Field(None, max_length=64)


def _serialize_dual_control_challenge(row: AamDualControlChallenge) -> Dict[str, Any]:
    return {
        "challenge_id": row.challenge_id,
        "action": row.action,
        "resource_id": row.resource_id,
        "requester": row.requester,
        "change_request_id": row.change_request_id,
        "reason": row.reason,
        "status": row.status,
        "approver": row.approver,
        "comment": row.comment,
        "mfa_verified": bool(row.mfa_verified),
        "approved_at": utc_iso_z(row.approved_at),
        "token_expires_at": utc_iso_z(row.token_expires_at),
        "consumed_at": utc_iso_z(row.consumed_at),
        "consumed_by": row.consumed_by,
        "expires_at": utc_iso_z(row.expires_at),
        "created_at": utc_iso_z(row.created_at),
    }


@router.post("/sod/check")
def sod_check_endpoint(
    request: Request,
    body: SodCheckIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Runtime Segregation-of-Duties (SoD) check endpoint for subsystems and UI."""
    ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    result = check_sod_conflicts(
        db,
        username=body.username,
        action_or_role=body.action_or_role,
        target_resource=body.target_resource,
        held_roles=body.held_roles,
        applicant=body.applicant,
        approver=body.approver,
        executor=body.executor,
        actor=current_user.username,
        ip_address=ip,
        record_audit=True,
    )
    if result["blocked"]:
        db.commit()
        conflict_types = {c["type"] for c in result["conflicts"]}
        http_status = (
            status.HTTP_403_FORBIDDEN
            if conflict_types & {"self_approval", "approver_executor", "self_execution"}
            else status.HTTP_409_CONFLICT
        )
        return JSONResponse(status_code=http_status, content=result)
    return result


@router.get("/sod/conflicts")
def list_sod_conflicts_endpoint(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Return active SoD conflict rules and recent SOD_BLOCKED audit events."""
    ensure_seeded(db)
    rules = list_sod_rules(db)
    events = (
        db.query(AamAuditLog)
        .filter(AamAuditLog.event_type == "SOD_BLOCKED")
        .order_by(AamAuditLog.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "enforced": False,
        "check_endpoint": "/api/v1/aam/sod/check",
        "rules": rules,
        "blocked_events": [
            {
                "id": e.id,
                "actor": e.actor,
                "subject": e.subject,
                "client_id": e.client_id,
                "ip_address": e.ip_address,
                "status": e.status,
                "detail": e.detail,
                "created_at": utc_iso_z(e.created_at),
            }
            for e in events
        ],
    }


@router.get("/dual-control/challenges")
def list_dual_control_challenges_endpoint(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List recent dual-control challenges (never exposes approval token or its hash)."""
    q = db.query(AamDualControlChallenge)
    if status_filter:
        q = q.filter(AamDualControlChallenge.status == status_filter)
    if current_user.role == "viewer":
        q = q.filter(AamDualControlChallenge.requester == current_user.username)
    rows = q.order_by(AamDualControlChallenge.id.desc()).limit(limit).all()
    return {"items": [_serialize_dual_control_challenge(r) for r in rows]}


@router.post("/dual-control/challenge", status_code=status.HTTP_201_CREATED)
def create_dual_control_challenge_endpoint(
    request: Request,
    body: DualControlChallengeIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("operator")),
):
    """Initiate a dual-control review challenge bound to action, resource_id, requester, and TTL."""
    ensure_seeded(db)
    requester = (body.requester or current_user.username).strip()
    if requester != current_user.username and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可代他人发起双人复核请求")
    ip = request.client.host if request.client else "127.0.0.1"
    row = create_dual_control_challenge(
        db,
        action=body.action,
        resource_id=body.resource_id,
        requester=requester,
        actor=current_user.username,
        ttl_seconds=body.ttl_seconds,
        change_request_id=body.change_request_id,
        reason=body.reason,
        ip_address=ip,
    )
    db.commit()
    db.refresh(row)
    return _serialize_dual_control_challenge(row)


@router.post("/dual-control/approve")
def approve_dual_control_endpoint(
    request: Request,
    body: DualControlApproveIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Verify second-person credentials (+ TOTP if enrolled) & SoD, then issue a one-time approval_token."""
    ensure_seeded(db)
    ip = request.client.host if request.client else "127.0.0.1"
    challenge = (
        db.query(AamDualControlChallenge)
        .filter(AamDualControlChallenge.challenge_id == body.challenge_id.strip())
        .first()
    )
    if challenge is None:
        raise HTTPException(status_code=404, detail="双人复核请求不存在")

    now = utc_now()
    if challenge.status == "pending" and now > challenge.expires_at:
        challenge.status = "expired"
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_EXPIRED",
            actor=current_user.username,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail="双人复核请求已过期，无法批准",
        )
        db.commit()
        return JSONResponse(status_code=410, content={"error": "challenge_expired", "detail": "双人复核请求已过期"})
    if challenge.status != "pending":
        return JSONResponse(
            status_code=409,
            content={
                "error": f"challenge_{challenge.status}",
                "detail": f"该复核请求当前状态为 {challenge.status}，不可重复审批",
            },
        )

    approver_name = (body.approver_username or current_user.username).strip()
    limiter_key = f"{ip}|dc_approve|{approver_name}"
    if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip):
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_RATE_LIMITED",
            actor=approver_name,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail="复核人凭据验证失败次数过多，临时锁定",
        )
        db.commit()
        raise HTTPException(status_code=429, detail="复核验证失败次数过多，请稍后再试")

    approver_user = db.query(User).filter(User.username == approver_name).first()
    if (
        approver_user is None
        or not approver_user.is_active
        or not verify_password(body.approver_password, approver_user.password_hash)
    ):
        login_limiter.record_failure(limiter_key)
        login_ip_limiter.record_failure(ip)
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_AUTH_FAILED",
            actor=approver_name,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="failed",
            detail="第二复核人账号或密码校验失败",
        )
        db.commit()
        raise HTTPException(status_code=401, detail="复核人账号或密码校验失败")

    if approver_user.role not in {"operator", "admin"}:
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_DENIED",
            actor=approver_user.username,
            subject=challenge.requester,
            client_id=challenge.challenge_id,
            ip_address=ip,
            status="blocked",
            detail=f"角色 {approver_user.role} 无权执行双人复核审批",
        )
        db.commit()
        raise HTTPException(status_code=403, detail="当前复核人角色无权执行双人复核")

    mfa_verified = False
    gov_policy = get_governance_policy(db)
    approver_has_totp = has_confirmed_totp(db, approver_user.username)
    if approver_has_totp or bool(gov_policy.mfa_enforce_dual_control):
        if not approver_has_totp:
            record_aam_audit(
                db,
                event_type="DUAL_CONTROL_MFA_REQUIRED_BLOCKED",
                actor=approver_user.username,
                subject=challenge.requester,
                client_id=challenge.challenge_id,
                ip_address=ip,
                status="blocked",
                detail="策略强制要求双人复核校验 TOTP MFA，但复核人尚未绑定",
            )
            db.commit()
            raise HTTPException(
                status_code=403,
                detail="策略强制要求双人复核通过 TOTP MFA 二次校验，请复核人先完成 MFA 绑定",
            )
        if not body.otp or verify_user_totp(db, approver_user.username, body.otp) is None:
            login_limiter.record_failure(limiter_key)
            record_aam_audit(
                db,
                event_type="DUAL_CONTROL_MFA_FAILED",
                actor=approver_user.username,
                subject=challenge.requester,
                client_id=challenge.challenge_id,
                ip_address=ip,
                status="failed",
                detail="第二复核人 TOTP 动态口令校验失败",
            )
            db.commit()
            raise HTTPException(status_code=401, detail="复核人已绑定 MFA，请提供有效的 6 位 TOTP 验证码")
        mfa_verified = True

    # Map approval step to "approve" unless caller explicitly passes a role/action to check,
    # so approving a "deploy:prod" challenge is not misclassified as executing it.
    sod_action = body.action_or_role or (
        "approve"
        if challenge.action.strip().lower() in {"execute", "deploy:prod", "deploy"}
        else challenge.action
    )
    sod = check_sod_conflicts(
        db,
        username=approver_user.username,
        action_or_role=sod_action,
        target_resource=challenge.resource_id,
        held_roles=body.held_roles,
        applicant=challenge.requester,
        approver=approver_user.username,
        actor=approver_user.username,
        ip_address=ip,
        record_audit=True,
    )
    if sod["blocked"]:
        db.commit()
        return JSONResponse(status_code=403, content={"detail": sod["reason"], **sod})

    login_limiter.reset(limiter_key)
    try:
        raw_token, ttl = issue_dual_control_approval_token(
            db,
            challenge,
            approver_username=approver_user.username,
            comment=body.comment,
            mfa_verified=mfa_verified,
            token_ttl_seconds=body.token_ttl_seconds,
            submitted_via=current_user.username,
            ip_address=ip,
        )
    except ValueError:
        db.rollback()
        return JSONResponse(
            status_code=409,
            content={"error": "challenge_already_processed", "detail": "该复核请求已被处理"},
        )

    db.commit()
    return {
        "challenge_id": challenge.challenge_id,
        "approval_token": raw_token,
        "action": challenge.action,
        "resource_id": challenge.resource_id,
        "requester": challenge.requester,
        "approver": approver_user.username,
        "change_request_id": challenge.change_request_id,
        "mfa_verified": mfa_verified,
        "ttl_seconds": ttl,
        "expires_at": utc_iso_z(challenge.token_expires_at),
    }


@router.post("/dual-control/verify")
def verify_dual_control_endpoint(
    request: Request,
    body: DualControlVerifyIn,
    db: Session = Depends(get_db),
):
    """Verify and atomically consume a single-use dual-control approval token."""
    ensure_seeded(db)
    authorization = request.headers.get("authorization", "")
    bearer = (
        authorization.split(" ", 1)[1].strip()
        if authorization.lower().startswith("bearer ") and " " in authorization
        else ""
    )
    action = body.action or body.operation
    resource_id = body.resource_id or body.target
    executor = body.executor or body.username
    if bearer and bearer == body.approval_token and bearer.startswith("aam_dc_"):
        consumer = (executor or body.requester or "service").strip() or "service"
    else:
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=bearer) if bearer else None
        current_user = get_current_user(request, credentials, db)
        consumer = current_user.username
    ip = request.client.host if request.client else "127.0.0.1"
    status_code, payload = verify_and_consume_dual_control_token(
        db,
        approval_token=body.approval_token,
        action=action,
        resource_id=resource_id,
        requester=body.requester,
        executor=executor,
        consumer=consumer,
        ip_address=ip,
    )
    if status_code == 200:
        payload["approved_at"] = utc_iso_z(payload.get("approved_at"))
        payload["consumed_at"] = utc_iso_z(payload.get("consumed_at"))
    return JSONResponse(status_code=status_code, content=payload)
