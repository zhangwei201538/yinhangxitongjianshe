"""API docs gating tests for Antigravity standalone subsystem entrypoints (A-2)."""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal import main as aam_main
from backend.core.config import settings
from backend.dev_release_hub import main as dev_main
from backend.release_audit_hub import main as audit_main

MODULES = [
    pytest.param(aam_main, id="aam"),
    pytest.param(dev_main, id="dev-release"),
    pytest.param(audit_main, id="release-audit"),
]


@pytest.mark.parametrize("mod", MODULES)
def test_api_docs_disabled_in_production(mod, monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DOCS_ENABLED", True)
    reloaded = importlib.reload(mod)
    try:
        with TestClient(reloaded.app) as client:
            for path in ("/docs", "/redoc", "/openapi.json"):
                resp = client.get(path)
                assert resp.status_code == 404, f"{path} returned {resp.status_code}"
            assert client.get("/health").status_code == 200
            assert client.get("/health/ready").status_code == 200
    finally:
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        importlib.reload(mod)


@pytest.mark.parametrize("mod", MODULES)
def test_api_docs_enabled_in_development(mod, monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "DOCS_ENABLED", True)
    reloaded = importlib.reload(mod)
    with TestClient(reloaded.app) as client:
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200
