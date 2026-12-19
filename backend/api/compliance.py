"""Administrator API for WORM compliance bundle export, download and verification."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import require_admin
from backend.models.models import User
from backend.release_audit.compliance_bundle import (
    compliance_archive_dir,
    default_bundle_filename,
    export_compliance_bundle,
    verify_compliance_bundle,
    verify_compliance_bundle_bytes,
)
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/compliance", tags=["WORM 监管合规归档"])


class BundleExportIn(BaseModel):
    start: datetime
    end: datetime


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


@router.post("/bundles", status_code=201)
def export_bundle(
    payload: BundleExportIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    directory = compliance_archive_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / default_bundle_filename()
    try:
        manifest = export_compliance_bundle(db=None, start=payload.start, end=payload.end, output_path=target)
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
        client_ip=request.client.host if request.client else "127.0.0.1",
    )
    item = dict(manifest)
    item["download_url"] = f"/api/v1/compliance/bundles/{manifest['filename']}/download"
    return {"item": item}


@router.get("/bundles")
def list_bundles(_: User = Depends(require_admin)):
    directory = compliance_archive_dir()
    items = []
    if directory.exists():
        for path in sorted(directory.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
            verification = verify_compliance_bundle(path)
            items.append(
                {
                    "filename": path.name,
                    "size_bytes": path.stat().st_size,
                    "modified_at": (
                        datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat().replace("+00:00", "Z")
                    ),
                    "valid": verification.get("ok", False),
                    "archive_sha256": verification.get("archive_sha256"),
                    "bundle_id": verification.get("bundle_id"),
                }
            )
    return {"items": items, "total": len(items), "read_only": True}


@router.get("/bundles/{filename}/download")
def download_bundle(filename: str, _: User = Depends(require_admin)):
    target = _safe_archive_path(filename)
    try:
        content = target.read_bytes()
    except OSError as exc:
        raise HTTPException(status_code=500, detail="归档包读取失败") from exc
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/bundles/{filename}/verify")
def verify_saved_bundle(filename: str, _: User = Depends(require_admin)):
    target = _safe_archive_path(filename)
    return verify_compliance_bundle(target)


@router.post("/bundles/verify")
async def verify_uploaded_bundle(request: Request, _: User = Depends(require_admin)):
    data = await request.body()
    return verify_compliance_bundle_bytes(data)
