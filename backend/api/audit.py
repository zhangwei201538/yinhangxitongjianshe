import csv
import io
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.core.database import SessionLocal, get_db
from backend.core.time_utils import utc_iso_z
from backend.core.pagination import paged_envelope, paginate_query, sort_expression, wants_paging
from backend.core.security import AUDITOR_ROLES, require_auditor, resolve_download_user
from backend.models.models import AuditLog, User

router = APIRouter(prefix="/audit", tags=["安全与日志审计 (Audit Logging)"])


def _parse_filter_time(raw: str, field: str) -> datetime:
    """Parse ISO time and normalize to naive UTC for DB comparisons.

    AuditLog.created_at stores naive UTC. An offset-aware ISO value such as
    `2026-01-01T08:00:00+08:00` must be converted (to 00:00 UTC) instead of
    compared raw; invalid values are a client error, not a silent empty filter.
    """
    value = str(raw).strip()
    if not value:
        raise HTTPException(status_code=400, detail=f"{field} 不能为空")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{field} 时间格式无效，需为 ISO 8601")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _apply_filters(q, username, module, status, keyword, start_time, end_time, app_id=None):
    if username and username != "ALL":
        q = q.filter(AuditLog.username == username)
    if module and module != "ALL":
        q = q.filter(AuditLog.module == module.upper())
    if status and status != "ALL":
        q = q.filter(AuditLog.status == status)
    if app_id is not None:
        q = q.filter(AuditLog.app_id == app_id)
    if keyword:
        like = f"%{keyword}%"
        q = q.filter(
            AuditLog.action.ilike(like)
            | AuditLog.target.ilike(like)
            | AuditLog.detail.ilike(like)
            | AuditLog.username.ilike(like)
        )
    if start_time:
        q = q.filter(AuditLog.created_at >= _parse_filter_time(start_time, "start_time"))
    if end_time:
        q = q.filter(AuditLog.created_at <= _parse_filter_time(end_time, "end_time"))
    return q


AUDIT_SORT_FIELDS = {
    "id": AuditLog.id,
    "created_at": AuditLog.created_at,
    "username": AuditLog.username,
    "module": AuditLog.module,
    "action": AuditLog.action,
    "status": AuditLog.status,
}


def _serialize_audit(r: AuditLog) -> dict:
    return {
        "id": r.id,
        "username": r.username,
        "module": r.module,
        "action": r.action,
        "target": r.target,
        "detail": r.detail,
        "client_ip": r.client_ip,
        "status": r.status,
        "app_id": r.app_id,
        "created_at": utc_iso_z(r.created_at),
    }


@router.get("/logs")
def query_audit_logs(
    username: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    start_time: Optional[str] = Query(None),
    end_time: Optional[str] = Query(None),
    app_id: Optional[int] = Query(None, ge=1),
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    sort_by: str = Query("created_at"),
    sort_order: str = Query("desc"),
    limit: int = Query(150, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: User = Depends(require_auditor),
):
    q = _apply_filters(db.query(AuditLog), username, module, status, keyword, start_time, end_time, app_id)
    q = q.order_by(sort_expression(AuditLog, sort_by, sort_order, AUDIT_SORT_FIELDS, "created_at"))

    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_audit(r) for r in rows], current_page, size, total)

    # Legacy callers keep the flat list shape.
    rows = q.limit(limit).all()
    return [_serialize_audit(r) for r in rows]


@router.get("/stats")
def audit_stats(db: Session = Depends(get_db), _: User = Depends(require_auditor)):
    by_module = db.query(AuditLog.module, func.count(AuditLog.id)).group_by(AuditLog.module).all()
    by_user = db.query(AuditLog.username, func.count(AuditLog.id)).group_by(AuditLog.username).all()
    total = db.query(AuditLog).count()
    failed = db.query(AuditLog).filter(AuditLog.status == "failed").count()
    return {
        "total": total,
        "failed": failed,
        "by_module": {m: c for m, c in by_module},
        "by_user": {u: c for u, c in by_user},
    }


@router.get("/verify")
def verify_chain(db: Session = Depends(get_db), _: User = Depends(require_auditor)):
    """Admin-only tamper-evident audit hash-chain verification."""
    from backend.services.audit_service import verify_audit_chain

    return verify_audit_chain(db)


def _safe_csv_cell(val) -> str:
    """Prevent CSV formula injection in spreadsheet tools."""
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _audit_csv_stream(
    username: Optional[str],
    module: Optional[str],
    status: Optional[str],
    keyword: Optional[str],
    start_time: Optional[str],
    end_time: Optional[str],
    app_id: Optional[int] = None,
):
    """Stream every row matching the current filters; pagination parameters are ignored."""
    db = SessionLocal()
    buf = io.StringIO()
    try:
        rows = (
            _apply_filters(db.query(AuditLog), username, module, status, keyword, start_time, end_time, app_id)
            .order_by(AuditLog.created_at.desc())
            .yield_per(500)
        )
        buf.write("\ufeff")  # UTF-8 BOM for Excel compatibility with Chinese characters
        writer = csv.writer(buf)
        writer.writerow(
            ["ID", "Time(UTC)", "Username", "Module", "Action", "Target", "Detail", "ClientIP", "Status", "AppID"]
        )
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)

        for r in rows:
            writer.writerow(
                [
                    r.id,
                    utc_iso_z(r.created_at) or "",
                    _safe_csv_cell(r.username),
                    _safe_csv_cell(r.module),
                    _safe_csv_cell(r.action),
                    _safe_csv_cell(r.target),
                    _safe_csv_cell(r.detail),
                    _safe_csv_cell(r.client_ip),
                    _safe_csv_cell(r.status),
                    r.app_id or "",
                ]
            )
            if buf.tell() > 32_768:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate(0)
        if buf.tell():
            yield buf.getvalue()
    finally:
        db.close()


@router.get("/export")
def export_audit_csv(
    request: Request,
    username: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    start_time: Optional[str] = Query(None),
    end_time: Optional[str] = Query(None),
    app_id: Optional[int] = Query(None, ge=1),
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    resolve_download_user(request, ticket, db, allowed_roles=AUDITOR_ROLES)
    # Validate before the streaming response starts (otherwise a 400 would be
    # emitted mid-stream after headers/status 200 were already sent).
    if start_time:
        _parse_filter_time(start_time, "start_time")
    if end_time:
        _parse_filter_time(end_time, "end_time")
    return StreamingResponse(
        _audit_csv_stream(username, module, status, keyword, start_time, end_time, app_id),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=aether_ops_audit_logs.csv"},
    )
