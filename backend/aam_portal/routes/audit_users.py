"""AAM audit logs, chain verification, TOTP MFA enrollment, and demo purge endpoints."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamAuditLog, AamMfaCredential, AamSession
from backend.aam_portal.routes.common import ensure_seeded
from backend.aam_portal.service import (
    generate_totp_secret,
    record_aam_audit,
    revoke_user_aam_sessions,
    verify_aam_audit_chain,
    verify_totp,
    verify_user_totp,
)
from backend.core.crypto import decrypt_text, encrypt_text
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
from backend.services.session_control import invalidate_user_sessions

router = APIRouter()


class MfaEnrollIn(BaseModel):
    current_password: Optional[str] = Field(None, max_length=256)
    current_otp: Optional[str] = Field(None, max_length=12)


class MfaVerifyIn(BaseModel):
    code: str = Field(..., min_length=6, max_length=12)


class MfaDeleteIn(BaseModel):
    current_password: Optional[str] = None
    username: Optional[str] = None


class PurgeDemoIn(BaseModel):
    confirm: bool = False


@router.get("/audit")
def list_aam_audit(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    q = db.query(AamAuditLog)
    if status_filter:
        q = q.filter(AamAuditLog.status == status_filter)
    rows = q.order_by(AamAuditLog.id.desc()).limit(limit).all()
    return {
        "items": [
            {
                "id": a.id,
                "event_type": a.event_type,
                "actor": a.actor,
                "subject": a.subject,
                "client_id": a.client_id,
                "ip_address": a.ip_address,
                "status": a.status,
                "detail": a.detail,
                "prev_hash": a.prev_hash,
                "entry_hash": a.entry_hash,
                "seeded_demo": bool(a.seeded_demo),
                "created_at": utc_iso_z(a.created_at),
            }
            for a in rows
        ]
    }


@router.get("/audit/verify")
def verify_audit_chain_endpoint(
    db: Session = Depends(get_db),
    _current_user: User = Depends(require_role("auditor")),
):
    return verify_aam_audit_chain(db)


@router.get("/mfa/status")
def get_mfa_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == current_user.username)
        .first()
    )
    return {
        "username": current_user.username,
        "enrolled": cred is not None,
        "confirmed": bool(cred and cred.confirmed_at is not None),
        "rotation_pending": bool(cred and cred.confirmed_at is not None and cred.pending_secret_encrypted),
        "created_at": utc_iso_z(cred.created_at) if cred else None,
        "confirmed_at": utc_iso_z(cred.confirmed_at) if cred and cred.confirmed_at else None,
    }


@router.post("/mfa/enroll")
def enroll_mfa(
    request: Request,
    body: Optional[MfaEnrollIn] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ip = request.client.host if request.client else "127.0.0.1"
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == current_user.username)
        .first()
    )

    # Already-confirmed factor: require re-authentication (current password + current OTP)
    # and stage the new secret in pending_secret_encrypted without disturbing the active factor.
    if cred is not None and cred.confirmed_at is not None:
        limiter_key = f"{ip}|mfa_rotate|{current_user.username}"
        if login_limiter.is_blocked(limiter_key) or login_ip_limiter.is_blocked(ip):
            record_aam_audit(
                db,
                event_type="MFA_ROTATION_DENIED",
                actor=current_user.username,
                subject=current_user.username,
                client_id="aam-portal",
                ip_address=ip,
                status="blocked",
                detail="MFA 轮换再认证失败次数过多，已临时锁定",
            )
            db.commit()
            raise HTTPException(status_code=429, detail="验证失败次数过多，请稍后再试")

        pwd = body.current_password if body else None
        otp = (body.current_otp or "").strip() if body else ""
        if not pwd or not verify_password(pwd, current_user.password_hash):
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="MFA_ROTATION_DENIED",
                actor=current_user.username,
                subject=current_user.username,
                client_id="aam-portal",
                ip_address=ip,
                status="failed",
                detail="轮换已确认 MFA 因子时当前密码校验失败或缺失",
            )
            db.commit()
            raise HTTPException(status_code=401, detail="轮换已绑定的 MFA 需校验当前密码与现有动态口令")

        if not otp or verify_user_totp(db, current_user.username, otp) is None:
            login_limiter.record_failure(limiter_key)
            login_ip_limiter.record_failure(ip)
            record_aam_audit(
                db,
                event_type="MFA_ROTATION_DENIED",
                actor=current_user.username,
                subject=current_user.username,
                client_id="aam-portal",
                ip_address=ip,
                status="failed",
                detail="轮换已确认 MFA 因子时现有动态口令校验失败或缺失",
            )
            db.commit()
            raise HTTPException(status_code=401, detail="轮换已绑定的 MFA 需提供有效的现有 6 位动态口令")

        login_limiter.reset(limiter_key)
        secret = generate_totp_secret()
        cred.pending_secret_encrypted = encrypt_text(secret)
        cred.pending_created_at = utc_now()
        record_aam_audit(
            db,
            event_type="MFA_ROTATION_INITIATED",
            actor=current_user.username,
            subject=current_user.username,
            client_id="aam-portal",
            ip_address=ip,
            status="success",
            detail="发起 TOTP MFA 因子轮换（新因子待校验，旧因子保持有效）",
        )
        db.commit()
        return {
            "username": current_user.username,
            "secret": secret,
            "otpauth_uri": f"otpauth://totp/AAM:{current_user.username}?secret={secret}&issuer=AAM",
            "rotation_pending": True,
        }

    # First-time enrollment (or re-generating an unconfirmed initial secret)
    secret = generate_totp_secret()
    encrypted = encrypt_text(secret)
    if cred is None:
        cred = AamMfaCredential(
            username=current_user.username,
            secret_encrypted=encrypted,
            confirmed_at=None,
            last_used_step=-1,
            pending_secret_encrypted=None,
            pending_created_at=None,
        )
        db.add(cred)
    else:
        cred.secret_encrypted = encrypted
        cred.confirmed_at = None
        cred.last_used_step = -1
        cred.pending_secret_encrypted = None
        cred.pending_created_at = None
    record_aam_audit(
        db,
        event_type="MFA_ENROLL_INITIATED",
        actor=current_user.username,
        subject=current_user.username,
        client_id="aam-portal",
        ip_address=ip,
        status="success",
        detail="发起首次 TOTP MFA 绑定",
    )
    db.commit()
    return {
        "username": current_user.username,
        "secret": secret,
        "otpauth_uri": f"otpauth://totp/AAM:{current_user.username}?secret={secret}&issuer=AAM",
        "rotation_pending": False,
    }


@router.post("/mfa/verify")
def verify_mfa_enrollment(
    request: Request,
    body: MfaVerifyIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ip = request.client.host if request.client else "127.0.0.1"
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == current_user.username)
        .first()
    )
    if cred is None:
        raise HTTPException(status_code=400, detail="TOTP 验证码无效或未发起绑定")

    # Staged rotation completion: verify against pending_secret_encrypted, keep old factor intact on failure.
    if cred.confirmed_at is not None and cred.pending_secret_encrypted:
        try:
            pending_secret = decrypt_text(cred.pending_secret_encrypted)
        except Exception:
            raise HTTPException(status_code=400, detail="待轮换 TOTP 密钥不可用，请重新发起轮换") from None
        matched_step = verify_totp(pending_secret, body.code, last_used_step=-1)
        if matched_step is None:
            record_aam_audit(
                db,
                event_type="MFA_ROTATION_FAILED",
                actor=current_user.username,
                subject=current_user.username,
                client_id="aam-portal",
                ip_address=ip,
                status="failed",
                detail="待轮换新 TOTP 因子校验失败（旧因子维持有效）",
            )
            db.commit()
            raise HTTPException(status_code=400, detail="新 TOTP 验证码无效，旧 MFA 因子保持有效")

        now = utc_now()
        cred.secret_encrypted = cred.pending_secret_encrypted
        cred.pending_secret_encrypted = None
        cred.pending_created_at = None
        cred.confirmed_at = now
        cred.last_used_step = matched_step

        if hasattr(current_user, "token_version"):
            current_user.token_version = int(getattr(current_user, "token_version", 0) or 0) + 1
        revoke_user_aam_sessions(
            db,
            current_user.username,
            reason="mfa_rotated",
            actor=current_user.username,
            ip_address=ip,
        )
        record_aam_audit(
            db,
            event_type="MFA_ROTATED",
            actor=current_user.username,
            subject=current_user.username,
            client_id="aam-portal",
            ip_address=ip,
            status="success",
            detail="用户完成 TOTP MFA 因子安全轮换并吊销既有会话",
        )
        db.commit()
        invalidate_user_sessions(current_user.username, "MFA 因子已完成轮换，请重新登录")
        return {"ok": True, "confirmed_at": utc_iso_z(cred.confirmed_at), "rotated": True}

    verified_cred = verify_user_totp(db, current_user.username, body.code, allow_unconfirmed=True)
    if verified_cred is None:
        raise HTTPException(status_code=400, detail="TOTP 验证码无效或未发起绑定")
    if verified_cred.confirmed_at is None:
        verified_cred.confirmed_at = utc_now()
    record_aam_audit(
        db,
        event_type="MFA_ENROLLED",
        actor=current_user.username,
        subject=current_user.username,
        client_id="aam-portal",
        ip_address=ip,
        detail="用户完成 TOTP MFA 绑定并验证通过",
    )
    db.commit()
    return {"ok": True, "confirmed_at": utc_iso_z(verified_cred.confirmed_at), "rotated": False}


@router.delete("/mfa")
def reset_mfa(
    body: Optional[MfaDeleteIn] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target_username = (body.username if body and body.username else current_user.username).strip()
    if target_username != current_user.username:
        if current_user.role != "admin":
            raise HTTPException(status_code=403, detail="仅管理员可重置他人 MFA")
    else:
        pwd = body.current_password if body else None
        if not pwd or not verify_password(pwd, current_user.password_hash):
            raise HTTPException(status_code=401, detail="当前密码错误，无法解除 MFA 绑定")

    cred = db.query(AamMfaCredential).filter(AamMfaCredential.username == target_username).first()
    if cred is None:
        raise HTTPException(status_code=404, detail="该用户尚未绑定 MFA")
    db.delete(cred)
    record_aam_audit(
        db,
        event_type="MFA_RESET",
        actor=current_user.username,
        subject=target_username,
        detail=f"重置用户 {target_username} 的 TOTP MFA 凭据",
    )
    db.commit()
    return {"ok": True, "username": target_username}


@router.post("/maintenance/purge-demo")
def purge_demo_data(
    body: PurgeDemoIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sessions_q = db.query(AamSession).filter(AamSession.seeded_demo.is_(True))
    audits_q = db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(True))
    sessions_count = sessions_q.count()
    audits_count = audits_q.count()
    if not body.confirm:
        return {
            "dry_run": True,
            "sessions_to_delete": sessions_count,
            "audits_to_delete": audits_count,
            "deleted_sessions": 0,
            "deleted_audits": 0,
        }

    deleted_sessions = sessions_q.delete(synchronize_session=False)
    deleted_audits = audits_q.delete(synchronize_session=False)
    record_aam_audit(
        db,
        event_type="AAM_DEMO_PURGED",
        actor=current_user.username,
        detail=f"清理演示种子数据：会话 {deleted_sessions} 条、审计 {deleted_audits} 条",
    )
    db.commit()
    return {
        "dry_run": False,
        "sessions_to_delete": sessions_count,
        "audits_to_delete": audits_count,
        "deleted_sessions": deleted_sessions,
        "deleted_audits": deleted_audits,
    }
