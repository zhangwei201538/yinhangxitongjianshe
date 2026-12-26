"""HTTP transport for the local, offline AIOps incident-context API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.models.models import User
from backend.models.obs_collab import ObsIncident
from backend.obs_collab.aiops_context import build_aiops_context

router = APIRouter(prefix="/obs-collab", tags=["AIOps 故障上下文"])


@router.get("/incidents/{incident_id}/aiops-context")
def get_incident_aiops_context(
    incident_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return local change/release correlation, similar wiki and runbook recommendations."""
    incident = db.get(ObsIncident, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"故障事件不存在: incident_id={incident_id}")
    try:
        return build_aiops_context(db, incident)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
