"""RFC 6238 TOTP MFA and AAM session policy enforcement services."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamMfaCredential,
    AamOidcClient,
    AamPolicyConfig,
    AamSession,
)
from backend.aam_portal.services.crypto_audit import record_aam_audit
from backend.core.crypto import decrypt_text
from backend.core.security import verify_password
from backend.core.time_utils import utc_now


def generate_totp_secret() -> str:
    """Return a 20-byte base32-encoded TOTP secret without padding."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_base32_secret(secret: str) -> bytes:
    cleaned = secret.strip().upper().replace(" ", "")
    padded = cleaned + "=" * (-len(cleaned) % 8)
    return base64.b32decode(padded, casefold=True)


def totp_code(secret: str, step: Optional[int] = None, period: int = 30, digits: int = 6) -> str:
    """Compute a 6-digit RFC 6238 TOTP code for the given time step."""
    if step is None:
        step = int(time.time()) // period
    key = _decode_base32_secret(secret)
    msg = struct.pack(">Q", step)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{binary % (10**digits):0{digits}d}"


def verify_totp(
    secret: str,
    code: str,
    last_used_step: int = -1,
    *,
    now: Optional[float] = None,
    period: int = 30,
) -> Optional[int]:
    """Verify a 6-digit TOTP within +/-1 step; returns matched step or None on failure/replay."""
    normalized = (code or "").strip()
    if len(normalized) != 6 or not normalized.isdigit():
        return None
    current_step = int((time.time() if now is None else now) // period)
    for delta in (-1, 0, 1):
        candidate_step = current_step + delta
        expected = totp_code(secret, step=candidate_step, period=period, digits=6)
        if hmac.compare_digest(expected, normalized):
            if candidate_step <= last_used_step:
                return None
            return candidate_step
    return None


def has_confirmed_totp(db: Session, username: str) -> bool:
    cred = (
        db.query(AamMfaCredential)
        .filter(AamMfaCredential.username == username, AamMfaCredential.confirmed_at.isnot(None))
        .first()
    )
    return cred is not None


def verify_user_totp(
    db: Session,
    username: str,
    code: str,
    *,
    allow_unconfirmed: bool = False,
) -> Optional[AamMfaCredential]:
    """Verify user's TOTP code, update last_used_step on success, and return the credential."""
    q = db.query(AamMfaCredential).filter(AamMfaCredential.username == username)
    if not allow_unconfirmed:
        q = q.filter(AamMfaCredential.confirmed_at.isnot(None))
    cred = q.first()
    if cred is None:
        return None
    try:
        secret = decrypt_text(cred.secret_encrypted)
    except Exception:
        return None
    matched_step = verify_totp(secret, code, cred.last_used_step)
    if matched_step is None:
        return None
    cred.last_used_step = matched_step
    db.flush()
    return cred


def get_default_policy(db: Session) -> Optional[AamPolicyConfig]:
    return db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()


def enforce_max_concurrent_sessions(
    db: Session,
    username: str,
    *,
    client_id: Optional[str] = None,
    actor: str = "system",
    ip_address: str = "127.0.0.1",
) -> int:
    """Revoke oldest active sessions for `username` (scoped to `client_id`) within max_concurrent_sessions."""
    policy = get_default_policy(db)
    limit = max(1, int(policy.max_concurrent_sessions)) if policy and policy.max_concurrent_sessions else 3
    q = db.query(AamSession).filter(AamSession.username == username, AamSession.status == "active")
    if client_id:
        q = q.filter(AamSession.client_id == client_id)
    active = q.order_by(AamSession.created_at.asc(), AamSession.id.asc()).all()
    revoked_count = 0
    while len(active) >= limit:
        oldest = active.pop(0)
        oldest.status = "revoked"
        oldest.revoked_at = utc_now()
        oldest.revoked_by = "policy:max_concurrent_sessions"
        record_aam_audit(
            db,
            event_type="SESSION_SUPERSEDED",
            actor=actor,
            subject=oldest.subject,
            client_id=oldest.client_id,
            ip_address=ip_address,
            status="success",
            detail=f"达到并发会话上限({limit})，自动撤销最旧会话 SESS-{oldest.id}",
        )
        revoked_count += 1
    return revoked_count


def is_session_idle_expired(
    sess: AamSession,
    policy: Optional[AamPolicyConfig],
    *,
    now: Optional[Any] = None,
) -> bool:
    idle_minutes = max(1, int(policy.idle_lock_minutes)) if policy and policy.idle_lock_minutes else 15
    ref = sess.last_seen_at or sess.created_at
    if ref is None:
        return False
    return (now or utc_now()) > ref + timedelta(minutes=idle_minutes)


def verify_client_credentials(client: AamOidcClient, client_secret: Optional[str]) -> bool:
    if not client_secret:
        return False
    return verify_password(client_secret, client.client_secret_hash)


def revoke_user_aam_sessions(
    db: Session,
    username: str,
    *,
    reason: str,
    actor: str = "system",
    ip_address: str = "127.0.0.1",
    exclude_session_id: Optional[str] = None,
) -> int:
    """Revoke all active AAM SSO and OIDC sessions for `username`."""
    q = db.query(AamSession).filter(AamSession.username == username, AamSession.status == "active")
    if exclude_session_id:
        q = q.filter(AamSession.session_id != exclude_session_id)
    rows = q.all()
    if not rows:
        return 0
    now = utc_now()
    for sess in rows:
        sess.status = "revoked"
        sess.revoked_at = now
        sess.revoked_by = f"security:{reason}"
    record_aam_audit(
        db,
        event_type="USER_SESSIONS_REVOKED",
        actor=actor,
        subject=username,
        client_id="aam-portal",
        ip_address=ip_address,
        status="success",
        detail=f"因 {reason} 吊销用户 {username} 的 {len(rows)} 个活跃 AAM 会话",
    )
    db.flush()
    return len(rows)


def validate_active_aam_session(
    db: Session,
    sess: Optional[AamSession],
    *,
    expected_role: Optional[str] = None,
    expected_triad_role: Optional[str] = None,
    expected_token_version: Optional[int] = None,
    policy: Optional[AamPolicyConfig] = None,
    now: Optional[Any] = None,
) -> Optional[Any]:
    """Fail-closed validation of an AAM session against live User state and token_version.

    Returns the active ``User`` row when valid, or ``None`` (revoking stale sessions on
    idle timeout, legacy NULL epoch, inactive account, token_version bump, or role change).
    """
    from backend.aam_portal.governance import get_user_identity_claims
    from backend.models.models import User

    if sess is None or sess.status != "active":
        return None
    ref_now = now or utc_now()
    if sess.expires_at is None or sess.expires_at < ref_now:
        return None

    pol = policy if policy is not None else get_default_policy(db)
    if is_session_idle_expired(sess, pol, now=ref_now):
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "policy:idle_lock"
        db.flush()
        return None

    # Pre-v35 legacy rows without a recorded user_token_version must fail closed.
    if sess.user_token_version is None:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:legacy_session_expired"
        db.flush()
        return None

    user = db.query(User).filter(User.username == sess.username).first()
    if user is None or not user.is_active:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:account_inactive"
        db.flush()
        return None

    # Fail-closed check for expired third-party access contracts.
    from backend.aam_portal.models import AamThirdPartyAccess

    expired_tp = (
        db.query(AamThirdPartyAccess)
        .filter(
            AamThirdPartyAccess.username == user.username,
            AamThirdPartyAccess.status == "active",
            AamThirdPartyAccess.contract_expires_at <= ref_now,
        )
        .all()
    )
    if expired_tp:
        for grant in expired_tp:
            grant.status = "expired"
            grant.auto_revoked_at = ref_now
            grant.revoked_by = "policy:contract_expiry"
            grant.revoke_reason = "合同到期自动撤权"
        user.is_active = False
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:third_party_contract_expired"
        db.flush()
        return None

    current_tv = int(getattr(user, "token_version", 0) or 0)
    if int(sess.user_token_version) != current_tv:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:token_version_changed"
        db.flush()
        return None
    if expected_token_version is not None and int(expected_token_version) != current_tv:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:token_version_changed"
        db.flush()
        return None

    current_role = (user.role or "").strip().lower()
    if (sess.role or "").strip().lower() != current_role:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:role_changed"
        db.flush()
        return None
    if expected_role is not None and (expected_role or "").strip().lower() != current_role:
        sess.status = "revoked"
        sess.revoked_at = ref_now
        sess.revoked_by = "security:role_changed"
        db.flush()
        return None
    if expected_triad_role is not None:
        current_triad = get_user_identity_claims(db, user.username, user.role)["triad_role"]
        if (expected_triad_role or "").strip().lower() != (current_triad or "").strip().lower():
            sess.status = "revoked"
            sess.revoked_at = ref_now
            sess.revoked_by = "security:triad_role_changed"
            db.flush()
            return None

    return user
