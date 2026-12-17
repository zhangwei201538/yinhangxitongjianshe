"""Shared /api/v1/system/capabilities must be exposed by every standalone business subsystem app."""
from fastapi.testclient import TestClient

from backend.dev_release_hub.main import app as dev_app
from backend.infra_ops.main import app as infra_app
from backend.obs_collab.main import app as obs_app
from backend.release_audit_hub.main import app as audit_app


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_business_subsystem_apps_expose_system_capabilities():
    for name, app_obj in (("dev", dev_app), ("audit", audit_app), ("infra", infra_app), ("obs", obs_app)):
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
