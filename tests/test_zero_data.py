import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.audit as audit_api
from backend.core.config import settings
from backend.core.database import Base, get_db
from backend.main import app
from backend.models.models import ServerAsset
import backend.models.models  # noqa: F401 - populate metadata
from backend.services.alert_service import evaluate_alert_rules
from backend.services.monitor_service import collect_cluster_metrics_once
from backend.services.seed_service import seed_initial_data


@pytest.fixture()
def zero_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine)
    db = SessionFactory()

    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Zero-Data-Admin1")
    seed_initial_data(db)
    assert db.query(ServerAsset).count() == 0

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(audit_api, "SessionLocal", SessionFactory)
    client = TestClient(app)
    try:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": settings.DEFAULT_ADMIN_USER, "password": "Zero-Data-Admin1"},
        )
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        yield client, db, headers
    finally:
        app.dependency_overrides.pop(get_db, None)
        db.close()
        engine.dispose()


def test_all_read_endpoints_are_usable_with_zero_business_data(zero_client):
    client, _db, headers = zero_client

    cmdb = client.get("/api/v1/cmdb/assets", headers=headers)
    assert cmdb.status_code == 200 and cmdb.json() == []
    meta = client.get("/api/v1/cmdb/meta", headers=headers).json()
    assert meta == {"groups": [], "regions": [], "tags": []}

    dash = client.get("/api/v1/dashboard/overview", headers=headers)
    assert dash.status_code == 200
    body = dash.json()
    assert body["kpis"]["total_nodes"] == 0
    assert body["kpis"]["health_score"] == 100.0
    assert body["kpis"]["avg_cpu"] == 0.0
    assert body["kpis"]["avg_mem"] == 0.0
    assert body["kpis"]["avg_disk"] == 0.0
    assert body["timeseries"]["timestamps"] == []
    assert body["heatmap"]["data"] == []
    assert body["firing_alerts"] == []

    metrics = client.get("/api/v1/observability/metrics/history", headers=headers)
    assert metrics.status_code == 200 and metrics.json() == []
    logs = client.get("/api/v1/observability/logs", headers=headers)
    assert logs.status_code == 200 and logs.json() == []

    assert client.get("/api/v1/alerts/rules", headers=headers).json() == []
    assert client.get("/api/v1/alerts/channels", headers=headers).json() == []
    assert client.get("/api/v1/alerts/events", headers=headers).json() == []
    evaluate = client.post("/api/v1/alerts/evaluate", headers=headers)
    assert evaluate.status_code == 200 and evaluate.json()["triggered_count"] == 0

    jobs = client.get("/api/v1/batch/jobs", headers=headers)
    assert jobs.status_code == 200 and jobs.json() == []
    rejected = client.post(
        "/api/v1/batch/jobs",
        headers=headers,
        json={"name": "empty", "execution_type": "command", "command": "uptime", "target_asset_ids": [999]},
    )
    assert rejected.status_code == 400

    audit = client.get("/api/v1/audit/logs", headers=headers)
    assert audit.status_code == 200
    # No seeded audit history: only explicit login/evaluate actions from this test.
    assert all(row["action"] in {"USER_LOGIN", "EVALUATE_ALERTS"} for row in audit.json())
    stats = client.get("/api/v1/audit/stats", headers=headers).json()
    assert stats["total"] >= 1 and stats["failed"] == 0
    export = client.get("/api/v1/audit/export", headers=headers)
    assert export.status_code == 200
    lines = [line for line in export.text.splitlines() if line.strip()]
    assert len(lines) == 1 + len(audit.json())  # header + login audit

    probe_all = client.post("/api/v1/cmdb/probe-all", headers=headers)
    assert probe_all.status_code == 200 and probe_all.json()["probed"] == 0


def test_collector_and_alert_engine_do_not_fail_with_zero_assets(zero_client):
    _client, db, _headers = zero_client
    collect_cluster_metrics_once(db)  # must not divide by zero / fail
    assert evaluate_alert_rules(db) == ([], [])
    assert db.query(ServerAsset).count() == 0


def test_first_asset_appears_in_cmdb_and_dashboard_then_metrics(zero_client):
    client, _db, headers = zero_client
    created = client.post(
        "/api/v1/cmdb/assets",
        headers=headers,
        json={
            "hostname": "first-node-local-test",
            "ip": "10.99.0.77",
            "auth_type": "simulated",
            "group_name": "首个纳管集群",
        },
    )
    assert created.status_code == 200, created.text
    asset_id = created.json()["id"]

    assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
    assert [asset["hostname"] for asset in assets] == ["first-node-local-test"]

    dashboard = client.get("/api/v1/dashboard/overview", headers=headers).json()
    assert dashboard["kpis"]["total_nodes"] == 1
    assert any(node["id"] == f"NODE_{asset_id}" for node in dashboard["topology"]["nodes"])
    assert len(dashboard["heatmap"]["data"]) == 4

    metrics_before = client.get(
        f"/api/v1/observability/metrics/history?asset_id={asset_id}", headers=headers
    ).json()
    assert metrics_before == []
    probe = client.post(f"/api/v1/cmdb/assets/{asset_id}/probe", headers=headers)
    assert probe.status_code == 200
    metrics_after = client.get(
        f"/api/v1/observability/metrics/history?asset_id={asset_id}", headers=headers
    ).json()
    assert len(metrics_after) >= 1
