"""Log and trace routes for the observability and collaboration router."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.models.obs_collab import (
    ObsLogEntry,
    ObsTraceSpan,
)
from backend.obs_collab.routes.common import LOG_LEVELS, _check_finite
from backend.obs_collab.routes.schemas import LogIngest, SpanIngest
from backend.obs_collab.routes.serializers import _serialize_log, _serialize_span

router = APIRouter()


# ---------------------------------------------------------------------------
# Logs & traces
# ---------------------------------------------------------------------------


@router.get("/logs")
def search_logs(
    service: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    trace_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(ObsLogEntry)
    if service and service != "all":
        query = query.filter(ObsLogEntry.service == service)
    if level and level.upper() != "ALL":
        query = query.filter(ObsLogEntry.level == level.upper())
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        query = query.filter(or_(ObsLogEntry.message.ilike(like), ObsLogEntry.trace_id.ilike(like)))
    if trace_id:
        query = query.filter(ObsLogEntry.trace_id == trace_id)
    rows = query.order_by(ObsLogEntry.ts.desc(), ObsLogEntry.id.desc()).limit(limit).all()
    return [_serialize_log(r) for r in rows]


@router.post("/logs", status_code=status.HTTP_201_CREATED)
def ingest_log(
    payload: LogIngest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    level = payload.level.strip().upper()
    if level not in LOG_LEVELS:
        raise HTTPException(status_code=400, detail="日志级别只能是 DEBUG / INFO / WARN / ERROR / CRITICAL")
    row = ObsLogEntry(
        service=payload.service.strip(),
        level=level,
        message=payload.message,
        trace_id=payload.trace_id.strip(),
        host=payload.host.strip(),
        ts=utc_now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_log(row)


@router.post("/traces/spans", status_code=status.HTTP_201_CREATED)
def ingest_span(
    payload: SpanIngest,
    db: Session = Depends(get_db),
    _user: User = Depends(require_operator),
):
    if payload.status not in {"ok", "error"}:
        raise HTTPException(status_code=400, detail="Span 状态只能是 ok 或 error")
    duration = _check_finite(payload.duration_ms, "Span 耗时")
    if duration < 0:
        raise HTTPException(status_code=400, detail="Span 耗时不能为负")
    row = ObsTraceSpan(
        trace_id=payload.trace_id,
        span_id=payload.span_id,
        parent_span_id=payload.parent_span_id,
        service=payload.service,
        operation=payload.operation,
        status=payload.status,
        duration_ms=duration,
        started_at=utc_now(),
        attributes_json=json.dumps(payload.attributes, ensure_ascii=False, default=str)[:16000],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _serialize_span(row)


def _trace_summary(trace_id: str, spans: list[ObsTraceSpan]) -> dict:
    root = next((s for s in spans if not s.parent_span_id), None) or min(spans, key=lambda s: s.started_at)
    return {
        "trace_id": trace_id,
        "root_service": root.service,
        "root_operation": root.operation,
        "status": "error" if any(s.status == "error" for s in spans) else "ok",
        "duration_ms": root.duration_ms,
        "span_count": len(spans),
        "started_at": utc_iso_z(min(s.started_at for s in spans)),
        "services": sorted({s.service for s in spans}),
    }


@router.get("/traces")
def list_traces(
    service: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    spans = db.query(ObsTraceSpan).order_by(ObsTraceSpan.started_at.desc()).limit(5000).all()
    grouped: dict[str, list[ObsTraceSpan]] = {}
    for span in spans:
        grouped.setdefault(span.trace_id, []).append(span)
    summaries = []
    for trace_id, items in grouped.items():
        if service and service != "all" and not any(s.service == service for s in items):
            continue
        summary = _trace_summary(trace_id, items)
        if status_filter and status_filter != "all" and summary["status"] != status_filter:
            continue
        summaries.append(summary)
    summaries.sort(key=lambda s: s["started_at"] or "", reverse=True)
    return summaries[:limit]


@router.get("/traces/{trace_id}")
def get_trace(trace_id: str, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    spans = (
        db.query(ObsTraceSpan)
        .filter(ObsTraceSpan.trace_id == trace_id)
        .order_by(ObsTraceSpan.started_at.asc(), ObsTraceSpan.id.asc())
        .all()
    )
    if not spans:
        raise HTTPException(status_code=404, detail="链路不存在")
    summary = _trace_summary(trace_id, spans)
    summary["spans"] = [_serialize_span(s) for s in spans]
    return summary
