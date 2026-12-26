"""Pure policy, state-marker and rotation helpers for production backups.

This module intentionally uses only the Python standard library.  The backup and
restore runners import it by file path, and D-51's self-check may also reuse
``parse_backup_state`` / ``load_backup_state`` without importing the runners.

State contract (``backup_state.json`` in the uploads root):

* ``last_success_at`` is an UTC timestamp ending in ``Z``.  It advances only
  after a complete database+uploads pair has been written, checked and committed.
* ``last_attempt_at`` / ``last_status`` describe the latest nightly attempt.
* ``size_bytes`` / ``sha256`` describe the pair from the latest successful run.
* ``last_restore`` is preserved by nightly backups and replaced by restore drills.

No function here talks to PostgreSQL, Docker or the network.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_BACKUP_KEEP = 14
DEFAULT_STAGING_MAX_AGE_SECONDS = 24 * 60 * 60
STATE_FILENAME = "backup_state.json"
INPROGRESS_PREFIX = ".inprogress-"
_BACKUP_ID_RE = re.compile(r"^\d{8}T\d{6}Z$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RESTORE_RESULTS = frozenset({"ok", "failed", "not_run", "skipped"})
_LAST_STATUSES = frozenset({"success", "failed"})


class BackupStateError(ValueError):
    """The persisted marker is malformed or violates the state contract."""


def utc_now() -> datetime:
    """Current UTC time truncated to whole seconds (the marker's precision)."""
    return datetime.now(UTC).replace(microsecond=0)


def utc_iso_z(value: datetime | None = None) -> str:
    """Render a timezone-aware (or naive-as-UTC) datetime as ``...Z``."""
    current = value or utc_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_z(value: Any, *, field: str = "timestamp") -> datetime:
    """Parse the canonical UTC timestamps written into state/markers."""
    if not isinstance(value, str) or not value.endswith("Z"):
        raise BackupStateError(f"{field} must be an UTC ISO timestamp ending in Z")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise BackupStateError(f"{field} is not a valid UTC ISO timestamp") from exc


def make_backup_id(moment: datetime | None = None) -> str:
    """Return the canonical directory name for a backup starting at ``moment``."""
    current = (moment or utc_now()).astimezone(UTC)
    return current.strftime("%Y%m%dT%H%M%SZ")


def is_backup_id(value: Any) -> bool:
    """True only for canonical ``YYYYMMDDTHHMMSSZ`` IDs accepted by rotation."""
    if not isinstance(value, str) or _BACKUP_ID_RE.fullmatch(value) is None:
        return False
    try:
        datetime.strptime(value, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return False
    return True


def is_complete_backup_dir(path: Path) -> bool:
    """A committed set is complete only with both payload files and a manifest."""
    try:
        if path.is_symlink() or not path.is_dir():
            return False
        for name in ("database.dump", "uploads.tar", "manifest.json"):
            candidate = path / name
            if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size <= 0:
                return False
        return True
    except OSError:
        return False


def list_backup_ids(backup_root: Path | str) -> list[str]:
    """List canonical committed set IDs, newest first; never includes staging."""
    sets_dir = Path(backup_root) / "sets"
    try:
        entries = list(sets_dir.iterdir())
    except OSError:
        return []
    ids = [entry.name for entry in entries if is_backup_id(entry.name) and is_complete_backup_dir(entry)]
    return sorted(ids, reverse=True)


def normalize_keep_count(value: Any, *, default: int = DEFAULT_BACKUP_KEEP) -> int:
    """Validate the retention count; zero/negative/ambiguous values fail closed."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ValueError("BACKUP_KEEP must be a positive integer")
    if isinstance(value, str):
        raw = value.strip()
        if not raw.isascii() or not raw.isdigit():
            raise ValueError("BACKUP_KEEP must be a positive integer")
        parsed = int(raw)
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError("BACKUP_KEEP must be a positive integer")
    if parsed < 1:
        raise ValueError("BACKUP_KEEP must be at least 1; refusing a retention policy that keeps no backup")
    return parsed


def resolve_retention_policy(
    keep: Any = None,
    env: Mapping[str, str] | None = None,
    *,
    default: int = DEFAULT_BACKUP_KEEP,
) -> dict[str, Any]:
    """Resolve the nightly retention policy from an explicit value or environment."""
    source = os.environ if env is None else env
    raw = source.get("BACKUP_KEEP") if keep is None else keep
    return {"backup_keep": normalize_keep_count(raw, default=default), "default_keep": default}


def normalize_staging_max_age(value: Any, *, default: int = DEFAULT_STAGING_MAX_AGE_SECONDS) -> int:
    """Validate the stale-staging age (seconds, non-negative)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        raise ValueError("BACKUP_STAGING_MAX_AGE_SECONDS must be a non-negative integer")
    if isinstance(value, str):
        raw = value.strip()
        if not raw.isascii() or not raw.isdigit():
            raise ValueError("BACKUP_STAGING_MAX_AGE_SECONDS must be a non-negative integer")
        parsed = int(raw)
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError("BACKUP_STAGING_MAX_AGE_SECONDS must be a non-negative integer")
    if parsed < 0:
        raise ValueError("BACKUP_STAGING_MAX_AGE_SECONDS must be a non-negative integer")
    return parsed


def plan_rotation(
    existing_ids: Iterable[str],
    keep: int = DEFAULT_BACKUP_KEEP,
    *,
    protected_ids: Iterable[str] = (),
) -> dict[str, list[str]]:
    """Choose newest ``keep`` committed sets and the older ones safe to remove.

    Unknown names are ignored, so a stray directory can never be selected for
    deletion by this policy.  ``protected_ids`` (for example the last successful
    set recorded in the marker) are retained even if the host clock moved back.
    """
    keep_count = normalize_keep_count(keep)
    canonical = sorted({item for item in existing_ids if is_backup_id(item)}, reverse=True)
    protected = {item for item in protected_ids if is_backup_id(item)}
    retained = set(canonical[:keep_count])
    retained.update(item for item in canonical if item in protected)
    return {
        "keep": sorted(retained, reverse=True),
        "delete": sorted(item for item in canonical if item not in retained),
    }


def plan_staging_cleanup(
    entries: Mapping[str, float] | Iterable[tuple[str, float]],
    now: float,
    *,
    max_age_seconds: int = DEFAULT_STAGING_MAX_AGE_SECONDS,
) -> list[str]:
    """Return stale ``.inprogress-*`` names; committed sets are never candidates."""
    limit = normalize_staging_max_age(max_age_seconds)
    pairs = entries.items() if isinstance(entries, Mapping) else entries
    stale: list[str] = []
    for name, mtime in pairs:
        if not isinstance(name, str) or not name.startswith(INPROGRESS_PREFIX) or len(name) == len(INPROGRESS_PREFIX):
            continue
        if "/" in name or "\\" in name:
            continue
        if now - float(mtime) > limit:
            stale.append(name)
    return sorted(stale)


def pair_sha256(database_sha256: str, uploads_sha256: str) -> str:
    """Digest binding both payload checksums into one unambiguous pair value."""
    for field, value in (("database", database_sha256), ("uploads", uploads_sha256)):
        if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
            raise ValueError(f"{field} sha256 must be 64 lowercase hexadecimal characters")
    return hashlib.sha256(f"{database_sha256}\n{uploads_sha256}\n".encode("ascii")).hexdigest()


def payload_sha256(files: Mapping[str, Any]) -> str:
    """Bind every named payload in a multi-volume recovery set."""
    digest = hashlib.sha256()
    if not files:
        raise ValueError("recovery set must contain payload files")
    for name in sorted(files):
        entry = files[name]
        if not isinstance(entry, Mapping):
            raise ValueError(f"{name} file entry must be an object")
        sha = entry.get("sha256")
        if not isinstance(sha, str) or _SHA256_RE.fullmatch(sha) is None:
            raise ValueError(f"{name} sha256 must be lowercase hexadecimal")
        digest.update(name.encode("utf-8") + b"\0" + sha.encode("ascii") + b"\n")
    return digest.hexdigest()


def sha256_file(path: Path | str, *, chunk_size: int = 1024 * 1024) -> str:
    """Stream a file through SHA-256 without loading it into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _default_restore(checked_at: str) -> dict[str, Any]:
    return {
        "result": "not_run",
        "checked_at": checked_at,
        "reason": "尚未执行恢复演练",
    }


def default_backup_state(now: datetime | str | None = None) -> dict[str, Any]:
    """An empty, non-successful marker used before the first attempt/drill."""
    stamp = _coerce_timestamp(now, "now")
    return {
        "schema_version": SCHEMA_VERSION,
        "last_success_at": None,
        "last_attempt_at": None,
        "last_status": None,
        "size_bytes": 0,
        "sha256": None,
        "backup_id": None,
        "database": None,
        "uploads": None,
        "files": None,
        "last_restore": _default_restore(stamp),
        "last_error": None,
        "updated_at": stamp,
    }


def _coerce_timestamp(value: datetime | str | None, field: str) -> str:
    if value is None:
        return utc_iso_z()
    if isinstance(value, datetime):
        return utc_iso_z(value)
    parse_utc_z(value, field=field)
    return value


def _validate_marker_fields(state: dict[str, Any]) -> dict[str, Any]:
    for field in ("last_success_at", "last_attempt_at", "updated_at"):
        value = state.get(field)
        if value is not None:
            parse_utc_z(value, field=field)
    for field in ("last_success_at", "last_error"):
        if state.get(field) is not None and not isinstance(state[field], str):
            raise BackupStateError(f"{field} must be a string or null")
    status = state.get("last_status")
    if status is not None and status not in _LAST_STATUSES:
        raise BackupStateError("last_status must be success, failed or null")
    size = state.get("size_bytes", 0)
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise BackupStateError("size_bytes must be a non-negative integer")
    digest = state.get("sha256")
    if digest is not None and (not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None):
        raise BackupStateError("sha256 must be 64 lowercase hexadecimal characters")
    backup_id = state.get("backup_id")
    if backup_id is not None and not is_backup_id(backup_id):
        raise BackupStateError("backup_id must be canonical YYYYMMDDTHHMMSSZ")
    if status == "success" and (
        state.get("last_success_at") is None
        or digest is None
        or not isinstance(state.get("backup_id"), str)
    ):
        raise BackupStateError("a successful marker needs last_success_at, backup_id and sha256")
    for field in ("database", "uploads"):
        value = state.get(field)
        if value is not None:
            if not isinstance(value, dict):
                raise BackupStateError(f"{field} must be an object or null")
            if "sha256" in value:
                sha = value["sha256"]
                if not isinstance(sha, str) or _SHA256_RE.fullmatch(sha) is None:
                    raise BackupStateError(f"{field}.sha256 must be lowercase hex")
            if "size_bytes" in value and (
                isinstance(value["size_bytes"], bool)
                or not isinstance(value["size_bytes"], int)
                or value["size_bytes"] < 0
            ):
                raise BackupStateError(f"{field}.size_bytes must be a non-negative integer")
    files = state.get("files")
    if files is not None:
        if not isinstance(files, dict) or not files:
            raise BackupStateError("files must be a non-empty object or null")
        for name, entry in files.items():
            _normalize_file_entry(entry, field=f"files.{name}")
    restore = state.get("last_restore")
    if not isinstance(restore, dict):
        raise BackupStateError("last_restore must be an object")
    result = restore.get("result")
    if result not in _RESTORE_RESULTS:
        raise BackupStateError("last_restore.result must be ok, failed, not_run or skipped")
    checked_at = restore.get("checked_at")
    if checked_at is not None:
        parse_utc_z(checked_at, field="last_restore.checked_at")
    if checked_at is None and result != "not_run":
        raise BackupStateError("last_restore.checked_at is required for this result")
    if not isinstance(restore.get("reason"), str):
        raise BackupStateError("last_restore.reason must be a string")
    return state


def parse_backup_state(raw: str | bytes | Mapping[str, Any]) -> dict[str, Any]:
    """Strictly parse and validate a marker; raise ``BackupStateError`` on corruption.

    Unknown forward-compatible fields are preserved.  Missing optional fields are
    filled from :func:`default_backup_state` without reading the clock.
    """
    if isinstance(raw, Mapping):
        payload: Any = copy.deepcopy(dict(raw))
    else:
        try:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            payload = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BackupStateError("backup_state.json is not valid UTF-8 JSON") from exc
    if not isinstance(payload, dict):
        raise BackupStateError("backup_state.json must contain a JSON object")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise BackupStateError(f"unsupported backup_state schema_version (expected {SCHEMA_VERSION})")
    fallback_stamp = payload.get("updated_at")
    if not isinstance(fallback_stamp, str):
        fallback_stamp = "1970-01-01T00:00:00Z"
    state = default_backup_state(fallback_stamp)
    state.update(payload)
    state["schema_version"] = SCHEMA_VERSION
    if "last_restore" not in payload or not isinstance(payload.get("last_restore"), dict):
        state["last_restore"] = _default_restore(fallback_stamp)
    return _validate_marker_fields(state)


def load_backup_state(path: Path | str) -> dict[str, Any] | None:
    """Read a marker for monitoring: missing, unreadable or corrupt => ``None``."""
    try:
        return parse_backup_state(Path(path).read_text(encoding="utf-8"))
    except (OSError, BackupStateError):
        return None


_SECRET_PATTERNS = (
    re.compile(r"(?i)(postgresql(?:\+\w+)?://[^:/\s@]+:)([^@\s]+)(@)"),
    re.compile(r"(?i)(password\s*[=:]\s*)([^\s,;]+)"),
    re.compile(r"(?i)(PGPASSWORD\s*[=:]\s*)([^\s,;]+)"),
)


def redact_state_text(text: str, *, limit: int = 1000) -> str:
    """Best-effort credential redaction before an error is stored in the marker."""
    cleaned = str(text)
    for pattern in _SECRET_PATTERNS:
        if pattern.groups == 3:
            cleaned = pattern.sub(r"\1[REDACTED]\3", cleaned)
        else:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit]


def _normalize_file_entry(raw: Any, *, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{field} detail must be an object")
    size = raw.get("size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValueError(f"{field}.size_bytes must be a positive integer")
    sha = raw.get("sha256")
    if not isinstance(sha, str) or _SHA256_RE.fullmatch(sha) is None:
        raise ValueError(f"{field}.sha256 must be 64 lowercase hexadecimal characters")
    normalized = copy.deepcopy(dict(raw))
    normalized["size_bytes"] = size
    normalized["sha256"] = sha
    return normalized


def merge_backup_record(
    existing: Mapping[str, Any] | None,
    record: Mapping[str, Any],
    *,
    observed_at: datetime | str | None = None,
) -> dict[str, Any]:
    """Merge one nightly attempt into a marker without losing the last drill.

    ``record`` is ``{"status": "success", "attempt_at", "completed_at",
    "database": {...}, "uploads": {...}}`` or ``{"status": "failed",
    "attempt_at", "error"}``.  Failed attempts keep the previous successful pair
    and never advance ``last_success_at``.
    """
    now = _coerce_timestamp(observed_at, "observed_at")
    state = parse_backup_state(existing) if existing is not None else default_backup_state(now)
    if not isinstance(record, Mapping):
        raise ValueError("backup record must be an object")
    status = record.get("status")
    if status not in _LAST_STATUSES:
        raise ValueError("backup record status must be success or failed")
    attempt_at = _coerce_timestamp(record.get("attempt_at"), "attempt_at")
    state["last_attempt_at"] = attempt_at
    state["last_status"] = status
    state["updated_at"] = now
    if status == "failed":
        state["last_error"] = redact_state_text(str(record.get("error") or "备份失败"))
        return _validate_marker_fields(state)

    completed_at = _coerce_timestamp(record.get("completed_at"), "completed_at")
    backup_id = record.get("backup_id")
    if not is_backup_id(backup_id):
        raise ValueError("successful backup needs a canonical backup_id")
    database = _normalize_file_entry(record.get("database"), field="database")
    uploads = _normalize_file_entry(record.get("uploads"), field="uploads")
    raw_files = record.get("files")
    if raw_files is not None:
        if not isinstance(raw_files, Mapping):
            raise ValueError("successful backup files must be an object")
        files = {name: _normalize_file_entry(entry, field=f"files.{name}") for name, entry in raw_files.items()}
        total_size = sum(entry["size_bytes"] for entry in files.values())
        digest = payload_sha256(files)
    else:
        files = None
        total_size = database["size_bytes"] + uploads["size_bytes"]
        digest = pair_sha256(database["sha256"], uploads["sha256"])
    state.update(
        {
            "last_success_at": completed_at,
            "last_status": "success",
            "size_bytes": total_size,
            "sha256": digest,
            "backup_id": backup_id,
            "database": database,
            "uploads": uploads,
            "files": files,
            "last_error": None,
        }
    )
    return _validate_marker_fields(state)


def merge_restore_result(
    existing: Mapping[str, Any] | None,
    result: Mapping[str, Any] | str,
    *,
    observed_at: datetime | str | None = None,
) -> dict[str, Any]:
    """Replace only ``last_restore``; backup freshness fields stay untouched."""
    now = _coerce_timestamp(observed_at, "observed_at")
    state = parse_backup_state(existing) if existing is not None else default_backup_state(now)
    if isinstance(result, str):
        payload: dict[str, Any] = {"result": result}
    elif isinstance(result, Mapping):
        payload = dict(result)
    else:
        raise ValueError("restore result must be a result name or object")
    outcome = payload.get("result")
    if outcome not in _RESTORE_RESULTS:
        raise ValueError("restore result must be ok, failed, not_run or skipped")
    checked_at = _coerce_timestamp(payload.get("checked_at") or now, "checked_at")
    reason = redact_state_text(str(payload.get("reason") or ""))
    if not reason:
        reason = "恢复演练通过" if outcome == "ok" else "尚未执行恢复演练" if outcome == "not_run" else "恢复演练失败"
    restore: dict[str, Any] = {"result": outcome, "checked_at": checked_at, "reason": reason}
    backup_id = payload.get("backup_id")
    if backup_id is not None:
        if not is_backup_id(backup_id):
            raise ValueError("last_restore.backup_id must be canonical YYYYMMDDTHHMMSSZ")
        restore["backup_id"] = backup_id
    if isinstance(payload.get("details"), Mapping):
        restore["details"] = copy.deepcopy(dict(payload["details"]))
    state["last_restore"] = restore
    state["updated_at"] = now
    return _validate_marker_fields(state)


def backup_is_due_for_retention(
    existing_ids: Iterable[str],
    *,
    keep: int = DEFAULT_BACKUP_KEEP,
    protected_ids: Iterable[str] = (),
) -> list[str]:
    """Convenience alias returning only the oldest set IDs eligible for deletion."""
    return plan_rotation(existing_ids, keep, protected_ids=protected_ids)["delete"]


def stale_staging_entries(backup_root: Path | str, now: float | None = None) -> dict[str, float]:
    """Collect direct ``.inprogress-*`` child mtimes for :func:`plan_staging_cleanup`."""
    root = Path(backup_root)
    current = time.time() if now is None else float(now)
    try:
        children = list(root.iterdir())
    except OSError:
        return {}
    result: dict[str, float] = {}
    for child in children:
        if child.name.startswith(INPROGRESS_PREFIX) and len(child.name) > len(INPROGRESS_PREFIX) and child.is_dir():
            try:
                if not child.is_symlink():
                    result[child.name] = child.stat().st_mtime
            except OSError:
                continue
    _ = current  # kept in the signature for callers that sample a fixed clock
    return result


def backup_root_entries(backup_root: Path | str) -> dict[str, float]:
    """All direct child names/mtimes (used for deterministic cleanup plans)."""
    root = Path(backup_root)
    try:
        children = list(root.iterdir())
    except OSError:
        return {}
    entries: dict[str, float] = {}
    for child in children:
        try:
            if not child.is_symlink():
                entries[child.name] = child.stat().st_mtime
        except OSError:
            continue
    return entries


def next_available_backup_id(moment: datetime, existing_ids: Iterable[str]) -> str:
    """Avoid reusing an existing canonical directory if retried in the same second."""
    taken = set(existing_ids)
    candidate_time = moment.astimezone(UTC).replace(microsecond=0)
    while True:
        candidate = make_backup_id(candidate_time)
        if candidate not in taken:
            return candidate
        candidate_time += timedelta(seconds=1)


def atomic_write_json(path: Path | str, payload: Mapping[str, Any], *, mode: int = 0o600) -> Path:
    """Durably replace a JSON file in its own directory (no partial readers)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{os.getpid()}.{time.time_ns()}.tmp")
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, mode)
        os.replace(temp, target)
        try:
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
    return target
