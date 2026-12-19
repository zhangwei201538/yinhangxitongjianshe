"""D-16: component-aware readiness probe and loopback syslog default."""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.core import spa_static
from backend.core.config import Settings, settings
from backend.infra_ops.main import create_infra_app
from backend.obs_collab.main import create_obs_collab_app


def test_readiness_without_redis_reports_components_and_stays_ready(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", "")
    response = spa_static.readiness_response("svc-a")
    assert response.status_code == 200
    payload = response.json() if hasattr(response, "json") else None
    if payload is None:
        import json

        payload = json.loads(response.body)
    assert payload["status"] == "ready"
    assert payload["service"] == "svc-a"
    assert payload["database"] == "ok"
    assert payload["redis"] == "not_configured"
    assert payload["components"]["database"]["status"] == "ok"
    assert payload["components"]["redis"]["status"] == "not_configured"


def test_readiness_pings_configured_redis_and_fails_closed_without_secrets(monkeypatch):
    secret_url = "redis://:super-secret-password@10.20.30.40:6399/2"
    monkeypatch.setattr(settings, "REDIS_URL", secret_url)
    seen = {}

    def ping_ok(url=None, *, timeout=0.0):
        seen["url"] = url
        seen["timeout"] = timeout
        return True

    monkeypatch.setattr(spa_static, "_redis_ping", ping_ok)
    response = spa_static.readiness_response("svc-b")
    assert response.status_code == 200
    assert seen["url"] == secret_url
    assert 0 < seen["timeout"] <= 1.0

    monkeypatch.setattr(spa_static, "_redis_ping", lambda url=None, *, timeout=0.0: False)
    failed = spa_static.readiness_response("svc-b")
    assert failed.status_code == 503
    text = failed.body.decode("utf-8")
    assert "not_ready" in text and "unavailable" in text
    assert "super-secret-password" not in text and "10.20.30.40" not in text
    assert "Traceback" not in text


def test_readiness_database_failure_returns_503_without_exception_text(monkeypatch):
    class BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise RuntimeError("postgresql://bank:do-not-leak@db.internal/prod")

        def close(self):
            return None

    monkeypatch.setattr("backend.core.database.SessionLocal", lambda: BrokenSession())
    monkeypatch.setattr(settings, "REDIS_URL", "")
    response = spa_static.readiness_response("svc-c")
    assert response.status_code == 503
    text = response.body.decode("utf-8")
    assert '"database":"unavailable"' in text or '"database": "unavailable"' in text
    assert "do-not-leak" not in text and "db.internal" not in text
    assert "RuntimeError" not in text


def test_syslog_bind_defaults_to_loopback_and_wildcard_without_cidrs_warns(monkeypatch):
    monkeypatch.delenv("OPS_SYSLOG_BIND", raising=False)
    fresh = Settings()
    assert fresh.SYSLOG_BIND == "127.0.0.1"

    monkeypatch.setattr(settings, "SYSLOG_BIND", "0.0.0.0")
    monkeypatch.setattr(settings, "SYSLOG_ALLOWED_CIDRS", [])
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    warnings = settings.insecure_defaults()
    assert any("OPS_SYSLOG_BIND" in item and "OPS_SYSLOG_ALLOWED_CIDRS" in item for item in warnings)

    monkeypatch.setattr(settings, "SYSLOG_ALLOWED_CIDRS", ["10.0.0.0/8"])
    assert not any("OPS_SYSLOG_ALLOWED_CIDRS" in item for item in settings.insecure_defaults())

    monkeypatch.setattr(settings, "SYSLOG_BIND", "127.0.0.1")
    monkeypatch.setattr(settings, "SYSLOG_ALLOWED_CIDRS", [])
    assert not any("OPS_SYSLOG_BIND" in item for item in settings.insecure_defaults())


def test_infra_and_obs_ready_routes_return_component_status(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REDIS_URL", "")
    for factory, service in (
        (create_infra_app, "bank-infra-ops"),
        (create_obs_collab_app, "bank-observability-collab"),
    ):
        with TestClient(factory(frontend_dist=tmp_path / "not-built")) as client:
            resp = client.get("/health/ready")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "ready" and body["service"] == service
        assert body["components"]["database"]["status"] == "ok"
        assert body["components"]["redis"]["status"] == "not_configured"
        assert "redis://" not in resp.text and "password" not in resp.text.lower()
