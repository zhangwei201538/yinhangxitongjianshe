"""Federated read projections for host/syslog and trace/collaboration logs.

``SystemLog`` remains the authoritative store for host/syslog records and
``ObsLogEntry`` remains the authoritative store for trace/collaboration
records.  The two HTTP log views query both stores without copying rows or
claiming that either table contains the other's history.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.models.models import SystemLog
from backend.models.obs_collab import ObsLogEntry

SOURCE_SYSLOG = "syslog"
SOURCE_COLLAB = "collab"
LOG_SOURCES = frozenset({SOURCE_SYSLOG, SOURCE_COLLAB})


def _project(
    *,
    record_id: int,
    source: str,
    source_detail: str,
    asset_id: Optional[int],
    hostname: str,
    service: str,
    level: str,
    message: str,
    trace_id: str,
    timestamp: Optional[datetime],
) -> dict:
    timestamp_text = utc_iso_z(timestamp)
    payload = {
        # Keep the historical numeric id and add a federation-wide unique key.
        "id": record_id,
        "record_key": f"{source}:{record_id}",
        "asset_id": asset_id,
        "hostname": hostname,
        "host": hostname,
        "service": service,
        "level": level,
        "message": message,
        "source": source,
        "source_detail": source_detail,
        "trace_id": trace_id,
        "timestamp": timestamp_text,
        # Legacy aliases used by the two existing UI clients.
        "created_at": timestamp_text,
        "ts": timestamp_text,
    }
    return payload


def project_system_log(row: SystemLog) -> dict:
    """Project one authoritative host/syslog row into the shared log shape."""

    return _project(
        record_id=row.id,
        source=SOURCE_SYSLOG,
        source_detail=row.source or "",
        asset_id=row.asset_id,
        hostname=row.hostname or "",
        service=row.service,
        level=row.level,
        message=row.message,
        trace_id="",
        timestamp=row.created_at,
    )


def project_collab_log(row: ObsLogEntry) -> dict:
    """Project one authoritative trace/collaboration row into the shared shape."""

    return _project(
        record_id=row.id,
        source=SOURCE_COLLAB,
        source_detail="obs_collab",
        asset_id=None,
        hostname=row.host or "",
        service=row.service,
        level=row.level,
        message=row.message,
        trace_id=row.trace_id or "",
        timestamp=row.ts,
    )


def _sort_timestamp(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.min
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _selected_source(source: Optional[str]) -> Optional[str]:
    if source is None or not source.strip() or source.strip().lower() == "all":
        return None
    selected = source.strip().lower()
    if selected not in LOG_SOURCES:
        raise ValueError("source must be syslog, collab, or all")
    return selected


def search_federated_logs(
    db: Session,
    *,
    hostname: Optional[str] = None,
    service: Optional[str] = None,
    level: Optional[str] = None,
    keyword: Optional[str] = None,
    trace_id: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 100,
) -> list[dict]:
    """Return the global newest ``limit`` records from both authoritative stores.

    Reading at most ``limit`` rows from each independently sorted source is
    sufficient for a correct global top-N merge.  ``source_detail`` preserves
    the original syslog origin while ``source`` is the stable ownership label.
    """

    selected_source = _selected_source(source)
    service_filter = service if service and service.lower() != "all" else None
    level_filter = level.upper() if level and level.lower() != "all" else None
    hostname_filter = hostname if hostname and hostname.lower() != "all" else None
    keyword_filter = keyword.strip() if keyword and keyword.strip() else None
    trace_filter = trace_id.strip() if trace_id and trace_id.strip() else None
    candidates: list[tuple[datetime, int, str, dict]] = []

    if selected_source in (None, SOURCE_SYSLOG) and not trace_filter:
        query = db.query(SystemLog)
        if hostname_filter:
            query = query.filter(SystemLog.hostname == hostname_filter)
        if service_filter:
            query = query.filter(SystemLog.service == service_filter)
        if level_filter:
            query = query.filter(SystemLog.level == level_filter)
        if keyword_filter:
            query = query.filter(SystemLog.message.ilike(f"%{keyword_filter}%"))
        rows = query.order_by(SystemLog.created_at.desc(), SystemLog.id.desc()).limit(limit).all()
        for row in rows:
            payload = project_system_log(row)
            candidates.append((_sort_timestamp(row.created_at), row.id, SOURCE_SYSLOG, payload))

    if selected_source in (None, SOURCE_COLLAB):
        query = db.query(ObsLogEntry)
        if hostname_filter:
            query = query.filter(ObsLogEntry.host == hostname_filter)
        if service_filter:
            query = query.filter(ObsLogEntry.service == service_filter)
        if level_filter:
            query = query.filter(ObsLogEntry.level == level_filter)
        if keyword_filter:
            like = f"%{keyword_filter}%"
            query = query.filter(or_(ObsLogEntry.message.ilike(like), ObsLogEntry.trace_id.ilike(like)))
        if trace_filter:
            query = query.filter(ObsLogEntry.trace_id == trace_filter)
        rows = query.order_by(ObsLogEntry.ts.desc(), ObsLogEntry.id.desc()).limit(limit).all()
        for row in rows:
            payload = project_collab_log(row)
            candidates.append((_sort_timestamp(row.ts), row.id, SOURCE_COLLAB, payload))

    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [item[3] for item in candidates[:limit]]
