from fastapi.testclient import TestClient

from backend.main import app


def test_history_mode_deep_links_serve_spa():
    with TestClient(app) as client:
        for path in ("/dashboard", "/observability?asset_id=3", "/alerts", "/users"):
            response = client.get(path)
            assert response.status_code == 200, path
            assert response.headers.get("content-type", "").startswith("text/html")
            assert 'id="app"' in response.text or "前端尚未构建" in response.text


def test_spa_fallback_does_not_swallow_api_or_operational_routes():
    with TestClient(app) as client:
        assert client.get("/api/v1/definitely-not-a-route").status_code == 404
        assert client.get("/health").status_code == 200
        assert client.get("/health/ready").status_code == 200
        # /metrics is closed by default but must not fall through to index.html.
        assert client.get("/metrics").status_code == 403
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200
