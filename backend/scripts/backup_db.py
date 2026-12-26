"""Database backup with optional restore verification.

* SQLite: online consistent backup via ``sqlite3.Connection.backup``.
* PostgreSQL: thin ``pg_dump``/``pg_restore`` wrapper (password only in PGPASSWORD).

``--verify`` compares table row counts between source and restored copy, then verifies
the restored audit hash chain. PostgreSQL verification requires a separate disposable
``--verify-url`` database; this script refuses to restore over the source database.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Engine, make_url
from sqlalchemy.orm import sessionmaker

from backend.core.config import DATA_DIR
from backend.core.redaction import redact_sensitive_text
from backend.services.audit_service import verify_audit_chain


class BackupError(RuntimeError):
    """Backup or restore verification failed; message never contains credentials."""


def _quote_identifier(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _table_counts(conn) -> dict[str, int]:
    inspector = inspect(conn)
    names = [
        name
        for name in inspector.get_table_names()
        if not name.startswith("sqlite_") and name != "sqlite_sequence"
    ]
    counts: dict[str, int] = {}
    for name in sorted(names):
        counts[name] = int(conn.execute(text(f"SELECT COUNT(*) FROM {_quote_identifier(name)}")).scalar_one())
    return counts


def _verify_restored_engines(source_engine: Engine, restored_engine: Engine) -> dict[str, Any]:
    try:
        with source_engine.connect() as source_conn, restored_engine.connect() as restored_conn:
            source_counts = _table_counts(source_conn)
            restored_counts = _table_counts(restored_conn)
        all_tables = sorted(set(source_counts) | set(restored_counts))
        mismatches = {
            table: {"source": source_counts.get(table), "restored": restored_counts.get(table)}
            for table in all_tables
            if source_counts.get(table) != restored_counts.get(table)
        }
        audit: dict[str, Any]
        db = sessionmaker(bind=restored_engine)()
        try:
            audit = verify_audit_chain(db)
        except Exception as exc:  # noqa: BLE001 - verification reports concrete failure
            audit = {"ok": False, "error": type(exc).__name__}
        finally:
            db.close()
        return {
            "counts_ok": not mismatches,
            "row_count_mismatches": mismatches,
            "source_table_counts": source_counts,
            "restored_table_counts": restored_counts,
            "audit_chain": audit,
            "ok": not mismatches and bool(audit.get("ok")),
        }
    finally:
        source_engine.dispose()
        restored_engine.dispose()


def _sqlite_path(url: str | URL) -> Path:
    parsed = make_url(url) if isinstance(url, str) else url
    if parsed.get_backend_name() != "sqlite":
        raise BackupError("不是 SQLite 数据库 URL")
    database = (parsed.database or "").strip()
    if not database or database == ":memory:":
        raise BackupError("SQLite 内存数据库不支持在线备份，请提供文件数据库 URL")
    return Path(database).expanduser().resolve()


def _prepare_destination(output_path: Path, *, overwrite: bool) -> Path:
    destination = Path(output_path).expanduser().resolve()
    if destination.exists() and not overwrite:
        raise BackupError(f"备份目标已存在：{destination.name}（如需覆盖请显式使用 --force）")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination


def backup_sqlite(source_url: str, output_path: Path, *, overwrite: bool = False) -> Path:
    """Create a transactionally consistent SQLite copy using the online backup API."""
    source_path = _sqlite_path(source_url)
    if not source_path.is_file():
        raise BackupError("SQLite 源数据库文件不存在")
    destination = _prepare_destination(output_path, overwrite=overwrite)
    if destination == source_path:
        raise BackupError("备份目标不能与源数据库相同")
    temp_path = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
    if temp_path.exists():
        temp_path.unlink()
    source_conn = sqlite3.connect(str(source_path), timeout=30.0)
    dest_conn = sqlite3.connect(str(temp_path))
    try:
        source_conn.backup(dest_conn)
        dest_conn.commit()
        integrity = dest_conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise BackupError("SQLite 备份完整性检查失败")
    except Exception:
        dest_conn.close()
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
    else:
        dest_conn.close()
        os.replace(temp_path, destination)
    finally:
        source_conn.close()
    return destination


def verify_sqlite_backup(source_url: str, backup_path: Path) -> dict[str, Any]:
    """Verify a SQLite backup file's integrity, row counts and audit hash chain."""
    source_path = _sqlite_path(source_url)
    restored = Path(backup_path).expanduser().resolve()
    if not source_path.is_file() or not restored.is_file():
        raise BackupError("SQLite 源库或备份文件不存在")
    check_conn = sqlite3.connect(str(restored))
    try:
        integrity = check_conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            return {"ok": False, "error": "PRAGMA integrity_check 失败"}
    finally:
        check_conn.close()
    source_engine = create_engine(URL.create("sqlite", database=str(source_path)))
    restored_engine = create_engine(URL.create("sqlite", database=str(restored)))
    return _verify_restored_engines(source_engine, restored_engine)


def _postgres_password(url: URL) -> Optional[str]:
    return None if url.password is None else str(url.password)


def _postgres_conn_url(url: URL, *, driver: str = "postgresql") -> str:
    """Render a libpq-compatible URL with the password removed (passed via PGPASSWORD)."""
    sanitized = URL.create(
        drivername=driver,
        username=url.username,
        password=None,
        host=url.host,
        port=url.port,
        database=url.database,
        query=url.query,
    )
    return sanitized.render_as_string(hide_password=False)


def _pg_env(url: URL) -> dict[str, str]:
    env = os.environ.copy()
    password = _postgres_password(url)
    if password is not None:
        env["PGPASSWORD"] = password
    return env


def backup_postgresql(
    source_url: str,
    output_path: Path,
    *,
    overwrite: bool = False,
    pg_dump: str = "pg_dump",
) -> Path:
    """Dump to a private temporary file and atomically publish a valid archive."""
    parsed = make_url(source_url)
    if parsed.get_backend_name() != "postgresql":
        raise BackupError("不是 PostgreSQL 数据库 URL")
    destination = _prepare_destination(output_path, overwrite=overwrite)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    os.chmod(temporary, 0o600)
    cmd = [
        pg_dump,
        "--format=custom",
        "--no-owner",
        "--no-privileges",
        "--file",
        str(temporary),
        "--dbname",
        _postgres_conn_url(parsed),
    ]
    try:
        try:
            subprocess.run(
                cmd,
                env=_pg_env(parsed),
                check=True,
                capture_output=True,
                text=True,
                timeout=3600,
            )
        except FileNotFoundError as exc:
            raise BackupError("找不到 pg_dump 可执行文件") from exc
        except subprocess.CalledProcessError as exc:
            detail = redact_sensitive_text((exc.stderr or "").strip())[:500]
            raise BackupError(f"pg_dump 失败 (exit={exc.returncode}): {detail}") from exc
        except subprocess.TimeoutExpired as exc:
            raise BackupError("pg_dump 超时") from exc
        if not temporary.is_file() or temporary.stat().st_size <= 5:
            raise BackupError("pg_dump 未生成有效备份文件")
        with temporary.open("rb") as handle:
            if handle.read(5) != b"PGDMP":
                raise BackupError("pg_dump 输出缺少 PostgreSQL custom-format PGDMP 头")
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return destination


def _postgres_identity(url: str) -> tuple[str, str]:
    """Return the actual PostgreSQL cluster and database, never a DNS alias."""
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT system_identifier::text, current_database() FROM pg_control_system()")
            ).one()
        return str(row[0]), str(row[1])
    except Exception as exc:
        raise BackupError(f"无法核验 PostgreSQL 实际实例身份: {type(exc).__name__}") from exc
    finally:
        engine.dispose()


def _assert_distinct_postgres_targets(source_url: str, verify_url: str) -> None:
    """Fail closed before dump/restore if both URLs resolve to the same database."""
    if _postgres_identity(source_url) == _postgres_identity(verify_url):
        raise BackupError("--verify-url 不得指向源数据库，请使用独立的临时恢复库")


def restore_postgresql(
    dump_path: Path,
    verify_url: str,
    *,
    pg_restore: str = "pg_restore",
) -> None:
    """Restore a custom-format dump into an explicitly supplied disposable database."""
    parsed = make_url(verify_url)
    if parsed.get_backend_name() != "postgresql":
        raise BackupError("--verify-url 必须是 PostgreSQL 数据库 URL")
    cmd = [
        pg_restore,
        "--clean",
        "--if-exists",
        "--no-owner",
        "--no-privileges",
        "--exit-on-error",
        "--dbname",
        _postgres_conn_url(parsed),
        str(Path(dump_path).expanduser().resolve()),
    ]
    try:
        subprocess.run(
            cmd,
            env=_pg_env(parsed),
            check=True,
            capture_output=True,
            text=True,
            timeout=3600,
        )
    except FileNotFoundError as exc:
        raise BackupError("找不到 pg_restore 可执行文件") from exc
    except subprocess.CalledProcessError as exc:
        detail = redact_sensitive_text((exc.stderr or "").strip())[:500]
        raise BackupError(f"pg_restore 失败 (exit={exc.returncode}): {detail}") from exc
    except subprocess.TimeoutExpired as exc:
        raise BackupError("pg_restore 超时") from exc


def backup_database(
    *,
    source_url: Optional[str] = None,
    output_path: Optional[Path] = None,
    verify: bool = False,
    verify_url: Optional[str] = None,
    overwrite: bool = False,
    pg_dump: str = "pg_dump",
    pg_restore: str = "pg_restore",
) -> dict[str, Any]:
    """Create a backup and optionally verify the restored copy."""
    from backend.core.config import settings

    source = (source_url or settings.DATABASE_URL or "").strip()
    if not source:
        raise BackupError("未配置数据库 URL（--source-url 或 OPS_DATABASE_URL）")
    parsed = make_url(source)
    backend = parsed.get_backend_name()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if output_path is None:
        suffix = ".db" if backend == "sqlite" else ".dump"
        output_path = DATA_DIR / "backups" / f"aether_ops_{stamp}{suffix}"

    if backend == "sqlite":
        destination = backup_sqlite(source, output_path, overwrite=overwrite)
        result: dict[str, Any] = {
            "ok": True,
            "backend": "sqlite",
            "backup_path": str(destination),
        }
        if verify:
            verification = verify_sqlite_backup(source, destination)
            result["verification"] = verification
            result["ok"] = bool(verification.get("ok"))
        return result

    if backend == "postgresql":
        if verify:
            if not verify_url:
                raise BackupError("PostgreSQL --verify 需要 --verify-url 指向独立的临时恢复数据库")
            verify_parsed = make_url(verify_url)
            if verify_parsed.get_backend_name() != "postgresql":
                raise BackupError("--verify-url 必须是 PostgreSQL 数据库 URL")
            if (
                (verify_parsed.host or "") == (parsed.host or "")
                and (verify_parsed.port or 5432) == (parsed.port or 5432)
                and (verify_parsed.database or "") == (parsed.database or "")
            ):
                raise BackupError("--verify-url 不得指向源数据库，请使用独立的临时恢复库")
            _assert_distinct_postgres_targets(source, verify_url)
        destination = backup_postgresql(source, output_path, overwrite=overwrite, pg_dump=pg_dump)
        result = {
            "ok": True,
            "backend": "postgresql",
            "backup_path": str(destination),
        }
        if verify:
            assert verify_url is not None
            restore_postgresql(destination, verify_url, pg_restore=pg_restore)
            source_engine = create_engine(source)
            restored_engine = create_engine(verify_url)
            verification = _verify_restored_engines(source_engine, restored_engine)
            result["verification"] = verification
            result["ok"] = bool(verification.get("ok"))
        return result

    raise BackupError(f"不支持的数据库后端: {backend}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQLite 在线备份 / PostgreSQL pg_dump 封装，可选恢复校验")
    parser.add_argument("--source-url", default="", help="源数据库 URL（默认读取 OPS_DATABASE_URL）")
    parser.add_argument("--output", default="", help="备份输出文件路径（默认 data/backups/aether_ops_<UTC时间>）")
    parser.add_argument("--verify", action="store_true", help="校验恢复后的表行数与审计哈希链完整性")
    parser.add_argument("--verify-url", default="", help="PostgreSQL --verify 使用的独立临时恢复库 URL")
    parser.add_argument("--force", action="store_true", help="允许覆盖已有备份目标")
    args = parser.parse_args(argv)
    try:
        result = backup_database(
            source_url=args.source_url or None,
            output_path=Path(args.output) if args.output else None,
            verify=args.verify,
            verify_url=args.verify_url or None,
            overwrite=args.force,
        )
    except Exception as exc:  # noqa: BLE001 - CLI emits redacted error and non-zero status
        print(f"备份失败: {type(exc).__name__}: {redact_sensitive_text(str(exc))}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
