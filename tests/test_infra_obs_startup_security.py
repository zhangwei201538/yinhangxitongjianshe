"""DSH-2: standalone infra/obs startup security gates, docs gating and JSON safety."""
from __future__ import annotations

import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.infra_ops.main import create_infra_app
from backend.obs_collab import main as obs_main
from backend.obs_collab.main import create_obs_collab_app

FACTORIES = [
    pytest.param(create_infra_app, id="infra"),
    pytest.param(create_obs_collab_app, id="obs"),
]


@pytest.mark.parametrize("factory", FACTORIES)
@pytest.mark.parametrize("case", ["missing_keys", "weak_admin_password"])
def test_production_startup_rejects_missing_keys_or_weak_admin(factory, case, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    if case == "missing_keys":
        monkeypatch.setattr(settings, "SECRET_KEY", "")
        monkeypatch.setattr(settings, "DATA_KEY", "")
        monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")
    else:
        monkeypatch.setattr(settings, "SECRET_KEY", "S" * 40)
        monkeypatch.setattr(settings, "DATA_KEY", "D" * 40)
        monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "admin123")
    with pytest.raises(RuntimeError, match="启动被拒绝"):
        with TestClient(factory(frontend_dist=tmp_path)):
            pass


@pytest.mark.parametrize("factory", FACTORIES)
def test_non_production_docs_disabled_returns_404(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "DOCS_ENABLED", False)
    with TestClient(factory(frontend_dist=tmp_path)) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/health").status_code == 200


NAN_CASES = [
    pytest.param(
        create_infra_app,
        "/api/v1/infra/hosts",
        '{"cluster_id": NaN, "hostname": "nan-host", "ip": "10.0.0.1"}',
        id="infra",
    ),
    pytest.param(
        create_obs_collab_app,
        "/api/v1/obs/rules",
        '{"name": "nan-rule", "metric": "cpu", "threshold": 1, "duration_seconds": NaN}',
        id="obs",
    ),
]


@pytest.mark.parametrize(("factory", "path", "body"), NAN_CASES)
def test_nan_json_validation_returns_422_without_crashing(factory, path, body, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "DOCS_ENABLED", False)
    with TestClient(factory(frontend_dist=tmp_path)) as client:
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200
        headers = {
            "Authorization": f"Bearer {login.json()['access_token']}",
            "Content-Type": "application/json",
        }
        response = client.post(path, content=body, headers=headers)
        assert response.status_code == 422, response.text
        detail = response.json()["detail"]
        assert any("nan" in repr(item).lower() for item in detail)
        assert client.get("/health").status_code == 200


def test_obs_log_relay_starts_with_shared_state_and_is_cancelled(monkeypatch, tmp_path):
    started = threading.Event()
    stopped = threading.Event()

    async def fake_relay():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(obs_main, "state_backend_is_shared", lambda: True)
    monkeypatch.setattr(obs_main, "log_relay_loop", fake_relay)
    app = create_obs_collab_app(frontend_dist=tmp_path)
    with TestClient(app):
        assert started.wait(2)
        assert app.state.log_relay_task is not None
    assert stopped.wait(2)


def test_obs_log_relay_not_started_with_process_local_state(monkeypatch, tmp_path):
    monkeypatch.setattr(obs_main, "state_backend_is_shared", lambda: False)
    app = create_obs_collab_app(frontend_dist=tmp_path)
    with TestClient(app):
        assert app.state.log_relay_task is None
