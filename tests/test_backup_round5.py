"""D-50: pure backup policy/state tests and side-effect-free dry-run plans."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "deploy" / "prod" / "backup"
if str(BACKUP_DIR) not in sys.path:
    sys.path.insert(0, str(BACKUP_DIR))

import backup_lib as lib  # noqa: E402
import nightly_backup as nightly  # noqa: E402
import restore_drill as drill  # noqa: E402


def _success_record(**overrides):
    record = {
        "status": "success",
        "attempt_at": "2026-12-21T02:00:00Z",
        "completed_at": "2026-12-21T02:01:05Z",
        "backup_id": "20261221T020000Z",
        "database": {"file": "database.dump", "size_bytes": 4096, "sha256": "a" * 64},
        "uploads": {"file": "uploads.tar", "size_bytes": 8192, "sha256": "b" * 64},
    }
    record.update(overrides)
    return record


def test_default_state_has_fixed_d51_fields_and_never_claims_success():
    state = lib.default_backup_state("2026-12-21T00:00:00Z")
    assert state["schema_version"] == 1
    for key in (
        "last_success_at",
        "last_attempt_at",
        "last_status",
        "size_bytes",
        "sha256",
        "last_restore",
        "updated_at",
    ):
        assert key in state
    assert state["last_success_at"] is None
    assert state["last_status"] is None
    assert state["last_restore"]["result"] == "not_run"
    assert state["last_restore"]["checked_at"].endswith("Z")
    assert "尚未" in state["last_restore"]["reason"]


def test_merge_success_sets_pair_summary_and_preserves_not_run_restore():
    state = lib.merge_backup_record(
        None,
        _success_record(),
        observed_at="2026-12-21T02:01:06Z",
    )
    expected_pair = lib.pair_sha256("a" * 64, "b" * 64)
    assert state["last_success_at"] == "2026-12-21T02:01:05Z"
    assert state["last_attempt_at"] == "2026-12-21T02:00:00Z"
    assert state["last_status"] == "success"
    assert state["backup_id"] == "20261221T020000Z"
    assert state["size_bytes"] == 12288
    assert state["sha256"] == expected_pair
    assert state["database"]["sha256"] == "a" * 64
    assert state["uploads"]["sha256"] == "b" * 64
    assert state["last_error"] is None
    assert state["last_restore"]["result"] == "not_run"
    assert lib.parse_backup_state(json.dumps(state)) == state


def test_merge_restore_only_replaces_restore_and_backup_keeps_previous_restore():
    success = lib.merge_backup_record(None, _success_record(), observed_at="2026-12-21T02:01:06Z")
    restored = lib.merge_restore_result(
        success,
        {
            "result": "ok",
            "checked_at": "2026-12-21T03:00:00Z",
            "reason": "临时恢复库表行数一致且审计链校验通过",
            "backup_id": "20261221T020000Z",
            "details": {"temporary_database_dropped": True, "audit_checked": 9},
        },
        observed_at="2026-12-21T03:00:01Z",
    )
    for key in (
        "last_success_at",
        "last_attempt_at",
        "last_status",
        "size_bytes",
        "sha256",
        "backup_id",
        "database",
        "uploads",
    ):
        assert restored[key] == success[key]
    assert restored["last_restore"]["result"] == "ok"
    assert restored["last_restore"]["checked_at"] == "2026-12-21T03:00:00Z"
    assert restored["last_restore"]["details"]["temporary_database_dropped"] is True
    next_night = lib.merge_backup_record(
        restored,
        _success_record(
            attempt_at="2026-12-22T02:00:00Z",
            completed_at="2026-12-22T02:01:00Z",
            backup_id="20261222T020000Z",
            uploads={"file": "uploads.tar", "size_bytes": 9000, "sha256": "c" * 64},
        ),
        observed_at="2026-12-22T02:01:01Z",
    )
    assert next_night["last_restore"] == restored["last_restore"]
    assert next_night["last_success_at"] == "2026-12-22T02:01:00Z"
    assert next_night["sha256"] == lib.pair_sha256("a" * 64, "c" * 64)


def test_failed_attempt_keeps_last_success_pair_and_restore_but_marks_failure():
    success = lib.merge_backup_record(None, _success_record())
    restored = lib.merge_restore_result(success, {"result": "ok", "checked_at": "2026-12-21T03:00:00Z"})
    failed = lib.merge_backup_record(
        restored,
        {
            "status": "failed",
            "attempt_at": "2026-12-22T02:00:00Z",
            "error": "pg_dump failed for postgresql+psycopg://aether:SECRET@db:5432/aether_ops password=SECRET",
        },
        observed_at="2026-12-22T02:00:08Z",
    )
    assert failed["last_status"] == "failed"
    assert failed["last_attempt_at"] == "2026-12-22T02:00:00Z"
    assert failed["last_success_at"] == success["last_success_at"]
    assert failed["size_bytes"] == success["size_bytes"]
    assert failed["sha256"] == success["sha256"]
    assert failed["backup_id"] == success["backup_id"]
    assert failed["last_restore"] == restored["last_restore"]
    assert "SECRET" not in failed["last_error"]
    assert "[REDACTED]" in failed["last_error"]
    first_failure = lib.merge_backup_record(
        None,
        {"status": "failed", "attempt_at": "2026-12-21T02:00:00Z", "error": "no dump"},
    )
    assert first_failure["last_status"] == "failed"
    assert first_failure["last_success_at"] is None
    assert first_failure["sha256"] is None


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (lambda s: s.update(schema_version=99), "schema_version"),
        (lambda s: s.update(last_success_at="2026-12-21T02:00:00+00:00"), "Z"),
        (lambda s: s.update(last_success_at="not-a-timeZ"), "UTC ISO"),
        (lambda s: s.update(last_status="unknown"), "last_status"),
        (lambda s: s.update(size_bytes=-1), "size_bytes"),
        (lambda s: s.update(sha256="nothex"), "sha256"),
        (lambda s: s.update(backup_id="../../escape"), "backup_id"),
        (
            lambda s: s.update(
                last_restore={"result": "passed", "checked_at": "2026-12-21T03:00:00Z", "reason": ""}
            ),
            "result",
        ),
        (lambda s: s.update(last_restore={"result": "ok", "checked_at": None, "reason": ""}), "checked_at"),
    ],
)
def test_parse_marker_fails_closed_on_corruption(mutate, error):
    state = lib.merge_restore_result(
        lib.merge_backup_record(None, _success_record()),
        {"result": "ok", "checked_at": "2026-12-21T03:00:00Z"},
    )
    mutate(state)
    with pytest.raises(lib.BackupStateError, match=error):
        lib.parse_backup_state(state)


def test_parse_rejects_non_json_and_non_object_and_load_hides_corruption(tmp_path):
    for raw in ("not json", "[]", b"\xff\xfe", "null"):
        with pytest.raises(lib.BackupStateError):
            lib.parse_backup_state(raw)
    path = tmp_path / "backup_state.json"
    assert lib.load_backup_state(path) is None
    path.write_text("{broken", encoding="utf-8")
    assert lib.load_backup_state(path) is None
    valid = lib.merge_backup_record(None, _success_record())
    path.write_text(json.dumps(valid), encoding="utf-8")
    assert lib.load_backup_state(path) == valid
    extra = dict(valid, future_field={"kept": True})
    assert lib.parse_backup_state(extra)["future_field"] == {"kept": True}


def test_skipped_restore_result_is_valid_and_preserves_backup():
    state = lib.merge_backup_record(None, _success_record())
    skipped = lib.merge_restore_result(
        state,
        {"result": "skipped", "checked_at": "2026-12-21T03:00:00Z", "reason": "维护窗口跳过"},
    )
    assert lib.parse_backup_state(skipped)["last_restore"]["result"] == "skipped"
    assert skipped["last_success_at"] == state["last_success_at"]


def test_pair_and_file_hashes_are_real_sha256(tmp_path):
    payload = tmp_path / "payload.bin"
    payload.write_bytes(b"abc" * 1000)
    import hashlib

    assert lib.sha256_file(payload, chunk_size=7) == hashlib.sha256(b"abc" * 1000).hexdigest()
    expected = hashlib.sha256(f"{'1' * 64}\n{'2' * 64}\n".encode("ascii")).hexdigest()
    assert lib.pair_sha256("1" * 64, "2" * 64) == expected
    with pytest.raises(ValueError):
        lib.pair_sha256("AB", "2" * 64)


def _ids(count: int) -> list[str]:
    start = datetime(2026, 11, 1, tzinfo=UTC)
    return [lib.make_backup_id(start + timedelta(seconds=i)) for i in range(count)]


def test_rotation_keeps_newest_n_and_defaults_to_fourteen():
    ids = _ids(16)
    plan = lib.plan_rotation(ids, 14)
    assert plan["keep"] == sorted(ids, reverse=True)[:14]
    assert plan["delete"] == sorted(ids)[:2]
    assert lib.plan_rotation(ids, 14) == lib.plan_rotation(list(reversed(ids)), "14")
    assert lib.plan_rotation([], 14) == {"keep": [], "delete": []}
    assert lib.plan_rotation(ids[:3], 14)["delete"] == []


def test_rotation_protects_latest_success_and_ignores_unknown_names():
    a, b, c = _ids(3)
    plan = lib.plan_rotation(
        [a, b, c, ".inprogress-x", "../escape", "manual-keep", "20261399T000000Z"],
        1,
        protected_ids=[a],
    )
    assert plan["keep"] == [c, a]
    assert plan["delete"] == [b]
    assert "manual-keep" not in plan["keep"] + plan["delete"]


@pytest.mark.parametrize("raw", [None, "", "  ", 14, "14"])
def test_keep_default_and_valid_values(raw):
    assert lib.normalize_keep_count(raw) == 14


@pytest.mark.parametrize("raw", [0, -1, "0", "-3", "1.5", "abc", "１４", True, 1.0])
def test_keep_rejects_zero_negative_and_non_integers(raw):
    with pytest.raises(ValueError, match="BACKUP_KEEP"):
        lib.normalize_keep_count(raw)


def test_resolve_retention_policy_reads_env_and_explicit_override():
    assert lib.resolve_retention_policy(env={})["backup_keep"] == 14
    assert lib.resolve_retention_policy(env={"BACKUP_KEEP": "7"})["backup_keep"] == 7
    assert lib.resolve_retention_policy(keep=3, env={"BACKUP_KEEP": "7"})["backup_keep"] == 3
    with pytest.raises(ValueError):
        lib.resolve_retention_policy(env={"BACKUP_KEEP": "0"})


def test_retention_alias_and_retry_id_does_not_collide():
    ids = _ids(4)
    assert lib.backup_is_due_for_retention(ids, keep=2) == sorted(ids)[:2]
    moment = datetime(2026, 12, 21, 2, 0, 0, tzinfo=UTC)
    existing = [lib.make_backup_id(moment), lib.make_backup_id(moment + timedelta(seconds=1))]
    assert lib.next_available_backup_id(moment, existing) == lib.make_backup_id(moment + timedelta(seconds=2))
    assert lib.is_backup_id("20261399T000000Z") is False
    assert lib.is_backup_id("../../x") is False


def test_staging_cleanup_only_selects_strictly_stale_inprogress_children():
    now = 1_000_000.0
    entries = {
        ".inprogress-old": now - 101,
        ".inprogress-boundary": now - 100,
        ".inprogress-new": now - 99,
        ".inprogress-future": now + 10,
        ".inprogress-": now - 1000,
        "sets": now - 1000,
        "20261201T000000Z": now - 1000,
        "nested/.inprogress-old": now - 1000,
    }
    assert lib.plan_staging_cleanup(entries, now, max_age_seconds=100) == [".inprogress-old"]
    assert lib.plan_staging_cleanup(entries, now, max_age_seconds=0) == [
        ".inprogress-boundary",
        ".inprogress-new",
        ".inprogress-old",
    ]
    with pytest.raises(ValueError):
        lib.plan_staging_cleanup(entries, now, max_age_seconds=-1)


def test_committed_set_listing_requires_canonical_complete_non_symlink_dirs(tmp_path):
    backup_root = tmp_path / "backups"
    sets = backup_root / "sets"
    good = lib.make_backup_id(datetime(2026, 12, 20, tzinfo=UTC))
    incomplete = lib.make_backup_id(datetime(2026, 12, 21, tzinfo=UTC))
    for name in ("database.dump", "uploads.tar", "manifest.json"):
        (sets / good).mkdir(parents=True, exist_ok=True)
        (sets / good / name).write_bytes(b"x")
    (sets / incomplete).mkdir(parents=True)
    (sets / incomplete / "database.dump").write_bytes(b"partial")
    (sets / "manual").mkdir()
    (backup_root / ".inprogress-stale").mkdir()
    assert lib.list_backup_ids(backup_root) == [good]
    assert lib.list_backup_ids(tmp_path / "missing") == []


def test_real_stale_staging_enumeration_excludes_symlinks_and_committed_sets(tmp_path):
    old = tmp_path / ".inprogress-old"
    old.mkdir()
    new = tmp_path / ".inprogress-new"
    new.mkdir()
    committed = tmp_path / "sets"
    committed.mkdir()
    now = time.time()
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now - 1, now - 1))
    entries = lib.stale_staging_entries(tmp_path)
    assert entries == {".inprogress-old": old.stat().st_mtime, ".inprogress-new": new.stat().st_mtime}
    assert lib.plan_staging_cleanup(entries, now, max_age_seconds=5) == [".inprogress-old"]


def test_atomic_marker_write_replaces_json_without_temp_leftovers(tmp_path):
    target = tmp_path / "backup_state.json"
    first = lib.merge_backup_record(None, _success_record())
    lib.atomic_write_json(target, first, mode=0o600)
    second = lib.merge_restore_result(first, {"result": "ok", "checked_at": "2026-12-21T03:00:00Z"})
    lib.atomic_write_json(target, second, mode=0o600)
    assert lib.load_backup_state(target) == second
    marker_artifacts = [
        path for path in tmp_path.iterdir()
        if path.name == target.name or path.name.startswith(f".{target.name}.")
    ]
    assert marker_artifacts == [target]


def test_nightly_dry_run_plan_is_json_and_creates_nothing(tmp_path, monkeypatch, capsys):
    backup_root = tmp_path / "backups"
    uploads_root = tmp_path / "uploads"
    uploads_root.mkdir()
    uploads_marker = uploads_root / "backup_state.json"

    def fail_if_called(*args, **kwargs):
        raise AssertionError("dry-run must not invoke a subprocess")

    monkeypatch.setattr(nightly.subprocess, "run", fail_if_called)
    code = nightly.main(
        [
            "--dry-run",
            "--backup-root",
            str(backup_root),
            "--uploads-root",
            str(uploads_root),
            "--keep",
            "3",
        ]
    )
    assert code == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["action"] == "nightly_backup"
    assert plan["dry_run"] is True and plan["writes_state"] is False
    assert plan["retention"]["keep"] == 3
    assert plan["stop_write"]["containers"] == list(nightly.DEFAULT_STOP_SERVICES)
    assert "pg_dump --format=custom" in plan["database"]["format"]
    assert plan["state_file"] == str(uploads_marker)
    assert not backup_root.exists()
    assert list(uploads_root.iterdir()) == []


def test_nightly_dry_run_defaults_to_fourteen_and_leaves_missing_root_missing(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("BACKUP_KEEP", raising=False)
    backup_root = tmp_path / "absent-root"
    code = nightly.main(
        ["--dry-run", "--backup-root", str(backup_root), "--uploads-root", str(tmp_path / "absent-uploads")]
    )
    assert code == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["retention"]["keep"] == 14
    assert plan["uploads_root"] == str(tmp_path / "absent-uploads")
    assert not backup_root.exists()
    assert not (tmp_path / "absent-uploads").exists()


def test_nightly_invalid_keep_fails_before_plan(tmp_path, capsys):
    code = nightly.main(["--dry-run", "--backup-root", str(tmp_path / "b"), "--keep", "0"])
    assert code == 64
    assert "BACKUP_KEEP" in capsys.readouterr().err
    assert not (tmp_path / "b").exists()


def test_restore_drill_dry_run_plan_reports_latest_and_creates_nothing(tmp_path, monkeypatch, capsys):
    backup_root = tmp_path / "backups"
    ids = _ids(2)
    chosen = ids[-1]
    set_dir = backup_root / "sets" / chosen
    set_dir.mkdir(parents=True)
    for name in ("database.dump", "uploads.tar", "manifest.json"):
        (set_dir / name).write_bytes(b"x")
    uploads_root = tmp_path / "uploads"
    uploads_root.mkdir()

    def fail_if_called(*args, **kwargs):
        raise AssertionError("dry-run must not invoke Docker")

    monkeypatch.setattr(drill.subprocess, "run", fail_if_called)
    code = drill.main(
        ["--dry-run", "--backup-root", str(backup_root), "--uploads-root", str(uploads_root)]
    )
    assert code == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["action"] == "restore_drill"
    assert plan["dry_run"] is True and plan["writes_state"] is False
    assert plan["latest_backup_id"] == chosen
    assert plan["complete_backup_count"] == 1
    assert plan["restore_command"]["database_dump"].endswith("database.dump")
    assert set(plan["restore_command"]["volumes"]) == set(nightly.VOLUME_SPECS)
    assert list(uploads_root.iterdir()) == []


def test_shell_and_python_dry_run_emit_only_json(tmp_path):
    backup_root = tmp_path / "does-not-exist"
    for script in ("nightly_backup.py", "restore_drill.py"):
        completed = subprocess.run(
            [
                sys.executable,
                str(BACKUP_DIR / script),
                "--dry-run",
                "--backup-root",
                str(backup_root),
                "--uploads-root",
                str(tmp_path / "also-absent"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        plan = json.loads(completed.stdout)
        assert plan["dry_run"] is True
        assert plan["writes_state"] is False
        assert completed.stderr == ""
    assert not backup_root.exists()


def test_embedded_container_drill_script_compiles():
    source = (BACKUP_DIR / "container_restore.py").read_text(encoding="utf-8")
    compile(source, "<container-restore-drill>", "exec")
    assert "pg_restore" in source and "source_table_counts" in source
    assert "verify_audit_chain" in source and "_restore_archive" in source
    assert "DROP DATABASE" in source and "WITH (FORCE)" in source


def _fake_uploads_tar() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        payload = b"package-bytes"
        info = tarfile.TarInfo("./packages/demo.bin")
        info.size = len(payload)
        info.mode = 0o644
        archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _mock_writers(monkeypatch, running, *, fail_pg_dump=False, fail_start=None):
    tar_payload = _fake_uploads_tar()

    def fake_capture(args, *, label, timeout=60):
        assert args[:2] == ["docker", "inspect"]
        fmt, name = args[3], args[-1]
        if fmt == "{{.Image}}":
            return "sha256:test-image\n"
        if fmt == "{{.State.Running}}":
            return "true\n" if name in running else "false\n"
        raise AssertionError((fmt, name, label, timeout))

    def fake_run_checked(args, *, label, stdin=None, stdout=subprocess.PIPE, timeout=3600):
        if args[1] == "stop":
            running.discard(args[-1])
            return
        if args[1] == "start":
            if args[2] == fail_start:
                raise nightly.BackupRunError("start failed")
            running.add(args[2])
            return
        if args[1] == "run":
            assert "--volumes-from" in args
            assert args[args.index("--volumes-from") + 1] in {
                "aether-infra-ops:ro", "aether-redis:ro"
            }
            stdout.write(tar_payload)
            return
        raise AssertionError((label, args, timeout))

    monkeypatch.setattr(nightly, "_exclusive_lock", lambda _root: contextlib.nullcontext())
    monkeypatch.setattr(nightly, "_run_capture", fake_capture)
    monkeypatch.setattr(nightly, "_run_checked", fake_run_checked)
    def fake_snapshot(config, staging, image_id):
        if fail_pg_dump:
            raise nightly.BackupRunError("pg_dump failed (exit=1): database unavailable")
        (staging / "database.dump").write_bytes(b"PGDMP-mock-custom-dump")
        (staging / "source_table_counts.json").write_text('{"audit_logs": 0}', encoding="utf-8")

    monkeypatch.setattr(nightly, "_run_snapshot", fake_snapshot)
    return tar_payload


def _config(tmp_path, keep=14):
    uploads_root = tmp_path / "uploads"
    uploads_root.mkdir(exist_ok=True)
    return nightly.BackupConfig(
        backup_root=tmp_path / "backups",
        uploads_root=uploads_root,
        compose_file=tmp_path / "docker-compose.yml",
        keep=keep,
        staging_max_age_seconds=86400,
        docker="docker",
    )


def _fake_committed_set(root: Path, backup_id: str):
    path = root / "sets" / backup_id
    path.mkdir(parents=True)
    for name in ("database.dump", "uploads.tar", "manifest.json"):
        (path / name).write_bytes(b"old-set")


def test_execute_backup_with_mocked_docker_writes_pair_marker_and_rotates(tmp_path, monkeypatch):
    config = _config(tmp_path, keep=2)
    _fake_committed_set(config.backup_root, "20250101T000000Z")
    _fake_committed_set(config.backup_root, "20250102T000000Z")
    running = set(nightly.DEFAULT_STOP_SERVICES)
    monkeypatch.setenv("BACKUP_SHOULD_NOT_BE_USED", "x")
    _mock_writers(monkeypatch, running)
    old_umask = os.umask(0)
    os.umask(old_umask)
    try:
        result, code = nightly.execute_backup(config)
    finally:
        os.umask(old_umask)
    assert code == 0 and result["ok"] is True and result["status"] == "success"
    assert running == set(nightly.DEFAULT_STOP_SERVICES)
    marker = config.uploads_root / "backup_state.json"
    state = lib.load_backup_state(marker)
    assert state["last_status"] == "success"
    assert state["last_success_at"] == result["completed_at"]
    assert state["backup_id"] == result["backup_id"]
    assert state["size_bytes"] == len(b"PGDMP-mock-custom-dump") + 4 * len(_fake_uploads_tar())
    assert state["uploads"]["member_count"] == 1
    assert state["sha256"] == lib.payload_sha256(state["files"])
    assert state["last_restore"]["result"] == "not_run"
    final_dir = config.backup_root / "sets" / result["backup_id"]
    assert sorted(path.name for path in final_dir.iterdir()) == [
        "compliance_archives.tar", "database.dump", "manifest.json",
        "redis_data.tar", "ssh_recordings.tar", "uploads.tar",
    ]
    assert (final_dir / "database.dump").read_bytes() == b"PGDMP-mock-custom-dump"
    assert (final_dir / "uploads.tar").read_bytes() == _fake_uploads_tar()
    assert result["rotated"] == ["20250101T000000Z"]
    assert not (config.backup_root / "sets" / "20250101T000000Z").exists()
    assert (config.backup_root / "sets" / "20250102T000000Z").is_dir()
    assert not list(config.backup_root.glob(".inprogress-*"))
    manifest = json.loads((final_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["backup_id"] == result["backup_id"]
    assert manifest["pair_sha256"] == lib.pair_sha256(state["database"]["sha256"], state["uploads"]["sha256"])
    assert manifest["payload_sha256"] == state["sha256"]
    assert set(manifest["files"]) == {"database", *nightly.VOLUME_SPECS}
    assert manifest["completed_at"] == state["last_success_at"]


def test_execute_backup_failure_restarts_writers_and_keeps_old_success_unchanged(tmp_path, monkeypatch):
    config = _config(tmp_path)
    previous = lib.merge_restore_result(
        lib.merge_backup_record(None, _success_record(backup_id="20250103T000000Z")),
        {"result": "ok", "checked_at": "2025-01-04T00:00:00Z"},
    )
    marker = config.uploads_root / "backup_state.json"
    marker.write_text(json.dumps(previous), encoding="utf-8")
    running = set(nightly.DEFAULT_STOP_SERVICES)
    _mock_writers(monkeypatch, running, fail_pg_dump=True)
    with pytest.raises(nightly.BackupRunError, match="failure merged"):
        nightly.execute_backup(config)
    assert running == set(nightly.DEFAULT_STOP_SERVICES)
    state = lib.load_backup_state(marker)
    assert state["last_status"] == "failed"
    assert "pg_dump failed" in state["last_error"]
    for key in ("last_success_at", "size_bytes", "sha256", "backup_id", "database", "uploads", "last_restore"):
        assert state[key] == previous[key]
    assert state["last_attempt_at"] != previous["last_attempt_at"]
    assert not list(config.backup_root.glob(".inprogress-*"))


def test_execute_backup_restart_failure_still_publishes_success_but_exits_nonzero(tmp_path, monkeypatch):
    config = _config(tmp_path)
    running = set(nightly.DEFAULT_STOP_SERVICES)
    _mock_writers(monkeypatch, running, fail_start="aether-scheduler")
    result, code = nightly.execute_backup(config)
    assert code == 2 and result["ok"] is False and result["status"] == "degraded"
    assert running == set(nightly.DEFAULT_STOP_SERVICES) - {"aether-scheduler"}
    state = lib.load_backup_state(config.uploads_root / "backup_state.json")
    assert state["last_status"] == "success"
    assert any("aether-scheduler" in warning for warning in result["warnings"])


def _manifest_for(root: Path, backup_id: str):
    path = root / "sets" / backup_id
    path.mkdir(parents=True)
    db_bytes, up_bytes = b"PGDMP-latest", _fake_uploads_tar()
    db_sha = hashlib.sha256(db_bytes).hexdigest()
    up_sha = hashlib.sha256(up_bytes).hexdigest()
    pair = lib.pair_sha256(db_sha, up_sha)
    (path / "database.dump").write_bytes(db_bytes)
    (path / "uploads.tar").write_bytes(up_bytes)
    files = {
        "database": {"file": "database.dump", "size_bytes": len(db_bytes), "sha256": db_sha},
    }
    for key, (_workdir, filename) in nightly.VOLUME_SPECS.items():
        (path / filename).write_bytes(up_bytes)
        files[key] = {
            "file": filename,
            "size_bytes": len(up_bytes),
            "sha256": up_sha,
            "members": nightly._tar_member_hashes(path / filename),
        }
    manifest = {
        "schema_version": 2,
        "backup_id": backup_id,
        "source_table_counts": {"audit_logs": 0},
        "files": files,
        "pair_sha256": pair,
        "payload_sha256": lib.payload_sha256(files),
    }
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_restore_drill_merges_only_restore_and_never_advances_last_success(tmp_path, monkeypatch):
    backup_root = tmp_path / "backups"
    backup_id = "20261220T020000Z"
    _manifest_for(backup_root, backup_id)
    config = drill.DrillConfig(backup_root=backup_root, uploads_root=tmp_path / "uploads", docker="docker")
    config.uploads_root.mkdir()
    initial = lib.merge_backup_record(
        None,
        _success_record(backup_id=backup_id, completed_at="2026-12-20T02:01:00Z"),
    )
    marker = config.uploads_root / "backup_state.json"
    marker.write_text(json.dumps(initial), encoding="utf-8")
    monkeypatch.setattr(drill, "_exclusive_lock", lambda _root: contextlib.nullcontext())
    monkeypatch.setattr(
        drill,
        "_run_container_drill",
        lambda _config: {
            "result": "ok",
            "reason": "临时恢复库表行数一致且审计链校验通过，临时恢复库与临时 dump 已清理",
            "details": {"counts_ok": True, "audit_chain_ok": True, "temporary_database_dropped": True},
        },
    )
    result = drill.execute_drill(config)
    assert result["ok"] is True and result["result"] == "ok"
    state = lib.load_backup_state(marker)
    assert state["last_restore"]["result"] == "ok"
    assert state["last_restore"]["checked_at"] == result["checked_at"]
    assert state["last_restore"]["details"]["temporary_database_dropped"] is True
    for key in (
        "last_success_at",
        "last_attempt_at",
        "last_status",
        "size_bytes",
        "sha256",
        "backup_id",
        "database",
        "uploads",
    ):
        assert state[key] == initial[key]


def test_restore_drill_preflight_catches_tampered_latest_dump_and_records_failure(tmp_path, monkeypatch):
    backup_root = tmp_path / "backups"
    backup_id = "20261220T020000Z"
    _manifest_for(backup_root, backup_id)
    (backup_root / "sets" / backup_id / "database.dump").write_bytes(b"TAMPERED")
    config = drill.DrillConfig(
        backup_root=backup_root,
        uploads_root=tmp_path / "uploads",
        docker="docker",
    )
    config.uploads_root.mkdir()
    monkeypatch.setattr(drill, "_exclusive_lock", lambda _root: contextlib.nullcontext())
    monkeypatch.setattr(
        drill,
        "_run_container_drill",
        lambda _config: (_ for _ in ()).throw(AssertionError("must not run after checksum mismatch")),
    )
    result = drill.execute_drill(config)
    assert result["ok"] is False and result["result"] == "failed"
    assert "大小与 manifest 不一致" in result["reason"]
    state = lib.load_backup_state(config.uploads_root / "backup_state.json")
    assert state["last_restore"]["result"] == "failed"
    assert state["last_success_at"] is None
