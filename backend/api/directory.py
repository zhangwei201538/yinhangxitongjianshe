"""Admin status/sync endpoints for LDAP/AD directory reconciliation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import require_admin
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.directory_sync import (
    DirectorySyncService,
    DirectorySyncUnavailable,
    directory_status,
    get_directory_provider,
)

router = APIRouter(prefix="/directory", tags=["企业目录同步 (LDAP/AD)"])


@router.get("/status")
def get_directory_status(_: User = Depends(require_admin)):
    return directory_status()


@router.post("/sync")
def trigger_directory_sync(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    provider = get_directory_provider()
    try:
        report = DirectorySyncService(provider=provider, actor=user.username).sync()
    except DirectorySyncUnavailable as exc:
        record_audit(
            db,
            username=user.username,
            module="DIRECTORY",
            action="DIRECTORY_SYNC_UNAVAILABLE",
            target=getattr(provider, "name", "custom"),
            detail=str(exc),
            client_ip=request.client.host if request.client else "127.0.0.1",
            status="failed",
        )
        raise HTTPException(
            status_code=503, detail={"code": "DIRECTORY_SYNC_UNAVAILABLE", "message": str(exc)}
        ) from exc
    record_audit(
        db,
        username=user.username,
        module="DIRECTORY",
        action="DIRECTORY_SYNC_TRIGGER",
        target=getattr(provider, "name", "custom"),
        detail=f"管理员触发目录同步：seen={report['seen']}, disabled={report['disabled']}, updated={report['updated']}",
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    return {"report": report}
