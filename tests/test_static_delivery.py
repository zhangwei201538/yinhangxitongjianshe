"""Static asset delivery: gzip transport + content-hashed cache policy.

These tests run against the real built `frontend/dist` tree (the repository ships
the current Vite build), so they exercise the actual 1 MB ECharts chunk and the
real ETag/Last-Modified/304 path instead of synthetic fixtures.
"""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import FRONTEND_DIST, app

ASSETS_DIR = FRONTEND_DIST / "assets"
IMMUTABLE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"


def _largest_js_asset() -> Path:
    """Pick the biggest hashed bundle dynamically (hashes change every build)."""
    assets = sorted(ASSETS_DIR.glob("*.js"), key=lambda path: path.stat().st_size)
    assert assets, f"no built JS assets under {ASSETS_DIR}; run `npm run build` first"
    return assets[-1]


def _asset_url(asset: Path) -> str:
    return f"/static/assets/{asset.name}"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def admin_headers(client):
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_hashed_asset_is_gzip_encoded_and_immutable(client):
    asset = _largest_js_asset()
    response = client.get(_asset_url(asset), headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers.get("vary", "").lower()
    assert response.headers["cache-control"] == IMMUTABLE
    # httpx transparently decodes the gzip body: the restored bytes must match disk.
    assert response.content == asset.read_bytes()
    # The security-header middleware must keep working alongside compression.
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert "default-src 'self'" in response.headers.get("content-security-policy", "")


def test_identity_requests_stay_uncompressed(client):
    asset = _largest_js_asset()
    response = client.get(_asset_url(asset), headers={"Accept-Encoding": "identity"})

    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.content == asset.read_bytes()


def test_head_request_keeps_immutable_cache_header(client):
    asset = _largest_js_asset()
    response = client.head(_asset_url(asset), headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.content == b""


def test_conditional_request_returns_304_with_immutable_cache_header(client):
    asset = _largest_js_asset()
    url = _asset_url(asset)
    first = client.get(url, headers={"Accept-Encoding": "gzip"})
    etag = first.headers["etag"]
    assert etag

    second = client.get(url, headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
    assert second.status_code == 304
    assert second.content == b""
    assert second.headers["cache-control"] == IMMUTABLE


@pytest.mark.parametrize("path", ["/", "/dashboard", "/observability?asset_id=3"])
def test_spa_shell_revalidates_on_every_release(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["cache-control"] == NO_CACHE
    assert response.headers.get("content-type", "").startswith("text/html")
    assert 'id="app"' in response.text


@pytest.mark.parametrize("path", ["/static/index.html", "/favicon.ico"])
def test_unhashed_frontend_files_are_not_immutable(client, path):
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["cache-control"] == NO_CACHE


def test_small_responses_are_not_compressed(client):
    response = client.get("/health", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert "content-encoding" not in response.headers


def test_json_api_payload_round_trips_through_gzip(client, admin_headers):
    url = "/api/v1/cmdb/assets"
    plain = client.get(url, headers={**admin_headers, "Accept-Encoding": "identity"})
    gzipped = client.get(url, headers={**admin_headers, "Accept-Encoding": "gzip"})

    assert plain.status_code == gzipped.status_code == 200
    # Precondition: the payload must exceed the middleware threshold for this test to mean anything.
    assert len(plain.content) >= 1024
    assert gzipped.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in gzipped.headers.get("vary", "").lower()
    assert gzipped.content == plain.content


def test_missing_asset_is_not_immutable(client):
    response = client.get("/static/assets/does-not-exist.js", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 404
    assert "immutable" not in response.headers.get("cache-control", "")


def test_metrics_text_round_trips_through_gzip(client, monkeypatch):
    from backend.core.config import settings

    monkeypatch.setattr(settings, "METRICS_TOKEN", "pytest-metrics-token")
    headers = {"Authorization": "Bearer pytest-metrics-token"}
    plain = client.get("/metrics", headers={**headers, "Accept-Encoding": "identity"})
    gzipped = client.get("/metrics", headers={**headers, "Accept-Encoding": "gzip"})

    assert plain.status_code == gzipped.status_code == 200
    assert len(plain.content) >= 1024
    assert gzipped.headers["content-encoding"] == "gzip"
    assert gzipped.content == plain.content


def test_audit_csv_export_round_trips_through_gzip(client, admin_headers):
    url = "/api/v1/audit/export"
    plain = client.get(url, headers={**admin_headers, "Accept-Encoding": "identity"})
    gzipped = client.get(url, headers={**admin_headers, "Accept-Encoding": "gzip"})

    assert plain.status_code == gzipped.status_code == 200
    assert plain.headers.get("content-type", "").startswith("text/csv")
    assert gzipped.headers["content-encoding"] == "gzip"
    # Streaming compression must not alter a single byte (BOM + CSRF-safe CSV included).
    assert gzipped.content == plain.content
    assert gzipped.content.startswith("\ufeff".encode("utf-8"))
    assert b"Username" in plain.content
