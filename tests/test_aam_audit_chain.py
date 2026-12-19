"""Regression tests for AAM audit hash-chain verifier (A-1)."""
from __future__ import annotations

import subprocess
import sys

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog
from backend.aam_portal.service import record_aam_audit, verify_aam_audit_chain
from backend.core.database import SessionLocal


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_aam_audit_chain_verify_and_tamper_detection():
    with TestClient(aam_app) as client:
        headers = _admin_headers(client)
        db = SessionLocal()
        try:
            db.query(AamAuditLog).delete()
            db.commit()
            r1 = record_aam_audit(db, "EVT_1", "alice", detail="first")
            r2 = record_aam_audit(db, "EVT_2", "bob", detail="second")
            r3 = record_aam_audit(db, "EVT_3", "carol", detail="third")
            db.commit()
            row2_id = r2.id
            assert r1.id < r2.id < r3.id
            assert verify_aam_audit_chain(db) == {"ok": True, "checked": 3, "first_break_id": None}
        finally:
            db.close()

        ok_api = client.get("/api/v1/aam/audit/verify", headers=headers)
        assert ok_api.status_code == 200
        assert ok_api.json() == {"ok": True, "checked": 3, "first_break_id": None}

        # Tamper row 2 detail and always restore a clean table so later tests
        # in the shared session DB do not inherit a broken audit chain.
        try:
            db = SessionLocal()
            try:
                row2 = db.query(AamAuditLog).filter(AamAuditLog.id == row2_id).first()
                assert row2 is not None
                row2.detail = "tampered"
                db.commit()
                broken = verify_aam_audit_chain(db)
                assert broken == {"ok": False, "checked": 2, "first_break_id": row2_id}
            finally:
                db.close()

            bad_api = client.get("/api/v1/aam/audit/verify", headers=headers)
            assert bad_api.status_code == 200
            assert bad_api.json() == {"ok": False, "checked": 2, "first_break_id": row2_id}

            proc = subprocess.run(
                [sys.executable, "-m", "backend.scripts.verify_aam_audit_chain"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 1
        finally:
            db = SessionLocal()
            try:
                db.query(AamAuditLog).delete()
                db.commit()
            finally:
                db.close()
