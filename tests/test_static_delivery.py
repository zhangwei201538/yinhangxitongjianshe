"""Static asset delivery invariants for the 3 Antigravity standalone subsystem apps."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.core.spa_static import resolve_frontend_dist
from backend.dev_release_hub.main import app as dev_release_app
from backend.release_audit_hub.main import app as release_audit_app

IMMUTABLE = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache"

SUBSYSTEM_APPS = [
    pytest.param("aam", aam_app, id="aam"),
    pytest.param("dev-release", dev_release_app, id="dev-release"),
    pytest.param("release-audit", release_audit_app, id="release-audit"),
]


def _require_dist(app_name: str) -> Path:
    dist = resolve_frontend_dist(app_name)
    if not dist.is_dir() or not (dist / "index.html").is_file():
        pytest.fail(
            f"{dist} 不存在；请先执行 `cd frontend && npm ci && npm run build` 生成各子系统前端构建产物"
        )
    return dist


def _largest_js_asset(app_name: str) -> Path:
    assets_dir = _require_dist(app_name) / "assets"
    assets = sorted(assets_dir.glob("*.js"), key=lambda path: path.stat().st_size)
    assert assets, f"no built JS assets under {assets_dir}; run `cd frontend && npm run build` first"
    return assets[-1]


def _asset_url(asset: Path) -> str:
    return f"/static/assets/{asset.name}"


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_hashed_asset_is_gzip_encoded_and_immutable(app_name: str, app):
    asset = _largest_js_asset(app_name)
    with TestClient(app) as client:
        response = client.get(_asset_url(asset), headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers.get("vary", "").lower()
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.content == asset.read_bytes()
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert "default-src 'self'" in response.headers.get("content-security-policy", "")


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_identity_requests_stay_uncompressed(app_name: str, app):
    asset = _largest_js_asset(app_name)
    with TestClient(app) as client:
        response = client.get(_asset_url(asset), headers={"Accept-Encoding": "identity"})

    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert response.headers["cache-control"] == IMMUTABLE
    assert response.content == asset.read_bytes()


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_head_and_conditional_304_keep_immutable_cache_header(app_name: str, app):
    asset = _largest_js_asset(app_name)
    url = _asset_url(asset)
    with TestClient(app) as client:
        head_resp = client.head(url, headers={"Accept-Encoding": "gzip"})
        assert head_resp.status_code == 200
        assert head_resp.headers["cache-control"] == IMMUTABLE
        assert head_resp.content == b""

        first = client.get(url, headers={"Accept-Encoding": "gzip"})
        etag = first.headers["etag"]
        assert etag
        second = client.get(url, headers={"Accept-Encoding": "gzip", "If-None-Match": etag})
        assert second.status_code == 304
        assert second.content == b""
        assert second.headers["cache-control"] == IMMUTABLE


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_spa_shell_and_unhashed_files_revalidate(app_name: str, app):
    _require_dist(app_name)
    with TestClient(app) as client:
        for path in ("/", "/apps", "/some-spa-route?tab=overview"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["cache-control"] == NO_CACHE
            assert response.headers.get("content-type", "").startswith("text/html")
            assert 'id="app"' in response.text

        static_index = client.get("/static/index.html")
        assert static_index.status_code == 200
        assert static_index.headers["cache-control"] == NO_CACHE


@pytest.mark.parametrize("app_name,app", SUBSYSTEM_APPS)
def test_small_responses_missing_assets_and_excluded_prefixes(app_name: str, app):
    _require_dist(app_name)
    with TestClient(app) as client:
        health = client.get("/health", headers={"Accept-Encoding": "gzip"})
        assert health.status_code == 200
        assert "content-encoding" not in health.headers

        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"

        missing = client.get("/static/assets/does-not-exist.js", headers={"Accept-Encoding": "gzip"})
        assert missing.status_code == 404
        assert "immutable" not in missing.headers.get("cache-control", "")

        for excluded in ("/api/v1/does-not-exist", "/ws/does-not-exist", "/oauth/does-not-exist"):
            resp = client.get(excluded)
            assert resp.status_code == 404


def test_missing_build_page_returns_503():
    from backend.core.spa_static import _missing_build_page

    resp = _missing_build_page("aam")
    assert resp.status_code == 503
    assert "aam" in resp.body.decode("utf-8")


def test_readiness_check_failure_returns_json_503(monkeypatch):
    import backend.core.database as database_mod

    class _BrokenSession:
        def execute(self, _sql):
            raise RuntimeError("db down")

        def close(self):
            pass

    with TestClient(aam_app) as client:
        # Patch after lifespan completes so startup uses the real session factory.
        monkeypatch.setattr(database_mod, "SessionLocal", lambda: _BrokenSession())
        resp = client.get("/health/ready")
    assert resp.status_code == 503
    payload = resp.json()
    assert payload["status"] == "not_ready"
    assert payload["database"] == "unavailable"
    assert payload["components"]["database"]["status"] == "unavailable"
    assert "error" not in payload
