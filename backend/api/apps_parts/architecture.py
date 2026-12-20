"""Architecture diagram endpoints: mermaid text, image upload and delivery."""

import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.api.permissions import assert_app_role
from backend.core.config import DATA_DIR, settings
from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.services.audit_service import record_audit

from .common import APP_MAINTAIN_ROLES, _get_app_or_404
from .schemas import ArchitectureUpdate

router = APIRouter()


# Upload root comes from configuration (the platform's UPLOAD_DIR, falling back to the
# historical location); resolved at call time so a configured/testing directory always wins.
_LEGACY_ARCH_UPLOAD_DIR = DATA_DIR / "uploads" / "architecture"
ALLOWED_ARCH_EXTENSIONS = {".png", ".svg", ".jpg", ".jpeg"}
MAX_ARCH_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _arch_upload_dir() -> Path:
    root = getattr(settings, "UPLOAD_DIR", None) or (DATA_DIR / "uploads")
    return Path(root) / "architecture"


def _detect_arch_image_type(data: bytes):
    """Decide the image type from its bytes: (allowed extensions, canonical extension) or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return {".png"}, "png"
    if data.startswith(b"\xff\xd8\xff"):
        return {".jpg", ".jpeg"}, "jpg"
    head = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return {".svg"}, "svg"
    return None


@router.put("/{app_id}/architecture")
def update_application_architecture(
    app_id: int,
    payload: ArchitectureUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)

    arch_type = (payload.architecture_type or "mermaid").strip().lower()
    if arch_type not in {"mermaid", "image"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="architecture_type 仅支持 mermaid 或 image",
        )
    mermaid_text = (
        payload.architecture_mermaid
        if payload.architecture_mermaid is not None
        else (payload.mermaid or "")
    )
    app_obj.architecture_type = arch_type
    if arch_type == "mermaid":
        app_obj.architecture_mermaid = mermaid_text
    app_obj.updated_at = utc_now()
    db.commit()
    db.refresh(app_obj)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="update_architecture",
        target=f"app:{app_obj.code}",
        detail=f"type={arch_type}, length={len(app_obj.architecture_mermaid or '')}",
        client_ip=client_ip,
        app_id=app_obj.id,
    )
    return {
        "app_id": app_obj.id,
        "architecture_type": app_obj.architecture_type,
        "architecture_mermaid": app_obj.architecture_mermaid or "",
        "architecture_image_url": app_obj.architecture_image_url or "",
        "updated_at": utc_iso_z(app_obj.updated_at),
    }


@router.post("/{app_id}/architecture/upload")
async def upload_application_architecture_image(
    app_id: int,
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)

    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_ARCH_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的架构图格式: {ext or '(无扩展名)'}，仅支持 PNG/SVG/JPG",
        )

    try:
        content = await file.read(MAX_ARCH_UPLOAD_BYTES + 1)
    finally:
        await file.close()
    if len(content) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件为空")
    if len(content) > MAX_ARCH_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="架构图文件过大，最大支持 10MB",
        )
    # The declared extension must match what the bytes really are.
    detected = _detect_arch_image_type(content)
    if detected is None or ext not in detected[0]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="文件内容与扩展名不符：架构图必须是真实的 PNG / JPG / SVG 文件",
        )
    canonical_ext = detected[1]

    upload_dir = _arch_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"app_{app_id}_{uuid.uuid4().hex}.{canonical_ext}"
    dest_path = (upload_dir / stored_name).resolve()
    if not dest_path.is_relative_to(upload_dir.resolve()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法文件路径")
    temp_path = dest_path.with_name(f".{dest_path.name}.{uuid.uuid4().hex}.part")

    def _write_architecture_image() -> None:
        try:
            with temp_path.open("wb") as out_f:
                out_f.write(content)
                out_f.flush()
                os.fsync(out_f.fileno())
            temp_path.replace(dest_path)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    await run_in_threadpool(_write_architecture_image)

    app_obj.architecture_type = "image"
    # Only the file name is stored: the directory is configuration, not data.
    app_obj.architecture_image_path = stored_name
    app_obj.architecture_image_url = f"/api/v1/apps/{app_id}/architecture/image"
    app_obj.updated_at = utc_now()
    try:
        db.commit()
        db.refresh(app_obj)
    except Exception:
        db.rollback()
        dest_path.unlink(missing_ok=True)
        raise

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="upload_architecture",
        target=f"app:{app_obj.code}",
        detail=f"filename={stored_name}, size={len(content)}",
        client_ip=client_ip,
        app_id=app_obj.id,
    )
    return {
        "app_id": app_obj.id,
        "architecture_type": app_obj.architecture_type,
        "architecture_image_url": app_obj.architecture_image_url,
        "size_bytes": len(content),
        "updated_at": utc_iso_z(app_obj.updated_at),
    }


@router.get("/{app_id}/architecture/image")
def get_application_architecture_image(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    app_obj = _get_app_or_404(db, app_id)
    if not app_obj.architecture_image_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该应用尚未上传架构图片")
    stored = app_obj.architecture_image_path
    # New rows hold a plain file name; older rows hold an absolute path from the old scheme.
    target = Path(stored).resolve() if Path(stored).is_absolute() else (_arch_upload_dir() / stored).resolve()
    allowed_roots = {_arch_upload_dir().resolve(), _LEGACY_ARCH_UPLOAD_DIR.resolve()}
    if not target.is_file() or not any(target.is_relative_to(root) for root in allowed_roots):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="架构图片文件不存在")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"}
    if target.suffix.lower() == ".svg":
        headers["Content-Security-Policy"] = "sandbox"
    return FileResponse(str(target), headers=headers)
