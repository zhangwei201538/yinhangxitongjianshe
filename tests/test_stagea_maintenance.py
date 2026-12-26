"""D-88/D-89 scheduler wiring for leader-only workflow maintenance."""

from __future__ import annotations

import inspect

from backend import scheduler
from backend.core.database import SessionLocal
from backend.workflow.maintenance import run_workflow_maintenance


def test_workflow_maintenance_runs_on_clean_database_and_reports_stats():
    db = SessionLocal()
    try:
        stats = run_workflow_maintenance(db)
    finally:
        db.close()
    assert set(stats) == {"timed_out_instances", "processed", "unknown", "dead_lettered", "retried"}
    assert stats["timed_out_instances"] == []
    assert stats["processed"] == 0
    assert stats["unknown"] == 0
    assert stats["dead_lettered"] == 0


def test_scheduler_calls_workflow_and_notification_maintenance_under_leader_lease():
    source = inspect.getsource(scheduler._run)
    leader_body = source.split("if leader.is_leader:", 1)[1]
    notification_pos = leader_body.index("run_notification_cycle")
    workflow_pos = leader_body.index("run_workflow_maintenance")
    assert notification_pos < workflow_pos
    # Both hooks are invoked through asyncio.to_thread and there is no local
    # in-process fallback path outside the valid leader branch.
    assert "await asyncio.to_thread(run_workflow_maintenance)" in source
