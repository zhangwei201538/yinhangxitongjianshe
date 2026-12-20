"""DR/BCM compliance evidence route for the DR/BCM router."""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.routes.common import _parse_time
from backend.dr_bcm.service import (
    collect_dr_bcm_compliance,
)
from backend.models.models import User

router = APIRouter()


# ---------------------------------------------------------------------------
# Compliance evidence view (read-only projection of the pure collector)
# ---------------------------------------------------------------------------


@router.get("/compliance")
def compliance_evidence(
    start: Optional[str] = Query(None, max_length=64),
    end: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    end_dt = _parse_time(end, "end") or utc_now()
    start_dt = _parse_time(start, "start") or (end_dt - timedelta(days=30))
    if start_dt > end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于或等于 end")
    items = collect_dr_bcm_compliance(db, start_dt, end_dt)
    return {
        "items": items,
        "total": len(items),
        "range": {"start": utc_iso_z(start_dt), "end": utc_iso_z(end_dt)},
    }
