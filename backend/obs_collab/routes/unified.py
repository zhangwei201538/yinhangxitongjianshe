"""Unified legacy/observability projection routes for the observability and collaboration router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.models.models import User
from backend.models.obs_collab import (
    ObsAlertRule,
)
from backend.obs_collab.routes.common import _audit

router = APIRouter()


# ---------------------------------------------------------------------------
# Unified legacy/obs views and explicit projection sync
# ---------------------------------------------------------------------------


@router.get("/unified/alert-rules")
def unified_alert_rules_view(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.unified import list_unified_alert_rules

    items = list_unified_alert_rules(db)
    return {"items": items, "total": len(items)}


@router.get("/unified/incidents")
def unified_incidents_view(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.unified import list_unified_incidents

    items = list_unified_incidents(db)
    return {"items": items, "total": len(items)}


@router.post("/unified/sync/alert-rules")
def sync_unified_alert_rules(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    from backend.obs_collab.unified import sync_obs_rule_to_legacy

    rows = db.query(ObsAlertRule).order_by(ObsAlertRule.id.asc()).all()
    for row in rows:
        sync_obs_rule_to_legacy(db, row)
    _audit(db, user, request, "SYNC_OBS_ALERT_RULES", "legacy-alert-rules", f"同步 {len(rows)} 条 Obs 告警规则")
    return {"synced": len(rows)}


@router.post("/unified/sync/incidents")
def sync_unified_incidents(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    from backend.models.bank_platform import AlertCollaboration
    from backend.obs_collab.unified import sync_alert_collaboration_to_incident

    rows = db.query(AlertCollaboration).order_by(AlertCollaboration.id.asc()).all()
    for row in rows:
        sync_alert_collaboration_to_incident(db, row)
    _audit(db, user, request, "SYNC_COLLAB_INCIDENTS", "obs-incidents", f"同步 {len(rows)} 条告警协同单到故障视图")
    return {"synced": len(rows)}
