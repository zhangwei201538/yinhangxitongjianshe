"""Cryptographic signing, PKCE verification, and hash-chained audit services for AAM."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import timedelta
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamAuditLog, AamSigningKey
from backend.core.crypto import decrypt_text, encrypt_text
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
