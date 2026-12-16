from typing import Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.models import AuditLog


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
    entry = AuditLog(
        # PostgreSQL enforces VARCHAR(64); unauthenticated login attempts can
        # carry attacker-controlled usernames, so truncate before insert.
        username=str(username or "system")[:64],
        module=module.upper(),
        action=action,
        target=str(target)[:250],
        detail=str(detail)[:4000],
        client_ip=client_ip or "127.0.0.1",
        status=status,
        app_id=app_id,
        created_at=utc_now(),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
