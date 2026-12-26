"""Scoped CMC variables, standardized pipelines, approvals and batch deployment."""
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.main import app
from backend.models.bank_platform import Application


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _make_user(client: TestClient, admin: dict, role: str) -> tuple[str, dict]:
    username = f"delivery_{role}_{uuid.uuid4().hex[:8]}"
    password = "Str0ng-pass1"
    response = client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": username, "password": password, "role": role},
    )
    assert response.status_code == 200, response.text
    return username, _login(client, username, password)


def _wait_run(client: TestClient, headers: dict, path: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    run = {}
    while time.time() < deadline:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        run = response.json()["run"]
        if run["status"] != "running":
            return run
        time.sleep(0.25)
    raise AssertionError(f"deployment did not finish in {timeout}s: {run}")


def _register_general_application(code: str) -> None:
    db = SessionLocal()
    try:
        if db.query(Application).filter(Application.code == code).first() is None:
            db.add(Application(code=code, name=code, tier="C"))
            db.commit()
    finally:
        db.close()


def test_cmc_variables_are_scoped_by_application_and_release_date():
    suffix = uuid.uuid4().hex[:8]
    application = f"scoped-app-{suffix}"
    first_date = "2031-01-10"
    second_date = "2031-02-15"
    with TestClient(app) as client:
        admin = _login(client)
        for date_value, value in ((first_date, "value-a"), (second_date, "value-b")):
            created = client.post(
                "/api/v1/release-audit/assets",
                headers=admin,
                json={
                    "category": "cmc_etcd",
                    "service_name": application,
                    "release_date": date_value,
                    "item_key": "some.key",
                    "item_value": value,
                    "status": "healthy",
                },
            )
            assert created.status_code == 200, created.text
            assert created.json()["item"]["release_date"] == date_value

        one = client.get(
            "/api/v1/release-audit/assets",
            headers=admin,
            params={"service_name": application, "release_date": first_date},
        ).json()["items"]
        assert [(item["release_date"], item["item_value"]) for item in one] == [(first_date, "value-a")]
        all_rows = client.get(
            "/api/v1/release-audit/assets", headers=admin, params={"service_name": application}
        ).json()["items"]
        assert {row["release_date"] for row in all_rows} == {first_date, second_date}

        docs = "- `some.key`: `value-b`"
        passed = client.post(
            "/api/v1/release-audit/audit",
            headers=admin,
            json={
                "service_name": application,
                "release_date": second_date,
                "deploy_doc": docs,
                "param_doc": docs,
            },
        )
        assert passed.status_code == 200, passed.text
        assert passed.json()["run"]["verdict"] == "PASS", passed.json()
        assert passed.json()["run"]["release_date"] == second_date

        missing_date = client.post(
            "/api/v1/release-audit/audit",
            headers=admin,
            json={
                "service_name": application,
                "release_date": "2031-03-01",
                "deploy_doc": docs,
                "param_doc": docs,
            },
        )
        assert missing_date.status_code == 200
        assert missing_date.json()["run"]["verdict"] == "BLOCK"
        assert any(
            item["category"] == "evidence" and item["risk_level"] == "HIGH"
            for item in missing_date.json()["run"]["diffs"]
        )

        dates = client.get(
            "/api/v1/release-audit/release-dates",
            headers=admin,
            params={"service_name": application},
        ).json()["items"]
        assert dates == [second_date, first_date]

        pipeline = client.post(
            "/api/v1/release-audit/pipelines",
            headers=admin,
            json={
                "service_name": application,
                "release_date": first_date,
                "branch": "release/scoped",
                "author": "pytest",
                "commit_msg": "scoped pipeline",
            },
        )
        assert pipeline.status_code == 200, pipeline.text
        assert pipeline.json()["item"]["release_date"] == first_date
        mismatch = client.post(
            "/api/v1/release-audit/audit",
            headers=admin,
            json={
                "service_name": application,
                "release_date": second_date,
                "pipeline_id": pipeline.json()["item"]["id"],
                "deploy_doc": docs,
                "param_doc": docs,
            },
        )
        assert mismatch.status_code == 400
        assert "投产日期" in mismatch.json()["detail"]


def test_standard_pipelines_have_separate_mock_test_and_production_types():
    with TestClient(app) as client:
        headers = _login(client)
        items = client.get("/api/v1/release-audit/standard-pipelines", headers=headers).json()["items"]
        assert {item["pipeline_type"] for item in items} == {"mock_test", "production"}
        mock_test = [item for item in items if item["pipeline_type"] == "mock_test"]
        production = [item for item in items if item["pipeline_type"] == "production"]
        assert len(mock_test) >= 2 and len(production) >= 2
        assert all(item["requires_approval"] is False for item in mock_test)
        assert all(item["requires_approval"] is True for item in production)
        assert all(item["stages"] for item in items)


def test_mock_test_pipeline_manual_deploy_and_production_requires_approval():
    suffix = uuid.uuid4().hex[:8]
    application = f"deploy-app-{suffix}"
    release_date = "2031-04-20"
    with TestClient(app) as client:
        admin = _login(client)
        reviewer_username, reviewer = _make_user(client, admin, "admin")
        items = client.get("/api/v1/release-audit/standard-pipelines", headers=admin).json()["items"]
        mock_pipeline = next(item for item in items if item["pipeline_type"] == "mock_test")
        prod_pipeline = next(item for item in items if item["pipeline_type"] == "production")

        mock_run = client.post(
            f"/api/v1/release-audit/standard-pipelines/{mock_pipeline['id']}/deploy",
            headers=admin,
            json={"application": application, "release_date": release_date},
        )
        assert mock_run.status_code == 200, mock_run.text
        run = mock_run.json()["run"]
        assert run["pipeline_type"] == "mock_test"
        assert run["status"] == "running"
        finished = _wait_run(client, admin, f"/api/v1/release-audit/deployment-runs/{run['id']}")
        assert finished["status"] == "success"
        assert finished["progress"] == 100
        assert all(stage["status"] == "success" for stage in finished["stages"])

        blocked = client.post(
            f"/api/v1/release-audit/standard-pipelines/{prod_pipeline['id']}/deploy",
            headers=admin,
            json={"application": application, "release_date": release_date},
        )
        assert blocked.status_code == 409
        assert "投产文档审批" in blocked.json()["detail"]

        approval = client.post(
            "/api/v1/release-audit/approvals",
            headers=admin,
            json={
                "application": application,
                "release_date": release_date,
                "title": "投产方案",
                "document_content": "变更窗口、回滚方案与验证步骤。",
            },
        )
        assert approval.status_code == 200, approval.text
        approval_id = approval.json()["item"]["id"]
        reviewed = client.post(
            f"/api/v1/release-audit/approvals/{approval_id}/review",
            headers=reviewer,
            json={"decision": "approved", "comment": "同意投产"},
        )
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["item"]["status"] == "approved"

        _register_general_application(application)
        version = "2026.12.9"
        image_digest = "sha256:" + "a" * 64
        prod_run = client.post(
            f"/api/v1/release-audit/standard-pipelines/{prod_pipeline['id']}/deploy",
            headers=admin,
            json={
                "application": application,
                "release_date": release_date,
                "version": version,
                "image_digest": image_digest,
            },
        )
        assert prod_run.status_code == 200, prod_run.text
        run = prod_run.json()["run"]
        assert run["approval_id"] == approval_id
        assert run["version"] == version and run["image_digest"] == image_digest
        assert run["stages"][0]["name"] == "投产审批"
        assert run["stages"][0]["status"] == "success"
        finished = _wait_run(client, admin, f"/api/v1/release-audit/deployment-runs/{run['id']}")
        assert finished["status"] == "success"

        pending = client.get(
            "/api/v1/release-audit/approvals",
            headers=admin,
            params={"application": application, "release_date": release_date, "status": "approved"},
        ).json()["items"]
        assert pending and pending[0]["reviewed_by"] == reviewer_username


def test_production_approval_rejection_and_rbac():
    suffix = uuid.uuid4().hex[:8]
    application = f"approval-app-{suffix}"
    release_date = "2031-05-01"
    with TestClient(app) as client:
        admin = _login(client)
        _, viewer = _make_user(client, admin, "viewer")
        _, operator = _make_user(client, admin, "operator")
        items = client.get("/api/v1/release-audit/standard-pipelines", headers=admin).json()["items"]
        prod_pipeline = next(item for item in items if item["pipeline_type"] == "production")

        submitted = client.post(
            "/api/v1/release-audit/approvals",
            headers=operator,
            json={
                "application": application,
                "release_date": release_date,
                "title": "待驳回方案",
                "document_content": "原始内容",
            },
        )
        assert submitted.status_code == 200, submitted.text
        approval_id = submitted.json()["item"]["id"]
        assert client.post(
            f"/api/v1/release-audit/approvals/{approval_id}/review",
            headers=operator,
            json={"decision": "approved", "comment": "越权审批"},
        ).status_code == 403
        rejected = client.post(
            f"/api/v1/release-audit/approvals/{approval_id}/review",
            headers=admin,
            json={"decision": "rejected", "comment": "回滚方案不完整"},
        )
        assert rejected.status_code == 200
        assert rejected.json()["item"]["status"] == "rejected"
        blocked = client.post(
            f"/api/v1/release-audit/standard-pipelines/{prod_pipeline['id']}/deploy",
            headers=admin,
            json={"application": application, "release_date": release_date},
        )
        assert blocked.status_code == 409
        assert client.post(
            f"/api/v1/release-audit/standard-pipelines/{prod_pipeline['id']}/deploy",
            headers=viewer,
            json={"application": application, "release_date": release_date},
        ).status_code == 403
        assert client.post(
            "/api/v1/release-audit/approvals",
            headers=viewer,
            json={
                "application": application,
                "release_date": release_date,
                "title": "x",
                "document_content": "y",
            },
        ).status_code == 403


def test_batch_deployment_requires_hosts_and_production_approval():
    suffix = uuid.uuid4().hex[:8]
    application = f"batch-app-{suffix}"
    release_date = "2031-06-15"
    with TestClient(app) as client:
        admin = _login(client)
        cmdb_assets = client.get("/api/v1/cmdb/assets?page_size=200", headers=admin).json()
        asset_items = cmdb_assets if isinstance(cmdb_assets, list) else cmdb_assets.get("items", [])
        assert asset_items, "demo CMDB assets should be available for batch tests"
        asset_ids = [item["id"] for item in asset_items[:2]]

        empty = client.post(
            "/api/v1/release-audit/batch-deployments",
            headers=admin,
            json={
                "application": application,
                "release_date": release_date,
                "environment": "mock_test",
                "asset_ids": [],
                "hostnames": [],
            },
        )
        assert empty.status_code == 400

        created = client.post(
            "/api/v1/release-audit/batch-deployments",
            headers=admin,
            json={
                "application": application,
                "release_date": release_date,
                "environment": "mock_test",
                "asset_ids": asset_ids,
                "hostnames": ["manual-host.example.test"],
            },
        )
        assert created.status_code == 200, created.text
        run = created.json()["run"]
        assert run["total_hosts"] == len(asset_ids) + 1
        assert run["status"] == "running"
        finished = _wait_run(client, admin, f"/api/v1/release-audit/batch-deployments/{run['id']}", timeout=4)
        assert finished["status"] == "success"
        assert finished["success_count"] == finished["total_hosts"]
        assert all(host["status"] == "success" for host in finished["results"])

        blocked = client.post(
            "/api/v1/release-audit/batch-deployments",
            headers=admin,
            json={
                "application": application,
                "release_date": release_date,
                "environment": "production",
                "asset_ids": asset_ids[:1],
                "hostnames": [],
            },
        )
        assert blocked.status_code == 409
