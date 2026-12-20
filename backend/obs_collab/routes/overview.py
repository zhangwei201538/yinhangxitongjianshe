"""Observability overview route for the observability and collaboration router."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_now
from backend.models.models import User
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsLogEntry,
    ObsOncallShift,
    ObsRoutingRule,
    ObsTraceSpan,
    ObsWikiDoc,
)
from backend.obs_collab.routes.serializers import _serialize_oncall

router = APIRouter()


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


@router.get("/overview")
def obs_overview(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from backend.obs_collab.seed import DEMO_LOGS, DEMO_ROUTING, DEMO_RULES, DEMO_TRACES, DEMO_WIKI

    seeded = 0
    total = 0
    rule_codes = {row[0] for row in DEMO_RULES}
    for (code,) in db.query(ObsAlertRule.code).all():
        total += 1
        seeded += int(code in rule_codes)
    routing_names = {row[0] for row in DEMO_ROUTING}
    for (name,) in db.query(ObsRoutingRule.name).all():
        total += 1
        seeded += int(name in routing_names)
    demo_log_keys = {(row[0], row[2], row[3]) for row in DEMO_LOGS}
    for row in db.query(ObsLogEntry).all():
        total += 1
        seeded += int((row.service, row.message, row.trace_id) in demo_log_keys)
    trace_ids = set(DEMO_TRACES)
    for trace_id in {row[0] for row in db.query(ObsTraceSpan.trace_id).distinct().all()}:
        total += 1
        seeded += int(trace_id in trace_ids)
    wiki_titles = {row["title"] for row in DEMO_WIKI}
    for (title,) in db.query(ObsWikiDoc.title).all():
        total += 1
        seeded += int(title in wiki_titles)
    for (code,) in db.query(ObsIncident.code).all():
        total += 1
        seeded += int(code == "INC-DEMO-014")
    real = total - seeded
    if seeded > 0 and real == 0:
        data_source, demo_seeded = "seeded_demo", True
    elif seeded > 0 and real > 0:
        data_source, demo_seeded = "mixed", True
    else:
        data_source, demo_seeded = "live", False
    rules = db.query(ObsAlertRule).all()
    enabled = [r for r in rules if r.enabled]
    firing = [r for r in enabled if r.state == "firing"]
    healthy = len(enabled) - len(firing)
    health_rate = round((healthy / len(enabled) * 100), 2) if enabled else 100.0
    by_severity: dict[str, int] = {}
    for rule in firing:
        by_severity[rule.severity] = by_severity.get(rule.severity, 0) + 1
    open_incidents = db.query(ObsIncident).filter(ObsIncident.status != "resolved").count()
    today = utc_now().date().isoformat()
    shift = db.query(ObsOncallShift).filter(ObsOncallShift.shift_date == today).first()
    return {
        "rules_total": len(rules),
        "rules_enabled": len(enabled),
        "rules_firing": len(firing),
        "rule_health_rate": health_rate,
        "firing_by_severity": by_severity,
        "routing_rules_enabled": db.query(ObsRoutingRule).filter(ObsRoutingRule.enabled == True).count(),  # noqa: E712
        "logs_total": db.query(ObsLogEntry).count(),
        "traces_total": db.query(func.count(func.distinct(ObsTraceSpan.trace_id))).scalar() or 0,
        "open_incidents": open_incidents,
        "wiki_docs": db.query(ObsWikiDoc).count(),
        "today_oncall": _serialize_oncall(shift) if shift else None,
        "data_source": data_source,
        "demo_seeded": demo_seeded,
    }
