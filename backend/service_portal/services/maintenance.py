"""Maintenance window lifecycle helpers: effective status, serialization, conflicts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.service_portal.models import MaintenanceWindow
from backend.service_portal.services.common import _loads_json, _naive_utc

MAINTENANCE_TYPES = ("planned_downtime", "planned_maintenance", "emergency_maintenance")
IMPACT_LEVELS = ("low", "medium", "high", "critical")


def maintenance_effective_status(row: MaintenanceWindow, *, now: Optional[datetime] = None) -> str:
    if row.status == "cancelled":
        return "cancelled"
    moment = now or utc_now()
    starts_at = _naive_utc(row.starts_at)
    ends_at = _naive_utc(row.ends_at)
    if starts_at is None or ends_at is None:
        return row.status or "scheduled"
    if moment < starts_at:
        return "scheduled"
    if moment <= ends_at:
        return "in_progress"
    return "completed"


def serialize_maintenance(row: MaintenanceWindow, *, now: Optional[datetime] = None) -> dict[str, Any]:
    moment = now or utc_now()
    applications = [str(item) for item in _loads_json(row.affected_applications_json, [])]
    channels = [str(item) for item in _loads_json(row.affected_channels_json, [])]
    starts_at = _naive_utc(row.starts_at)
    ends_at = _naive_utc(row.ends_at)
    duration_minutes = (
        int((ends_at - starts_at).total_seconds() // 60) if starts_at is not None and ends_at is not None else None
    )
    return {
        "id": int(row.id),
        "code": row.code,
        "title": row.title,
        "description": row.description or "",
        "maintenance_type": row.maintenance_type,
        "starts_at": utc_iso_z(starts_at),
        "ends_at": utc_iso_z(ends_at),
        "duration_minutes": duration_minutes,
        "affected_applications": applications,
        "affected_channels": channels,
        "impact_level": row.impact_level,
        "announcement": row.announcement or "",
        "status": maintenance_effective_status(row, now=moment),
        "lifecycle_status": row.status,
        "cancelled_at": utc_iso_z(row.cancelled_at),
        "cancelled_by": row.cancelled_by or "",
        "created_by": row.created_by or "",
        "updated_by": row.updated_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def find_maintenance_conflict(
    db: Session,
    *,
    starts_at: datetime,
    ends_at: datetime,
    affected_applications: list[str],
    affected_channels: list[str],
    exclude_id: Optional[int] = None,
) -> Optional[MaintenanceWindow]:
    """Return an overlapping scheduled window for the same channel or application."""
    candidates = (
        db.query(MaintenanceWindow)
        .filter(MaintenanceWindow.status == "scheduled", MaintenanceWindow.ends_at > starts_at)
        .order_by(MaintenanceWindow.starts_at.asc(), MaintenanceWindow.id.asc())
        .all()
    )
    channel_set = {item.casefold() for item in affected_channels}
    app_set = {item.casefold() for item in affected_applications}
    for row in candidates:
        if exclude_id is not None and int(row.id) == exclude_id:
            continue
        other_start = _naive_utc(row.starts_at)
        other_end = _naive_utc(row.ends_at)
        if other_start is None or other_end is None:
            continue
        if not (starts_at < other_end and ends_at > other_start):
            continue
        other_channels = {str(item).casefold() for item in _loads_json(row.affected_channels_json, [])}
        other_apps = {str(item).casefold() for item in _loads_json(row.affected_applications_json, [])}
        if channel_set & other_channels or (app_set and app_set & other_apps):
            return row
    return None
