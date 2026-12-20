"""WORM-style compliance evidence archive with SHA-256 manifest signature and offline verification."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.config import BASE_DIR, settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.service import collect_dr_bcm_compliance
from backend.itsm_hub.models import ChangeRequest
from backend.models.infra_ops import DrDrill
from backend.models.models import AuditLog
from backend.models.release_audit import (
    ReleaseAuditRun,
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
    ReleaseProductionApproval,
)
from backend.services.audit_service import verify_audit_chain

SCHEMA_VERSION = 1
MAX_BUNDLE_BYTES = int(getattr(settings, "MAX_BUNDLE_BYTES", 512 * 1024 * 1024))
MAX_ARCHIVE_MEMBERS = 1000
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
STREAM_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ExportRange:
    start: datetime
    end: datetime


def _parse_time(value: datetime | str | None, fallback: datetime) -> datetime:
    if value is None:
        return fallback
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return fallback
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _iso(value: Optional[datetime]) -> Optional[str]:
    return utc_iso_z(value)


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _change_to_dict(row: ChangeRequest) -> dict[str, Any]:
    return {
        "id": row.id,
        "change_no": row.change_no,
        "title": row.title,
        "change_type": row.change_type,
        "application": row.application,
        "system_tier": row.system_tier,
        "status": row.status,
        "applicant": row.applicant,
        "rollback_plan": row.rollback_plan or "",
        "emergency_exemption_no": row.emergency_exemption_no or "",
        "pvt_result": row.pvt_result or "",
        "pvt_summary": row.pvt_summary or "",
        "pvt_verified_by": row.pvt_verified_by,
        "submitted_at": _iso(row.submitted_at),
        "closed_at": _iso(row.closed_at),
        "created_at": _iso(row.created_at),
        "approvals": [
            {
                "id": approval.id,
                "approver": approval.approver,
                "level": approval.level,
                "decision": approval.decision,
                "comment": approval.comment or "",
                "aam_verified": bool(approval.aam_verified),
                "decided_at": _iso(approval.decided_at),
            }
            for approval in sorted(row.approvals, key=lambda item: item.id or 0)
        ],
    }


def _collect_data(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    changes = (
        db.query(ChangeRequest)
        .filter(ChangeRequest.created_at >= start, ChangeRequest.created_at <= end)
        .order_by(ChangeRequest.id.asc())
        .all()
    )
    runs = (
        db.query(ReleaseAuditRun)
        .filter(ReleaseAuditRun.created_at >= start, ReleaseAuditRun.created_at <= end)
        .order_by(ReleaseAuditRun.id.asc())
        .all()
    )
    approvals = (
        db.query(ReleaseProductionApproval)
        .filter(ReleaseProductionApproval.created_at >= start, ReleaseProductionApproval.created_at <= end)
        .order_by(ReleaseProductionApproval.id.asc())
        .all()
    )
    deployments = (
        db.query(ReleaseDeploymentRun)
        .filter(ReleaseDeploymentRun.created_at >= start, ReleaseDeploymentRun.created_at <= end)
        .order_by(ReleaseDeploymentRun.id.asc())
        .all()
    )
    batches = (
        db.query(ReleaseBatchDeployment)
        .filter(ReleaseBatchDeployment.created_at >= start, ReleaseBatchDeployment.created_at <= end)
        .order_by(ReleaseBatchDeployment.id.asc())
        .all()
    )
    audits = (
        db.query(AuditLog)
        .filter(AuditLog.created_at >= start, AuditLog.created_at <= end)
        .order_by(AuditLog.id.asc())
        .all()
    )
    drills = (
        db.query(DrDrill)
        .filter(DrDrill.created_at >= start, DrDrill.created_at <= end)
        .order_by(DrDrill.id.asc())
        .all()
    )
    return {
        "data/change_requests.json": [_change_to_dict(row) for row in changes],
        "data/release_audit.json": {
            "runs": [
                {
                    "id": row.id,
                    "service_name": row.service_name,
                    "release_date": row.release_date,
                    "verdict": row.verdict,
                    "summary": row.summary,
                    "report_md": row.report_md,
                    "created_by": row.created_by,
                    "created_at": _iso(row.created_at),
                }
                for row in runs
            ],
            "production_approvals": [
                {
                    "id": row.id,
                    "application": row.application,
                    "release_date": row.release_date,
                    "title": row.title,
                    "status": row.status,
                    "submitted_by": row.submitted_by,
                    "reviewed_by": row.reviewed_by,
                    "review_comment": row.review_comment or "",
                    "created_at": _iso(row.created_at),
                    "reviewed_at": _iso(row.reviewed_at),
                }
                for row in approvals
            ],
            "deployment_runs": [
                {
                    "id": row.id,
                    "pipeline_name": row.pipeline_name,
                    "pipeline_type": row.pipeline_type,
                    "application": row.application,
                    "release_date": row.release_date,
                    "status": row.status,
                    "requested_by": row.requested_by,
                    "stages": json.loads(row.stages_json or "[]"),
                    "started_at": _iso(row.started_at),
                    "finished_at": _iso(row.finished_at),
                }
                for row in deployments
            ],
            "batch_deployments": [
                {
                    "id": row.id,
                    "application": row.application,
                    "release_date": row.release_date,
                    "environment": row.environment,
                    "status": row.status,
                    "total_hosts": row.total_hosts,
                    "success_count": row.success_count,
                    "failed_count": row.failed_count,
                    "requested_by": row.requested_by,
                    "started_at": _iso(row.started_at),
                    "finished_at": _iso(row.finished_at),
                }
                for row in batches
            ],
        },
        "data/audit_logs.json": [
            {
                "id": row.id,
                "username": row.username,
                "module": row.module,
                "action": row.action,
                "target": row.target,
                "detail": row.detail,
                "client_ip": row.client_ip,
                "status": row.status,
                "app_id": row.app_id,
                "correlation_id": row.correlation_id,
                "created_at": _iso(row.created_at),
                "prev_hash": row.prev_hash,
                "entry_hash": row.entry_hash,
            }
            for row in audits
        ],
        "data/dr_drills.json": [
            {
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "cluster_id": row.cluster_id,
                "mode": row.mode,
                "status": row.status,
                "target_rpo_seconds": row.target_rpo_seconds,
                "target_rto_seconds": row.target_rto_seconds,
                "actual_rpo_seconds": row.actual_rpo_seconds,
                "actual_rto_seconds": row.actual_rto_seconds,
                "steps": json.loads(row.steps_json or "[]"),
                "started_by": row.started_by,
                "started_at": _iso(row.started_at),
                "finished_at": _iso(row.finished_at),
            }
            for row in drills
        ],
        "data/dr_bcm_drills.json": collect_dr_bcm_compliance(db, start, end),
    }


def _zip_info(name: str, generated_at: datetime, mode: int = 0o444) -> zipfile.ZipInfo:
    stamp = generated_at
    if stamp.year < 1980:
        stamp = datetime(1980, 1, 1)
    info = zipfile.ZipInfo(name, date_time=stamp.timetuple()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (mode & 0xFFFF) << 16
    return info


def export_compliance_bundle(
    db: Optional[Session] = None,
    *,
    start: Optional[datetime | str] = None,
    end: Optional[datetime | str] = None,
    output_path: Path | str,
    generated_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """Create a read-only zip containing scoped evidence, manifest and manifest SHA-256 signature."""
    now = utc_now()
    end_dt = _parse_time(end, now)
    start_dt = _parse_time(start, end_dt - timedelta(days=30))
    if start_dt > end_dt:
        raise ValueError("start 必须早于或等于 end")
    generated = _parse_time(generated_at, now)
    owns = db is None
    session = db or SessionLocal()
    try:
        payloads = _collect_data(session, start_dt, end_dt)
        chain_report = verify_audit_chain(session)
    finally:
        if owns:
            session.close()

    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"WORM 归档目标已存在，拒绝覆盖: {target}")
    payloads["data/audit_chain_verification.json"] = chain_report
    encoded = {name: _json_bytes(value) for name, value in sorted(payloads.items())}
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "bundle_id": uuid.uuid4().hex,
        "generated_at": _iso(generated),
        "range": {"start": _iso(start_dt), "end": _iso(end_dt)},
        "hash_algorithm": "sha256",
        "files": [
            {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for name, data in encoded.items()
        ],
        "audit_chain": chain_report,
        "worm": {"write_once": True, "archive_mode": "0444", "manifest_signature": "manifest.sha256"},
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    signature_bytes = f"{manifest_sha}  manifest.json\n".encode("ascii")
    fd, temp_name = tempfile.mkstemp(prefix=".compliance-", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name, data in encoded.items():
                archive.writestr(_zip_info(name, generated), data)
            archive.writestr(_zip_info("manifest.json", generated), manifest_bytes)
            archive.writestr(_zip_info("manifest.sha256", generated), signature_bytes)
        # Publish atomically without clobbering an existing WORM object.
        if target.exists():
            raise FileExistsError(f"WORM 归档目标已存在，拒绝覆盖: {target}")
        os.replace(temp_path, target)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise
    os.chmod(target, 0o444)
    archive_sha = _sha256_file(target)
    result = dict(manifest)
    result["manifest_sha256"] = manifest_sha
    result["archive_sha256"] = archive_sha
    result["sha256"] = archive_sha
    result["filename"] = target.name
    write_bundle_sidecar(target, result, valid=True, files_checked=len(encoded))
    return result


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _stream_zip_member(archive: zipfile.ZipFile, name: str, max_bytes: int) -> tuple[str, int]:
    """Hash one archive member in bounded chunks without loading it into memory."""
    digest = hashlib.sha256()
    size = 0
    with archive.open(name, "r") as member:
        while True:
            chunk = member.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"archive member exceeds size limit: {name}")
            digest.update(chunk)
    return digest.hexdigest(), size


def bundle_sidecar_path(path: Path | str) -> Path:
    return Path(path).with_suffix(".meta.json")


def write_bundle_sidecar(
    path: Path | str,
    manifest: dict[str, Any],
    *,
    valid: bool,
    files_checked: Optional[int] = None,
) -> Path:
    """Atomically persist list-view metadata next to a WORM archive (never re-hashes it)."""
    target = Path(path)
    sidecar = bundle_sidecar_path(target)
    try:
        stat_row = target.stat()
        size_bytes = stat_row.st_size
        modified_at = datetime.fromtimestamp(stat_row.st_mtime, UTC).isoformat().replace("+00:00", "Z")
    except OSError:
        size_bytes, modified_at = 0, None
    payload = {
        "filename": target.name,
        "bundle_id": manifest.get("bundle_id"),
        "archive_sha256": manifest.get("archive_sha256"),
        "size_bytes": size_bytes,
        "range": manifest.get("range"),
        "valid": bool(valid),
        "manifest_sha256": manifest.get("manifest_sha256"),
        "files_checked": files_checked if files_checked is not None else manifest.get("files_checked"),
        "modified_at": modified_at,
        "updated_at": utc_iso_z(utc_now()),
    }
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".bundle-meta-", suffix=".tmp", dir=str(sidecar.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(_json_bytes(payload))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, sidecar)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return sidecar


def read_bundle_sidecar(path: Path | str) -> Optional[dict[str, Any]]:
    """Read only the cached metadata; absence/corruption is reported as unknown (None)."""
    sidecar = bundle_sidecar_path(path)
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def verify_compliance_bundle_bytes(data: bytes) -> dict[str, Any]:
    """Verify signature, manifest membership and every payload digest in memory."""
    try:
        if len(data) > MAX_BUNDLE_BYTES:
            return {"ok": False, "error": "archive exceeds maximum supported size"}
        digest = hashlib.sha256(data).hexdigest()
        try:
            archive = zipfile.ZipFile(io.BytesIO(data), "r")
        except zipfile.BadZipFile:
            return {"ok": False, "error": "not a valid zip archive", "archive_sha256": digest}
        with archive:
            return _verify_zip_archive(archive, digest)
    except Exception as exc:  # Verification returns a report; corruption is never reported as valid.
        return {"ok": False, "error": f"verification failed: {type(exc).__name__}"}


def _verify_zip_archive(archive: zipfile.ZipFile, digest: str) -> dict[str, Any]:
    names = archive.namelist()
    if len(names) > MAX_ARCHIVE_MEMBERS:
        return {"ok": False, "error": "too many archive members", "archive_sha256": digest}
    if len(names) != len(set(names)):
        return {"ok": False, "error": "duplicate archive member names", "archive_sha256": digest}
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name:
            return {"ok": False, "error": f"unsafe archive member path: {name}", "archive_sha256": digest}
    if not {"manifest.json", "manifest.sha256"} <= set(names):
        return {"ok": False, "error": "manifest or manifest signature missing", "archive_sha256": digest}
    infos = archive.infolist()
    if sum(info.file_size for info in infos) > MAX_BUNDLE_BYTES:
        return {"ok": False, "error": "archive uncompressed size exceeds limit", "archive_sha256": digest}
    manifest_sha, manifest_size = _stream_zip_member(archive, "manifest.json", MAX_MANIFEST_BYTES)
    signature_sha, signature_size = _stream_zip_member(archive, "manifest.sha256", MAX_MANIFEST_BYTES)
    if signature_size > 4096:
        return {"ok": False, "error": "manifest signature is malformed", "archive_sha256": digest}
    with archive.open("manifest.json", "r") as stream:
        manifest_bytes = stream.read(manifest_size + 1)
    with archive.open("manifest.sha256", "r") as stream:
        signature_bytes = stream.read(signature_size + 1)
    if len(manifest_bytes) != manifest_size or len(signature_bytes) != signature_size:
        return {"ok": False, "error": "manifest changed while reading", "archive_sha256": digest}
    signature_line = signature_bytes.decode("ascii", errors="replace").strip().split()
    if not signature_line:
        return {"ok": False, "error": "manifest signature is empty", "archive_sha256": digest}
    expected_manifest_sha = signature_line[0].lower()
    actual_manifest_sha = manifest_sha
    if expected_manifest_sha != actual_manifest_sha:
        return {
            "ok": False,
            "error": "manifest sha256 signature mismatch",
            "archive_sha256": digest,
            "manifest_sha256": actual_manifest_sha,
        }
    try:
        manifest = json.loads(manifest_bytes)
    except (TypeError, ValueError):
        return {"ok": False, "error": "manifest is not valid JSON", "archive_sha256": digest}
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        return {"ok": False, "error": "unsupported manifest schema_version", "archive_sha256": digest}
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return {"ok": False, "error": "manifest files listing is missing", "archive_sha256": digest}
    listed: set[str] = set()
    for entry in files:
        if not isinstance(entry, dict):
            return {"ok": False, "error": "manifest file entry is malformed", "archive_sha256": digest}
        name = str(entry.get("path") or "")
        path = PurePosixPath(name)
        if not name or path.is_absolute() or ".." in path.parts or name in listed:
            return {"ok": False, "error": f"invalid manifest path: {name}", "archive_sha256": digest}
        listed.add(name)
        if name not in names:
            return {"ok": False, "error": f"manifest payload missing from archive: {name}", "archive_sha256": digest}
        actual, actual_size = _stream_zip_member(archive, name, MAX_BUNDLE_BYTES)
        if actual != str(entry.get("sha256") or "").lower():
            return {"ok": False, "error": f"payload sha256 mismatch: {name}", "archive_sha256": digest}
        if actual_size != int(entry.get("size", -1)):
            return {"ok": False, "error": f"payload size mismatch: {name}", "archive_sha256": digest}
    expected_names = listed | {"manifest.json", "manifest.sha256"}
    unexpected = set(names) - expected_names
    if unexpected:
        return {"ok": False, "error": f"unexpected archive members: {sorted(unexpected)}", "archive_sha256": digest}
    return {
        "ok": True,
        "error": "",
        "archive_sha256": digest,
        "manifest_sha256": actual_manifest_sha,
        "files_checked": len(listed),
        "bundle_id": manifest.get("bundle_id"),
        "range": manifest.get("range"),
        "audit_chain": manifest.get("audit_chain"),
    }


def verify_compliance_bundle(path: Path | str) -> dict[str, Any]:
    target = Path(path)
    try:
        if target.stat().st_size > MAX_BUNDLE_BYTES:
            return {"ok": False, "error": "archive exceeds maximum supported size"}
        digest = _sha256_file(target)
        try:
            archive = zipfile.ZipFile(target, "r")
        except zipfile.BadZipFile:
            return {"ok": False, "error": "not a valid zip archive", "archive_sha256": digest}
        with archive:
            return _verify_zip_archive(archive, digest)
    except OSError as exc:
        return {"ok": False, "error": f"archive read failed: {type(exc).__name__}"}
    except Exception as exc:  # corruption is never reported as valid
        return {"ok": False, "error": f"verification failed: {type(exc).__name__}"}


def default_bundle_filename(now: Optional[datetime] = None) -> str:
    stamp = now or utc_now()
    return f"compliance-bundle-{stamp:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}.zip"


def compliance_archive_dir() -> Path:
    configured = getattr(settings, "COMPLIANCE_ARCHIVE_DIR", None)
    return Path(configured) if configured is not None else BASE_DIR / "data" / "compliance_archives"
