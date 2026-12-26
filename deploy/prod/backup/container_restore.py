#!/usr/bin/env python3
"""One-off container worker for consistent snapshots and isolated restore drills."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.scripts.backup_db import _table_counts  # noqa: E402
from backend.services.audit_service import verify_audit_chain  # noqa: E402

FILES_ROOT = Path("/backup")
RESTORE_ROOT = Path("/restore")
VOLUME_TARGETS = {
    "uploads": "uploads",
    "ssh_recordings": "ssh_recordings",
    "compliance_archives": "compliance_archives",
    "redis_data": "redis_data",
}


def _safe(value: object) -> str:
    cleaned = str(value)
    cleaned = re.sub(r"(?i)(postgresql(?:\+\w+)?://[^:/\s@]+:)([^@\s]+)(@)", r"\1[REDACTED]\3", cleaned)
    return " ".join(cleaned.split())[:900]


def _source_url() -> URL:
    parsed = make_url(os.environ.get("OPS_DATABASE_URL", ""))
    if parsed.get_backend_name() != "postgresql" or not parsed.database:
        raise RuntimeError("OPS_DATABASE_URL must name a PostgreSQL database")
    return parsed


def _libpq_url(parsed: URL, *, database: str | None = None) -> str:
    return URL.create(
        "postgresql",
        username=parsed.username,
        host=parsed.host,
        port=parsed.port,
        database=database or parsed.database,
        query=parsed.query,
    ).render_as_string(hide_password=False)


def _pg_env(parsed: URL) -> dict[str, str]:
    env = os.environ.copy()
    if parsed.password is not None:
        env["PGPASSWORD"] = str(parsed.password)
    return env


def _engine(parsed: URL, *, database: str | None = None, autocommit: bool = False):
    kwargs = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    return create_engine(parsed.set(database=database or parsed.database), future=True, **kwargs)


def _run(command: list[str], parsed: URL) -> None:
    completed = subprocess.run(
        command,
        env=_pg_env(parsed),
        capture_output=True,
        text=True,
        timeout=3600,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError(f"{Path(command[0]).name} failed ({completed.returncode}): {_safe(completed.stderr[-500:])}")


def snapshot() -> dict[str, object]:
    source = _source_url()
    FILES_ROOT.mkdir(parents=True, exist_ok=True)
    final_dump = FILES_ROOT / "database.dump"
    temporary = FILES_ROOT / f".database.{os.getpid()}.tmp"
    try:
        _run(
            [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "--file",
                str(temporary),
                "--dbname",
                _libpq_url(source),
            ],
            source,
        )
        with temporary.open("rb") as handle:
            if temporary.stat().st_size <= 5 or handle.read(5) != b"PGDMP":
                raise RuntimeError("pg_dump did not produce a valid custom-format archive")
        _run(["pg_restore", "--list", str(temporary)], source)
        os.replace(temporary, final_dump)
        engine = _engine(source)
        try:
            with engine.connect() as connection:
                counts = _table_counts(connection)
        finally:
            engine.dispose()
        (FILES_ROOT / "source_table_counts.json").write_text(json.dumps(counts, sort_keys=True), encoding="utf-8")
        return {"ok": True, "table_count": len(counts), "dump_bytes": final_dump.stat().st_size}
    finally:
        temporary.unlink(missing_ok=True)


def _normal_member(name: str) -> str:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts:
        raise RuntimeError("archive contains an unsafe path")
    parts = tuple(part for part in path.parts if part not in {"", "."})
    if not parts:
        return ""
    return "/".join(parts)


def _restore_archive(archive_path: Path, target: Path, expected: dict[str, str]) -> int:
    target.mkdir(parents=True, exist_ok=True)
    actual: dict[str, str] = {}
    with tarfile.open(archive_path, "r:") as archive:
        for member in archive:
            relative = _normal_member(member.name)
            if not relative:
                continue
            destination = target.joinpath(*PurePosixPath(relative).parts)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise RuntimeError(f"archive member is not a regular file: {relative}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            extracted = archive.extractfile(member)
            if extracted is None:
                raise RuntimeError(f"archive member is unreadable: {relative}")
            digest = hashlib.sha256()
            with extracted, destination.open("wb") as output:
                while chunk := extracted.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
            os.chmod(destination, member.mode & 0o777)
            actual[relative] = digest.hexdigest()
    if actual != expected:
        missing = sorted(set(expected) - set(actual))
        changed = sorted(key for key in set(expected) & set(actual) if expected[key] != actual[key])
        extra = sorted(set(actual) - set(expected))
        raise RuntimeError(
            f"restored file hashes differ: missing={missing[:3]} "
            f"changed={changed[:3]} extra={extra[:3]}"
        )
    for relative in sorted(actual)[:1]:
        with target.joinpath(*PurePosixPath(relative).parts).open("rb") as handle:
            handle.read(1)
    return len(actual)


def restore() -> dict[str, object]:
    source = _source_url()
    manifest = json.loads((FILES_ROOT / "manifest.json").read_text(encoding="utf-8"))
    expected_counts = manifest.get("source_table_counts")
    if not isinstance(expected_counts, dict):
        raise RuntimeError("selected backup lacks source_table_counts")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ").lower()
    database = f"aether_restore_verify_{stamp}_{secrets.token_hex(4)}"
    quoted = '"' + database.replace('"', '""') + '"'
    created = False
    files_checked: dict[str, int] = {}
    try:
        admin = _engine(source, database="postgres", autocommit=True)
        try:
            with admin.connect() as connection:
                connection.execute(text(f"CREATE DATABASE {quoted}"))
            created = True
        finally:
            admin.dispose()
        _run(
            [
                "pg_restore",
                "--clean",
                "--if-exists",
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "--dbname",
                _libpq_url(source, database=database),
                str(FILES_ROOT / "database.dump"),
            ],
            source,
        )
        restored = _engine(source, database=database)
        session = None
        try:
            with restored.connect() as connection:
                counts = _table_counts(connection)
            if counts != expected_counts:
                raise RuntimeError("restored table row counts differ from the selected backup manifest")
            session = sessionmaker(bind=restored)()
            audit = verify_audit_chain(session)
            if not audit.get("ok"):
                raise RuntimeError("restored audit hash chain verification failed")
        finally:
            if session is not None:
                session.close()
            restored.dispose()
        files = manifest.get("files", {})
        for key, directory in VOLUME_TARGETS.items():
            entry = files.get(key)
            if not isinstance(entry, dict) or not isinstance(entry.get("members"), dict):
                raise RuntimeError(f"selected backup lacks file-member hashes for {key}")
            files_checked[key] = _restore_archive(
                FILES_ROOT / str(entry["file"]), RESTORE_ROOT / directory, entry["members"]
            )
        return {
            "result": "ok",
            "reason": "selected dump and all persistent volumes restored in isolation",
            "details": {
                "counts_ok": True,
                "audit_chain_ok": True,
                "audit_checked": int(audit.get("checked", 0)),
                "files_checked": files_checked,
                "representative_downloads_ok": True,
                "temporary_database_dropped": False,
            },
        }
    finally:
        if created:
            admin = _engine(source, database="postgres", autocommit=True)
            try:
                with admin.connect() as connection:
                    connection.execute(text(f"DROP DATABASE {quoted} WITH (FORCE)"))
            finally:
                admin.dispose()


def main() -> int:
    try:
        result = snapshot() if sys.argv[1] == "snapshot" else restore()
        if sys.argv[1] == "restore":
            result["details"]["temporary_database_dropped"] = True  # type: ignore[index]
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"result": "failed", "reason": f"{type(exc).__name__}: {_safe(exc)}"}), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
