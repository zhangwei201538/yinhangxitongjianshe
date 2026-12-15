from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.state_store import get_state_store, reset_state_store_for_tests
from backend.main import app


def _login(client: TestClient) -> dict:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_metrics_denied_without_configured_token(monkeypatch):
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 403

        monkeypatch.setattr(settings, "METRICS_TOKEN", "scrape-only-secret")
        assert client.get("/metrics").status_code == 401
        assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401

        ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-only-secret"})
        assert ok.status_code == 200
        assert "aether_node_cpu_usage_percent" in ok.text
        assert 'hostname="control-plane-local"' in ok.text

        # The SPA cannot attach headers to a new tab, so an authenticated UI token is also accepted.
        ui = client.get("/metrics", headers=_login(client))
        assert ui.status_code == 200
        assert "aether_node_up" in ui.text


def test_csp_and_hsts_headers():
    with TestClient(app) as client:
        plain = client.get("/health")
        csp = plain.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "connect-src 'self'" in csp
        assert "ws://testserver" in csp and "wss://testserver" in csp
        assert "unsafe-eval" not in csp
        assert "Strict-Transport-Security" not in plain.headers

        forwarded = client.get("/health", headers={"X-Forwarded-Proto": "https"})
        assert "max-age=31536000" in forwarded.headers.get("Strict-Transport-Security", "")

        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "https://cdn.jsdelivr.net" in docs.headers.get("Content-Security-Policy", "")


def test_state_store_memory_fallback_and_atomic_semantics(monkeypatch):
    # No Redis configured in tests: the fallback must still be correct for one process.
    monkeypatch.setattr(settings, "REDIS_URL", "")
    reset_state_store_for_tests()
    store = get_state_store()
    assert store.shared is False
    assert store.set_if_absent("unit:once", "1", 60) is True
    assert store.set_if_absent("unit:once", "1", 60) is False
    assert store.get("unit:once") == "1"
    assert store.delete("unit:once") is True

    assert store.increment_window("unit:rate", 60) == 1
    assert store.increment_window("unit:rate", 60) == 2
    assert store.window_count("unit:rate", 60) == 2
    store.reset_counter("unit:rate")
    assert store.window_count("unit:rate", 60) == 0

    # A broken Redis URL degrades to memory instead of failing startup.
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    reset_state_store_for_tests()
    assert get_state_store().shared is False


def test_api_process_does_not_start_collector_by_default(monkeypatch):
    monkeypatch.setattr(settings, "RUN_COLLECTOR", False)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert app.state.monitor_task is None


def test_explicit_collector_switch_starts_loop(monkeypatch):
    monkeypatch.setattr(settings, "RUN_COLLECTOR", True)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert app.state.monitor_task is not None
