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
    AamMfaCredential,
    AamOidcClient,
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
                "role_name": "安全管理员",
                "app_code": "global",
                "permissions": ["aam:clients", "aam:rbac", "aam:keys", "aam:sessions", "aam:audit"],
                "sod_conflicts": ["dev"],
                "description": "负责 AAM OIDC 客户端治理、密钥轮换与会话强制下线。",
            },
        ]
        for r in default_roles:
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
