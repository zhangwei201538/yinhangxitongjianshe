"""Integration tests for the merged release-audit module."""
import uuid

from fastapi.testclient import TestClient

from backend.main import app


def _login(client: TestClient, username: str, password: str) -> str:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _admin_headers(client: TestClient) -> dict:
    return {"Authorization": f"Bearer {_login(client, 'admin', 'admin123')}"}


def _make_user(client: TestClient, admin_headers: dict, role: str) -> tuple[str, dict]:
    username = f"rel_{role}_{uuid.uuid4().hex[:8]}"
    password = "Str0ng-pass1"
    response = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={"username": username, "password": password, "role": role},
    )
    assert response.status_code == 200, response.text
    return username, {"Authorization": f"Bearer {_login(client, username, password)}"}


def test_release_endpoints_require_unified_login():
    with TestClient(app) as client:
        assert client.get("/api/v1/release-audit/summary").status_code == 401
        assert client.get("/api/v1/release-audit/assets").status_code == 401
        assert client.post("/api/v1/release-audit/audit", json={"service_name": "x"}).status_code == 401
        assert client.get("/api/v1/release-audit/settings").status_code == 401


def test_release_asset_pipeline_knowledge_and_audit_flow():
    suffix = uuid.uuid4().hex[:8]
    service = f"release-svc-{suffix}"
    with TestClient(app) as client:
        headers = _admin_headers(client)
        metadata = client.get("/api/v1/release-audit/summary", headers=headers)
        assert metadata.status_code == 200
        assert set(metadata.json()) == {"assets", "pipelines", "knowledge", "audits"}

        created = client.post(
            "/api/v1/release-audit/assets",
            headers=headers,
            json={
                "category": "cmc_etcd",
                "service_name": service,
                "item_key": "some.key",
                "item_value": "value",
                "status": "healthy",
            },
        )
        assert created.status_code == 200, created.text
        asset = created.json()["item"]
        assert asset["service_name"] == service
        duplicate = client.post(
            "/api/v1/release-audit/assets",
            headers=headers,
            json={
                "category": "cmc_etcd",
                "service_name": service,
                "item_key": "other.key",
                "item_value": "other",
            },
        )
        assert duplicate.status_code == 200
        conflict = client.post(
            "/api/v1/release-audit/assets",
            headers=headers,
            json={
                "id": asset["id"],
                "category": "cmc_etcd",
                "service_name": service,
                "item_key": "other.key",
                "item_value": "value",
            },
        )
        assert conflict.status_code == 409
        updated = client.post(
            "/api/v1/release-audit/assets",
            headers=headers,
            json={
                "id": asset["id"],
                "category": "cmc_etcd",
                "service_name": service,
                "item_key": "renamed.key",
                "item_value": "value",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["item"]["item_key"] == "renamed.key"

        pipeline = client.post(
            "/api/v1/release-audit/pipelines",
            headers=headers,
            json={
                "branch": "release/test",
                "author": "pytest",
                "service_name": service,
                "commit_msg": "test pipeline",
                "git_diff": "- some: 1\n+ some: 2",
            },
        )
        assert pipeline.status_code == 200, pipeline.text
        pipeline_id = pipeline.json()["item"]["id"]
        pipelines = client.get("/api/v1/release-audit/pipelines", headers=headers)
        assert any(item["id"] == pipeline_id for item in pipelines.json()["items"])

        docs = "- `renamed.key`: `value`\n- `other.key`: `other`"
        run = client.post(
            "/api/v1/release-audit/audit",
            headers=headers,
            json={
                "service_name": service,
                "pipeline_id": pipeline_id,
                "deploy_doc": docs,
                "param_doc": docs,
            },
        )
        assert run.status_code == 200, run.text
        payload = run.json()["run"]
        assert payload["verdict"] == "PASS", payload
        assert payload["pipeline_id"] == pipeline_id
        assert payload["created_by"] == "admin"
        assert payload["report_md"].startswith("# 发布前 AI 审核")

        history = client.get("/api/v1/release-audit/audits", headers=headers)
        assert history.status_code == 200
        assert history.json()["total"] >= 1
        run_id = payload["id"]
        detail = client.get(f"/api/v1/release-audit/audits/{run_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["run"]["id"] == run_id
        assert client.get("/api/v1/release-audit/audits/99999999", headers=headers).status_code == 404

        knowledge = client.post(
            "/api/v1/release-audit/knowledge",
            headers=headers,
            json={
                "title": f"release-rule-{suffix}",
                "category": "测试规范",
                "content": "Kafka 分区与副本检查，release-rule 测试条目。",
            },
        )
        assert knowledge.status_code == 200, knowledge.text
        doc_id = knowledge.json()["item"]["id"]
        search = client.get("/api/v1/release-audit/rag/search", headers=headers, params={"q": "Kafka 分区"})
        assert search.status_code == 200
        assert any(hit["id"] == doc_id for hit in search.json()["hits"])
        deleted_doc = client.delete(f"/api/v1/release-audit/knowledge/{doc_id}", headers=headers)
        assert deleted_doc.status_code == 200

        deleted_asset = client.delete(f"/api/v1/release-audit/assets/{asset['id']}", headers=headers)
        assert deleted_asset.status_code == 200
        assert client.delete(f"/api/v1/release-audit/assets/{asset['id']}", headers=headers).status_code == 404


def test_release_rbac_viewer_operator_admin():
    suffix = uuid.uuid4().hex[:8]
    with TestClient(app) as client:
        admin = _admin_headers(client)
        _, viewer = _make_user(client, admin, "viewer")
        _, operator = _make_user(client, admin, "operator")
        service = f"rbac-svc-{suffix}"

        assert client.get("/api/v1/release-audit/summary", headers=viewer).status_code == 200
        asset = {
            "category": "cmc_etcd",
            "service_name": service,
            "item_key": "k",
            "item_value": "v",
        }
        assert client.post("/api/v1/release-audit/assets", headers=viewer, json=asset).status_code == 403
        created = client.post("/api/v1/release-audit/assets", headers=operator, json=asset)
        assert created.status_code == 200, created.text
        asset_id = created.json()["item"]["id"]
        assert client.post(
            "/api/v1/release-audit/audit",
            headers=viewer,
            json={"service_name": service, "deploy_doc": "- `k`: `v`", "param_doc": "- `k`: `v`"},
        ).status_code == 403
        assert client.delete(f"/api/v1/release-audit/assets/{asset_id}", headers=operator).status_code == 403
        assert client.get("/api/v1/release-audit/settings", headers=operator).status_code == 403
        assert client.get("/api/v1/release-audit/settings", headers=admin).status_code == 200
        assert client.delete(f"/api/v1/release-audit/assets/{asset_id}", headers=admin).status_code == 200


def test_release_settings_mask_key_validate_and_keep_rbac():
    with TestClient(app) as client:
        headers = _admin_headers(client)
        response = client.post(
            "/api/v1/release-audit/settings",
            headers=headers,
            json={"llm_api_key": "sk-release-test-secret", "llm_temperature": "0.2"},
        )
        assert response.status_code == 200, response.text
        assert "sk-release-test-secret" not in response.text
        assert response.json()["settings"]["llm_api_key"] == ""
        assert response.json()["settings"]["llm_api_key_set"] is True
        fetched = client.get("/api/v1/release-audit/settings", headers=headers)
        assert "sk-release-test-secret" not in fetched.text
        assert fetched.json()["settings"]["llm_api_key_set"] is True

        for bad in (
            {"llm_temperature": "abc"},
            {"llm_mode": "evil"},
            {"llm_base_url": "http://evil.example/v1"},
            {"llm_timeout": "1"},
            {"unknown_key": "x"},
        ):
            resp = client.post("/api/v1/release-audit/settings", headers=headers, json=bad)
            assert resp.status_code == 400, (bad, resp.text)

        cleared = client.post(
            "/api/v1/release-audit/settings", headers=headers, json={"clear_llm_api_key": True}
        )
        assert cleared.status_code == 200
        assert cleared.json()["settings"]["llm_api_key_set"] is False


def test_release_sample_docs_and_pipeline_validation():
    with TestClient(app) as client:
        headers = _admin_headers(client)
        docs = client.get("/api/v1/release-audit/sample-docs", headers=headers)
        assert docs.status_code == 200
        assert "payment-core" in docs.json()["deploy_doc"]
        bad = client.post(
            "/api/v1/release-audit/pipelines",
            headers=headers,
            json={"branch": "", "author": "pytest", "service_name": "svc", "commit_msg": "x"},
        )
        assert bad.status_code == 400
        bad_asset = client.post(
            "/api/v1/release-audit/assets",
            headers=headers,
            json={
                "category": "not-a-category",
                "service_name": "svc",
                "item_key": "k",
                "item_value": "v",
            },
        )
        assert bad_asset.status_code == 400
