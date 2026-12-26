"""D-19: backup/restore verification, SIEM outbound adapter and SBOM gate placeholder."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base
from backend.core.time_utils import utc_now
from backend.models.models import AuditLog, ServerAsset
from backend.release_audit import siem_export
from backend.release_audit.siem_export import (
    SiemDeliveryResult,
    WebhookSiemAdapter,
    audit_event_to_siem,
    export_pending_audit_events,
    export_pending_to_configured_siem,
)
from backend.release_audit.supply_chain_gate import (
    SupplyChainEvidence,
    SupplyChainGateError,
    enforce_supply_chain_gate,
    evaluate_supply_chain_gate,
)
from backend.scripts import backup_db
from backend.scripts.backup_db import (
    BackupError,
    backup_database,
    backup_postgresql,
    verify_sqlite_backup,
)
from backend.services.audit_service import record_audit


def _sqlalchemy_sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _make_audited_sqlite_db(db_path: Path) -> None:
    # Import all model modules so Base.metadata has the complete application schema.
    import backend.aam_portal.models  # noqa: F401
    import backend.models.bank_platform  # noqa: F401
    import backend.models.infra_ops  # noqa: F401
    import backend.models.obs_collab  # noqa: F401
    import backend.models.release_audit  # noqa: F401

    engine = create_engine(_sqlalchemy_sqlite_url(db_path))
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(ServerAsset(hostname="backup-node", ip="10.66.0.1", auth_type="simulated"))
        db.commit()
        record_audit(
            db,
            username="backup-admin",
            module="BACKUP",
            action="BACKUP_TEST_EVENT",
            target="backup-node",
            detail="first audit event",
            client_ip="127.0.0.1",
        )
        record_audit(
            db,
            username="backup-admin",
            module="BACKUP",
            action="BACKUP_TEST_EVENT",
            target="backup-node",
            detail="second audit event",
            client_ip="127.0.0.1",
        )
    finally:
        db.close()
        engine.dispose()


def test_sqlite_online_backup_verify_restore_counts_and_detect_tampering(tmp_path):
    source_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    _make_audited_sqlite_db(source_path)
    source_url = _sqlalchemy_sqlite_url(source_path)

    result = backup_database(source_url=source_url, output_path=backup_path, verify=True)
    assert result["ok"] is True
    assert result["backend"] == "sqlite"
    assert backup_path.is_file()
    verification = result["verification"]
    assert verification["counts_ok"] is True
    assert verification["audit_chain"]["ok"] is True
    assert verification["source_table_counts"] == verification["restored_table_counts"]
    assert verification["source_table_counts"]["audit_logs"] == 2
    assert verification["source_table_counts"]["server_assets"] == 1

    with sqlite3.connect(backup_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM server_assets").fetchone()[0] == 1

    # Tampering with a hash-chained row keeps row counts equal but breaks the chain.
    with sqlite3.connect(backup_path) as conn:
        conn.execute("UPDATE audit_logs SET detail='tampered' WHERE id=1")
        conn.commit()
    tampered = verify_sqlite_backup(source_url, backup_path)
    assert tampered["counts_ok"] is True
    assert tampered["audit_chain"]["ok"] is False
    assert tampered["ok"] is False


def test_backup_refuses_overwrite_by_default_and_pg_verify_requires_separate_db(tmp_path, monkeypatch):
    source_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    _make_audited_sqlite_db(source_path)
    source_url = _sqlalchemy_sqlite_url(source_path)
    backup_database(source_url=source_url, output_path=backup_path)
    with pytest.raises(BackupError):
        backup_database(source_url=source_url, output_path=backup_path)

    called = []
    monkeypatch.setattr(backup_db.subprocess, "run", lambda *a, **k: called.append((a, k)))
    pg_url = "postgresql+psycopg://dbuser:p%40ss@db.internal:5432/aether_ops"
    with pytest.raises(BackupError):
        backup_database(source_url=pg_url, output_path=tmp_path / "pg.dump", verify=True)
    with pytest.raises(BackupError):
        backup_database(
            source_url=pg_url,
            output_path=tmp_path / "pg.dump",
            verify=True,
            verify_url=pg_url,
        )
    assert called == []


def test_postgresql_pg_dump_wrapper_keeps_password_out_of_argv(tmp_path, monkeypatch):
    captured = {}
    destination = tmp_path / "pg.dump"

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        file_index = cmd.index("--file")
        Path(cmd[file_index + 1]).write_bytes(b"PGDMP-test")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
    source_url = "postgresql+psycopg://dbuser:p%40ss@db.internal:5432/aether_ops?sslmode=require"
    result = backup_postgresql(source_url, destination, pg_dump="pg_dump")
    assert result == destination.resolve()
    cmd = captured["cmd"]
    assert cmd[0] == "pg_dump" and "--format=custom" in cmd
    assert "p@ss" not in " ".join(cmd)
    dbname = cmd[cmd.index("--dbname") + 1]
    assert dbname.startswith("postgresql://dbuser@db.internal:5432/aether_ops")
    assert "sslmode=require" in dbname
    assert captured["kwargs"]["check"] is True
    assert captured["kwargs"]["env"]["PGPASSWORD"] == "p@ss"


@pytest.mark.parametrize("failure_kind", ("exit", "timeout"))
def test_pg_dump_partial_failure_preserves_previous_backup_and_cleans_temp(
    tmp_path, monkeypatch, failure_kind
):
    destination = tmp_path / "pg.dump"
    destination.write_bytes(b"known-good-backup")

    def fake_run(cmd, **kwargs):
        output = Path(cmd[cmd.index("--file") + 1])
        output.write_bytes(b"PGDMP-partial")
        if failure_kind == "timeout":
            raise backup_db.subprocess.TimeoutExpired(cmd=cmd, timeout=3600)
        raise backup_db.subprocess.CalledProcessError(returncode=1, cmd=cmd, stderr="injected")

    monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
    with pytest.raises(BackupError):
        backup_postgresql(
            "postgresql+psycopg://dbuser:secret@db.internal:5432/aether_ops",
            destination,
            overwrite=True,
        )
    assert destination.read_bytes() == b"known-good-backup"
    artifacts = [
        path for path in tmp_path.iterdir()
        if path.name == destination.name or path.name.startswith(f".{destination.name}.")
    ]
    assert artifacts == [destination]


def test_pg_verify_rejects_loopback_alias_before_any_subprocess(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(backup_db.subprocess, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setattr(
        backup_db,
        "_postgres_identity",
        lambda url: ("cluster-42", "aether_ops"),
    )
    source = "postgresql+psycopg://dbuser:secret@localhost:5432/aether_ops"
    alias = "postgresql+psycopg://dbuser:secret@127.0.0.1:5432/aether_ops"
    with pytest.raises(BackupError, match="不得指向源数据库"):
        backup_database(
            source_url=source,
            verify_url=alias,
            output_path=tmp_path / "pg.dump",
            verify=True,
        )
    assert calls == []


def test_siem_adapter_redacts_and_rejects_ssrf_targets(monkeypatch):
    row = SimpleNamespace(
        id=9,
        created_at=utc_now(),
        username="admin",
        module="AUTH",
        action="LOGIN",
        target="bank-app",
        detail="password=TopSecret123 token=abc.def",
        client_ip="127.0.0.1",
        status="success",
        app_id=1,
        prev_hash="a" * 64,
        entry_hash="b" * 64,
    )
    event = audit_event_to_siem(row)
    assert "TopSecret123" not in event["detail"]
    assert "abc.def" not in event["detail"]
    assert "[REDACTED]" in event["detail"]
    assert event["prev_hash"] == "a" * 64 and event["entry_hash"] == "b" * 64

    rejected = WebhookSiemAdapter("http://127.0.0.1:9200/hook").send([event])
    assert rejected.ok is False and rejected.delivered_ids == ()
    assert "https" in rejected.detail.lower()
    private = WebhookSiemAdapter("https://127.0.0.1/hook").send([event])
    assert private.ok is False and "不允许" in private.detail

    captured = {}

    def fake_validate(url):
        return True, "", ("https", "siem.bank.example", 443, ["203.0.113.20"])

    def fake_post(url, payload, **kwargs):
        captured["url"] = url
        captured["payload"] = payload
        captured["kwargs"] = kwargs
        return SimpleNamespace(status_code=202, content=b'{"accepted":true}')

    monkeypatch.setattr(siem_export, "_validate_webhook_url", fake_validate)
    monkeypatch.setattr(siem_export, "_post_siem_json_pinned", fake_post)
    delivered = WebhookSiemAdapter(
        "https://siem.bank.example/events", bearer_token="siem-bearer-secret"
    ).send([event])
    assert delivered.ok is True and delivered.delivered_ids == (9,)
    assert captured["kwargs"]["headers"]["Authorization"] == "Bearer siem-bearer-secret"
    assert captured["payload"]["events"][0]["detail"] == event["detail"]


def test_siem_export_cursor_only_pushes_hash_chained_rows_and_advances_on_success():
    engine = create_engine("sqlite://", future=True)
    AuditLog.__table__.create(engine)
    db = sessionmaker(bind=engine)()
    try:
        legacy = AuditLog(username="u", module="A", action="LEGACY", detail="not chained")
        chained1 = AuditLog(
            username="u",
            module="A",
            action="ONE",
            detail="password=one-secret",
            prev_hash="0" * 64,
            entry_hash="1" * 64,
        )
        chained2 = AuditLog(
            username="u",
            module="A",
            action="TWO",
            detail="token=two-secret",
            prev_hash="1" * 64,
            entry_hash="2" * 64,
        )
        db.add_all([legacy, chained1, chained2])
        db.commit()
        assert legacy.prev_hash is None

        class FakeAdapter:
            def __init__(self, ok=True):
                self.ok = ok
                self.batches = []

            def send(self, events):
                self.batches.append(list(events))
                if not self.ok:
                    return SiemDeliveryResult(ok=False, detail="HTTP 503", status_code=503)
                return SiemDeliveryResult(
                    ok=True, status_code=200, delivered_ids=tuple(int(e["id"]) for e in events)
                )

        failing = FakeAdapter(ok=False)
        failed = export_pending_audit_events(db, failing, after_id=0, limit=2)
        assert failed.ok is False and failed.exported == 0 and failed.next_cursor == 0
        assert len(failing.batches[0]) == 2
        assert {e["action"] for e in failing.batches[0]} == {"ONE", "TWO"}
        assert all("secret" not in e["detail"] for e in failing.batches[0])

        adapter = FakeAdapter()
        first = export_pending_audit_events(db, adapter, after_id=0, limit=1)
        assert first.ok and first.exported == 1 and first.next_cursor == chained1.id
        second = export_pending_audit_events(db, adapter, after_id=first.next_cursor, limit=10)
        assert second.ok and second.exported == 1 and second.next_cursor == chained2.id
        done = export_pending_audit_events(db, adapter, after_id=second.next_cursor, limit=10)
        assert done.ok and done.scanned == 0 and done.next_cursor == second.next_cursor

        monkeypatch_target = settings
        old_url = monkeypatch_target.SIEM_WEBHOOK_URL
        try:
            monkeypatch_target.SIEM_WEBHOOK_URL = ""
            not_configured = export_pending_to_configured_siem(db, after_id=0)
            assert not_configured.ok is False
            assert "未配置/待接入" in not_configured.detail
        finally:
            monkeypatch_target.SIEM_WEBHOOK_URL = old_url
    finally:
        db.close()
        engine.dispose()


def test_supply_chain_gate_reports_not_configured_and_never_fakes_pass():
    unconfigured = evaluate_supply_chain_gate(
        artifact="registry.bank.local/payments/app:1.0.0", digest="sha256:" + "a" * 64
    )
    assert unconfigured.status == "not_configured"
    assert unconfigured.passed is False
    assert unconfigured.configured is False
    assert "未配置/待接入" in unconfigured.message
    assert unconfigured.to_dict()["passed"] is False

    disabled = evaluate_supply_chain_gate(
        artifact="img", digest="sha256:" + "b" * 64, enabled=False
    )
    assert disabled.status == "disabled" and disabled.passed is None

    class IncompleteVerifier:
        def verify(self, *, artifact, digest, sbom=None):
            return SupplyChainEvidence(passed=True, sbom_present=False, signature_valid=True)

    incomplete = evaluate_supply_chain_gate(
        artifact="img", digest="sha256:" + "c" * 64, verifier=IncompleteVerifier()
    )
    assert incomplete.status == "failed" and incomplete.passed is False

    class GoodVerifier:
        def verify(self, *, artifact, digest, sbom=None):
            return SupplyChainEvidence(
                passed=True,
                sbom_present=True,
                signature_valid=True,
                reason="cyclonedx + cosign verified",
                details={"sbom_format": "cyclonedx"},
            )

    passed = evaluate_supply_chain_gate(
        artifact="img", digest="sha256:" + "d" * 64, verifier=GoodVerifier()
    )
    assert passed.status == "passed" and passed.passed is True and passed.ok

    with pytest.raises(SupplyChainGateError) as excinfo:
        enforce_supply_chain_gate(
            artifact="img", digest="sha256:" + "e" * 64, verifier=IncompleteVerifier(), required=True
        )
    assert excinfo.value.result.status == "failed"

    class BrokenVerifier:
        def verify(self, *, artifact, digest, sbom=None):
            raise RuntimeError("hsm unavailable")

    broken = evaluate_supply_chain_gate(
        artifact="img", digest="sha256:" + "f" * 64, verifier=BrokenVerifier()
    )
    assert broken.status == "failed" and broken.passed is False
    assert "hsm unavailable" not in broken.message
