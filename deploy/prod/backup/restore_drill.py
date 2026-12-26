#!/usr/bin/env python3
"""Restore a selected committed database+volume set into isolated Docker resources."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import backup_lib as lib
import nightly_backup as nightly

DEFAULT_BACKUP_ROOT = "/var/backups/aether-ops"
DEFAULT_RESTORE_TIMEOUT_SECONDS = 6 * 60 * 60
TEMP_DB_PREFIX = "aether_restore_verify_"


class DrillError(RuntimeError):
    """Sanitized operational drill failure."""


@dataclass(frozen=True)
class DrillConfig:
    backup_root: Path
    uploads_root: Path | None
    api_container: str = "aether-infra-ops"
    docker: str = "docker"
    timeout_seconds: int = DEFAULT_RESTORE_TIMEOUT_SECONDS
    backup_id: str | None = None


def _log(message: str) -> None:
    print(
        f"[{lib.utc_iso_z()}] [restore-drill] {lib.redact_state_text(message, limit=2000)}",
        file=sys.stderr,
        flush=True,
    )


def build_drill_plan(config: DrillConfig, now: datetime | None = None) -> dict[str, Any]:
    """Read-only dry-run plan; never contacts Docker or writes the marker."""
    moment = now or lib.utc_now()
    ids = lib.list_backup_ids(config.backup_root)
    selected = config.backup_id or (ids[0] if ids else None)
    state = lib.load_backup_state(config.uploads_root / lib.STATE_FILENAME) if config.uploads_root else None
    state_file = (
        str(config.uploads_root / lib.STATE_FILENAME)
        if config.uploads_root
        else "<uploads-root resolved from docker inspect>/" + lib.STATE_FILENAME
    )
    return {
        "schema_version": 2,
        "action": "restore_drill",
        "dry_run": True,
        "planned_at": lib.utc_iso_z(moment),
        "backup_root": str(config.backup_root),
        "selected_backup_id": selected,
        "latest_backup_id": ids[0] if ids else None,
        "complete_backup_count": len(ids),
        "state_file": state_file,
        "state_before": {
            "last_success_at": state.get("last_success_at") if state else None,
            "last_restore": state.get("last_restore") if state else None,
        },
        "preflight": [
            "verify selected set manifest and payload_sha256",
            "verify database.dump and every persistent-volume tar size and SHA-256",
            "require source table counts and per-member file hashes recorded by the backup",
        ],
        "restore_command": {
            "container": "one-off helper based on the rendered application image",
            "database_dump": str(config.backup_root / "sets" / str(selected) / "database.dump"),
            "database": TEMP_DB_PREFIX + "<utcstamp>_<random> (created and dropped by this run)",
            "volumes": {key: f"aether_restore_<random>_{key}" for key in nightly.VOLUME_SPECS},
            "source_mounts": "selected backup set read-only; production volumes are never mounted read-write",
            "checks": [
                "pg_restore selected database.dump into the temporary database",
                "compare all restored row counts with the selected backup manifest",
                "verify restored audit hash chain",
                "restore and compare every file-member SHA-256",
                "open representative restored files for download-style reads",
            ],
            "cleanup": ["drop only the temporary database", "remove only this run's temporary volumes"],
        },
        "steps": [
            "acquire the same exclusive host lock as nightly backup",
            "verify selected committed set and all checksums",
            "create isolated temporary database and volumes",
            "restore and validate the selected database and volume archives",
            "drop temporary resources and merge last_restore into backup_state.json",
        ],
        "writes_state": False,
    }


@contextlib.contextmanager
def _exclusive_lock(backup_root: Path) -> Iterator[None]:
    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(backup_root / ".backup.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl
        except ImportError as exc:  # pragma: no cover - production hosts are POSIX
            raise DrillError("host locking requires a POSIX platform") from exc
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DrillError("another backup/restore-drill holds the host lock") from exc
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _resolve_uploads_root(config: DrillConfig) -> Path:
    if config.uploads_root is not None:
        path = config.uploads_root.expanduser().resolve()
    else:
        output = nightly._run_capture(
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
            raise DrillError("无法唯一解析 /app/data/uploads 挂载")
        path = Path(output).expanduser().resolve()
    if not path.is_dir():
        raise DrillError("uploads 根目录不存在")
    return path


def _read_manifest_and_verify(backup_root: Path, backup_id: str) -> dict[str, Any]:
    """Verify a schema-2 recovery set before any temporary resource is created."""
    set_dir = backup_root / "sets" / backup_id
    if set_dir.is_symlink() or set_dir.resolve().parent != (backup_root / "sets").resolve():
        raise DrillError("备份集路径不安全")
    try:
        manifest = json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DrillError("备份集 manifest.json 不可读") from exc
    if manifest.get("schema_version") != 2 or manifest.get("backup_id") != backup_id:
        raise DrillError("所选备份不是含源行数和全卷成员哈希的 schema-2 恢复集")
    if not isinstance(manifest.get("source_table_counts"), dict):
        raise DrillError("所选备份缺少 source_table_counts")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise DrillError("备份集 manifest.files 缺失")
    checked: dict[str, Any] = {"backup_id": backup_id, "size_bytes": 0}
    for key in ("database", *nightly.VOLUME_SPECS):
        entry = files.get(key)
        if not isinstance(entry, dict):
            raise DrillError(f"备份集 manifest.files.{key} 缺失")
        filename = entry.get("file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise DrillError(f"备份集 {key} 文件名不安全")
        path = set_dir / filename
        if path.is_symlink() or not path.is_file():
            raise DrillError(f"备份集缺少 {filename}")
        size = path.stat().st_size
        if size <= 0 or size != entry.get("size_bytes"):
            raise DrillError(f"备份集 {filename} 大小与 manifest 不一致")
        if lib.sha256_file(path) != entry.get("sha256"):
            raise DrillError(f"备份集 {filename} SHA-256 与 manifest 不一致")
        if key != "database" and not isinstance(entry.get("members"), dict):
            raise DrillError(f"备份集 {filename} 缺少成员 SHA-256 清单")
        checked[f"{key}_size_bytes"] = size
        checked[f"{key}_sha256"] = entry["sha256"]
        checked["size_bytes"] += size
    try:
        payload = lib.payload_sha256(files)
        pair = lib.pair_sha256(checked["database_sha256"], checked["uploads_sha256"])
    except ValueError as exc:
        raise DrillError("备份集摘要格式非法") from exc
    if payload != manifest.get("payload_sha256") or pair != manifest.get("pair_sha256"):
        raise DrillError("备份集联合摘要与 manifest 不一致")
    checked["sha256"] = payload
    checked["checksums_ok"] = True
    return checked


def _docker_run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise DrillError("找不到 docker 可执行文件") from exc
    except subprocess.TimeoutExpired as exc:
        raise DrillError("隔离恢复演练超时") from exc


def _run_container_drill(config: DrillConfig) -> dict[str, Any]:
    if not config.backup_id or not lib.is_backup_id(config.backup_id):
        raise DrillError("未选择合法的备份集")
    set_dir = config.backup_root / "sets" / config.backup_id
    image_id = nightly._image_id(config)
    token = secrets.token_hex(8)
    volumes = {key: f"aether_restore_{token}_{key}" for key in nightly.VOLUME_SPECS}
    created: list[str] = []
    cleanup_errors: list[str] = []
    try:
        for name in volumes.values():
            completed = _docker_run([config.docker, "volume", "create", name], timeout=60)
            if completed.returncode:
                raise DrillError("无法创建隔离恢复卷")
            created.append(name)
        with nightly._helper_connection(config, config.backup_root) as (env_file, network):
            command = [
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
                f"{set_dir}:/backup:ro",
            ]
            for key, name in volumes.items():
                command += ["--volume", f"{name}:/restore/{key}"]
            command += [
                "--entrypoint",
                "python",
                image_id,
                "/app/deploy/prod/backup/container_restore.py",
                "restore",
            ]
            completed = _docker_run(command, timeout=config.timeout_seconds)
        stdout = (completed.stdout or b"").decode("utf-8", errors="replace").strip()
        stderr = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
        if completed.returncode:
            detail = lib.redact_state_text((stdout or stderr)[-900:])
            raise DrillError(f"隔离恢复演练失败 (exit={completed.returncode}): {detail}")
        try:
            payload = json.loads(stdout.splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            raise DrillError("隔离恢复演练未返回 JSON 结果") from exc
        if payload.get("result") != "ok":
            raise DrillError(lib.redact_state_text(str(payload.get("reason") or "恢复校验失败")))
        return payload
    finally:
        for name in created:
            completed = _docker_run([config.docker, "volume", "rm", name], timeout=60)
            if completed.returncode:
                cleanup_errors.append(name)
        if cleanup_errors:
            raise DrillError("临时恢复卷清理失败: " + ",".join(cleanup_errors))


def _write_state(path: Path, state: dict[str, Any]) -> None:
    os.chmod(lib.atomic_write_json(path, state, mode=0o644), 0o644)


def execute_drill(config: DrillConfig) -> dict[str, Any]:
    """Run one isolated restore and atomically publish its result into the marker."""
    os.umask(0o077)
    planned_at = lib.utc_now()
    with _exclusive_lock(config.backup_root):
        uploads_root = _resolve_uploads_root(config)
        state_path = uploads_root / lib.STATE_FILENAME
        existing = lib.load_backup_state(state_path)
        ids = lib.list_backup_ids(config.backup_root)
        backup_id = config.backup_id or (ids[0] if ids else None)
        details: dict[str, Any] = {}
        outcome = "failed"
        reason = ""
        try:
            if backup_id is None or backup_id not in ids:
                raise DrillError("选择的已提交备份集不存在")
            details = _read_manifest_and_verify(config.backup_root, backup_id)
            _log(f"restoring selected committed set {backup_id} into isolated resources")
            payload = _run_container_drill(replace(config, backup_id=backup_id))
            outcome = "ok"
            reason = str(payload.get("reason") or "隔离恢复演练通过")
            if isinstance(payload.get("details"), dict):
                details.update(payload["details"])
        except DrillError as exc:
            reason = lib.redact_state_text(str(exc))
        except Exception as exc:  # noqa: BLE001 - record a sanitized failure
            reason = lib.redact_state_text(f"恢复演练异常: {type(exc).__name__}")
        checked_at = lib.utc_now()
        checked_stamp = lib.utc_iso_z(checked_at)
        restore_payload: dict[str, Any] = {
            "result": outcome,
            "checked_at": checked_stamp,
            "reason": reason or ("恢复演练通过" if outcome == "ok" else "恢复演练失败"),
            "details": details,
        }
        if backup_id is not None:
            restore_payload["backup_id"] = backup_id
        state = lib.merge_restore_result(existing, restore_payload, observed_at=checked_at)
        _write_state(state_path, state)
        result = {
            "schema_version": 2,
            "action": "restore_drill",
            "ok": outcome == "ok",
            "dry_run": False,
            "backup_id": backup_id,
            "started_at": lib.utc_iso_z(planned_at),
            "checked_at": checked_stamp,
            "result": outcome,
            "reason": restore_payload["reason"],
            "details": details,
            "state_file": str(state_path),
            "last_success_at_preserved": state.get("last_success_at"),
        }
        _log("restore drill passed" if outcome == "ok" else f"restore drill FAILED: {reason}")
        return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="恢复所选已提交备份到隔离数据库与卷并清理")
    parser.add_argument("--dry-run", action="store_true", help="只打印结构化 JSON 计划，不执行任何变更")
    parser.add_argument("--backup-root", default=os.environ.get("BACKUP_ROOT", DEFAULT_BACKUP_ROOT))
    parser.add_argument("--backup-id", default=os.environ.get("BACKUP_RESTORE_ID") or None)
    parser.add_argument("--uploads-root", default=os.environ.get("BACKUP_UPLOADS_ROOT") or None)
    parser.add_argument("--api-container", default=os.environ.get("BACKUP_API_CONTAINER", "aether-infra-ops"))
    parser.add_argument("--docker", default=os.environ.get("BACKUP_DOCKER", "docker"))
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=int(os.environ.get("BACKUP_RESTORE_TIMEOUT_SECONDS", str(DEFAULT_RESTORE_TIMEOUT_SECONDS))),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.timeout_seconds < 60:
        print("restore drill configuration error: timeout-seconds must be at least 60", file=sys.stderr)
        return 64
    config = DrillConfig(
        backup_root=Path(args.backup_root).expanduser().resolve(),
        uploads_root=Path(args.uploads_root).expanduser().resolve() if args.uploads_root else None,
        api_container=args.api_container,
        docker=args.docker,
        timeout_seconds=args.timeout_seconds,
        backup_id=args.backup_id,
    )
    if args.dry_run:
        print(json.dumps(build_drill_plan(config), ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    try:
        result = execute_drill(config)
    except DrillError as exc:
        _log(f"FAILED: {exc}")
        return 1
    except BaseException as exc:  # noqa: BLE001 - never emit an unredacted traceback
        if isinstance(exc, KeyboardInterrupt):
            _log("interrupted")
            return 130
        _log(f"FAILED: {lib.redact_state_text(f'{type(exc).__name__}: {exc}')}")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
