"""Startup security gates, interrupted pipeline recovery, and NaN-safe 422 handling
for the 3 Antigravity standalone subsystem apps (AG-1)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.core.config import settings
from backend.core.database import SessionLocal, init_db
from backend.dev_release_hub.main import app as dev_release_app
from backend.models.bank_platform import Application, PipelineRun, VisualPipeline
from backend.release_audit_hub.main import app as release_audit_app

SUBSYSTEM_APPS = [
    pytest.param("aam", aam_app, id="aam"),
    pytest.param("dev-release", dev_release_app, id="dev-release"),
    pytest.param("release-audit", release_audit_app, id="release-audit"),
]


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_production_rejects_weak_secret_key(monkeypatch, app_name: str, app):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "dev-secret-change-me")
    monkeypatch.setattr(settings, "SEED_DEMO", False)

    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_production_rejects_missing_aam_client_secret_when_required(monkeypatch, app_name: str, app):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", "S" * 48)
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://ops.example.com"])
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "AAM_REQUIRED", True)
    monkeypatch.setattr(settings, "AAM_CLIENT_ID", "bank-client")
    monkeypatch.setattr(settings, "AAM_CLIENT_SECRET", "")
    monkeypatch.setattr(settings, "AAM_REDIRECT_URI", "https://ops.example.com/api/v1/auth/aam/callback")
    monkeypatch.setattr(settings, "AAM_ISSUER", "https://aam.example.com")

    with pytest.raises(RuntimeError):
        with TestClient(app):
            pass


def test_dev_release_startup_marks_interrupted_running_pipeline_as_failed():
    init_db()
    db = SessionLocal()
    try:
        app_row = db.query(Application).filter(Application.code == "ag1-test-app").first()
        if app_row is None:
            app_row = Application(code="ag1-test-app", name="AG1 Test App")
            db.add(app_row)
            db.flush()
        pipeline = db.query(VisualPipeline).filter(VisualPipeline.name == "ag1-interrupted-test").first()
        if pipeline is None:
            pipeline = VisualPipeline(app_id=app_row.id, name="ag1-interrupted-test", stages_json="[]")
            db.add(pipeline)
            db.flush()
        run = PipelineRun(
            pipeline_id=pipeline.id,
            app_id=app_row.id,
            version_ref="v1.0.0-ag1",
            status="running",
        )
        db.add(run)
        db.commit()
        run_id = run.id
    finally:
        db.close()

    with TestClient(dev_release_app):
        pass

    db = SessionLocal()
    try:
        refreshed = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        assert refreshed is not None
        assert refreshed.status == "failed"
    finally:
        db.close()


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_nan_json_input_returns_422_without_crashing(app_name: str, app):
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/login",
            content=b'{"username": NaN, "password": "x"}',
            headers={"Content-Type": "application/json"},
        )
    assert resp.status_code == 422
    assert "detail" in resp.json()
