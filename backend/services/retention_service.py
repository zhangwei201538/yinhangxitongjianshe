"""Data retention: bounds time-series, log and audit tables so the DB cannot grow without limit."""
from datetime import timedelta
from typing import Dict

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.models.models import AuditLog, MetricSnapshot, SystemLog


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
    """Apply retention policy; safe to call repeatedly."""
    result = {
        "metric_snapshots": _keep_newest_ids(db, MetricSnapshot, settings.MAX_METRIC_POINTS_PER_HOST, MetricSnapshot.asset_id),
        "system_logs": _keep_newest_ids(db, SystemLog, settings.MAX_LOG_ENTRIES),
        "audit_logs": 0,
    }
    if settings.AUDIT_RETENTION_DAYS > 0:
        cutoff = utc_now() - timedelta(days=settings.AUDIT_RETENTION_DAYS)
        result["audit_logs"] = db.query(AuditLog).filter(AuditLog.created_at < cutoff).delete(synchronize_session=False)
    db.commit()
    return result
