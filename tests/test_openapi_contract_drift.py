"""D-26: prevent breaking drift from docs/handoff/api-contract.md and key response schemas."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app


def test_documented_http_routes_and_methods_exist_in_openapi():
    contract_path = Path(__file__).resolve().parent.parent / "docs" / "handoff" / "api-contract.md"
    text = contract_path.read_text(encoding="utf-8")
    documented = re.findall(r"^### `(GET|POST|PUT|PATCH|DELETE) (/api/v1/[^`]+)`", text, re.MULTILINE)
    assert len(documented) >= 7
    spec = app.openapi()
    paths = spec["paths"]
    for method, path in documented:
        assert path in paths, f"contract route removed from OpenAPI: {method} {path}"
        assert method.lower() in paths[path], f"contract method removed: {method} {path}"
        operation = paths[path][method.lower()]
        assert operation.get("responses"), f"contract operation has no response schema: {method} {path}"
        placeholders = set(re.findall(r"\{([^}]+)\}", path))
        declared = {
            item.get("name")
            for item in operation.get("parameters", [])
            if item.get("in") == "path"
        }
        assert placeholders <= declared, (method, path, placeholders, declared)


def test_system_capabilities_response_keeps_contract_keys_and_types():
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.get("/api/v1/system/capabilities", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        for key in ("app_version", "registry_mode", "pipeline_live_enabled", "ai_audit", "executors"):
            assert key in body, f"capabilities contract missing key {key}"
        assert isinstance(body["app_version"], str) and body["app_version"]
        assert body["registry_mode"] in {"simulation", "harbor"}
        assert isinstance(body["pipeline_live_enabled"], bool)
        assert isinstance(body["ai_audit"], dict) and "llm_mode" in body["ai_audit"]
        assert "block_on_fail" in body["ai_audit"]
        executors = body["executors"]
        assert isinstance(executors, dict)
        for key in (
            "git_build",
            "push_dev_image",
            "ai_doc_audit",
            "promote_image",
            "qa_verify_and_freeze",
            "ops_approval",
            "paas_or_batch_deploy",
            "publish_announcement",
        ):
            assert key in executors, f"executor capability missing {key}"
        assert isinstance(executors["paas_or_batch_deploy"], dict)
        assert set(executors["paas_or_batch_deploy"]) >= {"paas_rolling", "batch_ssh"}


def test_validation_errors_keep_detail_envelope_and_new_domains_are_documented():
    with TestClient(app) as client:
        invalid = client.post(
            "/api/v1/auth/login",
            headers={"X-Correlation-ID": "contract-validation-check"},
            json={"username": "admin"},
        )
        assert invalid.status_code == 422
        assert "detail" in invalid.json() and isinstance(invalid.json()["detail"], list)
        assert invalid.headers.get("X-Correlation-ID") == "contract-validation-check"

    paths = app.openapi()["paths"]
    expected = {
        "/api/v1/itsm/inbox": {"get"},
        "/api/v1/pam/grants": {"get", "post"},
        "/api/v1/qa/gates/evaluate": {"get"},
        "/api/v1/directory/status": {"get"},
        "/api/v1/cmdb/impact": {"get"},
        "/api/v1/compliance/bundles": {"get", "post"},
        "/api/v1/metrics/executive": {"get"},
        "/api/v1/metrics/release-journey": {"get"},
    }
    for path, methods in expected.items():
        assert path in paths, f"new domain endpoint absent from OpenAPI: {path}"
        assert methods <= set(paths[path]), (path, methods, set(paths[path]))
        for method in methods:
            assert paths[path][method].get("responses")
