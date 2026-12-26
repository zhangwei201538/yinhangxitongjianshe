"""Scheduler-facing maintenance for Stage A workflow orchestration.

The workflow engine only orchestrates.  This maintenance entry performs the two
process-independent housekeeping steps under the scheduler leader lease:

1. atomically time out overdue active stages (outcome ``unknown``), and
2. let the ITSM adapter consume terminal ``workflow.*`` outbox events.

Business execution stays with the consumer adapter; this module never executes
release or production commands.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.database import SessionLocal
from backend.itsm_hub.workflow_adapter import process_itsm_workflow_events
from backend.workflow.service import sweep_due_stages

logger = logging.getLogger("aether.scheduler")


def run_workflow_maintenance(
    db: Optional[Session] = None,
    *,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Sweep due stages and consume terminal ITSM workflow events once per tick."""

    owns_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        timed_out = sweep_due_stages(session, now=now)
        result = process_itsm_workflow_events(session, now=now)
        stats = {
            "timed_out_instances": [inst.instance_no for inst in timed_out],
            "processed": int(getattr(result, "processed", 0) or 0),
            "unknown": int(getattr(result, "unknown", 0) or 0),
            "dead_lettered": int(getattr(result, "dead_lettered", 0) or 0),
            "retried": int(getattr(result, "retried", 0) or 0),
        }
        if timed_out or stats["processed"] or stats["unknown"] or stats["dead_lettered"]:
            logger.info("[WORKFLOW] 阶段 A 维护：%s", stats)
        return stats
    finally:
        if owns_session:
            session.close()


__all__ = ["run_workflow_maintenance"]
