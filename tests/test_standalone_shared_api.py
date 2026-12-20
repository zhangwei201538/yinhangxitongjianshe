"""Shared /api/v1/system/capabilities must be exposed by every standalone business subsystem app."""
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamMfaCredential, AamSession
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.dev_release_hub.main import app as dev_app
from backend.infra_ops.main import app as infra_app
from backend.obs_collab.main import app as obs_app
from backend.release_audit_hub.main import app as audit_app


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_business_subsystem_apps_expose_system_capabilities():
    for name, app_obj in (("aam", aam_app), ("dev", dev_app), ("audit", audit_app), ("infra", infra_app), ("obs", obs_app)):
        with TestClient(app_obj) as client:
            assert client.get("/api/v1/system/capabilities").status_code == 401, name
            headers = _login(client)
            resp = client.get("/api/v1/system/capabilities", headers=headers)
            assert resp.status_code == 200, f"{name}: {resp.text}"
            body = resp.json()
            for key in ("app_version", "registry_mode", "pipeline_live_enabled", "ai_audit", "executors"):
                assert key in body, f"{name}: missing {key}"
            assert body["executors"]["paas_or_batch_deploy"] == {
                "paas_rolling": "not_configured",
                "batch_ssh": "live",
            }


def test_aam_overview_data_source_states_and_mfa_counts(monkeypatch):
    # 0. Clean AAM sessions/audits/credentials so seed_aam_demo populates the 3 demo sessions &
    # 2 demo audits and earlier suites' TOTP enrollments do not leak into the enrollment count.
    db = SessionLocal()
    try:
        db.query(AamSession).delete()
        db.query(AamAuditLog).delete()
        db.query(AamMfaCredential).delete()
        db.commit()
    finally:
        db.close()

    # 1. Seeded demo only -> seeded_demo
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    with TestClient(aam_app) as client:
        headers = _login(client)
        # Clear console_login's live SSO session so only seeded_demo rows remain
        db = SessionLocal()
        try:
            db.query(AamSession).filter(AamSession.seeded_demo.is_(False)).delete()
            db.query(AamAuditLog).filter(AamAuditLog.seeded_demo.is_(False)).delete()
            db.commit()
        finally:
            db.close()
        ov = client.get("/api/v1/aam/overview", headers=headers)
        assert ov.status_code == 200
        body = ov.json()
        assert body["demo_seeded"] is True
        assert body["data_source"] == "seeded_demo"
        assert body["mfa_enrolled_users"] == 0
        assert body["mfa_unenrolled_users"] >= 1

        # 2. Add a live session -> mixed
        db = SessionLocal()
        try:
            now = utc_now()
            db.add(
                AamSession(
                    session_id="sess-ov-live",
                    subject="aam-admin",
                    username="admin",
                    display_name="Admin",
                    role="admin",
                    client_id="bank-aam-portal",
                    mfa_verified=False,
                    status="active",
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + timedelta(minutes=30),
                    seeded_demo=False,
                )
            )
            db.commit()
        finally:
            db.close()
        ov_mixed = client.get("/api/v1/aam/overview", headers=headers)
        assert ov_mixed.json()["data_source"] == "mixed"

        # 3. Purge demo -> live
        client.post("/api/v1/aam/maintenance/purge-demo", headers=headers, json={"confirm": True})
        ov_live = client.get("/api/v1/aam/overview", headers=headers)
        assert ov_live.json()["demo_seeded"] is False
        assert ov_live.json()["data_source"] == "live"
