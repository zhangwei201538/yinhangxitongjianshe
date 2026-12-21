#!/usr/bin/env python3
"""Weekly restore drill using the existing ``backend/scripts/backup_db.py --verify-url``.

The host runner first verifies the latest committed backup pair.  It then asks the
running ``aether-api`` container (which already owns the backend dependencies and
database URL) to create a uniquely named temporary PostgreSQL database, invoke
the existing backup module with ``--verify --verify-url``, check row counts plus
the restored audit chain, and drop only that newly created database in ``finally``.

Passwords stay in the container's ``OPS_DATABASE_URL`` / derived ``PGPASSWORD``
environment; command arguments and logs contain only sanitized URLs.
``--dry-run`` is side-effect free and prints a structured JSON plan.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import backup_lib as lib

DEFAULT_BACKUP_ROOT = "/var/backups/aether-ops"
DEFAULT_RESTORE_TIMEOUT_SECONDS = 6 * 60 * 60
TEMP_DB_PREFIX = "aether_restore_verify_"

# Executed by ``python -`` inside the already-running API container.  It must only
# emit the final JSON object on stdout; the child backup module's stdout is captured.
_CONTAINER_DRILL_SCRIPT = r'''
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def safe(value):
    cleaned = str(value)
    cleaned = re.sub(r"(?i)(postgresql(?:\+\w+)?://[^:/\s@]+:)([^@\s]+)(@)", r"\1[REDACTED]\3", cleaned)
    cleaned = re.sub(r"(?i)(password\s*[=:]\s*)([^\s,;]+)", r"\1[REDACTED]", cleaned)
    cleaned = re.sub(r"(?i)(PGPASSWORD\s*[=:]\s*)([^\s,;]+)", r"\1[REDACTED]", cleaned)
    return " ".join(cleaned.split())[:900]


def emit(result, reason, details=None):
    payload = {"result": result, "reason": reason}
    if details:
        payload["details"] = details
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    sys.stdout.flush()


source = os.environ.get("OPS_DATABASE_URL", "").strip()
if not source:
    emit("failed", "容器内未配置 OPS_DATABASE_URL")
    raise SystemExit(0)
try:
    source_url = make_url(source)
    if source_url.get_backend_name() != "postgresql" or not source_url.database:
        emit("failed", "OPS_DATABASE_URL 不是带数据库名的 PostgreSQL URL")
        raise SystemExit(0)
except Exception as exc:
    emit("failed", "OPS_DATABASE_URL 解析失败: " + safe(type(exc).__name__))
    raise SystemExit(0)

password = None if source_url.password is None else str(source_url.password)
sanitized = source_url.set(password=None)
env = os.environ.copy()
if password is not None:
    env["PGPASSWORD"] = password

stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
database_name = "aether_restore_verify_" + stamp + "_" + secrets.token_hex(4)
token = secrets.token_hex(8)
output_path = "/tmp/aether_restore_drill_" + token + ".dump"
created = False
details = {}
dump_removed = False
cleanup_error = ""
completed = None
try:
    admin_engine = create_engine(
        sanitized.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True
    )
    try:
        with admin_engine.connect() as connection:
            connection.execute(text('CREATE DATABASE "' + database_name + '"'))
        created = True
    finally:
        admin_engine.dispose()

    verify_url = sanitized.set(database=database_name).render_as_string(hide_password=False)
    source_arg = sanitized.render_as_string(hide_password=False)
    command = [
        sys.executable,
        "-m",
        "backend.scripts.backup_db",
        "--source-url",
        source_arg,
        "--output",
        output_path,
        "--verify",
        "--verify-url",
        verify_url,
        "--force",
    ]
    completed = subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        timeout=3000,
        check=False,
    )
    if completed.returncode == 0:
        try:
            backup_result = json.loads(completed.stdout)
        except Exception:
            backup_result = None
        verification = backup_result.get("verification", {}) if isinstance(backup_result, dict) else {}
        audit = verification.get("audit_chain", {}) if isinstance(verification, dict) else {}
        details.update(
            {
                "backup_module_returncode": completed.returncode,
                "verification_ok": bool(isinstance(backup_result, dict) and backup_result.get("ok") is True),
                "counts_ok": bool(verification.get("counts_ok") is True),
                "audit_chain_ok": bool(isinstance(audit, dict) and audit.get("ok") is True),
                "audit_checked": int(audit.get("checked", 0)) if isinstance(audit, dict) else 0,
                "row_count_mismatches": len(verification.get("row_count_mismatches", {}))
                if isinstance(verification, dict)
                else 0,
            }
        )
        if not isinstance(backup_result, dict) or backup_result.get("ok") is not True:
            cleanup_error = "backup_db.py 未返回成功的校验结果"
    else:
        stderr = safe((completed.stderr or "").strip()[-600:])
        cleanup_error = "backup_db.py 失败 (exit=" + str(completed.returncode) + ")" + (": " + stderr if stderr else "")
except subprocess.TimeoutExpired:
    cleanup_error = "backup_db.py 执行超时"
except Exception as exc:
    cleanup_error = "恢复演练异常: " + type(exc).__name__ + ": " + safe(exc)
finally:
    if created:
        try:
            drop_engine = create_engine(
                sanitized.set(database="postgres"), isolation_level="AUTOCOMMIT", future=True
            )
            try:
                with drop_engine.connect() as connection:
                    connection.execute(text('DROP DATABASE "' + database_name + '" WITH (FORCE)'))
                details["temporary_database_dropped"] = True
            finally:
                drop_engine.dispose()
        except Exception as exc:
            details["temporary_database_dropped"] = False
            cleanup_error = (cleanup_error + "; " if cleanup_error else "") + "临时恢复库清理失败: " + safe(exc)
    try:
        if os.path.exists(output_path):
            os.remove(output_path)
        dump_removed = True
    except Exception as exc:
        cleanup_error = (cleanup_error + "; " if cleanup_error else "") + "临时 dump 清理失败: " + safe(exc)

details["temporary_database_created"] = created
details["temporary_dump_removed"] = dump_removed
if cleanup_error:
    emit("failed", cleanup_error, details)
elif not details.get("verification_ok"):
    emit("failed", "恢复校验未通过", details)
else:
    emit("ok", "临时恢复库表行数一致且审计链校验通过，临时恢复库与临时 dump 已清理", details)
'''


class DrillError(RuntimeError):
    """Sanitized operational drill failure."""


@dataclass(frozen=True)
class DrillConfig:
    backup_root: Path
    uploads_root: Path | None
    api_container: str = "aether-api"
    docker: str = "docker"
    timeout_seconds: int = DEFAULT_RESTORE_TIMEOUT_SECONDS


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
    state: dict[str, Any] | None = None
    if config.uploads_root is not None:
        state = lib.load_backup_state(config.uploads_root / lib.STATE_FILENAME)
        state_file = str(config.uploads_root / lib.STATE_FILENAME)
    else:
        state_file = "<uploads-root resolved from docker inspect>/" + lib.STATE_FILENAME
    return {
        "schema_version": 1,
        "action": "restore_drill",
        "dry_run": True,
        "planned_at": lib.utc_iso_z(moment),
        "backup_root": str(config.backup_root),
        "latest_backup_id": ids[0] if ids else None,
        "complete_backup_count": len(ids),
        "state_file": state_file,
        "state_before": {
            "last_success_at": state.get("last_success_at") if state else None,
            "last_restore": state.get("last_restore") if state else None,
        },
        "preflight": [
            "verify latest set manifest.json",
            "verify database.dump and uploads.tar sizes and SHA-256 against the manifest",
            "verify manifest pair_sha256 binds both payload checksums",
        ],
        "temporary_database": {
            "server": "same PostgreSQL server as OPS_DATABASE_URL in aether-api",
            "name_pattern": TEMP_DB_PREFIX + "<utcstamp>_<8 random hex>",
            "creation": "CREATE DATABASE quoted identifier in aether-api",
            "cleanup": "DROP DATABASE ... WITH (FORCE) only if this run created it, in finally",
        },
        "restore_command": {
            "container": config.api_container,
            "transport": "docker exec --interactive ... python - (script via stdin)",
            "child_argv": [
                "python",
                "-m",
                "backend.scripts.backup_db",
                "--source-url",
                "postgresql+psycopg://<user>@<host>:<port>/<source-db>?<options>",
                "--output",
                "/tmp/aether_restore_drill_<random>.dump",
                "--verify",
                "--verify-url",
                "postgresql+psycopg://<user>@<host>:<port>/" + TEMP_DB_PREFIX + "<utcstamp>_<random>?<options>",
                "--force",
            ],
            "password": "in memory -> child PGPASSWORD environment only; sanitized URLs are argv",
            "checks": [
                "pg_dump custom backup + pg_restore to the temporary database",
                "all table row counts",
                "restored audit hash chain",
            ],
            "cleanup": ["unlink generated temporary dump in finally", "drop only the database created by this run"],
        },
        "state_effect_on_completion": {
            "preserve": ["last_success_at", "last_attempt_at", "last_status", "size_bytes", "sha256", "backup_id"],
            "replace": {
                "result": "ok on verified restore, otherwise failed",
                "checked_at": "UTC ISO timestamp ending in Z",
                "reason": "sanitized explanation",
            },
            "write": "atomic replace of backup_state.json, mode 0644, under the same exclusive lock as nightly backup",
        },
        "steps": [
            "acquire exclusive host backup lock",
            "verify latest committed set and pair checksums",
            "run backup_db.py --verify --verify-url against the temporary recovery database",
            "validate restored row counts and audit hash chain",
            "drop the newly created temporary recovery database and remove temporary dump",
            "merge last_restore into backup_state.json without changing backup freshness fields",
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
        completed = subprocess.run(
            [
                config.docker,
                "inspect",
                "--format",
                '{{range .Mounts}}{{if eq .Destination "/app/data/uploads"}}{{.Source}}{{end}}{{end}}',
                config.api_container,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        if completed.returncode != 0:
            raise DrillError("无法通过 docker inspect 解析 uploads 根目录")
        output = (completed.stdout or "").strip()
        if not output or "\n" in output:
            raise DrillError("无法唯一解析 aether-api 的 /app/data/uploads 挂载")
        path = Path(output).expanduser().resolve()
    if not path.is_dir():
        raise DrillError("uploads 根目录不存在")
    return path


def _read_manifest_and_verify(backup_root: Path, backup_id: str) -> dict[str, Any]:
    """Independently verify the newest committed set against its own manifest."""
    set_dir = backup_root / "sets" / backup_id
    if set_dir.is_symlink() or set_dir.resolve().parent != (backup_root / "sets").resolve():
        raise DrillError("最近备份集路径不安全")
    manifest_path = set_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DrillError("最近备份集 manifest.json 不可读") from exc
    if not isinstance(manifest, dict) or manifest.get("backup_id") != backup_id:
        raise DrillError("最近备份集 manifest.backup_id 不匹配")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise DrillError("最近备份集 manifest.files 缺失")
    checked: dict[str, Any] = {"backup_id": backup_id}
    for key, filename in (("database", "database.dump"), ("uploads", "uploads.tar")):
        entry = files.get(key)
        if not isinstance(entry, dict):
            raise DrillError(f"最近备份集 manifest.files.{key} 缺失")
        path = set_dir / filename
        try:
            if path.is_symlink() or not path.is_file():
                raise DrillError(f"最近备份集缺少 {filename}")
            actual_size = path.stat().st_size
            if actual_size != entry.get("size_bytes") or actual_size <= 0:
                raise DrillError(f"最近备份集 {filename} 大小与 manifest 不一致")
            actual_sha = lib.sha256_file(path)
        except OSError as exc:
            raise DrillError(f"最近备份集 {filename} 不可读") from exc
        if actual_sha != entry.get("sha256"):
            raise DrillError(f"最近备份集 {filename} SHA-256 与 manifest 不一致")
        checked[f"{key}_size_bytes"] = actual_size
        checked[f"{key}_sha256"] = actual_sha
    try:
        actual_pair = lib.pair_sha256(checked["database_sha256"], checked["uploads_sha256"])
    except ValueError as exc:
        raise DrillError("最近备份集 manifest 校验和格式非法") from exc
    if actual_pair != manifest.get("pair_sha256"):
        raise DrillError("最近备份集成对摘要与 manifest 不一致")
    checked["size_bytes"] = checked["database_size_bytes"] + checked["uploads_size_bytes"]
    checked["sha256"] = actual_pair
    checked["checksums_ok"] = True
    return checked


def _run_container_drill(config: DrillConfig) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            [
                config.docker,
                "exec",
                "--interactive",
                "--workdir",
                "/app",
                config.api_container,
                "python",
                "-",
            ],
            input=_CONTAINER_DRILL_SCRIPT.encode("utf-8"),
            capture_output=True,
            timeout=config.timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise DrillError("找不到 docker 可执行文件") from exc
    except subprocess.TimeoutExpired as exc:
        raise DrillError("容器内恢复演练超时；请检查并清理遗留的 aether_restore_verify_* 临时库") from exc
    stderr = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
    if completed.returncode != 0:
        detail = lib.redact_state_text(stderr[-500:]) if stderr else ""
        raise DrillError(f"容器内恢复演练失败 (exit={completed.returncode})" + (f": {detail}" if detail else ""))
    stdout = (completed.stdout or b"").decode("utf-8", errors="replace").strip()
    if not stdout:
        raise DrillError("容器内恢复演练未返回 JSON 结果")
    try:
        payload = json.loads(stdout.splitlines()[-1])
    except json.JSONDecodeError as exc:
        raise DrillError("容器内恢复演练返回了无法解析的结果") from exc
    if not isinstance(payload, dict) or payload.get("result") not in {"ok", "failed"}:
        raise DrillError("容器内恢复演练返回了非法结果")
    return payload


def _write_state(path: Path, state: dict[str, Any]) -> None:
    os.chmod(lib.atomic_write_json(path, state, mode=0o644), 0o644)


def execute_drill(config: DrillConfig) -> dict[str, Any]:
    """Run one real drill and atomically publish its result into the marker."""
    os.umask(0o077)
    planned_at = lib.utc_now()
    with _exclusive_lock(config.backup_root):
        uploads_root = _resolve_uploads_root(config)
        state_path = uploads_root / lib.STATE_FILENAME
        existing = lib.load_backup_state(state_path)
        ids = lib.list_backup_ids(config.backup_root)
        backup_id = ids[0] if ids else None
        details: dict[str, Any] = {}
        outcome = "failed"
        reason = ""
        try:
            if backup_id is None:
                raise DrillError("没有完整的已提交备份集可供演练")
            _log(f"verifying latest committed set {backup_id}")
            details = _read_manifest_and_verify(config.backup_root, backup_id)
            _log("running backup_db.py --verify --verify-url in aether-api")
            payload = _run_container_drill(config)
            outcome = payload["result"]
            reason = str(payload.get("reason") or "")
            inner_details = payload.get("details")
            if isinstance(inner_details, dict):
                details.update(inner_details)
        except DrillError as exc:
            outcome = "failed"
            reason = lib.redact_state_text(str(exc))
        except Exception as exc:  # noqa: BLE001 - record a sanitized failure
            outcome = "failed"
            reason = lib.redact_state_text(f"恢复演练异常: {type(exc).__name__}")
        checked_at = lib.utc_now()
        checked_stamp = lib.utc_iso_z(checked_at)
        if not reason:
            reason = "恢复演练通过" if outcome == "ok" else "恢复演练失败"
        restore_payload: dict[str, Any] = {
            "result": outcome,
            "checked_at": checked_stamp,
            "reason": lib.redact_state_text(reason),
            "details": details,
        }
        if backup_id is not None:
            restore_payload["backup_id"] = backup_id
        state = lib.merge_restore_result(existing, restore_payload, observed_at=checked_at)
        _write_state(state_path, state)
        result = {
            "schema_version": 1,
            "action": "restore_drill",
            "ok": outcome == "ok",
            "dry_run": False,
            "backup_id": backup_id,
            "started_at": lib.utc_iso_z(planned_at),
            "checked_at": checked_stamp,
            "result": outcome,
            "reason": lib.redact_state_text(reason),
            "details": details,
            "state_file": str(state_path),
            "last_success_at_preserved": state.get("last_success_at"),
        }
        _log("restore drill passed" if outcome == "ok" else f"restore drill FAILED: {reason}")
        return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="每周恢复演练：校验最新备份并恢复到临时 PostgreSQL 库后清理")
    parser.add_argument("--dry-run", action="store_true", help="只打印结构化 JSON 计划，不执行任何变更")
    parser.add_argument("--backup-root", default=os.environ.get("BACKUP_ROOT", DEFAULT_BACKUP_ROOT))
    parser.add_argument("--uploads-root", default=os.environ.get("BACKUP_UPLOADS_ROOT") or None)
    parser.add_argument("--api-container", default=os.environ.get("BACKUP_API_CONTAINER", "aether-api"))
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
        detail = lib.redact_state_text(f"{type(exc).__name__}: {exc}")
        _log(f"FAILED: {detail}")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
