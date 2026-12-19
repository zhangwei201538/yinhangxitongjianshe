"""JIT privilege grant lifecycle and expiry reclamation."""
from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.models.pam import PrivilegeGrant
from backend.services.audit_service import record_audit

MAX_JIT_MINUTES = 120


def grant_request_no(now=None) -> str:
    stamp = now or utc_now()
    return f"JIT-{stamp:%Y%m%d}-{secrets.token_hex(3).upper()}"


def effective_grant(grant: PrivilegeGrant, now=None) -> bool:
    current = now or utc_now()
    return (
        grant.status == "active"
        and grant.starts_at is not None
        and grant.expires_at is not None
        and grant.starts_at <= current < grant.expires_at
    )


def check_active_grant(
    db: Session,
    *,
    username: str,
    asset_id: int,
    operation: str,
    client_ip: str = "127.0.0.1",
) -> Optional[PrivilegeGrant]:
    """Return an active grant, reclaiming every expired row encountered on the way."""
    now = utc_now()
    candidates = (
        db.query(PrivilegeGrant)
        .filter(PrivilegeGrant.applicant == username, PrivilegeGrant.status == "active")
        .order_by(PrivilegeGrant.expires_at.asc())
        .all()
    )
    changed = False
    for row in candidates:
        if row.expires_at is None or row.expires_at <= now:
            row.status = "expired"
            row.revoked_at = now
            row.revoked_by = "system:jit-expiry"
            row.revoke_reason = "授权到期自动回收"
            row.updated_at = now
            changed = True
            record_audit(
                db,
                username="system",
                module="PAM",
                action="JIT_GRANT_EXPIRED",
                target=row.request_no,
                detail=f"JIT 授权到期自动回收：user={row.applicant}, asset={row.asset_id}, operation={row.operation}",
                client_ip=client_ip,
                commit=False,
            )
    if changed:
        db.commit()
    for row in candidates:
        if row.status != "active" or not effective_grant(row, now):
            continue
        if row.asset_id != asset_id:
            continue
        if row.operation not in {operation, "*"} and not (
            row.operation.endswith(".*") and operation.startswith(row.operation[:-1])
        ):
            continue
        return row
    return None


def approve_grant_fields(row: PrivilegeGrant, *, approver: str, comment: str) -> None:
    now = utc_now()
    row.status = "active"
    row.approved_by = approver
    row.approval_comment = comment
    row.approved_at = now
    row.starts_at = now
    row.expires_at = now + timedelta(minutes=max(1, min(MAX_JIT_MINUTES, int(row.duration_minutes or 60))))
    row.updated_at = now


def expire_privilege_grants(db: Optional[Session] = None, *, client_ip: str = "127.0.0.1") -> int:
    """Reclaim expired grants. Safe to call from the scheduler and from request checks."""
    owns_session = db is None
    session = db or SessionLocal()
    try:
        now = utc_now()
        rows = (
            session.query(PrivilegeGrant)
            .filter(PrivilegeGrant.status == "active", PrivilegeGrant.expires_at <= now)
            .order_by(PrivilegeGrant.id.asc())
            .all()
        )
        for row in rows:
            row.status = "expired"
            row.revoked_at = now
            row.revoked_by = "system:jit-expiry"
            row.revoke_reason = "授权到期自动回收"
            row.updated_at = now
            record_audit(
                session,
                username="system",
                module="PAM",
                action="JIT_GRANT_EXPIRED",
                target=row.request_no,
                detail=f"JIT 授权到期自动回收：user={row.applicant}, asset={row.asset_id}, operation={row.operation}",
                client_ip=client_ip,
                commit=False,
            )
        if rows:
            session.commit()
        return len(rows)
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()
