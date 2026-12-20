"""Core cryptographic, OIDC/PKCE, RBAC, and audit services for AAM Portal."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from datetime import timedelta
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy.orm import Session

from backend.aam_portal.models import (
    AamAuditLog,
    AamDualControlChallenge,
    AamMfaCredential,
    AamOidcClient,
    AamPasswordPolicyState,
    AamPolicyConfig,
    AamRbacMatrix,
    AamSession,
    AamSigningKey,
)
from backend.core.config import settings
from backend.core.crypto import decrypt_text, encrypt_text
from backend.core.security import hash_password, verify_password
from backend.core.time_utils import utc_now


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _int_to_b64url(value: int) -> str:
    length = max(1, (value.bit_length() + 7) // 8)
    return b64url_encode(value.to_bytes(length, "big"))


def compute_s256_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return b64url_encode(digest)


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    if not code_verifier or not code_challenge:
        return False
    expected = compute_s256_challenge(code_verifier)
    return hmac.compare_digest(expected, code_challenge)


def generate_rsa_signing_key(db: Session, mark_active: bool = True) -> AamSigningKey:
    """Generate a 2048-bit RSA keypair, encrypt private PEM, and store public JWK."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_numbers = private_key.public_key().public_numbers()
    kid = f"aam-rsa-{utc_now().strftime('%Y%m%d')}-{secrets.token_hex(4)}"

    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    public_der = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    fp = hashlib.sha256(public_der).hexdigest()

    jwk = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _int_to_b64url(public_numbers.n),
        "e": _int_to_b64url(public_numbers.e),
    }

    if mark_active:
        now = utc_now()
        for prev in db.query(AamSigningKey).filter(AamSigningKey.status == "active").all():
            prev.status = "retired"
            prev.rotated_at = now

    key_row = AamSigningKey(
        kid=kid,
        algorithm="RS256",
        public_jwk=jwk,
        private_pem_encrypted=encrypt_text(private_pem),
        fingerprint_sha256=fp,
        status="active" if mark_active else "retired",
        created_at=utc_now(),
        expires_at=utc_now() + timedelta(days=180),
    )
    db.add(key_row)
    db.flush()
    return key_row


def get_active_signing_key(db: Session) -> AamSigningKey:
    key = (
        db.query(AamSigningKey)
        .filter(AamSigningKey.status == "active")
        .order_by(AamSigningKey.id.desc())
        .first()
    )
    if key is None:
        key = generate_rsa_signing_key(db, mark_active=True)
        db.commit()
    return key


def sign_rs256_jwt(db: Session, claims: Dict[str, Any], ttl_seconds: int = 1800) -> str:
    """Sign a standard RS256 JWT using the active AAM RSA key."""
    key_row = get_active_signing_key(db)
    private_pem = decrypt_text(key_row.private_pem_encrypted)
    private_key = serialization.load_pem_private_key(private_pem.encode("ascii"), password=None)

    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT", "kid": key_row.kid}
    payload = {
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": secrets.token_hex(12),
        **claims,
    }
    h_b64 = b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{h_b64}.{p_b64}.{b64url_encode(signature)}"


def verify_rs256_jwt(db: Session, token: str) -> Optional[Dict[str, Any]]:
    """Verify an RS256 JWT against active/retired AAM signing keys."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        h_b64, p_b64, s_b64 = parts
        header = json.loads(b64url_decode(h_b64).decode("utf-8"))
        kid = header.get("kid")
        if not kid:
            return None
        key_row = db.query(AamSigningKey).filter(AamSigningKey.kid == kid).first()
        if key_row is None:
            return None
        private_pem = decrypt_text(key_row.private_pem_encrypted)
        private_key = serialization.load_pem_private_key(private_pem.encode("ascii"), password=None)
        public_key = private_key.public_key()
        public_key.verify(
            b64url_decode(s_b64),
            f"{h_b64}.{p_b64}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        payload = json.loads(b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def record_aam_audit(
    db: Session,
    event_type: str,
    actor: str,
    subject: str = "",
    client_id: str = "",
    ip_address: str = "127.0.0.1",
    status: str = "success",
    detail: str = "",
    seeded_demo: bool = False,
) -> AamAuditLog:
    """Append a hash-chained tamper-evident audit entry."""
    last = db.query(AamAuditLog).order_by(AamAuditLog.id.desc()).first()
    prev_hash = last.entry_hash if last else "0" * 64
    now = utc_now()
    canonical = f"{prev_hash}|{event_type}|{actor}|{subject}|{client_id}|{status}|{detail}|{now.isoformat()}"
    entry_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    row = AamAuditLog(
        event_type=event_type,
        actor=actor,
        subject=subject,
        client_id=client_id,
        ip_address=ip_address,
        status=status,
        detail=detail,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        seeded_demo=seeded_demo,
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def verify_aam_audit_chain(db: Session) -> Dict[str, Any]:
    """Recompute and verify every AAM audit log entry's hash chain in insertion order."""
    rows = db.query(AamAuditLog).order_by(AamAuditLog.id.asc()).all()
    expected_prev = "0" * 64
    for idx, row in enumerate(rows, start=1):
        if row.prev_hash != expected_prev:
            return {"ok": False, "checked": idx, "first_break_id": row.id}
        ts = row.created_at.isoformat() if row.created_at else ""
        canonical = (
            f"{row.prev_hash}|{row.event_type}|{row.actor}|{row.subject}|"
            f"{row.client_id}|{row.status}|{row.detail}|{ts}"
        )
        expected_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if not hmac.compare_digest(row.entry_hash or "", expected_hash):
            return {"ok": False, "checked": idx, "first_break_id": row.id}
        expected_prev = row.entry_hash
    return {"ok": True, "checked": len(rows), "first_break_id": None}


# ---------------------------------------------------------------------------
# RFC 6238 TOTP MFA (HMAC-SHA1, 30s step, 6 digits, +/-1 window, anti-replay)
# ---------------------------------------------------------------------------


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


def verify_user_totp(db: Session, username: str, code: str, *, allow_unconfirmed: bool = False) -> Optional[AamMfaCredential]:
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


# ---------------------------------------------------------------------------
# Session Policy Enforcement
# ---------------------------------------------------------------------------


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
    """Revoke oldest active sessions for `username` (scoped to `client_id` when given) within max_concurrent_sessions."""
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
            detail=f"达到并发会话上限({limit})，自动撤销最旧会话 {oldest.session_id}",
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


# ---------------------------------------------------------------------------
# Runtime SoD (Segregation of Duties) Policy Engine
# ---------------------------------------------------------------------------


def _normalize_role(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def _load_sod_matrix_map(db: Session) -> Dict[str, set[str]]:
    """Return symmetric conflict map derived from AamRbacMatrix.sod_conflicts."""
    conflicts_map: Dict[str, set[str]] = {}
    rows = db.query(AamRbacMatrix).all()
    for row in rows:
        rc = _normalize_role(row.role_code)
        if not rc:
            continue
        conflicts_map.setdefault(rc, set())
        for conflict in row.sod_conflicts or []:
            cc = _normalize_role(str(conflict))
            if not cc or cc == rc:
                continue
            conflicts_map[rc].add(cc)
            conflicts_map.setdefault(cc, set()).add(rc)
    return conflicts_map


def check_sod_conflicts(
    db: Session,
    username: str,
    action_or_role: str,
    target_resource: Optional[str] = None,
    *,
    held_roles: Optional[list[str]] = None,
    applicant: Optional[str] = None,
    approver: Optional[str] = None,
    executor: Optional[str] = None,
    actor: Optional[str] = None,
    ip_address: str = "127.0.0.1",
    record_audit: bool = True,
) -> Dict[str, Any]:
    """Evaluate runtime SoD rules against mutually exclusive roles and self-approval flows.

    Writes a hash-chained AamAuditLog entry (event_type="SOD_BLOCKED", status="blocked")
    whenever a conflict is detected and `record_audit` is True.
    """
    norm_user = (username or "").strip()
    norm_target_action = _normalize_role(action_or_role)
    norm_applicant = (applicant or "").strip()
    norm_approver = (approver or "").strip()
    norm_executor = (executor or "").strip()

    conflicts: list[Dict[str, str]] = []

    # 1. Self-review / self-approval / approver==executor checks (four-eyes principle)
    if norm_applicant and norm_approver and norm_applicant.lower() == norm_approver.lower():
        conflicts.append(
            {
                "rule_id": "SOD_SELF_APPROVAL",
                "type": "self_approval",
                "reason": f"违反职责分离四眼原则：申请人（{norm_applicant}）与审批人（{norm_approver}）不能为同一用户",
            }
        )
    if norm_approver and norm_executor and norm_approver.lower() == norm_executor.lower():
        conflicts.append(
            {
                "rule_id": "SOD_APPROVER_EXECUTOR",
                "type": "approver_executor",
                "reason": f"违反职责分离原则：审批人（{norm_approver}）与执行人（{norm_executor}）不能为同一用户",
            }
        )
    if norm_applicant and norm_executor and norm_applicant.lower() == norm_executor.lower():
        conflicts.append(
            {
                "rule_id": "SOD_SELF_EXECUTION",
                "type": "self_execution",
                "reason": f"违反职责分离原则：申请人（{norm_applicant}）与生产执行人（{norm_executor}）不能为同一用户",
            }
        )

    # Also catch implicit self-action when caller only supplies username + applicant/approver
    if norm_user and norm_applicant and norm_target_action in {"approve", "qa_approve", "ops_approve", "ticket:qa_approve", "ticket:ops_approve"}:
        if norm_user.lower() == norm_applicant.lower() and not any(c["rule_id"] == "SOD_SELF_APPROVAL" for c in conflicts):
            conflicts.append(
                {
                    "rule_id": "SOD_SELF_APPROVAL",
                    "type": "self_approval",
                    "reason": f"违反职责分离四眼原则：用户 {norm_user} 不得审批自己提交的申请",
                }
            )
    if norm_user and norm_approver and norm_target_action in {"execute", "deploy:prod", "deploy"}:
        if norm_user.lower() == norm_approver.lower() and not any(c["rule_id"] == "SOD_APPROVER_EXECUTOR" for c in conflicts):
            conflicts.append(
                {
                    "rule_id": "SOD_APPROVER_EXECUTOR",
                    "type": "approver_executor",
                    "reason": f"违反职责分离原则：用户 {norm_user} 不得执行自己审批通过的变更",
                }
            )

    # 2. Mutually exclusive role binding checks from AamRbacMatrix
    matrix_map = _load_sod_matrix_map(db)
    effective_roles: set[str] = {_normalize_role(r) for r in (held_roles or []) if _normalize_role(r)}
    if held_roles is None and norm_user:
        # Derive currently held roles from active AAM sessions
        active_sessions = (
            db.query(AamSession)
            .filter(AamSession.username == norm_user, AamSession.status == "active")
            .all()
        )
        for sess in active_sessions:
            sr = _normalize_role(sess.role)
            if sr:
                effective_roles.add(sr)

    conflicting_with = matrix_map.get(norm_target_action, set())
    for existing in sorted(effective_roles):
        if existing in conflicting_with or norm_target_action in matrix_map.get(existing, set()):
            pair = sorted([existing, norm_target_action])
            rule_id = f"SOD_ROLE_{pair[0].upper()}_{pair[1].upper()}"
            conflicts.append(
                {
                    "rule_id": rule_id,
                    "type": "role_conflict",
                    "reason": f"角色互斥冲突：用户 {norm_user} 已持有角色 '{existing}'，禁止兼任互斥角色 '{norm_target_action}'",
                }
            )

    blocked = len(conflicts) > 0
    if blocked and record_audit:
        summary_rules = ",".join(c["rule_id"] for c in conflicts)
        summary_reason = "；".join(c["reason"] for c in conflicts)
        res_suffix = f" [resource={target_resource}]" if target_resource else ""
        record_aam_audit(
            db,
            event_type="SOD_BLOCKED",
            actor=actor or norm_user or "unknown",
            subject=norm_user,
            client_id=target_resource or "aam-sod-engine",
            ip_address=ip_address,
            status="blocked",
            detail=f"[{summary_rules}] {summary_reason}{res_suffix}",
        )
        db.flush()

    return {
        "allowed": not blocked,
        "blocked": blocked,
        "username": norm_user,
        "action_or_role": action_or_role,
        "target_resource": target_resource,
        "conflicts": conflicts,
        "rule_id": conflicts[0]["rule_id"] if conflicts else None,
        "reason": conflicts[0]["reason"] if conflicts else None,
    }


def list_sod_rules(db: Session) -> list[Dict[str, Any]]:
    """Return all configured role SoD conflict rules plus built-in four-eyes rules."""
    rows = db.query(AamRbacMatrix).order_by(AamRbacMatrix.id.asc()).all()
    rules: list[Dict[str, Any]] = [
        {
            "rule_id": "SOD_SELF_APPROVAL",
            "type": "self_approval",
            "description": "申请人与审批人不能为同一用户（四眼原则）",
            "roles": ["applicant", "approver"],
        },
        {
            "rule_id": "SOD_APPROVER_EXECUTOR",
            "type": "approver_executor",
            "description": "审批人与执行人不能为同一用户",
            "roles": ["approver", "executor"],
        },
        {
            "rule_id": "SOD_SELF_EXECUTION",
            "type": "self_execution",
            "description": "申请人与生产执行人不能为同一用户",
            "roles": ["applicant", "executor"],
        },
    ]
    seen_pairs: set[tuple[str, str]] = set()
    for row in rows:
        rc = _normalize_role(row.role_code)
        for c in row.sod_conflicts or []:
            cc = _normalize_role(str(c))
            if not rc or not cc or rc == cc:
                continue
            pair = tuple(sorted((rc, cc)))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            rules.append(
                {
                    "rule_id": f"SOD_ROLE_{pair[0].upper()}_{pair[1].upper()}",
                    "type": "role_conflict",
                    "description": f"角色 {pair[0]} 与 {pair[1]} 互斥，禁止同一用户兼任",
                    "roles": list(pair),
                }
            )
    return rules


# ---------------------------------------------------------------------------
# Password Lifecycle & Rotation Enforcement (A-8)
# ---------------------------------------------------------------------------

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
    rotation_days = max(1, int(policy.password_rotation_days)) if policy and policy.password_rotation_days else 90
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


def ensure_aam_essentials(db: Session) -> None:
    """Idempotently seed essential AAM policy, RS256 signing key, and RBAC reference matrix."""
    if db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first() is None:
        db.add(
            AamPolicyConfig(
                policy_key="default",
                mfa_required=True,
                mfa_methods=["totp"],
                pkce_s256_required=True,
                session_timeout_minutes=30,
                idle_lock_minutes=15,
                max_concurrent_sessions=3,
                password_rotation_days=90,
                updated_by="sec_admin",
            )
        )

    if db.query(AamSigningKey).count() == 0:
        generate_rsa_signing_key(db, mark_active=True)

    if db.query(AamRbacMatrix).count() == 0:
        default_roles = [
            {
                "role_code": "dev",
                "role_name": "研发提交人",
                "app_code": "global",
                "permissions": ["app:read", "var:write_dev", "pipeline:trigger", "ticket:submit"],
                "sod_conflicts": ["qa", "ops"],
                "description": "负责应用开发、流水线触发与投产变更单提交，禁止自审或生产放行。",
            },
            {
                "role_code": "qa",
                "role_name": "质量签核人",
                "app_code": "global",
                "permissions": ["app:read", "diff:verify", "bundle:freeze", "ticket:qa_approve"],
                "sod_conflicts": ["dev", "ops"],
                "description": "负责测试二次比对、冻结包 SHA256 校验与质量签核。",
            },
            {
                "role_code": "ops",
                "role_name": "运维审批人",
                "app_code": "global",
                "permissions": ["app:read", "ticket:ops_approve", "deploy:prod", "cmdb:manage"],
                "sod_conflicts": ["dev", "qa"],
                "description": "负责生产变更终审放行与基础设施运维操作。",
            },
            {
                "role_code": "sec_admin",
                "role_name": "安全保密员",
                "app_code": "global",
                "permissions": ["aam:clients", "aam:rbac", "aam:keys", "aam:sessions", "aam:policies"],
                "sod_conflicts": ["sys_admin", "auditor", "dev"],
                "description": "负责 AAM OIDC 客户端治理、安全策略、密钥轮换与会话强制下线，与系统管理员及安全审计员互斥。",
            },
            {
                "role_code": "sys_admin",
                "role_name": "系统管理员",
                "app_code": "global",
                "permissions": ["system:config", "users:manage", "cmdb:manage", "aam:delegations:admin"],
                "sod_conflicts": ["sec_admin", "auditor"],
                "description": "负责系统参数、账号生命周期与基础架构运维，禁止兼任安全保密员或安全审计员。",
            },
            {
                "role_code": "auditor",
                "role_name": "安全审计员",
                "app_code": "global",
                "permissions": ["audit:read", "audit:verify", "session:record:read", "worm:export", "aam:audit"],
                "sod_conflicts": ["sys_admin", "sec_admin"],
                "description": "负责全平台日志核验、会话录像回放与合规归档导出，严格与系统管理员及安全保密员互斥。",
            },
        ]
        for r in default_roles:
            db.add(AamRbacMatrix(**r))
    else:
        existing_codes = {
            (r.role_code or "").strip().lower()
            for r in db.query(AamRbacMatrix).all()
        }
        triad_defaults = [
            {
                "role_code": "sys_admin",
                "role_name": "系统管理员",
                "app_code": "global",
                "permissions": ["system:config", "users:manage", "cmdb:manage", "aam:delegations:admin"],
                "sod_conflicts": ["sec_admin", "auditor"],
                "description": "负责系统参数、账号生命周期与基础架构运维，禁止兼任安全保密员或安全审计员。",
            },
            {
                "role_code": "auditor",
                "role_name": "安全审计员",
                "app_code": "global",
                "permissions": ["audit:read", "audit:verify", "session:record:read", "worm:export", "aam:audit"],
                "sod_conflicts": ["sys_admin", "sec_admin"],
                "description": "负责全平台日志核验、会话录像回放与合规归档导出，严格与系统管理员及安全保密员互斥。",
            },
        ]
        for r in triad_defaults:
            if r["role_code"] not in existing_codes:
                db.add(AamRbacMatrix(**r))

    db.commit()


def seed_aam_demo(db: Session) -> None:
    """Seed demo OIDC clients, sample sessions, and demo audit entries ONLY when OPS_SEED_DEMO=true in non-prod."""
    if not settings.SEED_DEMO or settings.is_production():
        return

    default_clients = [
        {
            "client_id": "bank-dev-release-hub",
            "client_name": "应用与研发交付中心",
            "app_code": "DEV-HUB",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
                "http://127.0.0.1:8000/api/v1/auth/aam/callback",
                "http://localhost:5173/api/v1/auth/aam/callback",
            ],
            "owner": "平台研发部",
        },
        {
            "client_id": "bank-release-audit",
            "client_name": "发布审核与合规中心",
            "app_code": "REL-AUDIT",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
                "http://127.0.0.1:8000/api/v1/auth/aam/callback",
            ],
            "owner": "质量保障部",
        },
        {
            "client_id": "bank-infra-ops",
            "client_name": "基础设施与运维中心",
            "app_code": "INFRA-OPS",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
            ],
            "owner": "运维中心",
        },
        {
            "client_id": "bank-observability-collab",
            "client_name": "可观测性与协同中心",
            "app_code": "OBS-COLLAB",
            "redirect_uris": [
                "http://localhost:8000/api/v1/auth/aam/callback",
            ],
            "owner": "运维中心",
        },
    ]
    for item in default_clients:
        if db.query(AamOidcClient).filter(AamOidcClient.client_id == item["client_id"]).first() is None:
            one_time_secret = secrets.token_urlsafe(24)
            db.add(
                AamOidcClient(
                    client_id=item["client_id"],
                    client_name=item["client_name"],
                    app_code=item["app_code"],
                    client_secret_hash=hash_password(one_time_secret),
                    redirect_uris=item["redirect_uris"],
                    grant_types=["authorization_code", "refresh_token"],
                    scopes="openid profile email roles",
                    require_pkce=True,
                    token_auth_method="client_secret_basic",
                    token_ttl_minutes=30,
                    owner=item["owner"],
                    status="active",
                )
            )

    if db.query(AamSession).count() == 0:
        now = utc_now()
        db.add_all(
            [
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="sec-0088",
                    username="zhanggong",
                    display_name="张工",
                    role="sec_admin",
                    client_id="bank-aam-portal",
                    ip_address="10.24.18.12",
                    user_agent="BankChrome/128.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=25),
                    last_seen_at=now - timedelta(minutes=25),
                    expires_at=now + timedelta(minutes=35),
                    seeded_demo=True,
                ),
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="dev-204118",
                    username="chenyu.cs",
                    display_name="陈屿",
                    role="dev",
                    client_id="bank-dev-release-hub",
                    ip_address="10.24.22.45",
                    user_agent="BankEdge/127.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=12),
                    last_seen_at=now - timedelta(minutes=12),
                    expires_at=now + timedelta(minutes=18),
                    seeded_demo=True,
                ),
                AamSession(
                    session_id=f"sess-{secrets.token_hex(6)}",
                    subject="qa-08732",
                    username="zhoumin",
                    display_name="周敏",
                    role="qa",
                    client_id="bank-release-audit",
                    ip_address="10.24.30.19",
                    user_agent="BankChrome/128.0",
                    mfa_verified=False,
                    status="active",
                    created_at=now - timedelta(minutes=8),
                    last_seen_at=now - timedelta(minutes=8),
                    expires_at=now + timedelta(minutes=22),
                    seeded_demo=True,
                ),
            ]
        )

    if db.query(AamAuditLog).count() == 0:
        record_aam_audit(
            db,
            event_type="AAM_BOOTSTRAP",
            actor="system",
            subject="aam-core-01",
            client_id="bank-aam-portal",
            status="success",
            detail="初始化 AAM OIDC Discovery、RS256 签名密钥与 SoD 角色矩阵",
            seeded_demo=True,
        )
        record_aam_audit(
            db,
            event_type="OIDC_TOKEN_ISSUED",
            actor="chenyu.cs",
            subject="dev-204118",
            client_id="bank-dev-release-hub",
            ip_address="10.24.22.45",
            status="success",
            detail="PKCE S256 授权码换取 RS256 ID Token 成功",
            seeded_demo=True,
        )

    db.commit()


def seed_aam_defaults(db: Session) -> None:
    """Seed essential AAM config and, when OPS_SEED_DEMO=true in non-prod, demo data."""
    ensure_aam_essentials(db)
    seed_aam_demo(db)


# ---------------------------------------------------------------------------
# Dual-Control Single-Use Approval Token Service (A-14)
# ---------------------------------------------------------------------------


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
        detail=f"发起双人复核请求 action={row.action} resource={row.resource_id} cr={row.change_request_id or '-'} ttl={bounded_ttl}s",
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
        detail=f"双人复核通过并签发一次性令牌 action={challenge.action} resource={challenge.resource_id} mfa={bool(mfa_verified)}{via_suffix}",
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
        return 404, {"valid": False, "consumed": False, "error": "token_not_found", "detail": "双人复核令牌无效或不存在"}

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
        return 409, {"valid": False, "consumed": False, "error": "token_replayed", "detail": "双人复核令牌已被消费，禁止重放"}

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
        return 410, {"valid": False, "consumed": False, "error": "token_expired", "detail": "双人复核令牌已过期，请重新发起复核"}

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
        return 409, {"valid": False, "consumed": False, "error": "token_invalid_state", "detail": f"双人复核令牌当前状态不可用（{row.status}）"}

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
        return 403, {"valid": False, "consumed": False, "error": "scope_mismatch", "detail": "令牌绑定的操作、资源或申请人不匹配"}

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
            return 403, {"valid": False, "consumed": False, "error": "sod_blocked", "detail": sod["reason"], **sod}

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
        return 409, {"valid": False, "consumed": False, "error": "token_replayed", "detail": "双人复核令牌已被消费，禁止重放"}

    record_aam_audit(
        db,
        event_type="DUAL_CONTROL_CONSUMED",
        actor=consumer,
        subject=row.requester,
        client_id=row.challenge_id,
        ip_address=ip_address,
        status="success",
        detail=f"双人复核令牌校验通过并已原子消费 approver={row.approver} action={row.action} resource={row.resource_id}",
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
