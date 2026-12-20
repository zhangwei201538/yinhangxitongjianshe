"""Auditor/admin API for WORM compliance bundle export, streaming download and verification."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import AUDITOR_ROLES, require_auditor, resolve_download_user
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import MajorIncidentReport
from backend.models.models import User
from backend.release_audit.compliance_bundle import (
    compliance_archive_dir,
    default_bundle_filename,
    export_compliance_bundle,
    read_bundle_sidecar,
    verify_compliance_bundle,
    write_bundle_sidecar,
)
from backend.release_audit.regulatory_report import generate_regulatory_report
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/compliance", tags=["WORM 监管合规归档"])

# Exposed for tests/ops tuning. Runtime verification reads the same configured ceiling.
MAX_BUNDLE_BYTES = int(getattr(settings, "MAX_BUNDLE_BYTES", 512 * 1024 * 1024))
STREAM_READ_CHUNK_BYTES = 1024 * 1024


class BundleExportIn(BaseModel):
    start: datetime
    end: datetime


class RegulatoryReportIn(BaseModel):
    evidence: dict[str, Any] = {}
    format: str = "both"


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _safe_archive_path(filename: str) -> Path:
    if not filename or Path(filename).name != filename or not filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="归档文件名不合法")
    directory = compliance_archive_dir().resolve()
    target = (directory / filename).resolve()
    if target.parent != directory:
        raise HTTPException(status_code=400, detail="归档路径越界")
    if not target.exists():
        raise HTTPException(status_code=404, detail="合规归档包不存在")
    return target


def _max_upload_bytes() -> int:
    configured = int(getattr(settings, "MAX_BUNDLE_BYTES", MAX_BUNDLE_BYTES) or MAX_BUNDLE_BYTES)
    return min(configured, MAX_BUNDLE_BYTES)


@router.post("/bundles", status_code=201)
def export_bundle(
    payload: BundleExportIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_auditor),
):
    directory = compliance_archive_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / default_bundle_filename()
    try:
        manifest = export_compliance_bundle(db=db, start=payload.start, end=payload.end, output_path=target)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_BUNDLE_EXPORT",
        target=manifest["filename"],
        detail=(
            f"导出 WORM 合规归档包 files={len(manifest['files'])} archive_sha256={manifest['archive_sha256']} "
            f"range={manifest['range']['start']}..{manifest['range']['end']}"
        ),
        client_ip=_client_ip(request),
    )
    item = dict(manifest)
    item["download_url"] = f"/api/v1/compliance/bundles/{manifest['filename']}/download"
    return {"item": item}


@router.get("/bundles")
def list_bundles(_: User = Depends(require_auditor)):
    """List archives from sidecar metadata only; no archive hashing or disk reads on listing."""
    directory = compliance_archive_dir()
    items: list[dict] = []
    if directory.exists():
        paths = sorted(directory.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in paths:
            stat_row = path.stat()
            meta = read_bundle_sidecar(path) or {}
            items.append(
                {
                    "filename": path.name,
                    "size_bytes": int(meta.get("size_bytes", stat_row.st_size)),
                    "modified_at": datetime.fromtimestamp(stat_row.st_mtime, UTC).isoformat().replace("+00:00", "Z"),
                    "valid": meta.get("valid") if meta else None,
                    "archive_sha256": meta.get("archive_sha256"),
                    "bundle_id": meta.get("bundle_id"),
                    "range": meta.get("range"),
                    "metadata_cached": bool(meta),
                }
            )
    return {"items": items, "total": len(items), "read_only": True}


@router.get("/bundles/{filename}/download")
def download_bundle(
    filename: str,
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    """Stream a WORM bundle via bearer auth or a one-time path-bound browser ticket."""
    target = _safe_archive_path(filename)
    user = resolve_download_user(request, ticket, db, allowed_roles=AUDITOR_ROLES)
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_BUNDLE_DOWNLOAD",
        target=filename,
        detail=f"流式下载合规归档包 via={'ticket' if ticket else 'bearer'}",
        client_ip=_client_ip(request),
    )
    return FileResponse(
        path=str(target),
        filename=filename,
        media_type="application/zip",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.get("/worm/export")
def export_worm_archive(
    request: Request,
    start: Optional[datetime] = Query(None),
    end: Optional[datetime] = Query(None),
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    """Build a WORM compliance archive for the range and stream it in one response.

    Used by the auditor workbench "导出 WORM 归档" action. Accepts a bearer token or a
    one-time path-bound download ticket so the browser streams straight to disk.
    """
    user = resolve_download_user(request, ticket, db, allowed_roles=AUDITOR_ROLES)
    end_dt = (end.astimezone(UTC).replace(tzinfo=None) if end and end.tzinfo else end) or utc_now()
    start_dt = (
        start.astimezone(UTC).replace(tzinfo=None) if start and start.tzinfo else start
    ) or (end_dt - timedelta(hours=24))
    if start_dt > end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于或等于 end")
    directory = compliance_archive_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / default_bundle_filename()
    try:
        manifest = export_compliance_bundle(db=db, start=start_dt, end=end_dt, output_path=target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_WORM_EXPORT",
        target=manifest["filename"],
        detail=(
            f"WORM 归档一键导出 files={len(manifest['files'])} archive_sha256={manifest['archive_sha256']} "
            f"via={'ticket' if ticket else 'bearer'}"
        ),
        client_ip=_client_ip(request),
    )
    return FileResponse(
        path=str(target),
        filename=target.name,
        media_type="application/zip",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@router.post("/bundles/{filename}/verify")
def verify_saved_bundle(
    filename: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_auditor),
):
    target = _safe_archive_path(filename)
    result = verify_compliance_bundle(target)
    try:
        write_bundle_sidecar(
            target,
            result,
            valid=bool(result.get("ok")),
            files_checked=result.get("files_checked"),
        )
    except OSError:
        # A read-only WORM volume may not permit sidecar updates; verification still succeeds.
        pass
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_BUNDLE_VERIFY",
        target=filename,
        detail=f"全量重验归档包 ok={bool(result.get('ok'))}",
        client_ip=_client_ip(request),
    )
    return result


@router.post("/bundles/verify")
async def verify_uploaded_bundle(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_auditor),
):
    """Chunk-stream an uploaded archive to disk with a hard size cap, then verify incrementally."""
    limit = _max_upload_bytes()
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail=f"上传归档超过最大允许体积 {limit} 字节")
    fd, temp_name = tempfile.mkstemp(prefix="compliance-upload-", suffix=".zip")
    temp_path = Path(temp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as stream:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > limit:
                    raise HTTPException(status_code=413, detail=f"上传归档超过最大允许体积 {limit} 字节")
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        result = await run_in_threadpool(verify_compliance_bundle, temp_path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_BUNDLE_UPLOAD_VERIFY",
        target="uploaded-bundle",
        detail=f"流式校验上传归档 total_bytes={total} ok={bool(result.get('ok'))}",
        client_ip=_client_ip(request),
        status="success" if result.get("ok") else "failed",
    )
    return result


def _regulatory_payload(
    report: MajorIncidentReport,
    *,
    evidence: Optional[dict[str, Any]],
    output_format: str,
    request: Request,
    db: Session,
    user: User,
) -> Response | dict[str, Any]:
    fmt = (output_format or "both").strip().lower()
    if fmt not in {"json", "markdown", "both"}:
        raise HTTPException(status_code=400, detail="format 只能是 json、markdown 或 both")
    data, markdown = generate_regulatory_report(report, evidence or None)
    record_audit(
        db,
        username=user.username,
        module="COMPLIANCE",
        action="COMPLIANCE_REGULATORY_REPORT_EXPORT",
        target=report.incident_no,
        detail=f"导出监管快报 format={fmt} incident_id={report.id}",
        client_ip=_client_ip(request),
    )
    if fmt == "markdown":
        return Response(
            content=markdown,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="regulatory-report-{report.incident_no}.md"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )
    # Keep both top-level report fields and the conventional {item, markdown} envelope.
    return {**data, "item": data, "markdown": markdown}


@router.get("/major-incidents/{incident_id}/regulatory-report")
def export_regulatory_report(
    incident_id: int,
    request: Request,
    format: str = Query("both"),
    db: Session = Depends(get_db),
    user: User = Depends(require_auditor),
):
    """Generate a banking 30-minute flash report + MLPS evidence checklist (JSON/Markdown)."""
    report = db.get(MajorIncidentReport, incident_id)
    if report is None:
        raise HTTPException(status_code=404, detail="重大故障报告不存在")
    return _regulatory_payload(
        report, evidence=None, output_format=format, request=request, db=db, user=user
    )


@router.post("/major-incidents/{incident_id}/regulatory-report")
def export_regulatory_report_with_evidence(
    incident_id: int,
    payload: RegulatoryReportIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_auditor),
):
    """Same report with caller-supplied evidence; missing fields stay pending (no fabrication)."""
    report = db.get(MajorIncidentReport, incident_id)
    if report is None:
        raise HTTPException(status_code=404, detail="重大故障报告不存在")
    return _regulatory_payload(
        report,
        evidence=payload.evidence or None,
        output_format=payload.format,
        request=request,
        db=db,
        user=user,
    )
