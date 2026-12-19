"""D-6: tamper-evident audit hash chain, concurrency and admin verify endpoint."""

import hashlib
import threading
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.core.config import settings
from backend.core.database import Base, SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditChainHead, AuditLog, User
from backend.services import retention_service
from backend.services.audit_service import (
    GENESIS_HASH,
    _audit_digest,
    audit_canonical,
    record_audit,
    verify_audit_chain,
)


def _isolated(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'audit.db').as_posix()}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


def test_chain_three_entries_and_tamper_detail_or_client_ip(tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        for i in range(3):
            record_audit(db, "admin", "TEST", f"ACTION_{i}", target=f"t{i}", detail=f"detail-{i}", client_ip="10.0.0.1")
        result = verify_audit_chain(db)
        assert result == {"ok": True, "checked": 3, "legacy_prefix": 0, "first_break_id": None}
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
        assert len({r.prev_hash for r in rows}) == 3
        assert rows[0].prev_hash == GENESIS_HASH
        rows[1].detail = "tampered detail"
        db.commit()
        bad = verify_audit_chain(db)
        assert bad["ok"] is False and bad["first_break_id"] == rows[1].id
        # Restore detail, then tamper the IP: it must be covered by the canonical string.
        rows[1].detail = "detail-1"
        rows[1].client_ip = "10.0.0.99"
        db.commit()
        bad_ip = verify_audit_chain(db)
        assert bad_ip["ok"] is False and bad_ip["first_break_id"] == rows[1].id
    finally:
        db.close()


def test_legacy_null_prefix_is_accepted_and_verified_after_it(tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        db.add_all(
            [
                AuditLog(username="legacy", module="OLD", action="OLD_1"),
                AuditLog(username="legacy", module="OLD", action="OLD_2"),
            ]
        )
        db.commit()
        record_audit(db, "admin", "TEST", "NEW", detail="new")
        result = verify_audit_chain(db)
        assert result["ok"] is True and result["legacy_prefix"] == 2 and result["checked"] == 1
    finally:
        db.close()


def test_two_threads_each_write_ten_entries_without_duplicate_prev_hash(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'threads.db').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    errors = []

    def worker(tag):
        db = Session()
        try:
            for i in range(10):
                record_audit(db, f"user-{tag}", "TEST", "WRITE", target=f"{tag}-{i}", detail="concurrent")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=(tag,)) for tag in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    db = Session()
    try:
        rows = db.query(AuditLog).order_by(AuditLog.id).all()
        assert len(rows) == 20
        assert len({r.prev_hash for r in rows}) == 20
        result = verify_audit_chain(db)
        assert result["ok"] is True and result["checked"] == 20
        head = db.get(AuditChainHead, 1)
        assert head.last_hash == rows[-1].entry_hash and head.last_id == rows[-1].id
    finally:
        db.close()


def test_audit_verify_endpoint_is_admin_only():
    viewer = f"audit_viewer_{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=viewer,
                password_hash=hash_password("Pass1234!"),
                full_name="Viewer",
                role="viewer",
                email=f"{viewer}@bank.local",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        admin = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert admin.status_code == 200
        ah = {"Authorization": f"Bearer {admin.json()['access_token']}"}
        verify_resp = client.get("/api/v1/audit/verify", headers=ah)
        assert verify_resp.status_code == 200
        body = verify_resp.json()
        assert body["ok"] is True and set(body) == {"ok", "checked", "legacy_prefix", "first_break_id"}
        viewer_login = client.post("/api/v1/auth/login", json={"username": viewer, "password": "Pass1234!"})
        vh = {"Authorization": f"Bearer {viewer_login.json()['access_token']}"}
        assert client.get("/api/v1/audit/verify", headers=vh).status_code == 403


def test_purge_retention_keeps_hashed_chain_intact_and_removes_legacy_rows(monkeypatch, tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        state = {"now": datetime(2026, 1, 1)}
        monkeypatch.setattr(retention_service, "utc_now", lambda: state["now"])
        monkeypatch.setattr(settings, "AUDIT_RETENTION_DAYS", 180)
        for i in range(3):
            record_audit(db, "admin", "TEST", f"KEEP_{i}", detail=f"detail-{i}")
        legacy = AuditLog(
            username="legacy",
            module="OLD",
            action="OLD_UNHASHED",
            created_at=state["now"] - timedelta(days=365),
        )
        db.add(legacy)
        db.commit()
        state["now"] += timedelta(days=365)
        result = retention_service.purge_old_data(db)
        assert result["audit_logs"] == 1
        assert db.query(AuditLog).filter(AuditLog.action == "OLD_UNHASHED").count() == 0
        assert db.query(AuditLog).filter(AuditLog.entry_hash.isnot(None)).count() == 3
        verified = verify_audit_chain(db)
        assert verified == {"ok": True, "checked": 3, "legacy_prefix": 0, "first_break_id": None}
    finally:
        db.close()


def test_v2_canonical_is_unambiguous_for_pipe_characters_and_detects_tampering(tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        row = record_audit(
            db,
            "admin|ops",
            "TEST",
            "PIPE",
            target="team|prod|app",
            detail="left|middle||right",
            status="success",
        )
        assert audit_canonical(
            GENESIS_HASH,
            "admin|ops",
            "TEST",
            "PIPE",
            "team|prod|app",
            "left|middle||right",
            "127.0.0.1",
            "success",
            row.created_at,
            version=2,
        ).startswith("v2:")
        expected = hashlib.sha256(
            audit_canonical(
                GENESIS_HASH,
                "admin|ops",
                "TEST",
                "PIPE",
                "team|prod|app",
                "left|middle||right",
                "127.0.0.1",
                "success",
                row.created_at,
                version=2,
            ).encode("utf-8")
        ).hexdigest()
        assert row.entry_hash == expected
        assert verify_audit_chain(db)["ok"] is True
        row.target = "team|prod"
        row.detail = "app|left|middle||right"
        db.commit()
        broken = verify_audit_chain(db)
        assert broken["ok"] is False and broken["first_break_id"] == row.id
    finally:
        db.close()


def test_v1_legacy_pipe_hash_chain_remains_verifiable(tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        created_at = datetime(2025, 1, 2, 3, 4, 5)
        fields = ("legacy", "OLD", "WRITE", "target|with|pipes", "detail|with|pipes", "10.0.0.1", "success")
        first_hash = _audit_digest(GENESIS_HASH, *fields, created_at, version=1)
        second_hash = _audit_digest(first_hash, *fields, created_at, version=1)
        db.add_all(
            [
                AuditLog(
                    username=fields[0],
                    module=fields[1],
                    action=fields[2],
                    target=fields[3],
                    detail=fields[4],
                    client_ip=fields[5],
                    status=fields[6],
                    created_at=created_at,
                    prev_hash=GENESIS_HASH,
                    entry_hash=first_hash,
                ),
                AuditLog(
                    username=fields[0],
                    module=fields[1],
                    action=fields[2],
                    target=fields[3],
                    detail=fields[4],
                    client_ip=fields[5],
                    status=fields[6],
                    created_at=created_at,
                    prev_hash=first_hash,
                    entry_hash=second_hash,
                ),
            ]
        )
        db.commit()
        assert verify_audit_chain(db) == {"ok": True, "checked": 2, "legacy_prefix": 0, "first_break_id": None}
    finally:
        db.close()


def test_verify_streams_across_small_batches_and_detects_boundary_tamper(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'batches.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        for i in range(7):
            record_audit(db, "admin", "TEST", f"BATCH_{i}", detail=f"detail-{i}")
        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = verify_audit_chain(db, batch_size=2)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert result == {"ok": True, "checked": 7, "legacy_prefix": 0, "first_break_id": None}
        selects = [sql for sql in statements if "FROM audit_logs" in sql and "SELECT" in sql.upper()]
        assert len(selects) == 5
        assert all("LIMIT" in sql.upper() for sql in selects)

        rows = db.query(AuditLog).order_by(AuditLog.id.asc()).all()
        rows[4].detail = "tampered"
        db.commit()
        broken = verify_audit_chain(db, batch_size=2)
        assert broken["ok"] is False and broken["first_break_id"] == rows[4].id
    finally:
        db.close()
        engine.dispose()


def test_record_audit_commit_false_joins_caller_transaction(tmp_path):
    Session = _isolated(tmp_path)
    db = Session()
    try:
        entry = record_audit(db, "admin", "TEST", "DEFER", detail="uncommitted", commit=False)
        assert entry.id is not None
        assert db.query(AuditLog).filter(AuditLog.id == entry.id).count() == 1
        db.rollback()
        assert db.query(AuditLog).count() == 0
        assert db.get(AuditChainHead, 1) is None
        entry = record_audit(db, "admin", "TEST", "DEFER_OK", detail="committed by caller", commit=False)
        db.commit()
        assert verify_audit_chain(db)["ok"] is True
        assert db.query(AuditLog).filter(AuditLog.id == entry.id).count() == 1
    finally:
        db.close()
