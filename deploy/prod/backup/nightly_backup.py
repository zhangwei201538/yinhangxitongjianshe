#!/usr/bin/env python3
"""Nightly paired PostgreSQL + uploads backup for the standalone production host.

The live-write services are stopped before either payload is read and stay stopped
until both files have been checksummed, validated and durably committed as one
backup set.  Only services that were running before the run are started again.

``--dry-run`` performs read-only planning and prints JSON; it creates no directory,
lock, Docker command, database dump, archive or state marker.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

import backup_lib as lib

try:
    import yaml
except ImportError:  # pragma: no cover - host may provide only Docker Compose
    yaml = None

DEFAULT_BACKUP_ROOT = "/var/backups/aether-ops"
DEFAULT_COMPOSE_FILE = "/opt/aether-ops/docker-compose.yml"
DEFAULT_STOP_SERVICES = (
    "aether-aam-portal",
    "aether-dev-release-hub",
    "aether-release-audit",
    "aether-infra-ops",
    "aether-obs-collab",
    "aether-itsm-hub",
    "aether-celery-worker",
    "aether-scheduler",
)
WRITER_SERVICES = (
    "aam-portal",
    "dev-release-hub",
    "release-audit",
    "infra-ops",
    "obs-collab",
    "itsm-hub",
    "celery-worker",
    "scheduler",
    "aether-api",
)
VOLUME_SPECS = {
    "uploads": ("/app/data/uploads", "uploads.tar"),
    "ssh_recordings": ("/app/data/recordings/ssh", "ssh_recordings.tar"),
    "compliance_archives": ("/app/data/compliance_archives", "compliance_archives.tar"),
    "redis_data": ("/data", "redis_data.tar"),
}
DEFAULT_COMMAND_TIMEOUT_SECONDS = 6 * 60 * 60


class BackupRunError(RuntimeError):
    """Operational failure with a message already safe to log."""


class _Terminated(BaseException):
    """Raised by our signal handler so ``finally`` can always restart writers."""


@dataclass(frozen=True)
class BackupConfig:
    backup_root: Path
    uploads_root: Path | None
    compose_file: Path
    keep: int
    staging_max_age_seconds: int
    db_container: str = "aether-db"
    api_container: str = "aether-infra-ops"
    stop_services: tuple[str, ...] = DEFAULT_STOP_SERVICES
    docker: str = "docker"
    command_timeout_seconds: int = DEFAULT_COMMAND_TIMEOUT_SECONDS


def _log(message: str) -> None:
    stamp = lib.utc_iso_z()
    print(f"[{stamp}] [backup] {lib.redact_state_text(message, limit=2000)}", file=sys.stderr, flush=True)


def _safe_error(exc: BaseException) -> str:
    detail = str(exc)
    name = type(exc).__name__
    return lib.redact_state_text(f"{name}: {detail}" if detail else name)


def build_backup_plan(config: BackupConfig, now: datetime | None = None) -> dict[str, Any]:
    """Pure read-only plan (apart from reading existing directory listings/marker)."""
    moment = now or lib.utc_now()
    existing_ids = lib.list_backup_ids(config.backup_root)
    backup_id = lib.next_available_backup_id(moment, existing_ids)
    existing_state: dict[str, Any] | None = None
    state_file: str
    if config.uploads_root is not None:
        state_path = config.uploads_root / lib.STATE_FILENAME
        state_file = str(state_path)
        existing_state = lib.load_backup_state(state_path)
    else:
        state_file = "<uploads-root resolved from docker inspect>/" + lib.STATE_FILENAME
    protected = [existing_state["backup_id"]] if existing_state and existing_state.get("backup_id") else []
    rotation = lib.plan_rotation(
        [*existing_ids, backup_id],
        config.keep,
        protected_ids=[*protected, backup_id],
    )
    stale = lib.plan_staging_cleanup(
        lib.backup_root_entries(config.backup_root),
        time.time(),
        max_age_seconds=config.staging_max_age_seconds,
    )
    sets_dir = config.backup_root / "sets"
    final_dir = sets_dir / backup_id
    return {
        "schema_version": 2,
        "action": "nightly_backup",
        "dry_run": True,
        "planned_at": lib.utc_iso_z(moment),
        "backup_id": backup_id,
        "backup_root": str(config.backup_root),
        "sets_dir": str(sets_dir),
        "staging_dir": str(config.backup_root / f"{lib.INPROGRESS_PREFIX}{backup_id}-<pid>"),
        "final_dir": str(final_dir),
        "uploads_root": (
            str(config.uploads_root) if config.uploads_root is not None else "<resolved from docker inspect>"
        ),
        "state_file": state_file,
        "retention": {
            "keep": config.keep,
            "existing": existing_ids,
            "existing_count": len(existing_ids),
            "keep_after_commit": rotation["keep"],
            "delete_after_commit": rotation["delete"],
            "protected": protected,
        },
        "cleanup": {
            "stale_staging_max_age_seconds": config.staging_max_age_seconds,
            "stale_staging_candidates": stale,
        },
        "stop_write": {
            "containers": list(config.stop_services),
            "container_prefix": config.api_container,
            "method": "docker stop --time 30; inspect State.Running=false for all",
            "restart": "only containers observed running before the attempt; docker start after commit/failure",
            "snapshot_reads_during_stop": True,
        },
        "database": {
            "container": config.db_container,
            "format": "pg_dump --format=custom --no-owner --no-privileges",
            "output": str(final_dir / "database.dump"),
            "credentials": "PGPASSWORD is set only from the db container's environment; not in argv/log",
            "validation": ["non-empty PGDMP magic", "pg_restore --list", "sha256"],
        },
        "uploads": {
            "source": "read-only one-off helpers over uploads, SSH recordings, compliance archives and Redis /data",
            "output": str(final_dir / "uploads.tar"),
            "format": "uncompressed tar, numeric owner, relative paths/modes preserved",
            "validation": ["readable tar headers", "sha256"],
        },
        "additional_volumes": {
            key: str(final_dir / filename) for key, (_workdir, filename) in VOLUME_SPECS.items() if key != "uploads"
        },
        "manifest": str(final_dir / "manifest.json"),
        "commit": "rename complete staging directory into sets/<backup_id>, fsync, then rotate old sets",
        "after_success": [
            "merge success into backup_state.json, preserving last_restore",
            "restart previously running writers before publishing the success marker",
        ],
        "after_failure": [
            "restart previously running writers",
            "atomically merge last_status=failed without changing the previous last_success_at/pair",
        ],
        "steps": [
            "acquire exclusive host lock",
            "resolve uploads root and clean stale .inprogress-* directories",
            "stop all rendered standalone writers and verify stopped",
            "pg_dump custom format inside aether-db to staging",
            "tar the complete uploads volume read-only to staging",
            "validate archive formats and compute SHA-256 for both files",
            "write manifest and atomically commit backup set",
            "rotate sets older than BACKUP_KEEP",
            "restart previously running writers and write backup_state.json",
        ],
        "writes_state": False,
    }


class _WritersGuard:
    """Stop the write services and restart exactly those that were running."""

    def __init__(self, config: BackupConfig, stop_services: tuple[str, ...] | None = None) -> None:
        self.config = config
        self.stop_services = stop_services or config.stop_services
        self.was_running: dict[str, bool] = {}
        self.stop_attempted = False

    def _capture(self, args: list[str], *, label: str, timeout: int = 60) -> str:
        return _run_capture(args, label=label, timeout=timeout)

    def is_running(self, name: str) -> bool:
        output = self._capture(
            [self.config.docker, "inspect", "--format", "{{.State.Running}}", name],
            label=f"inspect {name}",
        ).strip()
        if output not in {"true", "false"}:
            raise BackupRunError(f"unexpected docker inspect state for {name}")
        return output == "true"

    def stop(self) -> None:
        for name in self.stop_services:
            self.was_running[name] = self.is_running(name)
        self.stop_attempted = True
        for name, was_running in self.was_running.items():
            if not was_running:
                _log(f"{name} was already stopped; leaving its lifecycle untouched")
                continue
            _log(f"stopping writer {name}")
            _run_checked(
                [self.config.docker, "stop", "--time", "30", name],
                label=f"stop {name}",
                timeout=120,
            )
        for name in self.stop_services:
            if self.is_running(name):
                raise BackupRunError(f"writer {name} is still running; refusing an inconsistent snapshot")
        _log("all writers are stopped; paired snapshot window is open")

    def restore(self) -> list[str]:
        errors: list[str] = []
        if not self.stop_attempted:
            return errors
        for name, was_running in self.was_running.items():
            if not was_running:
                continue
            try:
                if not self.is_running(name):
                    _log(f"restarting writer {name}")
                    _run_checked(
                        [self.config.docker, "start", name],
                        label=f"start {name}",
                        timeout=120,
                    )
                if not self.is_running(name):
                    raise BackupRunError(f"{name} did not reach running state")
            except BaseException as exc:  # noqa: BLE001 - every restart failure must be reported
                errors.append(lib.redact_state_text(f"restart {name}: {_safe_error(exc)}"))
        if not errors:
            _log("previous writer lifecycle restored")
        return errors


def _run_checked(
    args: list[str],
    *,
    label: str,
    stdin: TextIO | None = None,
    stdout: int | TextIO | None = subprocess.PIPE,
    timeout: int = 3600,
) -> None:
    try:
        completed = subprocess.run(
            args,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            check=False,
            timeout=timeout,
            text=False,
        )
    except FileNotFoundError as exc:
        raise BackupRunError(f"{label}: executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupRunError(f"{label}: timed out after {timeout}s") from exc
    if completed.returncode != 0:
        raw = completed.stderr or b""
        detail = raw.decode("utf-8", errors="replace").strip()[-1000:] if isinstance(raw, bytes) else str(raw)
        suffix = f": {lib.redact_state_text(detail)}" if detail else ""
        raise BackupRunError(f"{label} failed (exit={completed.returncode}){suffix}")


def _run_capture(args: list[str], *, label: str, timeout: int = 60) -> str:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            check=False,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise BackupRunError(f"{label}: executable not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupRunError(f"{label}: timed out after {timeout}s") from exc
    if completed.returncode != 0:
        detail = lib.redact_state_text((completed.stderr or "").strip()[-1000:])
        suffix = f": {detail}" if detail else ""
        raise BackupRunError(f"{label} failed (exit={completed.returncode}){suffix}")
    return completed.stdout or ""


def _resolve_writer_containers(config: BackupConfig) -> tuple[str, ...]:
    """Resolve writer container names from the actual rendered Compose topology."""
    if yaml is not None:
        try:
            services = yaml.safe_load(config.compose_file.read_text(encoding="utf-8")).get("services", {})
        except (OSError, ValueError, AttributeError) as exc:
            raise BackupRunError("could not parse rendered Compose topology") from exc
    else:
        raw = _run_capture(
            [config.docker, "compose", "-f", str(config.compose_file), "config", "--format", "json"],
            label="resolve rendered writer topology",
            timeout=120,
        )
        try:
            services = json.loads(raw).get("services", {})
        except (json.JSONDecodeError, AttributeError) as exc:
            raise BackupRunError("docker compose returned an invalid service topology") from exc
    names = tuple(
        str(services[name].get("container_name") or name)
        for name in WRITER_SERVICES
        if isinstance(services.get(name), dict)
    )
    required = {
        "aam-portal",
        "dev-release-hub",
        "release-audit",
        "infra-ops",
        "obs-collab",
        "itsm-hub",
        "celery-worker",
        "scheduler",
    }
    if not required.issubset(services) or len(names) < len(required):
        raise BackupRunError("rendered topology is missing one or more standalone writers")
    return names


@contextlib.contextmanager
def _helper_connection(config: BackupConfig, root: Path) -> Iterator[tuple[Path, str]]:
    """Pass only OPS_DATABASE_URL to a one-off helper via a private env file."""
    raw_env = _run_capture(
        [config.docker, "inspect", "--format", "{{range .Config.Env}}{{println .}}{{end}}", config.api_container],
        label="inspect helper database configuration",
    )
    values = [line for line in raw_env.splitlines() if line.startswith("OPS_DATABASE_URL=")]
    raw_networks = _run_capture(
        [config.docker, "inspect", "--format", "{{json .NetworkSettings.Networks}}", config.api_container],
        label="inspect helper network",
    ).strip()
    try:
        networks = list(json.loads(raw_networks))
    except (json.JSONDecodeError, TypeError) as exc:
        raise BackupRunError("could not resolve helper Docker network") from exc
    if len(values) != 1 or len(networks) != 1:
        raise BackupRunError("could not uniquely resolve helper database URL/network")
    descriptor, name = tempfile.mkstemp(prefix=".helper-", suffix=".env", dir=root)
    path = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(values[0] + "\n")
        os.chmod(path, 0o600)
        yield path, networks[0]
    finally:
        path.unlink(missing_ok=True)


def _run_snapshot(config: BackupConfig, staging: Path, image_id: str) -> None:
    with _helper_connection(config, config.backup_root) as (env_file, network):
        _run_checked(
            [
                config.docker,
                "run",
                "--rm",
                "--user",
                "0",
                "--network",
                network,
                "--env-file",
                str(env_file),
                "--volume",
                f"{staging}:/backup",
                "--entrypoint",
                "python",
                image_id,
                "/app/deploy/prod/backup/container_restore.py",
                "snapshot",
            ],
            label="one-off PostgreSQL snapshot helper",
            stdout=subprocess.DEVNULL,
            timeout=config.command_timeout_seconds,
        )


def _resolve_uploads_root(config: BackupConfig) -> Path:
    if config.uploads_root is not None:
        path = config.uploads_root.expanduser().resolve()
    else:
        output = _run_capture(
            [
                config.docker,
                "inspect",
                "--format",
                '{{range .Mounts}}{{if eq .Destination "/app/data/uploads"}}{{.Source}}{{end}}{{end}}',
                config.api_container,
            ],
            label="resolve uploads mount",
        ).strip()
        if not output or "\n" in output:
            raise BackupRunError("could not resolve exactly one /app/data/uploads mount from docker inspect")
        path = Path(output).expanduser().resolve()
    if not path.is_dir():
        raise BackupRunError("uploads root is not a directory")
    return path


def _image_id(config: BackupConfig) -> str:
    image = _run_capture(
        [config.docker, "inspect", "--format", "{{.Image}}", config.api_container],
        label="inspect app image",
    ).strip()
    if not image or any(ch.isspace() for ch in image):
        raise BackupRunError("could not determine the app image ID for the read-only tar helper")
    return image


def _fsync_file(path: Path) -> None:
    # Open writable so the same implementation is testable on Windows; the file
    # descriptor is only flushed to storage and no content is modified here.
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _fsync_dir(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        try:
            os.fsync(descriptor)
        except OSError:
            # Some filesystems/platforms do not support fsync on a directory;
            # the files themselves have already been fsynced.
            pass
    finally:
        os.close(descriptor)


def _verify_tar(path: Path) -> int:
    count = 0
    try:
        with tarfile.open(path, mode="r:") as archive:
            for member in archive:
                parts = Path(member.name.replace("\\", "/")).parts
                if member.name.startswith("/") or ".." in parts:
                    raise BackupRunError("uploads archive contains an unsafe absolute/parent path")
                count += 1
    except (tarfile.TarError, OSError) as exc:
        raise BackupRunError(f"uploads archive is unreadable: {_safe_error(exc)}") from exc
    return count


def _tar_member_hashes(path: Path) -> dict[str, str]:
    members: dict[str, str] = {}
    with tarfile.open(path, mode="r:") as archive:
        for member in archive:
            normalized = member.name.replace("\\", "/")
            parts = tuple(part for part in Path(normalized).parts if part not in {"", "."})
            if not parts:
                continue
            if member.isdir():
                continue
            if not member.isfile():
                raise BackupRunError("persistent-volume archive contains a non-regular file")
            extracted = archive.extractfile(member)
            if extracted is None:
                raise BackupRunError("persistent-volume archive member is unreadable")
            digest = hashlib.sha256()
            with extracted:
                while chunk := extracted.read(1024 * 1024):
                    digest.update(chunk)
            members["/".join(parts)] = digest.hexdigest()
    return members


def _cleanup_stale_staging(config: BackupConfig, now_epoch: float) -> list[str]:
    root = config.backup_root
    entries: dict[str, float] = {}
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    for child in children:
        if not child.name.startswith(lib.INPROGRESS_PREFIX) or len(child.name) == len(lib.INPROGRESS_PREFIX):
            continue
        try:
            if child.is_symlink() or not child.is_dir():
                continue
            entries[child.name] = child.stat().st_mtime
        except OSError:
            continue
    stale = lib.plan_staging_cleanup(entries, now_epoch, max_age_seconds=config.staging_max_age_seconds)
    removed: list[str] = []
    resolved_root = root.resolve()
    for name in stale:
        if "/" in name or "\\" in name:
            continue
        target = root / name
        try:
            if target.is_symlink() or target.resolve().parent != resolved_root:
                continue
            shutil.rmtree(target)
            removed.append(name)
        except OSError as exc:
            _log(f"warning: could not remove stale staging {name}: {_safe_error(exc)}")
    return removed


def _apply_rotation(config: BackupConfig, delete_ids: list[str], protected_ids: set[str]) -> list[str]:
    sets_dir = (config.backup_root / "sets").resolve()
    removed: list[str] = []
    for backup_id in delete_ids:
        if not lib.is_backup_id(backup_id) or backup_id in protected_ids:
            continue
        target = sets_dir / backup_id
        try:
            if target.is_symlink() or target.parent.resolve() != sets_dir or not target.is_dir():
                _log(f"warning: skipped unsafe rotation candidate {backup_id}")
                continue
            shutil.rmtree(target)
            removed.append(backup_id)
        except OSError as exc:
            _log(f"warning: could not rotate {backup_id}: {_safe_error(exc)}")
    if removed:
        _log(f"rotated {len(removed)} old backup set(s)")
    return removed


@contextlib.contextmanager
def _exclusive_lock(backup_root: Path) -> Iterator[None]:
    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = backup_root / ".backup.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl
        except ImportError as exc:  # pragma: no cover - production hosts are POSIX
            raise BackupRunError("host locking requires a POSIX platform") from exc
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupRunError("another backup/restore-drill holds the host lock") from exc
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    # The marker contains no credentials and must be readable by uid 10001 inside
    # the app containers; temporary files are created 0600 and atomically replaced.
    os.chmod(lib.atomic_write_json(path, state, mode=0o644), 0o644)


def execute_backup(config: BackupConfig) -> tuple[dict[str, Any], int]:
    """Execute one real backup. Returns ``(result, exit_code)``; failures write a marker."""
    os.umask(0o077)
    attempt_at = lib.utc_now()
    attempt_stamp = lib.utc_iso_z(attempt_at)
    with _exclusive_lock(config.backup_root):
        existing_state: dict[str, Any] | None = None
        state_path: Path | None = None
        resolved_writers = _resolve_writer_containers(config) if config.compose_file.is_file() else config.stop_services
        writers = _WritersGuard(config, resolved_writers)
        staging: Path | None = None
        committed: dict[str, Any] | None = None
        primary_error: BaseException | None = None
        restart_errors: list[str] = []
        warnings: list[str] = []
        rotation_removed: list[str] = []
        stale_removed: list[str] = []
        total_files = 0
        backup_id = lib.next_available_backup_id(attempt_at, lib.list_backup_ids(config.backup_root))
        previous_handlers: dict[int, Any] = {}

        def _on_signal(signum: int, _frame: Any) -> None:
            raise _Terminated(f"received signal {signum}")

        try:
            for signum in (signal.SIGTERM, signal.SIGINT):
                previous_handlers[signum] = signal.getsignal(signum)
                signal.signal(signum, _on_signal)
            uploads_root = _resolve_uploads_root(config)
            state_path = uploads_root / lib.STATE_FILENAME
            existing_state = lib.load_backup_state(state_path)
            stale_removed = _cleanup_stale_staging(config, time.time())
            sets_dir = config.backup_root / "sets"
            sets_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            _log(f"starting backup {backup_id}")
            writers.stop()
            staging = Path(tempfile.mkdtemp(prefix=f"{lib.INPROGRESS_PREFIX}{backup_id}-", dir=config.backup_root))
            os.chmod(staging, 0o700)
            image_id = _image_id(config)
            database_path = staging / "database.dump"
            _log("snapshotting PostgreSQL and source row counts with a one-off helper")
            _run_snapshot(config, staging, image_id)
            source_counts_path = staging / "source_table_counts.json"
            try:
                source_counts = json.loads(source_counts_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise BackupRunError("snapshot helper did not publish source table counts") from exc
            source_counts_path.unlink()
            _fsync_file(database_path)

            archive_entries: dict[str, dict[str, Any]] = {}
            for key, (workdir, filename) in VOLUME_SPECS.items():
                archive_path = staging / filename
                source_container = "aether-redis" if key == "redis_data" else config.api_container
                _log(f"archiving {key} with a read-only one-off helper")
                with archive_path.open("wb") as tar_handle:
                    _run_checked(
                        [
                            config.docker,
                            "run",
                            "--rm",
                            "--user",
                            "0",
                            "--volumes-from",
                            f"{source_container}:ro",
                            "--workdir",
                            workdir,
                            "--entrypoint",
                            "tar",
                            image_id,
                            "--create",
                            "--file=-",
                            "--numeric-owner",
                            "--",
                            ".",
                        ],
                        label=f"tar {key} volume",
                        stdout=tar_handle,
                        timeout=config.command_timeout_seconds,
                    )
                if archive_path.stat().st_size <= 0:
                    raise BackupRunError(f"{key} tar produced an empty file")
                member_count = _verify_tar(archive_path)
                members = _tar_member_hashes(archive_path)
                _fsync_file(archive_path)
                archive_entries[key] = {
                    "file": filename,
                    "format": "tar",
                    "size_bytes": archive_path.stat().st_size,
                    "sha256": lib.sha256_file(archive_path),
                    "member_count": member_count,
                    "members": members,
                }
            total_files = int(archive_entries["uploads"]["member_count"])

            _log("computing SHA-256 checksums")
            database_sha = lib.sha256_file(database_path)
            uploads_sha = str(archive_entries["uploads"]["sha256"])
            pair_sha = lib.pair_sha256(database_sha, uploads_sha)
            completed_at = lib.utc_now()
            completed_stamp = lib.utc_iso_z(completed_at)
            db_entry = {
                "file": "database.dump",
                "format": "pg_dump_custom",
                "size_bytes": database_path.stat().st_size,
                "sha256": database_sha,
            }
            uploads_entry = archive_entries["uploads"]
            files = {"database": db_entry, **archive_entries}
            manifest = {
                "schema_version": 2,
                "backup_id": backup_id,
                "created_at": attempt_stamp,
                "completed_at": completed_stamp,
                "pair_sha256": pair_sha,
                "payload_sha256": lib.payload_sha256(files),
                "source_table_counts": source_counts,
                "application": {"image_id": image_id},
                "files": files,
                "consistency": {
                    "method": "writers-stopped volume tar + logical dump",
                    "stopped_writers": [name for name, running in writers.was_running.items() if running],
                },
            }
            manifest_path = staging / "manifest.json"
            manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
            descriptor = os.open(manifest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as manifest_handle:
                manifest_handle.write(manifest_bytes)
                manifest_handle.flush()
                os.fsync(manifest_handle.fileno())
            _fsync_dir(staging)
            final_dir = sets_dir / backup_id
            if final_dir.exists() or final_dir.is_symlink():
                raise BackupRunError(f"backup set {backup_id} already exists; refusing to overwrite")
            os.rename(staging, final_dir)
            staging = None
            _fsync_dir(sets_dir)
            _log(f"committed full recovery set {backup_id}")
            committed = {
                "status": "success",
                "attempt_at": attempt_stamp,
                "completed_at": completed_stamp,
                "backup_id": backup_id,
                "database": db_entry,
                "uploads": uploads_entry,
                "files": files,
            }
            protected = {backup_id}
            if existing_state and existing_state.get("backup_id"):
                protected.add(existing_state["backup_id"])
            rotation = lib.plan_rotation(
                lib.list_backup_ids(config.backup_root),
                config.keep,
                protected_ids=protected,
            )
            rotation_removed = _apply_rotation(config, rotation["delete"], protected)
        except BaseException as exc:  # noqa: BLE001 - persist failure then re-raise a safe error
            primary_error = exc
        finally:
            if staging is not None:
                try:
                    if staging.name.startswith(lib.INPROGRESS_PREFIX):
                        shutil.rmtree(staging, ignore_errors=True)
                except OSError:
                    pass
            restart_errors = writers.restore()
            for signum, handler in previous_handlers.items():
                signal.signal(signum, handler)

        if primary_error is not None:
            message = _safe_error(primary_error)
            marker_note = "state marker not written (uploads root unresolved)"
            if state_path is not None:
                try:
                    failed_state = lib.merge_backup_record(
                        existing_state,
                        {"status": "failed", "attempt_at": attempt_stamp, "error": message},
                    )
                    _write_state(state_path, failed_state)
                    marker_note = "failure merged into backup_state.json"
                except BaseException as marker_exc:  # noqa: BLE001
                    marker_note = f"could not write failure marker: {_safe_error(marker_exc)}"
            errors = "; ".join(restart_errors)
            if errors:
                message = f"{message}; {errors}"
            raise BackupRunError(f"{message} ({marker_note})") from None

        assert committed is not None
        state = lib.merge_backup_record(existing_state, committed)
        assert state_path is not None
        _write_state(state_path, state)
        result = {
            "schema_version": 2,
            "action": "nightly_backup",
            "ok": not restart_errors,
            "dry_run": False,
            "backup_id": backup_id,
            "status": "success" if not restart_errors else "degraded",
            "started_at": attempt_stamp,
            "completed_at": committed["completed_at"],
            "backup_dir": str(config.backup_root / "sets" / backup_id),
            "state_file": str(state_path),
            "size_bytes": state["size_bytes"],
            "sha256": state["sha256"],
            "database_sha256": committed["database"]["sha256"],
            "uploads_sha256": committed["uploads"]["sha256"],
            "files": {name: entry["sha256"] for name, entry in committed["files"].items()},
            "uploads_member_count": total_files,
            "rotated": rotation_removed,
            "stale_staging_removed": stale_removed,
            "warnings": warnings + [f"restart failed: {item}" for item in restart_errors],
        }
        _log(
            f"backup {backup_id} successful: {state['size_bytes']} bytes, payload sha256 {state['sha256']}"
            if not restart_errors
            else f"backup {backup_id} committed, but one or more writers failed to restart"
        )
        return result, (0 if not restart_errors else 2)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="夜间恢复集备份：PostgreSQL + 全部持久卷")
    parser.add_argument("--dry-run", action="store_true", help="只打印结构化 JSON 计划，不执行任何变更")
    parser.add_argument("--backup-root", default=os.environ.get("BACKUP_ROOT", DEFAULT_BACKUP_ROOT))
    parser.add_argument("--uploads-root", default=os.environ.get("BACKUP_UPLOADS_ROOT") or None)
    parser.add_argument("--compose-file", default=os.environ.get("BACKUP_COMPOSE_FILE", DEFAULT_COMPOSE_FILE))
    parser.add_argument("--keep", default=os.environ.get("BACKUP_KEEP"))
    parser.add_argument(
        "--staging-max-age-seconds",
        default=os.environ.get("BACKUP_STAGING_MAX_AGE_SECONDS"),
    )
    parser.add_argument("--db-container", default=os.environ.get("BACKUP_DB_CONTAINER", "aether-db"))
    parser.add_argument("--api-container", default=os.environ.get("BACKUP_API_CONTAINER", "aether-infra-ops"))
    parser.add_argument("--docker", default=os.environ.get("BACKUP_DOCKER", "docker"))
    return parser


def _config_from_args(args: argparse.Namespace) -> BackupConfig:
    keep = lib.normalize_keep_count(args.keep)
    max_age = lib.normalize_staging_max_age(args.staging_max_age_seconds)
    backup_root = Path(args.backup_root).expanduser().resolve()
    uploads_root = Path(args.uploads_root).expanduser().resolve() if args.uploads_root else None
    return BackupConfig(
        backup_root=backup_root,
        uploads_root=uploads_root,
        compose_file=Path(args.compose_file),
        keep=keep,
        staging_max_age_seconds=max_age,
        db_container=args.db_container,
        api_container=args.api_container,
        docker=args.docker,
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = _config_from_args(args)
    except ValueError as exc:
        print(f"backup configuration error: {lib.redact_state_text(str(exc))}", file=sys.stderr)
        return 64
    if args.dry_run:
        print(json.dumps(build_backup_plan(config), ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    try:
        result, code = execute_backup(config)
    except BackupRunError as exc:
        _log(f"FAILED: {exc}")
        return 1
    except BaseException as exc:  # noqa: BLE001 - never emit an unredacted traceback
        if isinstance(exc, KeyboardInterrupt):
            _log("interrupted")
            return 130
        _log(f"FAILED: {_safe_error(exc)}")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
