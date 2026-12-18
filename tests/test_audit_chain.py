"""D-6: tamper-evident audit hash chain, concurrency and admin verify endpoint."""

import threading
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.database import Base, SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditChainHead, AuditLog, User
from backend.services.audit_service import GENESIS_HASH, record_audit, verify_audit_chain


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
