import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.core.config import settings
from backend.core.database import get_db
from backend.core.security import VALID_ROLES, get_current_user, require_admin, resolve_download_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import SoftwareDownload, SoftwarePackage
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/packages", tags=["软件与升级包制品库 (Software Packages)"])

MAX_PACKAGE_UPLOAD_BYTES = 500 * 1024 * 1024  # 500 MB
UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB

PACKAGE_CATEGORIES = {"runtime", "dev_tool", "database", "middleware_patch", "os_patch"}
PACKAGE_STATUSES = {"active", "archived"}
ALLOWED_EXTERNAL_SCHEMES = {"http", "https", "smb", "nas"}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-]+")
_WINDOWS_ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


class _UploadTooLargeError(Exception):
    pass


class _UploadEmptyError(Exception):
    pass


def _package_upload_dir() -> Path:
    """Resolve the package directory from settings at call time (never at import)."""
    return Path(settings.UPLOAD_DIR).expanduser() / "packages"


def _stored_package_name(file_path: str) -> Optional[str]:
    """Return a safe basename for a new relative or legacy absolute reference."""
    raw = (file_path or "").strip()
    if not raw or "\x00" in raw:
        return None
    normalized = raw.replace("\\", "/")
    is_absolute = normalized.startswith("/") or bool(_WINDOWS_ABS_RE.match(raw))
    if is_absolute:
        name = Path(normalized).name
    else:
        # Relative records are created by this module as a bare filename only.
        if "/" in normalized or ":" in normalized or normalized in (".", ".."):
            return None
        name = normalized
    if not name or name in (".", "..") or ":" in name or Path(name).name != name:
        return None
    return name


def _resolve_package_file(file_path: str) -> Optional[Path]:
    """Resolve a stored package file inside the current upload root.

    Legacy absolute paths are reduced to their basename so restoring the upload
    volume under a different prefix keeps downloads working without a migration.
    """
    name = _stored_package_name(file_path)
    if name is None:
        return None
    try:
        root = _package_upload_dir().resolve()
        candidate = (root / name).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    return candidate


def _stream_upload_to_disk(
    src,
    temp_path: Path,
    dest_path: Path,
    max_bytes: int,
    chunk_size: int,
) -> tuple[int, str]:
    """Blocking worker-thread helper: stream, hash and atomically publish a file."""
    hasher = hashlib.sha256()
    total_bytes = 0
    try:
        try:
            src.seek(0)
        except (AttributeError, OSError):
            pass
        with temp_path.open("wb") as out_f:
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise _UploadTooLargeError()
                hasher.update(chunk)
                out_f.write(chunk)
            out_f.flush()
            os.fsync(out_f.fileno())
        if total_bytes == 0:
            raise _UploadEmptyError()
        os.replace(temp_path, dest_path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return total_bytes, hasher.hexdigest()


def validate_external_package_url(raw_url: str) -> str:
    """Strictly validate external/NAS package URLs against scheme allowlist."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="外链登记模式必须提供有效的内网或 NAS 下载地址",
        )
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="下载地址包含非法控制字符",
        )
    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_EXTERNAL_SCHEMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"不支持的 URL 协议: {scheme or '(空)'}，"
                f"仅允许 {', '.join(sorted(ALLOWED_EXTERNAL_SCHEMES))}"
            ),
        )
    if not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="下载地址缺少主机名或共享服务地址",
        )
    return cleaned


def _sanitize_filename(filename: Optional[str]) -> str:
    raw = Path(filename or "package.bin").name
    cleaned = _SAFE_FILENAME_RE.sub("_", raw).strip("._")
    if not cleaned:
        cleaned = "package.bin"
    return cleaned[:120]


def _serialize_package(pkg: SoftwarePackage, download_count: int = 0) -> dict:
    return {
        "id": pkg.id,
        "name": pkg.name,
        "category": pkg.category,
        "version": pkg.version,
        "os_arch": pkg.os_arch or "",
        "storage_mode": pkg.storage_mode,
        "file_path": Path(pkg.file_path).name if pkg.file_path else "",
        "external_url": pkg.external_url or "",
        "file_size": int(pkg.file_size or 0),
        "sha256": pkg.sha256 or "",
        "is_baseline": bool(pkg.is_baseline),
        "status": pkg.status,
        "release_notes": pkg.release_notes or "",
        "uploaded_by": pkg.uploaded_by or "",
        "download_count": int(download_count),
        "created_at": utc_iso_z(pkg.created_at),
        "updated_at": utc_iso_z(pkg.updated_at),
    }


# ---- Schemas ---------------------------------------------------------------------------------

class PackageRegisterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    category: str = Field("database", max_length=32)
    version: str = Field(..., min_length=1, max_length=64)
    os_arch: str = Field("linux-x86_64", max_length=64)
    external_url: str = Field(..., min_length=1, max_length=1024)
    file_size: int = Field(0, ge=0)
    sha256: str = Field(..., pattern=r"^[0-9a-fA-F]{64}$")
    is_baseline: bool = False
    release_notes: str = Field("", max_length=4000)


class PackageStatusUpdate(BaseModel):
    status: str = Field(..., min_length=2, max_length=32)
    is_baseline: Optional[bool] = None


# ---- Endpoints -------------------------------------------------------------------------------

@router.get("")
def list_packages(
    category: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    is_baseline: Optional[bool] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),  # noqa: ARG001
):
    query = db.query(SoftwarePackage)
    if category:
        cat = category.strip().lower()
        if cat not in PACKAGE_CATEGORIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的软件分类: {category}",
            )
        query = query.filter(SoftwarePackage.category == cat)

    if is_baseline is not None:
        query = query.filter(SoftwarePackage.is_baseline == is_baseline)

    if status_filter:
        st = status_filter.strip().lower()
        if st not in PACKAGE_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的制品状态: {status_filter}",
            )
        query = query.filter(SoftwarePackage.status == st)

    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                SoftwarePackage.name.ilike(pattern),
                SoftwarePackage.version.ilike(pattern),
                SoftwarePackage.os_arch.ilike(pattern),
                SoftwarePackage.release_notes.ilike(pattern),
            )
        )

    rows = (
        query.order_by(
            SoftwarePackage.is_baseline.desc(),
            SoftwarePackage.created_at.desc(),
            SoftwarePackage.id.desc(),
        ).all()
    )
    pkg_ids = [r.id for r in rows]
    counts_map: Dict[int, int] = {}
    if pkg_ids:
        count_rows = (
            db.query(SoftwareDownload.package_id, func.count(SoftwareDownload.id))
            .filter(SoftwareDownload.package_id.in_(pkg_ids))
            .group_by(SoftwareDownload.package_id)
            .all()
        )
        counts_map = {pid: cnt for pid, cnt in count_rows}

    return [_serialize_package(r, counts_map.get(r.id, 0)) for r in rows]


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_software_package(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(...),
    category: str = Form("runtime"),
    version: str = Form(...),
    os_arch: str = Form("linux-x86_64"),
    is_baseline: bool = Form(False),
    release_notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    cat = category.strip().lower()
    if cat not in PACKAGE_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的软件分类: {category}，允许值: {', '.join(sorted(PACKAGE_CATEGORIES))}",
        )
    pkg_name = name.strip()
    pkg_version = version.strip()
    if not pkg_name or not pkg_version:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="软件名称与版本号不能为空",
        )

    pkg_root = _package_upload_dir()
    pkg_root.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_filename(file.filename)
    stored_filename = f"{uuid.uuid4().hex}_{safe_name}"
    root_resolved = pkg_root.resolve()
    dest_path = (root_resolved / stored_filename).resolve()
    if not dest_path.is_relative_to(root_resolved):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法文件名")

    max_bytes = MAX_PACKAGE_UPLOAD_BYTES
    chunk_size = UPLOAD_CHUNK_SIZE
    temp_path = dest_path.with_name(f".{dest_path.name}.{uuid.uuid4().hex}.part")

    try:
        total_bytes, digest = await run_in_threadpool(
            _stream_upload_to_disk,
            file.file,
            temp_path,
            dest_path,
            max_bytes,
            chunk_size,
        )
    except _UploadTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"文件超过单次直传上限 ({max_bytes} 字节)，多 GB 介质请使用 NAS/内网 URL 登记模式",
        ) from exc
    except _UploadEmptyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件不能为空") from exc
    finally:
        await file.close()

    now = utc_now()
    pkg = SoftwarePackage(
        name=pkg_name,
        category=cat,
        version=pkg_version,
        os_arch=(os_arch or "linux-x86_64").strip(),
        storage_mode="upload",
        file_path=stored_filename,
        external_url="",
        file_size=total_bytes,
        sha256=digest,
        is_baseline=bool(is_baseline),
        status="active",
        release_notes=(release_notes or "").strip(),
        uploaded_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(pkg)
    try:
        db.commit()
        db.refresh(pkg)
    except Exception:
        db.rollback()
        dest_path.unlink(missing_ok=True)
        raise

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PACKAGES",
        action="upload_package",
        target=f"{pkg.name}:{pkg.version}",
        detail=f"pkg_id={pkg.id}, size={total_bytes}, sha256={digest}",
        client_ip=client_ip,
    )
    return _serialize_package(pkg, 0)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_external_package(
    payload: PackageRegisterCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    cat = payload.category.strip().lower()
    if cat not in PACKAGE_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的软件分类: {payload.category}，允许值: {', '.join(sorted(PACKAGE_CATEGORIES))}",
        )
    cleaned_url = validate_external_package_url(payload.external_url)

    now = utc_now()
    pkg = SoftwarePackage(
        name=payload.name.strip(),
        category=cat,
        version=payload.version.strip(),
        os_arch=(payload.os_arch or "linux-x86_64").strip(),
        storage_mode="external_url",
        file_path="",
        external_url=cleaned_url,
        file_size=int(payload.file_size or 0),
        sha256=payload.sha256.lower(),
        is_baseline=bool(payload.is_baseline),
        status="active",
        release_notes=(payload.release_notes or "").strip(),
        uploaded_by=current_user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(pkg)
    db.commit()
    db.refresh(pkg)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PACKAGES",
        action="register_package",
        target=f"{pkg.name}:{pkg.version}",
        detail=f"pkg_id={pkg.id}, url={cleaned_url}, sha256={pkg.sha256}",
        client_ip=client_ip,
    )
    return _serialize_package(pkg, 0)


@router.patch("/{pkg_id}/status")
def update_package_status(
    pkg_id: int,
    payload: PackageStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    pkg = db.query(SoftwarePackage).filter(SoftwarePackage.id == pkg_id).first()
    if not pkg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="软件包不存在")

    new_status = payload.status.strip().lower()
    if new_status not in PACKAGE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的制品状态: {payload.status}，允许值: active, archived",
        )

    pkg.status = new_status
    if payload.is_baseline is not None:
        pkg.is_baseline = bool(payload.is_baseline)
    pkg.updated_at = utc_now()
    db.commit()
    db.refresh(pkg)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="PACKAGES",
        action="update_package_status",
        target=f"{pkg.name}:{pkg.version}",
        detail=f"pkg_id={pkg.id}, status={pkg.status}, is_baseline={pkg.is_baseline}",
        client_ip=client_ip,
    )
    dl_count = db.query(SoftwareDownload).filter(SoftwareDownload.package_id == pkg.id).count()
    return _serialize_package(pkg, dl_count)


@router.get("/{pkg_id}/download")
def download_software_package(
    pkg_id: int,
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    pkg = db.query(SoftwarePackage).filter(SoftwarePackage.id == pkg_id).first()
    if not pkg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="软件包不存在")
    if pkg.status != "active":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该软件包已归档，不可下载")
    current_user = resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)

    client_ip = request.client.host if request.client else "127.0.0.1"

    if pkg.storage_mode == "upload":
        if not pkg.file_path:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="软件包文件不存在")
        target_path = _resolve_package_file(pkg.file_path)
        if target_path is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="软件包文件已丢失或路径非法")

        db.add(
            SoftwareDownload(
                package_id=pkg.id,
                user_id=current_user.id,
                client_ip=client_ip,
                downloaded_at=utc_now(),
            )
        )
        db.commit()
        record_audit(
            db,
            username=current_user.username,
            module="PACKAGES",
            action="download_package",
            target=f"{pkg.name}:{pkg.version}",
            detail=f"pkg_id={pkg.id}, mode=upload, sha256={pkg.sha256}",
            client_ip=client_ip,
        )
        download_name = target_path.name.split("_", 1)[1] if "_" in target_path.name else target_path.name
        return FileResponse(
            path=str(target_path),
            filename=download_name,
            media_type="application/octet-stream",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    # external_url mode
    cleaned_url = validate_external_package_url(pkg.external_url)
    db.add(
        SoftwareDownload(
            package_id=pkg.id,
            user_id=current_user.id,
            client_ip=client_ip,
            downloaded_at=utc_now(),
        )
    )
    db.commit()
    record_audit(
        db,
        username=current_user.username,
        module="PACKAGES",
        action="download_package",
        target=f"{pkg.name}:{pkg.version}",
        detail=f"pkg_id={pkg.id}, mode=external_url, url={cleaned_url}",
        client_ip=client_ip,
    )
    return {
        "id": pkg.id,
        "name": pkg.name,
        "version": pkg.version,
        "os_arch": pkg.os_arch or "",
        "storage_mode": "external_url",
        "download_url": cleaned_url,
        "sha256": pkg.sha256 or "",
        "file_size": int(pkg.file_size or 0),
    }


@router.get("/{pkg_id}/downloads")
def list_package_downloads(
    pkg_id: int,
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),  # noqa: ARG001
):
    pkg = db.query(SoftwarePackage).filter(SoftwarePackage.id == pkg_id).first()
    if not pkg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="软件包不存在")

    rows = (
        db.query(SoftwareDownload)
        .filter(SoftwareDownload.package_id == pkg_id)
        .order_by(SoftwareDownload.downloaded_at.desc(), SoftwareDownload.id.desc())
        .limit(limit)
        .all()
    )
    user_ids = list({r.user_id for r in rows if r.user_id is not None})
    user_map: Dict[int, User] = {}
    if user_ids:
        user_map = {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}

    result: List[dict] = []
    for row in rows:
        user = user_map.get(row.user_id) if row.user_id else None
        result.append(
            {
                "id": row.id,
                "package_id": row.package_id,
                "user_id": row.user_id,
                "username": user.username if user else "",
                "client_ip": row.client_ip or "",
                "downloaded_at": utc_iso_z(row.downloaded_at),
            }
        )
    return result
