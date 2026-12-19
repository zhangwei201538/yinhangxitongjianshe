"""A-19 regression: AAM portal mounts /api/v1/itsm routes (providing /itsm/inbox)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from backend.aam_portal.main import app


def test_aam_openapi_exposes_itsm_inbox():
    paths = app.openapi().get("paths", {})
    assert "/api/v1/itsm/inbox" in paths


def test_aam_itsm_inbox_requires_auth_not_404():
    with TestClient(app) as client:
        resp = client.get("/api/v1/itsm/inbox")
        assert resp.status_code == 401, resp.text


def test_aam_itsm_inbox_returns_envelope_for_admin():
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        resp = client.get("/api/v1/itsm/inbox", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        for key in ("generated_at", "user", "counts", "items"):
            assert key in body
        assert body["user"] == "admin"
        assert isinstance(body["items"], list)
        counts = body["counts"]
        assert "total" in counts
        if "dual_control" in counts:
            assert isinstance(counts["dual_control"], int)
