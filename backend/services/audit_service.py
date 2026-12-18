import hashlib
import threading
from typing import Optional

from sqlalchemy.orm import Session

from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_now
from backend.models.models import AuditChainHead, AuditLog

GENESIS_HASH = "0" * 64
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
) -> str:
    return f"{prev_hash}|{username}|{module}|{action}|{target}|{detail}|{client_ip}|{status}|{created_at.isoformat()}"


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
) -> str:
    canonical = audit_canonical(prev_hash, username, module, action, target, detail, client_ip, status, created_at)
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
) -> AuditLog:
    """Append a tamper-evident audit row and advance the single-row chain head atomically.

    PostgreSQL takes a row lock via SELECT ... FOR UPDATE on ``audit_chain_head``;
    SQLite writes are serialized by the process lock (single writer).  A failure
    rolls back the pending audit write and is re-raised to the caller.
    """
    username_v = redact_sensitive_text(str(username or "system"))[:64]
    module_v = module.upper()
    action_v = str(action)
    target_v = redact_sensitive_text(target)[:250]
    detail_v = redact_sensitive_text(detail)[:4000]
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
                created_at=now,
                prev_hash=prev_hash,
                entry_hash=entry_hash,
            )
            db.add(entry)
            db.flush()
            head.last_hash = entry_hash
            head.last_id = entry.id
            db.commit()
            db.refresh(entry)
            return entry
        except Exception:
            db.rollback()
            raise


def verify_audit_chain(db: Session) -> dict:
    """Verify audit rows in id order. Leading NULL rows are the legacy prefix."""
    rows = db.query(AuditLog).order_by(AuditLog.id.asc()).all()
    legacy_prefix = 0
    checked = 0
    first_break_id: Optional[int] = None
    expected_prev = GENESIS_HASH
    chain_started = False
    for row in rows:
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
        recomputed = _audit_digest(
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
        if recomputed != row.entry_hash:
            first_break_id = row.id
            break
        expected_prev = row.entry_hash
    return {
        "ok": first_break_id is None,
        "checked": checked,
        "legacy_prefix": legacy_prefix,
        "first_break_id": first_break_id,
    }
