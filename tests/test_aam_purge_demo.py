"""Regression tests for AAM demo data purge endpoint (A-4)."""
from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamOidcClient, AamSession
from backend.aam_portal.service import record_aam_audit
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now


def _admin_headers(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_purge_demo_dry_run_and_confirm_preserves_live_rows_and_clients(monkeypatch):
    db = SessionLocal()
    try:
        db.query(AamSession).delete()
        db.query(AamAuditLog).delete()
        db.query(AamOidcClient).delete()
        db.commit()
    finally:
        db.close()

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "SEED_DEMO", True)

    with TestClient(aam_app) as client:
        headers = _admin_headers(client)

        # Add a live session and a live audit entry
        db = SessionLocal()
        try:
            now = utc_now()
            db.add(
                AamSession(
                    session_id="sess-live-keep",
                    subject="aam-admin",
                    username="admin",
                    display_name="Admin",
                    role="admin",
                    client_id="bank-dev-release-hub",
                    mfa_verified=False,
                    status="active",
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + timedelta(minutes=30),
                    seeded_demo=False,
                )
            )
            record_aam_audit(db, "LIVE_EVENT", "admin", detail="keep me", seeded_demo=False)
            db.commit()
        finally:
            db.close()

        # Dry run
        dry = client.post("/api/v1/aam/maintenance/purge-demo", headers=headers, json={"confirm": False})
        assert dry.status_code == 200
        dry_body = dry.json()
        assert dry_body["dry_run"] is True
        assert dry_body["sessions_to_delete"] == 3
        assert dry_body["audits_to_delete"] == 2
        assert dry_body["deleted_sessions"] == 0
        assert dry_body["deleted_audits"] == 0

        # Confirm purge
        real = client.post("/api/v1/aam/maintenance/purge-demo", headers=headers, json={"confirm": True})
        assert real.status_code == 200
        real_body = real.json()
        assert real_body["dry_run"] is False
        assert real_body["deleted_sessions"] == 3
        assert real_body["deleted_audits"] == 2

    db = SessionLocal()
    try:
        # Live session & live audit preserved, clients untouched
        assert db.query(AamOidcClient).count() == 4
        assert db.query(AamSession).filter(AamSession.session_id == "sess-live-keep").count() == 1
        assert db.query(AamSession).filter(AamSession.seeded_demo.is_(True)).count() == 0
        assert db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(True)).count() == 0
        assert db.query(AamAuditLog).filter(AamAuditLog.event_type == "AAM_DEMO_PURGED").count() == 1
    finally:
        db.close()
