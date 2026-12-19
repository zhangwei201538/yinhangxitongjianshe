"""D-27/D-28: ITSM, QA and metrics routes are mounted on every owning subsystem."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend import main as monolith_main
from backend.dev_release_hub import main as dev_main
from backend.infra_ops.main import create_infra_app
from backend.obs_collab.main import create_obs_collab_app
from backend.release_audit_hub import main as audit_main


def _login(client: TestClient) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


ROUTE_CASES = [
    pytest.param(
        lambda _tmp: dev_main.app,
        ["/api/v1/qa/gates", "/api/v1/qa/environments", "/api/v1/itsm/inbox", "/api/v1/metrics/executive"],
        id="dev",
    ),
    pytest.param(
        lambda _tmp: audit_main.app,
        [
            "/api/v1/itsm/changes",
            "/api/v1/itsm/incidents",
            "/api/v1/itsm/inbox",
            "/api/v1/qa/gates",
            "/api/v1/qa/environments",
            "/api/v1/metrics/executive",
        ],
        id="audit",
    ),
    pytest.param(
        lambda tmp: create_obs_collab_app(frontend_dist=tmp),
        ["/api/v1/itsm/inbox", "/api/v1/metrics/executive"],
        id="obs",
    ),
    pytest.param(
        lambda tmp: create_infra_app(frontend_dist=tmp),
        ["/api/v1/itsm/inbox", "/api/v1/qa/gates", "/api/v1/metrics/executive"],
        id="infra",
    ),
    pytest.param(
        lambda _tmp: monolith_main.app,
        [
            "/api/v1/itsm/changes",
            "/api/v1/itsm/inbox",
            "/api/v1/qa/gates",
            "/api/v1/metrics/executive",
        ],
        id="monolith",
    ),
]


@pytest.mark.parametrize(("factory", "paths"), ROUTE_CASES)
def test_itsm_qa_and_metrics_routes_are_mounted_and_authenticated(factory, paths, tmp_path):
    app_obj = factory(tmp_path)
    openapi_paths = app_obj.openapi()["paths"]
    for path in paths:
        assert path in openapi_paths, f"{path} missing from OpenAPI"
        assert "get" in openapi_paths[path], f"GET {path} missing from OpenAPI"
    with TestClient(app_obj) as client:
        headers = _login(client)
        for path in paths:
            anonymous = client.get(path)
            assert anonymous.status_code == 401, (path, anonymous.status_code, anonymous.text)
            authorized = client.get(path, headers=headers)
            assert authorized.status_code == 200, (path, authorized.status_code, authorized.text)
