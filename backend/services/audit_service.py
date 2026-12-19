import hashlib
import json
import threading
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id
from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_now
from backend.models.models import AuditChainHead, AuditLog

GENESIS_HASH = "0" * 64
AUDIT_HASH_VERSION = 2
# Correlation-aware rows use a separate canonical version so legacy v1/v2 rows keep verifying.
AUDIT_HASH_VERSION_CORRELATION = 3
VERIFY_BATCH_SIZE = 500
_AUDIT_CHAIN_LOCK = threading.RLock()


def audit_canonical(
    prev_hash: str,
    username: str,
    module: str,
    action: str,
    target: str,
    detail: str,
    client_ip: str,
    status: str,
    created_at,
    version: int = AUDIT_HASH_VERSION,
    correlation_id: str = "",
) -> str:
    """Return the versioned canonical representation fed into SHA-256.

    v1 is the historical pipe-delimited format and remains verifier-only for compatibility.
    v2 is length/field-safe: a versioned JSON object with sorted keys and compact separators.
    """
    if version == 1:
        return (
            f"{prev_hash}|{username}|{module}|{action}|{target}|{detail}|"
            f"{client_ip}|{status}|{created_at.isoformat()}"
        )
    if version == AUDIT_HASH_VERSION:
        payload = {
            "version": AUDIT_HASH_VERSION,
            "prev_hash": prev_hash,
            "username": username,
            "module": module,
            "action": action,
            "target": target,
            "detail": detail,
            "client_ip": client_ip,
            "status": status,
            "created_at": created_at.isoformat(),
        }
        return "v2:" + json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if version == AUDIT_HASH_VERSION_CORRELATION:
        payload = {
            "version": AUDIT_HASH_VERSION_CORRELATION,
            "prev_hash": prev_hash,
            "username": username,
            "module": module,
            "action": action,
            "target": target,
            "detail": detail,
            "client_ip": client_ip,
            "status": status,
            "created_at": created_at.isoformat(),
            "correlation_id": correlation_id,
        }
        return "v3:" + json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    raise ValueError(f"unsupported audit canonical version: {version}")


def _audit_digest(
    prev_hash: str,
    username: str,
    module: str,
    action: str,
    target: str,
    detail: str,
    client_ip: str,
    status: str,
    created_at,
    version: int = AUDIT_HASH_VERSION,
    correlation_id: str = "",
) -> str:
    canonical = audit_canonical(
        prev_hash, username, module, action, target, detail, client_ip, status, created_at,
        version=version, correlation_id=correlation_id,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_audit(
    db: Session,
    username: str,
    module: str,
    action: str,
    target: str = "",
    detail: str = "",
    client_ip: str = "127.0.0.1",
    status: str = "success",
    app_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    commit: bool = True,
) -> AuditLog:
    """Append a tamper-evident audit row and advance the single-row chain head atomically.

    PostgreSQL takes a row lock via SELECT ... FOR UPDATE on ``audit_chain_head``;
    SQLite writes are serialized by the process lock (single writer).  A failure
    rolls back the pending audit write and is re-raised to the caller.

    Transaction boundary: with the default ``commit=True`` the audit row and chain-head
    update commit together before returning, and any error rolls back the pending unit.
    ``commit=False`` leaves both uncommitted in the caller-owned transaction (the entry is
    flushed and already has an id); the caller must commit or roll back. The in-process
    lock cannot span that outer transaction, so concurrent in-process writers must use the
    default; PostgreSQL still retains its head row lock until the caller commits.
    """
    username_v = redact_sensitive_text(str(username or "system"))[:64]
    module_v = module.upper()
    action_v = str(action)
    target_v = redact_sensitive_text(target)[:250]
    correlation_v = ((correlation_id if correlation_id is not None else get_correlation_id()) or "")[:128] or None
    detail_v = redact_sensitive_text(detail)
    detail_v = detail_v[:4000]
    client_ip_v = client_ip or "127.0.0.1"
    status_v = status
    with _AUDIT_CHAIN_LOCK:
        try:
            bind = db.get_bind()
            dialect = bind.dialect.name if bind is not None else ""
            if dialect == "postgresql":
                from sqlalchemy.dialects.postgresql import insert as pg_insert

                db.execute(
                    pg_insert(AuditChainHead)
                    .values(id=1, last_hash=GENESIS_HASH, last_id=None)
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                head = db.query(AuditChainHead).filter(AuditChainHead.id == 1).with_for_update().one()
            else:
                head = db.query(AuditChainHead).filter(AuditChainHead.id == 1).first()
                if head is None:
                    head = AuditChainHead(id=1, last_hash=GENESIS_HASH, last_id=None)
                    db.add(head)
                    db.flush()
            prev_hash = head.last_hash or GENESIS_HASH
            now = utc_now()
            if correlation_v:
                entry_hash = _audit_digest(
                    prev_hash, username_v, module_v, action_v, target_v, detail_v, client_ip_v, status_v, now,
                    version=AUDIT_HASH_VERSION_CORRELATION, correlation_id=correlation_v,
                )
            else:
                entry_hash = _audit_digest(
                    prev_hash, username_v, module_v, action_v, target_v, detail_v, client_ip_v, status_v, now
                )
            entry = AuditLog(
                username=username_v,
                module=module_v,
                action=action_v,
                target=target_v,
                detail=detail_v,
                client_ip=client_ip_v,
                status=status_v,
                app_id=app_id,
                correlation_id=(correlation_v or "")[:128] or None,
                created_at=now,
                prev_hash=prev_hash,
                entry_hash=entry_hash,
            )
            db.add(entry)
            db.flush()
            head.last_hash = entry_hash
            head.last_id = entry.id
            if commit:
                db.commit()
                db.refresh(entry)
            return entry
        except Exception:
            db.rollback()
            raise


def _audit_digest_matches(row: AuditLog, expected_prev: str) -> bool:
    args = (
        row.prev_hash,
        row.username or "",
        row.module or "",
        row.action or "",
        row.target or "",
        row.detail or "",
        row.client_ip or "",
        row.status or "",
        row.created_at,
    )
    versions = ([AUDIT_HASH_VERSION_CORRELATION] if row.correlation_id else []) + [AUDIT_HASH_VERSION, 1]
    for version in versions:
        try:
            version_correlation = (
                (row.correlation_id or "") if version == AUDIT_HASH_VERSION_CORRELATION else ""
            )
            recomputed = _audit_digest(
                *args, version=version, correlation_id=version_correlation
            )
        except (AttributeError, TypeError, ValueError):
            return False
        if recomputed == row.entry_hash:
            return True
    return False


def verify_audit_chain(db: Session, batch_size: int = VERIFY_BATCH_SIZE) -> dict:
    """Verify audit rows by keyset batches (constant memory); v2 hashes, legacy v1 accepted."""
    if batch_size < 1:
        raise ValueError("batch_size 必须大于等于 1")
    legacy_prefix = 0
    checked = 0
    first_break_id: Optional[int] = None
    expected_prev = GENESIS_HASH
    chain_started = False
    last_id = 0
    while first_break_id is None:
        rows = (
            db.query(AuditLog)
            .filter(AuditLog.id > last_id)
            .order_by(AuditLog.id.asc())
            .limit(batch_size)
            .all()
        )
        if not rows:
            break
        for row in rows:
            last_id = row.id
            if row.prev_hash is None and row.entry_hash is None:
                if chain_started:
                    first_break_id = row.id
                    break
                legacy_prefix += 1
                continue
            chain_started = True
            checked += 1
            if not row.prev_hash or not row.entry_hash or row.prev_hash != expected_prev:
                first_break_id = row.id
                break
            if not _audit_digest_matches(row, expected_prev):
                first_break_id = row.id
                break
            expected_prev = row.entry_hash
    return {
        "ok": first_break_id is None,
        "checked": checked,
        "legacy_prefix": legacy_prefix,
        "first_break_id": first_break_id,
    }
