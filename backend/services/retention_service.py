"""Data retention: bounds time-series, log and audit tables so the DB cannot grow without limit."""
import logging
from datetime import timedelta
from typing import Dict

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import InboxReadReceipt
from backend.models.models import AlertEvent, AuditLog, BatchJob, BatchJobResult, MetricSnapshot, SystemLog
from backend.models.obs_collab import ObsIncidentTimeline
from backend.models.pam import PrivilegeGrant

logger = logging.getLogger("uvicorn.error")


def _keep_newest_ids(db: Session, model, keep: int, group_col=None) -> int:
    """Delete rows beyond the newest `keep` (optionally per group). Returns deleted row count."""
    deleted = 0
    if group_col is None:
        cutoff = db.query(model.id).order_by(model.id.desc()).offset(keep).limit(1).scalar()
        if cutoff is not None:
            deleted += db.query(model).filter(model.id <= cutoff).delete(synchronize_session=False)
        return deleted
    for (key,) in db.query(group_col).distinct().all():
        cutoff = (
            db.query(model.id)
            .filter(group_col == key)
            .order_by(model.id.desc())
            .offset(keep)
            .limit(1)
            .scalar()
        )
        if cutoff is not None:
            deleted += (
                db.query(model)
                .filter(group_col == key, model.id <= cutoff)
                .delete(synchronize_session=False)
            )
    return deleted


def purge_old_data(db: Session) -> Dict[str, int]:
    """Apply retention policy; safe to call repeatedly.

    Legacy unhashed audit rows are deleted when OPS_AUDIT_RETENTION_DAYS > 0 (0 disables).
    Rows already enrolled in the tamper-evident hash chain (entry_hash IS NOT NULL) are
    never deleted here: removing a middle row would permanently break prev_hash linkage.
    They require an explicit archive/checkpoint procedure with an anchor record.
    Alert deletion only removes already-resolved events; batch deletion only removes
    terminal jobs (pending/running jobs are never deleted).
    Inbox receipts and terminal PAM grants use independent day-based policies (0
    disables each). Incident timelines are bounded like system logs by keeping the
    newest OPS_MAX_LOG_ENTRIES rows. Audit hash-chain rows and WORM compliance/
    recording evidence directories are never deleted here.
    """
    now = utc_now()
    result = {
        "metric_snapshots": _keep_newest_ids(db, MetricSnapshot, settings.MAX_METRIC_POINTS_PER_HOST, MetricSnapshot.asset_id),
        "system_logs": _keep_newest_ids(db, SystemLog, settings.MAX_LOG_ENTRIES),
        "audit_logs": 0,
        "alert_events": 0,
        "batch_jobs": 0,
        "inbox_receipts": 0,
        "pam_grants": 0,
        "obs_incident_timeline": 0,
    }
    if settings.AUDIT_RETENTION_DAYS > 0:
        cutoff = now - timedelta(days=settings.AUDIT_RETENTION_DAYS)
        protected = (
            db.query(AuditLog.id)
            .filter(AuditLog.created_at < cutoff, AuditLog.entry_hash.isnot(None))
            .count()
        )
        if protected:
            logger.warning(
                "[AUDIT] 保留策略跳过 %s 条已纳入哈希链的过期审计记录；请先执行带锚点的归档流程",
                protected,
            )
        result["audit_logs"] = (
            db.query(AuditLog)
            .filter(AuditLog.created_at < cutoff, AuditLog.entry_hash.is_(None))
            .delete(synchronize_session=False)
        )
    if settings.ALERT_EVENT_RETENTION_DAYS > 0:
        cutoff = now - timedelta(days=settings.ALERT_EVENT_RETENTION_DAYS)
        result["alert_events"] = (
            db.query(AlertEvent)
            .filter(AlertEvent.status == "resolved", AlertEvent.fired_at < cutoff)
            .delete(synchronize_session=False)
        )
    if settings.BATCH_RESULT_RETENTION_DAYS > 0:
        cutoff = now - timedelta(days=settings.BATCH_RESULT_RETENTION_DAYS)
        result["batch_jobs"] = (
            db.query(BatchJob)
            .filter(
                BatchJob.status.in_(("completed", "partial_failed", "failed")),
                BatchJob.created_at < cutoff,
            )
            .delete(synchronize_session=False)
        )
        db.query(BatchJobResult).filter(BatchJobResult.executed_at < cutoff).delete(synchronize_session=False)
    if settings.INBOX_RECEIPT_RETENTION_DAYS > 0:
        cutoff = now - timedelta(days=settings.INBOX_RECEIPT_RETENTION_DAYS)
        result["inbox_receipts"] = (
            db.query(InboxReadReceipt)
            .filter(InboxReadReceipt.read_at < cutoff)
            .delete(synchronize_session=False)
        )
    if settings.PAM_GRANT_RETENTION_DAYS > 0:
        cutoff = now - timedelta(days=settings.PAM_GRANT_RETENTION_DAYS)
        # Pending rows may be waiting for dual approval and active rows may still be
        # usable even with a stale timestamp; neither is ever removed by retention.
        result["pam_grants"] = (
            db.query(PrivilegeGrant)
            .filter(
                PrivilegeGrant.status.in_(("expired", "rejected", "revoked")),
                PrivilegeGrant.expires_at.isnot(None),
                PrivilegeGrant.expires_at < cutoff,
            )
            .delete(synchronize_session=False)
        )
    if settings.MAX_LOG_ENTRIES > 0:
        result["obs_incident_timeline"] = _keep_newest_ids(
            db, ObsIncidentTimeline, settings.MAX_LOG_ENTRIES
        )
    db.commit()
    return result
