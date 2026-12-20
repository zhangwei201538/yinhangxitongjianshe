"""Dual-control single-use approval token service (A-14)."""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.aam_portal.models import AamDualControlChallenge
from backend.aam_portal.services.crypto_audit import record_aam_audit
from backend.aam_portal.services.sod import check_sod_conflicts
from backend.core.time_utils import utc_now


def hash_approval_token(raw_token: str) -> str:
    """Return hex SHA-256 digest of a raw dual-control approval token."""
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def create_dual_control_challenge(
    db: Session,
    *,
    action: str,
    resource_id: str,
    requester: str,
    actor: str,
    ttl_seconds: int = 300,
    change_request_id: str = "",
    reason: str = "",
    ip_address: str = "127.0.0.1",
) -> AamDualControlChallenge:
    """Persist a pending dual-control review challenge and log it to the audit chain."""
    now = utc_now()
    bounded_ttl = max(30, min(int(ttl_seconds), 3600))
    challenge_id = f"dc_{secrets.token_hex(10)}"
    row = AamDualControlChallenge(
        challenge_id=challenge_id,
        action=action.strip(),
        resource_id=resource_id.strip(),
        requester=requester.strip(),
        change_request_id=(change_request_id or "").strip(),
        reason=(reason or "").strip(),
        status="pending",
        expires_at=now + timedelta(seconds=bounded_ttl),
        created_at=now,
    )
    db.add(row)
    db.flush()
    record_aam_audit(
        db,
        event_type="DUAL_CONTROL_CHALLENGE_CREATED",
        actor=actor,
        subject=row.requester,
        client_id=row.challenge_id,
        ip_address=ip_address,
        status="success",
        detail=(
            f"发起双人复核请求 action={row.action} resource={row.resource_id} "
            f"cr={row.change_request_id or '-'} ttl={bounded_ttl}s"
        ),
    )
    return row


def issue_dual_control_approval_token(
    db: Session,
    challenge: AamDualControlChallenge,
    *,
    approver_username: str,
    comment: str,
    mfa_verified: bool,
    token_ttl_seconds: int = 300,
    submitted_via: str = "",
    ip_address: str = "127.0.0.1",
) -> tuple[str, int]:
    """Mark a pending challenge approved and store only the SHA-256 hash of a one-time token."""
    now = utc_now()
    bounded_ttl = max(30, min(int(token_ttl_seconds), 600))
    raw_token = f"aam_dc_{secrets.token_urlsafe(32)}"
    token_hash = hash_approval_token(raw_token)
    expires_at = now + timedelta(seconds=bounded_ttl)

    updated = (
        db.query(AamDualControlChallenge)
        .filter(
            AamDualControlChallenge.id == challenge.id,
            AamDualControlChallenge.status == "pending",
        )
        .update(
            {
                "status": "approved",
                "approver": approver_username,
                "comment": (comment or "").strip(),
                "mfa_verified": bool(mfa_verified),
                "approval_token_hash": token_hash,
                "approved_at": now,
                "token_expires_at": expires_at,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        raise ValueError("challenge_already_processed")

    challenge.status = "approved"
    challenge.approver = approver_username
    challenge.comment = (comment or "").strip()
    challenge.mfa_verified = bool(mfa_verified)
    challenge.approval_token_hash = token_hash
    challenge.approved_at = now
    challenge.token_expires_at = expires_at

    via_suffix = f" submitted_via={submitted_via}" if submitted_via and submitted_via != approver_username else ""
    record_aam_audit(
        db,
        event_type="DUAL_CONTROL_APPROVED",
        actor=approver_username,
        subject=challenge.requester,
        client_id=challenge.challenge_id,
        ip_address=ip_address,
        status="success",
        detail=(
            f"双人复核通过并签发一次性令牌 action={challenge.action} "
            f"resource={challenge.resource_id} mfa={bool(mfa_verified)}{via_suffix}"
        ),
    )
    return raw_token, bounded_ttl


def verify_and_consume_dual_control_token(
    db: Session,
    *,
    approval_token: str,
    action: Optional[str] = None,
    resource_id: Optional[str] = None,
    requester: Optional[str] = None,
    executor: Optional[str] = None,
    consumer: str = "system",
    ip_address: str = "127.0.0.1",
) -> tuple[int, Dict[str, Any]]:
    """Validate and atomically consume a single-use approval token. Returns (http_status, payload)."""
    token_hash = hash_approval_token(approval_token)
    row = (
        db.query(AamDualControlChallenge)
        .filter(AamDualControlChallenge.approval_token_hash == token_hash)
        .first()
    )
    if row is None:
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_VERIFY_FAILED",
            actor=consumer,
            client_id="dual-control",
            ip_address=ip_address,
            status="blocked",
            detail="双人复核令牌校验失败：令牌不存在或无效",
        )
        db.commit()
        return 404, {
            "valid": False,
            "consumed": False,
            "error": "token_not_found",
            "detail": "双人复核令牌无效或不存在",
        }

    now = utc_now()
    if row.status == "consumed":
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_REPLAY_BLOCKED",
            actor=consumer,
            subject=row.requester,
            client_id=row.challenge_id,
            ip_address=ip_address,
            status="blocked",
            detail=f"拦截重放双人复核令牌 action={row.action} resource={row.resource_id}",
        )
        db.commit()
        return 409, {
            "valid": False,
            "consumed": False,
            "error": "token_replayed",
            "detail": "双人复核令牌已被消费，禁止重放",
        }

    if row.status == "expired" or (row.token_expires_at is not None and now > row.token_expires_at):
        row.status = "expired"
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_EXPIRED",
            actor=consumer,
            subject=row.requester,
            client_id=row.challenge_id,
            ip_address=ip_address,
            status="blocked",
            detail=f"双人复核令牌已过期 action={row.action} resource={row.resource_id}",
        )
        db.commit()
        return 410, {
            "valid": False,
            "consumed": False,
            "error": "token_expired",
            "detail": "双人复核令牌已过期，请重新发起复核",
        }

    if row.status != "approved":
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_VERIFY_FAILED",
            actor=consumer,
            subject=row.requester,
            client_id=row.challenge_id,
            ip_address=ip_address,
            status="blocked",
            detail=f"双人复核令牌状态非法：{row.status}",
        )
        db.commit()
        return 409, {
            "valid": False,
            "consumed": False,
            "error": "token_invalid_state",
            "detail": f"双人复核令牌当前状态不可用（{row.status}）",
        }

    if (
        (action and action.strip() != row.action)
        or (resource_id and resource_id.strip() != row.resource_id)
        or (requester and requester.strip().lower() != row.requester.lower())
    ):
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_SCOPE_MISMATCH",
            actor=consumer,
            subject=row.requester,
            client_id=row.challenge_id,
            ip_address=ip_address,
            status="blocked",
            detail=f"双人复核令牌绑定范围不匹配 expected=({row.action},{row.resource_id},{row.requester})",
        )
        db.commit()
        return 403, {
            "valid": False,
            "consumed": False,
            "error": "scope_mismatch",
            "detail": "令牌绑定的操作、资源或申请人不匹配",
        }

    # Prevent approver from executing the same approved change when executor is specified.
    if executor:
        sod = check_sod_conflicts(
            db,
            username=executor.strip(),
            action_or_role="execute",
            target_resource=row.resource_id,
            approver=row.approver,
            executor=executor.strip(),
            actor=consumer,
            ip_address=ip_address,
            record_audit=True,
        )
        if sod["blocked"]:
            db.commit()
            return 403, {
                "valid": False,
                "consumed": False,
                "error": "sod_blocked",
                "detail": sod["reason"],
                **sod,
            }

    updated = (
        db.query(AamDualControlChallenge)
        .filter(
            AamDualControlChallenge.id == row.id,
            AamDualControlChallenge.status == "approved",
        )
        .update(
            {
                "status": "consumed",
                "consumed_at": now,
                "consumed_by": consumer,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        record_aam_audit(
            db,
            event_type="DUAL_CONTROL_REPLAY_BLOCKED",
            actor=consumer,
            subject=row.requester,
            client_id=row.challenge_id,
            ip_address=ip_address,
            status="blocked",
            detail=f"并发重放拦截 challenge={row.challenge_id}",
        )
        db.commit()
        return 409, {
            "valid": False,
            "consumed": False,
            "error": "token_replayed",
            "detail": "双人复核令牌已被消费，禁止重放",
        }

    record_aam_audit(
        db,
        event_type="DUAL_CONTROL_CONSUMED",
        actor=consumer,
        subject=row.requester,
        client_id=row.challenge_id,
        ip_address=ip_address,
        status="success",
        detail=(
            f"双人复核令牌校验通过并已原子消费 approver={row.approver} "
            f"action={row.action} resource={row.resource_id}"
        ),
    )
    db.commit()
    return 200, {
        "valid": True,
        "consumed": True,
        "challenge_id": row.challenge_id,
        "action": row.action,
        "resource_id": row.resource_id,
        "requester": row.requester,
        "approver": row.approver,
        "change_request_id": row.change_request_id,
        "mfa_verified": bool(row.mfa_verified),
        "approved_at": row.approved_at,
        "consumed_at": now,
        "consumed_by": consumer,
    }
