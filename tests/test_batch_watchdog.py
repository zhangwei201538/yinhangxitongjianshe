from datetime import datetime, timedelta, timezone

from backend.core.database import SessionLocal
from backend.models.models import AuditLog, BatchJob
from backend.services.batch_service import reap_stale_batch_jobs
from backend.services.monitor_service import _run_monitor_iteration


def _utc_naive(offset_seconds: int = 0) -> datetime:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).replace(tzinfo=None)


def test_reap_stale_batch_jobs_marks_old_non_terminal_failed_with_audit():
    db = SessionLocal()
    try:
        stale_running = BatchJob(
            name="stale-running",
            command="echo hi",
            status="running",
            total_targets=1,
            operator="alice",
            created_at=_utc_naive(-700),
        )
        stale_pending = BatchJob(
            name="stale-pending",
            command="echo hi",
            status="pending",
            total_targets=1,
            operator="bob",
            created_at=_utc_naive(-900),
        )
        fresh_running = BatchJob(
            name="fresh-running",
            command="echo hi",
            status="running",
            total_targets=1,
            operator="alice",
            created_at=_utc_naive(-30),
        )
        old_completed = BatchJob(
            name="old-completed",
            command="echo ok",
            status="completed",
            total_targets=1,
            success_count=1,
            operator="alice",
            created_at=_utc_naive(-1200),
            finished_at=_utc_naive(-1190),
            duration_ms=10000,
        )
        db.add_all([stale_running, stale_pending, fresh_running, old_completed])
        db.commit()
        for job in (stale_running, stale_pending, fresh_running, old_completed):
            db.refresh(job)

        reaped = reap_stale_batch_jobs(db, timeout_seconds=600)
        assert reaped == 2

        db.refresh(stale_running)
        db.refresh(stale_pending)
        db.refresh(fresh_running)
        db.refresh(old_completed)

        assert stale_running.status == "failed"
        assert stale_running.finished_at is not None
        assert stale_running.duration_ms >= 600_000

        assert stale_pending.status == "failed"
        assert stale_pending.finished_at is not None
        assert stale_pending.duration_ms >= 600_000

        assert fresh_running.status == "running"
        assert fresh_running.finished_at is None
        assert old_completed.status == "completed"
        assert old_completed.duration_ms == 10000

        audits = (
            db.query(AuditLog)
            .filter(AuditLog.action == "BATCH_JOB_TIMEOUT")
            .order_by(AuditLog.id.asc())
            .all()
        )
        targets = {a.target for a in audits}
        assert f"Job#{stale_running.id} (stale-running)" in targets
        assert f"Job#{stale_pending.id} (stale-pending)" in targets
        assert all(a.status == "failed" for a in audits)
    finally:
        db.close()


def test_reap_stale_batch_jobs_disabled_when_non_positive():
    db = SessionLocal()
    try:
        stale = BatchJob(
            name="stale-disabled",
            command="echo hi",
            status="running",
            total_targets=1,
            operator="alice",
            created_at=_utc_naive(-3600),
        )
        db.add(stale)
        db.commit()
        db.refresh(stale)

        assert reap_stale_batch_jobs(db, timeout_seconds=0) == 0
        db.refresh(stale)
        assert stale.status == "running"
    finally:
        db.close()


def test_monitor_iteration_runs_batch_watchdog(monkeypatch):
    db = SessionLocal()
    try:
        stale = BatchJob(
            name="stale-via-monitor",
            command="echo hi",
            status="running",
            total_targets=1,
            operator="ops",
            created_at=_utc_naive(-720),
        )
        db.add(stale)
        db.commit()
        db.refresh(stale)
        stale_id = stale.id
    finally:
        db.close()

    monkeypatch.setattr("backend.services.monitor_service.collect_cluster_metrics_once", lambda _db: None)
    monkeypatch.setattr("backend.services.monitor_service.should_emit_demo_log_stream", lambda: False)

    _run_monitor_iteration(0)

    db = SessionLocal()
    try:
        refreshed = db.query(BatchJob).filter(BatchJob.id == stale_id).first()
        assert refreshed is not None
        assert refreshed.status == "failed"
        assert refreshed.finished_at is not None
    finally:
        db.close()
