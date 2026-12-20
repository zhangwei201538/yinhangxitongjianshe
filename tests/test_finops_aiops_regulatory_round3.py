"""Round-3 D-37: FinOps analytics, AIOps incident context and regulatory reports."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.finops.router import router as finops_router
from backend.finops.service import (
    allocate_resource_costs,
    assess_peak_scenario,
    forecast_capacity,
    identify_zombie_assets,
)
from backend.itsm_hub.models import ChangeRequest, MajorIncidentReport
from backend.models.bank_platform import (
    Application,
    AppServer,
    PipelineRun,
    VisualPipeline,
    WikiPage,
)
from backend.models.infra_ops import InfraCluster, InfraHost
from backend.models.models import MetricSnapshot, ServerAsset, User
from backend.models.obs_collab import ObsIncident, ObsWikiDoc
from backend.models.release_audit import (
    ReleaseAuditPipeline,
    ReleaseBatchDeployment,
    ReleaseDeploymentRun,
)
from backend.obs_collab.aiops import router as aiops_router
from backend.release_audit.regulatory_report import (
    build_regulatory_report,
    generate_regulatory_report,
    render_regulatory_report_markdown,
)

PASSWORD = "Round3-Pass123!"


def _seed_users(session_local, *roles: str) -> None:
    db = session_local()
    try:
        for role in roles:
            db.add(
                User(
                    username=f"{role}_r3",
                    password_hash=hash_password(PASSWORD),
                    full_name=f"R3 {role}",
                    role=role,
                    email=f"{role}_r3@bank.local",
                    is_active=True,
                )
            )
        db.commit()
    finally:
        db.close()


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _asset(db, hostname: str, **kwargs) -> ServerAsset:
    row = ServerAsset(hostname=hostname, ip="10.20.30.40", **kwargs)
    db.add(row)
    db.flush()
    return row


def _snapshot(
    db,
    asset: ServerAsset,
    recorded_at: datetime,
    cpu: float,
    memory: float,
    disk: float = 20.0,
) -> MetricSnapshot:
    row = MetricSnapshot(
        asset_id=asset.id,
        hostname=asset.hostname,
        cpu_usage=cpu,
        mem_usage=memory,
        disk_usage=disk,
        recorded_at=recorded_at,
    )
    db.add(row)
    return row


def _application(db, code: str, name: str, department: str) -> Application:
    row = Application(code=code, name=name, department=department)
    db.add(row)
    db.flush()
    return row


def _bind(db, app: Application, asset: ServerAsset) -> None:
    db.add(AppServer(app_id=app.id, server_id=asset.id, env="prod"))


# ---------------------------------------------------------------------------
# FinOps service: forecasts, scenarios, zombies, cost allocation
# ---------------------------------------------------------------------------


def test_finops_forecast_trends_high_water_and_insufficient_data(isolated_api_factory):
    _, session_local = isolated_api_factory(finops_router)
    now = datetime(2026, 12, 20, 3, 0, 0)
    db = session_local()
    try:
        trend = _asset(db, "trend-host", cpu_usage=60, mem_usage=30, disk_usage=66)
        for offset, cpu, memory, disk in (
            (2, 40, 30, 70),
            (1, 50, 30, 68),
            (0, 60, 30, 66),
        ):
            _snapshot(
                db, trend, now - timedelta(hours=offset), cpu, memory, disk
            )
        warning = _asset(db, "warning-host", cpu_usage=76, mem_usage=30, disk_usage=20)
        for offset, cpu in ((2, 60), (1, 68), (0, 76)):
            _snapshot(db, warning, now - timedelta(hours=offset), cpu, 30, 20)
        sparse = _asset(db, "sparse-host")
        _snapshot(db, sparse, now - timedelta(hours=2), 10, 10, 10)
        _snapshot(db, sparse, now - timedelta(hours=1), 11, 10, 10)
        short_span = _asset(db, "short-span-host")
        for minutes in (30, 20, 10):
            _snapshot(
                db, short_span, now - timedelta(minutes=minutes), 12, 12, 12
            )
        db.commit()

        result = forecast_capacity(db, horizon_hours=24, now=now)
        assert result["status"] == "partial"
        assert result["read_only"] is True
        assert result["summary"]["assets_total"] == 4
        assert result["summary"]["assets_with_any_forecast"] == 2
        assert result["summary"]["metrics_total"] == 12
        assert result["summary"]["metrics_forecast_ok"] == 6
        assert result["summary"]["metrics_insufficient_data"] == 6
        items = {item["hostname"]: item for item in result["items"]}

        trend_metrics = items["trend-host"]["metrics"]
        assert items["trend-host"]["status"] == "ok"
        cpu = trend_metrics["cpu"]
        assert cpu["status"] == "ok"
        assert cpu["trend"] == "rising"
        assert cpu["slope_per_hour"] == pytest.approx(10.0)
        assert cpu["projected_usage_pct"] == 100.0
        assert cpu["raw_projected_usage_pct"] == 300.0
        assert cpu["alert_level"] == "critical"
        assert cpu["high_water_alert"] is True
        assert cpu["samples_used"] == 3
        memory = trend_metrics["memory"]
        assert memory["projected_usage_pct"] == pytest.approx(30.0)
        assert memory["trend"] == "stable"
        assert memory["alert_level"] == "ok"
        disk = trend_metrics["disk"]
        assert disk["trend"] == "falling"
        assert disk["slope_per_hour"] == pytest.approx(-2.0)
        assert disk["projected_usage_pct"] == pytest.approx(18.0)
        assert disk["alert_level"] == "ok"

        sparse_metrics = items["sparse-host"]["metrics"]
        assert items["sparse-host"]["status"] == "insufficient_data"
        for metric in sparse_metrics.values():
            assert metric["status"] == "insufficient_data"
            assert metric["alert_level"] == "insufficient_data"
            assert metric["high_water_alert"] is None
            assert metric["projected_usage_pct"] is None
            assert metric["samples_used"] == 2
            assert "少于" in metric["reason"]
            assert metric["current_usage_pct"] is not None

        short_metrics = items["short-span-host"]["metrics"]
        assert all(m["status"] == "insufficient_data" for m in short_metrics.values())
        assert all("时间跨度" in m["reason"] for m in short_metrics.values())
        assert all(m["samples_used"] == 3 for m in short_metrics.values())

        one_hour = forecast_capacity(db, horizon_hours=1, now=now)
        one_hour_items = {item["hostname"]: item for item in one_hour["items"]}
        assert one_hour_items["trend-host"]["metrics"]["cpu"]["projected_usage_pct"] == 70.0
        assert one_hour_items["trend-host"]["metrics"]["cpu"]["alert_level"] == "ok"
        warning_cpu = one_hour_items["warning-host"]["metrics"]["cpu"]
        assert warning_cpu["projected_usage_pct"] == 84.0
        assert warning_cpu["alert_level"] == "warning"
        assert one_hour["summary"]["high_water_alerts"] == 1
        assert one_hour["high_water_alerts"][0]["hostname"] == "warning-host"
        assert one_hour["high_water_alerts"][0]["resource"] == "cpu"
    finally:
        db.close()


def test_finops_peak_scenario_numeric_boundaries_and_scope(isolated_api_factory):
    _, session_local = isolated_api_factory(finops_router)
    now = datetime(2026, 12, 20, 3, 0, 0)
    db = session_local()
    try:
        _asset(
            db, "peak-a", cpu_usage=40, mem_usage=30, disk_usage=75, status="online"
        )
        asset_b = _asset(
            db, "peak-b", cpu_usage=28, mem_usage=5, disk_usage=0, status="warning"
        )
        asset_c = _asset(
            db, "peak-c", cpu_usage=0, mem_usage=20, disk_usage=20, status="online"
        )
        app = _application(db, "PAY", "统一支付", "支付清算科技部")
        _bind(db, app, asset_b)
        db.commit()

        result = assess_peak_scenario(
            db,
            scenario="year_end_interest",
            peak_multiplier=3,
            now=now,
        )
        assert result["status"] == "partial"
        assert result["scenario"]["label"] == "年末结息"
        assert result["summary"] == {
            "assets_total": 3,
            "resource_entries_total": 9,
            "resource_entries_with_data": 7,
            "resource_entries_insufficient": 2,
            "warning_count": 1,
            "critical_count": 3,
            "action_required_count": 4,
        }
        items = {item["hostname"]: item for item in result["items"]}
        a_resources = {m["resource"]: m for m in items["peak-a"]["resources"]}
        cpu = a_resources["cpu"]
        assert cpu["current_usage_pct"] == 40.0
        assert cpu["projected_usage_pct"] == 120.0
        assert cpu["breach_level"] == "critical"
        assert cpu["action_required"] is True
        assert cpu["required_capacity_multiplier"] == pytest.approx(1.5)
        assert cpu["additional_capacity_pct_of_current"] == pytest.approx(50.0)
        assert cpu["headroom_to_warning_pct"] == pytest.approx(40.0)
        memory_a = a_resources["memory"]
        assert memory_a["projected_usage_pct"] == 90.0
        assert memory_a["breach_level"] == "critical"
        assert memory_a["additional_capacity_pct_of_current"] == pytest.approx(12.5)
        disk_a = a_resources["disk"]
        assert disk_a["projected_usage_pct"] == 225.0
        assert disk_a["required_capacity_multiplier"] == pytest.approx(2.8125)
        assert disk_a["additional_capacity_pct_of_current"] == pytest.approx(181.25)

        b_resources = {m["resource"]: m for m in items["peak-b"]["resources"]}
        cpu_b = b_resources["cpu"]
        assert cpu_b["projected_usage_pct"] == 84.0
        assert cpu_b["breach_level"] == "warning"
        assert cpu_b["required_capacity_multiplier"] == pytest.approx(1.05)
        assert cpu_b["additional_capacity_pct_of_current"] == pytest.approx(5.0)
        assert cpu_b["headroom_to_warning_pct"] == pytest.approx(52.0)
        assert b_resources["memory"]["breach_level"] == "ok"
        assert b_resources["memory"]["required_capacity_multiplier"] == 1.0
        disk_b = b_resources["disk"]
        assert disk_b["status"] == "insufficient_data"
        assert disk_b["projected_usage_pct"] is None
        assert disk_b["action_required"] is None
        assert disk_b["breach_level"] == "insufficient_data"
        assert "无法区分" in disk_b["reason"]

        c_resources = {m["resource"]: m for m in items["peak-c"]["resources"]}
        assert c_resources["cpu"]["status"] == "insufficient_data"
        assert c_resources["memory"]["projected_usage_pct"] == 60.0
        assert c_resources["disk"]["projected_usage_pct"] == 60.0

        scoped = assess_peak_scenario(
            db,
            scenario="month_end_interest",
            peak_multiplier=3,
            resources=["cpu", "memory"],
            application_id=app.id,
            now=now,
        )
        assert scoped["status"] == "ok"
        assert scoped["summary"]["assets_total"] == 1
        assert scoped["scope"]["asset_ids"] == [asset_b.id]
        scoped_resources = {
            m["resource"]: m for m in scoped["items"][0]["resources"]
        }
        assert set(scoped_resources) == {"cpu", "memory"}
        assert scoped_resources["cpu"]["breach_level"] == "warning"

        empty = assess_peak_scenario(
            db,
            scenario="what_if",
            peak_multiplier=2,
            asset_ids=[asset_c.id],
            resources=["cpu"],
            now=now,
        )
        assert empty["status"] == "insufficient_data"
        assert empty["summary"]["resource_entries_insufficient"] == 1
        assert empty["items"][0]["resources"][0]["projected_usage_pct"] is None
        with pytest.raises(ValueError):
            assess_peak_scenario(db, scenario="x", peak_multiplier=0.5)
        with pytest.raises(ValueError):
            assess_peak_scenario(
                db, scenario="x", peak_multiplier=2, warning_threshold=90, critical_threshold=80
            )
        with pytest.raises(LookupError):
            assess_peak_scenario(db, scenario="x", peak_multiplier=2, asset_ids=[99999])
    finally:
        db.close()


def test_finops_zombie_asset_rules_thresholds_and_insufficient(isolated_api_factory):
    _, session_local = isolated_api_factory(finops_router)
    now = datetime(2026, 12, 20, 3, 0, 0)
    db = session_local()
    try:
        zombie = _asset(db, "zombie-host", group_name="batch")
        cpu_values = (1.0, 2.0, 1.0, 0.5, 1.5)
        mem_values = (3.0, 4.0, 3.5, 4.5, 3.0)
        for index, (cpu, memory) in enumerate(zip(cpu_values, mem_values, strict=True)):
            _snapshot(
                db, zombie, now - timedelta(hours=48 - index * 12), cpu, memory
            )
        threshold = _asset(db, "threshold-host")
        for index, cpu in enumerate((5.0, 6.0, 7.0)):
            _snapshot(db, threshold, now - timedelta(hours=48 - index * 24), cpu, 2.0 + index * 0.5)
        busy = _asset(db, "busy-host")
        for index, cpu in enumerate((20.0, 25.0, 30.0)):
            _snapshot(db, busy, now - timedelta(hours=48 - index * 24), cpu, 2.0)
        insufficient = _asset(db, "insufficient-host")
        _snapshot(db, insufficient, now - timedelta(hours=2), 1, 1)
        _snapshot(db, insufficient, now - timedelta(hours=1), 1, 1)
        short = _asset(db, "short-span-host")
        for hours in (2.0, 1.5, 1.0):
            _snapshot(db, short, now - timedelta(hours=hours), 1, 1)
        app = _application(db, "BATCH", "批处理", "运营科技部")
        _bind(db, app, zombie)
        db.commit()

        result = identify_zombie_assets(db, now=now)
        assert result["status"] == "partial"
        assert result["rules"]["min_samples"] == 3
        assert result["rules"]["min_span_hours"] == 24.0
        assert result["rules"]["thresholds"]["cpu_avg_threshold"] == 5.0
        assert result["summary"] == {
            "assets_total": 5,
            "assets_evaluated": 3,
            "candidates": 1,
            "insufficient_data": 2,
        }
        assert [item["hostname"] for item in result["items"]] == ["zombie-host"]
        candidate = result["items"][0]
        assert candidate["avg_cpu_pct"] == pytest.approx(1.2)
        assert candidate["max_cpu_pct"] == pytest.approx(2.0)
        assert candidate["sample_count"] == 5
        assert candidate["observed_span_hours"] == pytest.approx(48.0)
        assert candidate["applications"][0]["code"] == "BATCH"
        assert "不执行回收" in candidate["recommendation"]
        insufficient_hosts = {
            item["hostname"]: item for item in result["insufficient_data"]
        }
        assert set(insufficient_hosts) == {"insufficient-host", "short-span-host"}
        assert "样本" in insufficient_hosts["insufficient-host"]["reason"]
        assert "观测跨度" in insufficient_hosts["short-span-host"]["reason"]

        tuned = identify_zombie_assets(
            db, now=now, cpu_avg_threshold=6.0, min_span_hours=1.0
        )
        assert {item["hostname"] for item in tuned["items"]} == {
            "zombie-host",
            "threshold-host",
            "short-span-host",
        }
        assert tuned["status"] == "partial"
        assert tuned["rules"]["min_span_hours"] == 1.0
        with pytest.raises(ValueError):
            identify_zombie_assets(db, now=now, cpu_avg_threshold=20, cpu_max_threshold=10)
    finally:
        db.close()


def test_finops_cost_allocation_estimates_shared_assets_and_never_invents_rates(
    isolated_api_factory,
):
    _, session_local = isolated_api_factory(finops_router)
    now = datetime(2026, 12, 20, 3, 0, 0)
    db = session_local()
    try:
        core_app = _application(db, "CORE", "核心账务", "核心银行科技部")
        pay_app = _application(db, "PAY", "支付网关", "支付清算科技部")
        shared = _asset(db, "shared-host", cpu_cores=8, memory_gb=32, disk_gb=500)
        dedicated = _asset(db, "dedicated-host", cpu_cores=4, memory_gb=16, disk_gb=200)
        unbound = _asset(db, "unbound-host", cpu_cores=2, memory_gb=8, disk_gb=100)
        _bind(db, core_app, shared)
        _bind(db, pay_app, shared)
        _bind(db, core_app, dedicated)
        db.commit()

        result = allocate_resource_costs(
            db,
            cpu_cost_per_core_month=100,
            memory_cost_per_gb_month=10,
            disk_cost_per_gb_month=0.5,
            now=now,
        )
        assert result["status"] == "ok"
        assert result["estimated"] is True
        assert result["actual_billing"] is False
        assert result["currency"] == "CNY"
        assert result["pricing"]["complete"] is True
        assert result["summary"]["assets_total"] == 3
        assert result["summary"]["assets_bound"] == 2
        assert result["summary"]["assets_unbound"] == 1
        assert result["summary"]["estimated_monthly_cost"] == pytest.approx(2360.0)
        assert result["summary"]["allocated_to_departments_monthly_cost"] == pytest.approx(2030.0)
        assert result["summary"]["unallocated_monthly_cost"] == pytest.approx(330.0)
        assert result["unallocated"]["asset_ids"] == [unbound.id]
        assert result["unallocated"]["estimated_monthly_cost"] == pytest.approx(330.0)

        apps = {item["code"]: item for item in result["by_application"]}
        assert apps["CORE"]["estimated_monthly_cost"] == pytest.approx(1345.0)
        assert apps["CORE"]["allocated_resources"]["cpu_cores"] == pytest.approx(8.0)
        assert apps["CORE"]["allocated_resources"]["memory_gb"] == pytest.approx(32.0)
        assert apps["CORE"]["allocated_resources"]["disk_gb"] == pytest.approx(450.0)
        assert apps["CORE"]["asset_ids"] == [shared.id, dedicated.id]
        assert apps["PAY"]["estimated_monthly_cost"] == pytest.approx(685.0)
        assert apps["PAY"]["allocated_resources"]["cpu_cores"] == pytest.approx(4.0)
        assert apps["PAY"]["allocated_resources"]["memory_gb"] == pytest.approx(16.0)
        assert apps["PAY"]["allocated_resources"]["disk_gb"] == pytest.approx(250.0)
        departments = {item["department"]: item for item in result["by_department"]}
        assert departments["核心银行科技部"]["estimated_monthly_cost"] == pytest.approx(1345.0)
        assert departments["核心银行科技部"]["asset_count"] == 2
        assert departments["支付清算科技部"]["estimated_monthly_cost"] == pytest.approx(685.0)
        assert departments["支付清算科技部"]["asset_count"] == 1

        partial_pricing = allocate_resource_costs(db, cpu_cost_per_core_month=100, now=now)
        assert partial_pricing["status"] == "insufficient_pricing"
        assert partial_pricing["estimated"] is True
        assert partial_pricing["pricing"]["complete"] is False
        assert partial_pricing["pricing"]["missing"] == [
            "memory_cost_per_gb_month",
            "disk_cost_per_gb_month",
        ]
        assert partial_pricing["summary"]["estimated_monthly_cost"] is None
        assert all(item["estimated_monthly_cost"] is None for item in partial_pricing["by_application"])
        assert all(item["cost_status"] == "incomplete_pricing" for item in partial_pricing["by_application"])
        assert partial_pricing["unallocated"]["estimated_monthly_cost"] is None

        incomplete_app = _application(db, "NEW", "未配置容量应用", "")
        incomplete = _asset(db, "incomplete-host", cpu_cores=0, memory_gb=0, disk_gb=0)
        _bind(db, incomplete_app, incomplete)
        db.commit()
        incomplete_result = allocate_resource_costs(
            db,
            cpu_cost_per_core_month=100,
            memory_cost_per_gb_month=10,
            disk_cost_per_gb_month=0.5,
            now=now,
        )
        assert incomplete_result["status"] == "partial_data"
        assert incomplete_result["summary"]["estimated_monthly_cost"] is None
        assert incomplete_result["summary"]["capacity_missing_counts"] == {
            "cpu": 1,
            "memory": 1,
            "disk": 1,
        }
        apps_incomplete = {
            item["code"]: item for item in incomplete_result["by_application"]
        }
        assert apps_incomplete["NEW"]["estimated_monthly_cost"] is None
        assert apps_incomplete["NEW"]["capacity_incomplete"] is True
        assert apps_incomplete["NEW"]["cost_status"] == "incomplete_capacity"
        assert apps_incomplete["CORE"]["estimated_monthly_cost"] == pytest.approx(1345.0)
        with pytest.raises(ValueError):
            allocate_resource_costs(db, cpu_cost_per_core_month=-1, now=now)
    finally:
        db.close()


def test_finops_empty_database_is_honest(isolated_api_factory):
    _, session_local = isolated_api_factory(finops_router)
    now = datetime(2026, 12, 20, 3, 0, 0)
    db = session_local()
    try:
        forecast = forecast_capacity(db, now=now)
        assert forecast["status"] == "insufficient_data"
        assert forecast["items"] == []
        assert forecast["high_water_alerts"] == []
        scenario = assess_peak_scenario(
            db, scenario="month_end_interest", peak_multiplier=2, now=now
        )
        assert scenario["status"] == "insufficient_data"
        assert scenario["items"] == []
        zombies = identify_zombie_assets(db, now=now)
        assert zombies["status"] == "insufficient_data"
        assert zombies["items"] == []
        cost = allocate_resource_costs(
            db,
            cpu_cost_per_core_month=100,
            memory_cost_per_gb_month=10,
            disk_cost_per_gb_month=1,
            now=now,
        )
        assert cost["status"] == "insufficient_data"
        assert cost["estimated"] is True
        assert cost["summary"]["estimated_monthly_cost"] is None
        assert cost["by_department"] == []
    finally:
        db.close()


# ---------------------------------------------------------------------------
# FinOps HTTP: auth, RBAC, validation, contracts
# ---------------------------------------------------------------------------


def test_finops_api_permissions_validation_and_empty_contracts(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(finops_router)
    _seed_users(session_local, "admin", "operator", "viewer")
    with TestClient(app_obj) as client:
        get_paths = [
            "/api/v1/finops/capacity/forecast",
            "/api/v1/finops/capacity/scenarios?scenario=month_end_interest&peak_multiplier=2",
            "/api/v1/finops/zombie-assets",
            "/api/v1/finops/cost-allocation",
        ]
        for path in get_paths:
            assert client.get(path).status_code == 401, path
        scenario_body = {
            "scenario": "month_end_interest",
            "peak_multiplier": 2,
            "resources": ["cpu"],
        }
        assert client.post("/api/v1/finops/capacity/scenarios", json=scenario_body).status_code == 401
        viewer = _login(client, "viewer_r3")
        operator = _login(client, "operator_r3")
        for path in get_paths:
            response = client.get(path, headers=viewer)
            assert response.status_code == 200, (path, response.text)
        assert client.get(get_paths[0], headers=viewer).json()["status"] == "insufficient_data"
        assert client.get(get_paths[1], headers=viewer).json()["status"] == "insufficient_data"
        assert client.get(get_paths[2], headers=viewer).json()["items"] == []
        cost = client.get(get_paths[3], headers=viewer).json()
        assert cost["estimated"] is True
        assert cost["summary"]["estimated_monthly_cost"] is None
        assert client.post(
            "/api/v1/finops/capacity/scenarios", headers=viewer, json=scenario_body
        ).status_code == 403
        posted = client.post(
            "/api/v1/finops/capacity/scenarios", headers=operator, json=scenario_body
        )
        assert posted.status_code == 200, posted.text
        assert posted.json()["status"] == "insufficient_data"
        assert client.get(
            "/api/v1/finops/capacity/forecast?asset_id=99999", headers=viewer
        ).status_code == 404
        assert client.get(
            "/api/v1/finops/capacity/forecast?warning_threshold=95&critical_threshold=90",
            headers=viewer,
        ).status_code == 422
        assert client.get(
            "/api/v1/finops/capacity/scenarios?scenario=x&peak_multiplier=0.5",
            headers=viewer,
        ).status_code == 422
        assert client.get(
            "/api/v1/finops/capacity/scenarios?scenario=x&peak_multiplier=2&asset_ids=99999",
            headers=viewer,
        ).status_code == 404
        assert client.get(
            "/api/v1/finops/zombie-assets?cpu_avg_threshold=20&cpu_max_threshold=10",
            headers=viewer,
        ).status_code == 422
        assert client.get(
            "/api/v1/finops/cost-allocation?cpu_cost_per_core_month=-1",
            headers=viewer,
        ).status_code == 422
        assert client.post(
            "/api/v1/finops/capacity/scenarios",
            headers=operator,
            json={**scenario_body, "unknown": 1},
        ).status_code == 422


def test_finops_api_with_data_serializes_forecast_scenario_and_cost(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(finops_router)
    _seed_users(session_local, "operator", "viewer")
    now = utc_now()
    db = session_local()
    try:
        app = _application(db, "CORE", "核心账务系统", "核心银行科技部")
        asset = _asset(
            db,
            "api-host",
            cpu_cores=8,
            memory_gb=32,
            disk_gb=500,
            cpu_usage=40,
            mem_usage=30,
            disk_usage=20,
        )
        _bind(db, app, asset)
        for offset, cpu in ((2, 60), (1, 70), (0, 80)):
            _snapshot(db, asset, now - timedelta(hours=offset), cpu, 30, 20)
        db.commit()
        asset_id, app_id = asset.id, app.id
    finally:
        db.close()
    with TestClient(app_obj) as client:
        viewer = _login(client, "viewer_r3")
        operator = _login(client, "operator_r3")
        forecast = client.get(
            f"/api/v1/finops/capacity/forecast?asset_id={asset_id}", headers=viewer
        )
        assert forecast.status_code == 200, forecast.text
        body = forecast.json()
        assert body["status"] == "ok"
        assert body["items"][0]["applications"][0]["code"] == "CORE"
        assert body["items"][0]["metrics"]["cpu"]["alert_level"] == "critical"
        scenario = client.get(
            "/api/v1/finops/capacity/scenarios",
            params={
                "scenario": "month_end_interest",
                "peak_multiplier": 3,
                "resources": ["cpu"],
                "application_id": app_id,
            },
            headers=viewer,
        )
        assert scenario.status_code == 200, scenario.text
        scenario_body = scenario.json()
        assert scenario_body["scope"]["asset_ids"] == [asset_id]
        assert scenario_body["items"][0]["resources"][0]["projected_usage_pct"] == 120.0
        assert scenario_body["items"][0]["resources"][0]["breach_level"] == "critical"
        posted = client.post(
            "/api/v1/finops/capacity/scenarios",
            headers=operator,
            json={
                "scenario": "year_end_interest",
                "peak_multiplier": 2,
                "asset_ids": [asset_id],
                "resources": ["memory", "disk"],
            },
        )
        assert posted.status_code == 200, posted.text
        assert posted.json()["status"] == "ok"
        cost = client.get(
            "/api/v1/finops/cost-allocation",
            params={
                "cpu_cost_per_core_month": 100,
                "memory_cost_per_gb_month": 10,
                "disk_cost_per_gb_month": 0.5,
            },
            headers=viewer,
        )
        assert cost.status_code == 200, cost.text
        cost_body = cost.json()
        assert cost_body["estimated"] is True
        assert cost_body["summary"]["estimated_monthly_cost"] == pytest.approx(1370.0)
        assert cost_body["by_application"][0]["code"] == "CORE"


# ---------------------------------------------------------------------------
# AIOps: local correlation over change/release/wiki/runbooks
# ---------------------------------------------------------------------------


def test_aiops_context_window_scope_similarity_and_runbook_http(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(aiops_router)
    _seed_users(session_local, "viewer")
    incident_time = utc_now() - timedelta(minutes=5)
    db = session_local()
    try:
        app_cbs = _application(db, "CBS", "核心账务系统", "核心银行科技部")
        app_other = _application(db, "OTHER", "其他应用", "其他部门")
        cluster_core = InfraCluster(code="CL-CORE", name="核心账务集群")
        cluster_other = InfraCluster(code="CL-OTHER", name="其他集群")
        db.add_all([cluster_core, cluster_other])
        db.flush()
        host_core_app = InfraHost(
            cluster_id=cluster_core.id, hostname="app-core-01", ip="10.10.1.1"
        )
        host_core_db = InfraHost(
            cluster_id=cluster_core.id, hostname="db-core-01", ip="10.10.1.2"
        )
        host_other = InfraHost(
            cluster_id=cluster_other.id, hostname="db-other-01", ip="10.10.2.1"
        )
        db.add_all([host_core_app, host_core_db, host_other])
        server_core_app = _asset(db, "app-core-01")
        server_core_db = _asset(db, "db-core-01")
        server_other = _asset(db, "db-other-01")
        _bind(db, app_cbs, server_core_app)
        _bind(db, app_cbs, server_core_db)
        _bind(db, app_other, server_other)

        incident = ObsIncident(
            code="INC-AIOPS-01",
            title="核心账务系统交易超时 P99升高",
            severity="P1",
            status="investigating",
            summary="CBS 联机交易连接池耗尽导致超时",
            systems_json=json.dumps(["CBS"]),
            created_at=incident_time,
            updated_at=incident_time,
        )
        db.add(incident)
        db.flush()

        def change(
            change_no: str,
            app_code: str,
            *,
            app_id: int | None = None,
            planned_start: datetime | None = None,
            submitted_at: datetime | None = None,
            created_at: datetime | None = None,
            impact_scope: str = "",
        ) -> ChangeRequest:
            row = ChangeRequest(
                change_no=change_no,
                title=f"{app_code} 参数变更",
                application_id=app_id,
                application=app_code,
                planned_start=planned_start,
                planned_end=planned_start + timedelta(minutes=10)
                if planned_start is not None
                else None,
                submitted_at=submitted_at,
                created_at=created_at or incident_time - timedelta(days=1),
                impact_scope=impact_scope,
                status="approved",
            )
            db.add(row)
            return row

        change(
            "CHG-RECENT", "CBS", app_id=app_cbs.id, planned_start=incident_time - timedelta(minutes=30)
        )
        change(
            "CHG-START", "CBS", app_id=app_cbs.id, planned_start=incident_time - timedelta(minutes=120)
        )
        change(
            "CHG-SUBMITTED",
            "CBS",
            app_id=app_cbs.id,
            submitted_at=incident_time - timedelta(minutes=20),
            created_at=incident_time - timedelta(hours=3),
        )
        change(
            "CHG-CLUSTER",
            "batch-platform",
            planned_start=incident_time - timedelta(minutes=45),
            impact_scope="涉及 CL-CORE 核心账务集群数据库连接调整",
        )
        change(
            "CHG-OLD", "CBS", app_id=app_cbs.id, planned_start=incident_time - timedelta(minutes=121)
        )
        change(
            "CHG-AFTER", "CBS", app_id=app_cbs.id, planned_start=incident_time + timedelta(minutes=1)
        )
        change(
            "CHG-OTHER", "OTHER", app_id=app_other.id, planned_start=incident_time - timedelta(minutes=30)
        )

        pipeline = VisualPipeline(app_id=app_cbs.id, name="核心账务发布流水线")
        db.add(pipeline)
        db.flush()

        def pipeline_run(
            app_id: int,
            version: str,
            started: datetime,
            finished: datetime | None,
            status: str = "succeeded",
        ) -> PipelineRun:
            row = PipelineRun(
                pipeline_id=pipeline.id,
                app_id=app_id,
                version_ref=version,
                status=status,
                started_at=started,
                finished_at=finished,
            )
            db.add(row)
            return row

        pipeline_run(
            app_cbs.id,
            "v3.1.0",
            incident_time - timedelta(minutes=40),
            incident_time - timedelta(minutes=20),
        )
        pipeline_run(
            app_cbs.id,
            "v3.0.9",
            incident_time - timedelta(hours=3),
            incident_time - timedelta(minutes=10),
        )
        pipeline_run(
            app_other.id,
            "v9.0.0",
            incident_time - timedelta(minutes=40),
            incident_time - timedelta(minutes=20),
        )
        pipeline_run(
            app_cbs.id,
            "v2.9.0",
            incident_time - timedelta(hours=3),
            incident_time - timedelta(minutes=121),
        )
        pipeline_run(
            app_cbs.id,
            "v4.0.0",
            incident_time + timedelta(minutes=1),
            incident_time + timedelta(minutes=5),
        )

        def audit_pipeline(
            commit_id: str, service: str, created: datetime
        ) -> ReleaseAuditPipeline:
            row = ReleaseAuditPipeline(
                commit_id=commit_id,
                branch="release/r3",
                author="tester",
                service_name=service,
                release_date="2026-12-20",
                commit_msg="连接池参数调整",
                deploy_env="prod",
                paas_status="DEPLOYED_TEST_SUCCESS",
                created_at=created,
            )
            db.add(row)
            return row

        audit_pipeline("aud-ok", "CBS", incident_time - timedelta(minutes=15))
        audit_pipeline("aud-start", "CBS", incident_time - timedelta(minutes=120))
        audit_pipeline("aud-other", "OTHER", incident_time - timedelta(minutes=15))
        audit_pipeline("aud-old", "CBS", incident_time - timedelta(minutes=121))
        audit_pipeline("aud-after", "CBS", incident_time + timedelta(minutes=1))

        def deployment(
            name: str, app_code: str, started: datetime, finished: datetime | None
        ) -> ReleaseDeploymentRun:
            row = ReleaseDeploymentRun(
                pipeline_name=name,
                pipeline_type="production",
                application=app_code,
                status="succeeded",
                started_at=started,
                finished_at=finished,
            )
            db.add(row)
            return row

        deployment(
            "DEP-OK", "CBS", incident_time - timedelta(minutes=25), incident_time - timedelta(minutes=5)
        )
        deployment(
            "DEP-OTHER", "OTHER", incident_time - timedelta(minutes=25), incident_time - timedelta(minutes=5)
        )
        deployment(
            "DEP-OLD", "CBS", incident_time - timedelta(minutes=130), incident_time - timedelta(minutes=121)
        )

        def batch(
            app_code: str, hosts: list[str], started: datetime, finished: datetime, suffix: str
        ) -> ReleaseBatchDeployment:
            row = ReleaseBatchDeployment(
                application=app_code,
                environment="production",
                hosts_json=json.dumps(hosts),
                status="succeeded",
                total_hosts=len(hosts),
                success_count=len(hosts),
                started_at=started,
                finished_at=finished,
                note=suffix,
            )
            db.add(row)
            return row

        batch(
            "batch-platform",
            ["db-core-01"],
            incident_time - timedelta(minutes=50),
            incident_time - timedelta(minutes=30),
            "cluster-host-match",
        )
        batch(
            "CBS",
            ["app-core-01"],
            incident_time - timedelta(minutes=35),
            incident_time - timedelta(minutes=15),
            "app-match",
        )
        batch(
            "OTHER",
            ["db-other-01"],
            incident_time - timedelta(minutes=35),
            incident_time - timedelta(minutes=15),
            "other",
        )
        batch(
            "CBS",
            ["app-core-01"],
            incident_time - timedelta(minutes=150),
            incident_time - timedelta(minutes=130),
            "old",
        )

        db.add_all(
            [
                ObsWikiDoc(
                    title="核心账务系统连接池耗尽故障复盘",
                    category="postmortem",
                    tags_json=json.dumps(["CBS", "连接池", "交易超时", "P99"], ensure_ascii=False),
                    summary="核心账务 CBS 连接池耗尽导致 P99 升高与交易超时",
                    content_md="复盘：连接池上限不足，高峰期重试放大，回滚参数后 P99 恢复。",
                    updated_at=incident_time - timedelta(days=3),
                ),
                ObsWikiDoc(
                    title="营业网点装修延期复盘",
                    category="postmortem",
                    tags_json=json.dumps(["ADMIN"], ensure_ascii=False),
                    summary="施工排期与供应商协调问题",
                    content_md="复盘：装修排期调整与供应商沟通。",
                    updated_at=incident_time - timedelta(days=5),
                ),
                ObsWikiDoc(
                    title="核心账务系统连接池耗尽应急Runbook",
                    category="runbook",
                    tags_json=json.dumps(["CBS", "连接池", "回滚"], ensure_ascii=False),
                    summary="CBS 连接池耗尽时扩容连接池、摘流并回滚最近参数变更",
                    content_md="步骤：确认连接池指标，冻结二次变更，回滚到上一稳定版本并观察 P99。",
                    updated_at=incident_time - timedelta(days=2),
                ),
                ObsWikiDoc(
                    title="数据中心空调制冷手册",
                    category="runbook",
                    tags_json=json.dumps(["FACILITY"], ensure_ascii=False),
                    summary="冷水机组巡检与温度控制",
                    content_md="步骤：检查冷水机组运行状态、滤网与机房温度。",
                    updated_at=incident_time - timedelta(days=2),
                ),
            ]
        )
        db.add_all(
            [
                WikiPage(
                    app_id=app_cbs.id,
                    title="CBS 交易超时历史故障复盘",
                    slug="cbs-timeout-postmortem",
                    category="postmortem",
                    content_md="核心账务 CBS 连接池耗尽导致交易超时，回滚连接池参数后恢复。",
                    updated_at=incident_time - timedelta(days=1),
                ),
                WikiPage(
                    app_id=app_cbs.id,
                    title="核心账务三环境发布与回滚手册",
                    slug="cbs-runbook",
                    category="runbook",
                    content_md="异常时回滚上一冻结包，核对 CBS 发布公告与连接池配置。",
                    updated_at=incident_time - timedelta(days=1),
                ),
                WikiPage(
                    app_id=app_other.id,
                    title="其他应用无关手册",
                    slug="other-runbook",
                    category="runbook",
                    content_md="用于其他应用的数据导出流程。",
                    updated_at=incident_time - timedelta(days=1),
                ),
            ]
        )
        db.flush()
        self_doc = ObsWikiDoc(
            title="核心账务系统交易超时 P99升高 复盘（本事件）",
            category="postmortem",
            tags_json=json.dumps(["CBS", "连接池"], ensure_ascii=False),
            summary="CBS 连接池耗尽交易超时",
            content_md="本事件自动沉淀文档，不应作为历史相似故障返回。",
            source_incident_id=incident.id,
        )
        db.add(self_doc)
        db.flush()
        incident.promoted_wiki_id = self_doc.id
        empty_incident = ObsIncident(
            code="INC-AIOPS-EMPTY",
            title="",
            summary="",
            systems_json="[]",
            created_at=incident_time,
            updated_at=incident_time,
        )
        db.add(empty_incident)
        db.commit()
        incident_id, empty_id = incident.id, empty_incident.id
    finally:
        db.close()

    with TestClient(app_obj) as client:
        path = f"/api/v1/obs-collab/incidents/{incident_id}/aiops-context"
        assert client.get(path).status_code == 401
        viewer = _login(client, "viewer_r3")
        response = client.get(path, headers=viewer)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["read_only"] is True
        assert body["window"]["minutes"] == 120
        assert body["window"]["start"].endswith("Z")
        assert body["window"]["end"].endswith("Z")
        assert body["scope"]["applications"][0]["code"] == "CBS"
        assert [item["code"] for item in body["scope"]["clusters"]] == ["CL-CORE"]
        assert set(body["scope"]["hostnames"]) == {"app-core-01", "db-core-01"}

        changes = body["related_changes"]
        change_nos = {item["change_no"] for item in changes}
        assert change_nos == {"CHG-RECENT", "CHG-START", "CHG-SUBMITTED", "CHG-CLUSTER"}
        by_no = {item["change_no"]: item for item in changes}
        assert by_no["CHG-START"]["time_basis"] == "planned_start"
        assert by_no["CHG-SUBMITTED"]["time_basis"] == "submitted_at"
        assert "cluster:CL-CORE" in by_no["CHG-CLUSTER"]["matched_by"]
        assert all(item["matched_by"] for item in changes)

        releases = body["related_releases"]
        source_counts = body["sources"]["releases"]["matched_by_source"]
        assert source_counts == {
            "pipeline_run": 2,
            "release_audit_pipeline": 2,
            "release_deployment_run": 1,
            "release_batch_deployment": 2,
        }
        assert len(releases) == 7
        pipeline_versions = {
            item["version_ref"] for item in releases if item["source"] == "pipeline_run"
        }
        assert pipeline_versions == {"v3.1.0", "v3.0.9"}
        audit_commits = {
            item["commit_id"] for item in releases if item["source"] == "release_audit_pipeline"
        }
        assert audit_commits == {"aud-ok", "aud-start"}
        batch_items = [
            item for item in releases if item["source"] == "release_batch_deployment"
        ]
        assert any("host:db-core-01" in item["matched_by"] for item in batch_items)
        assert any(item.get("note") == "app-match" for item in batch_items)
        assert not any(item.get("note") == "old" for item in batch_items)
        assert all(item["matched_by"] for item in releases)

        wiki_titles = {item["title"] for item in body["similar_wiki"]}
        assert "核心账务系统连接池耗尽故障复盘" in wiki_titles
        assert "CBS 交易超时历史故障复盘" in wiki_titles
        assert "营业网点装修延期复盘" not in wiki_titles
        assert "其他应用无关手册" not in wiki_titles
        assert not any("本事件" in title for title in wiki_titles)
        assert all(item["similarity_score"] > 0 for item in body["similar_wiki"])

        runbooks = body["recommended_runbooks"]
        runbook_titles = {item["title"] for item in runbooks}
        assert "核心账务系统连接池耗尽应急Runbook" in runbook_titles
        assert "核心账务三环境发布与回滚手册" in runbook_titles
        assert "数据中心空调制冷手册" not in runbook_titles
        assert "其他应用无关手册" not in runbook_titles
        assert all(item["category"] == "runbook" for item in runbooks)
        assert any(item["scope_matches"] for item in runbooks)
        assert len(body["sources"]["notes"]) >= 3
        assert body["sources"]["changes"]["matched"] == len(changes)
        assert body["sources"]["releases"]["matched"] == len(releases)
        assert body["sources"]["similar_wiki"]["matched"] == len(body["similar_wiki"])
        assert body["sources"]["runbooks"]["matched"] == len(runbooks)

        missing = client.get(
            "/api/v1/obs-collab/incidents/999999/aiops-context", headers=viewer
        )
        assert missing.status_code == 404
        assert "不存在" in missing.json()["detail"]

        empty = client.get(
            f"/api/v1/obs-collab/incidents/{empty_id}/aiops-context", headers=viewer
        )
        assert empty.status_code == 200, empty.text
        empty_body = empty.json()
        assert empty_body["related_changes"] == []
        assert empty_body["related_releases"] == []
        assert empty_body["similar_wiki"] == []
        assert empty_body["recommended_runbooks"] == []
        assert any("未找到" in note for note in empty_body["sources"]["notes"])
        assert any("未命中" in note for note in empty_body["sources"]["notes"])


# ---------------------------------------------------------------------------
# Regulatory flash report and MLPS evidence checklist
# ---------------------------------------------------------------------------


def _complete_report_mapping(now: datetime) -> dict[str, object]:
    actions = [
        {
            "id": 1,
            "title": "补充连接池容量告警",
            "owner": "sre",
            "due_date": "2027-01-10",
            "status": "closed",
            "evidence": "monitor://alert/pool-001",
            "completion_note": "已上线并验证",
        },
        {
            "id": 2,
            "title": "完成全链路压测",
            "owner": "qa",
            "due_date": "2027-01-20",
            "status": "closed",
            "completion_note": "压测报告已归档",
        },
    ]
    return {
        "id": 7,
        "incident_no": "MIR-2026-0002",
        "title": "核心支付系统 P1 中断",
        "severity": "P1",
        "application": "core-pay",
        "summary": "部分交易超时，已回滚并恢复。",
        "impact_scope": "手机银行与柜面支付渠道，预计影响 2 万笔交易",
        "regulatory_report": "已形成重大突发事件快报并完成监管报送登记。",
        "root_cause": "数据库连接池参数调整后容量不足",
        "rca": "容量评估未覆盖峰值重试系数，连接池耗尽。",
        "action_items_json": json.dumps(actions, ensure_ascii=False),
        "status": "closed",
        "detected_at": now,
        "resolved_at": now + timedelta(minutes=40),
        "reported_at": now + timedelta(minutes=30),
        "closed_at": now + timedelta(minutes=90),
        "created_by": "operator_r3",
        "closed_by": "admin_r3",
        "created_at": now + timedelta(minutes=1),
        "updated_at": now + timedelta(minutes=90),
    }


def _complete_evidence() -> dict[str, object]:
    return {
        "occurred_at": {"value": "2026-12-20T01:00:00Z", "source": "监控平台事件记录"},
        "customer_impact": "手机银行及柜面支付短时超时，无资金损失",
        "affected_channels": ["手机银行", "柜面"],
        "response_actions": ["回滚连接池配置", "限流并摘除异常节点", "持续观察 P99"],
        "recovery_verification": "09:40 交易成功率与 P99 恢复至基线",
        "next_steps": "完成容量告警补充与全链路压测",
        "commander": "值班指挥 A",
        "contact_name": "合规联系人 B",
        "contact_phone": "021-00000000",
        "submission_target": "属地监管机构",
        "submission_channel": "监管报送平台",
        "receipt_no": "REG-RECEIPT-0002",
        "monitoring_alert_record": "ALERT-20261220-001",
        "response_timeline": "01:00 发现；01:10 回滚；01:40 恢复",
        "emergency_plan": "核心支付系统突发事件应急预案 V3.2",
        "drill_record": "DRILL-2026-Q3-004",
        "command_record": "CMD-20261220-01",
        "customer_notice": "NOTICE-20261220-01",
        "log_retention_record": "AUDIT-EXPORT-20261220-01",
        "backup_recovery_record": "BACKUP-RESTORE-20261220-01",
        "postmortem_report": "POSTMORTEM-20261220-01",
        "plan_revision_record": "PLAN-REV-20261220-01",
    }


def test_regulatory_report_missing_items_pending_and_no_fabrication(isolated_api_factory):
    _, session_local = isolated_api_factory()
    detected = datetime(2026, 12, 20, 1, 0, 0)
    row = MajorIncidentReport(
        incident_no="MIR-2026-MISSING",
        title="核心支付 P1 中断",
        severity="P1",
        application="core-pay",
        summary="09:01 起部分交易超时",
        status="open",
        detected_at=detected,
        created_by="operator_r3",
        created_at=detected,
        updated_at=detected,
    )
    db = session_local()
    try:
        db.add(row)
        db.commit()
        db.refresh(row)
        generated = datetime(2026, 12, 20, 2, 0, 0)
        data, markdown = generate_regulatory_report(row, None, generated_at=generated)
        assert data["schema"] == "bank-major-incident-flash-report/v1"
        assert data["generated_at"] == "2026-12-20T02:00:00Z"
        assert data["incident"]["incident_no"] == "MIR-2026-MISSING"
        assert data["incident"]["reported_at"] is None
        timeliness = data["timeliness"]
        assert timeliness["status"] == "pending"
        assert timeliness["within_30_minutes"] is None
        assert timeliness["elapsed_minutes"] is None
        assert timeliness["detected_at"] == "2026-12-20T01:00:00Z"
        assert timeliness["reporting_deadline"] == "2026-12-20T01:30:00Z"
        assert timeliness["reported_at"] is None
        for key in (
            "occurred_at",
            "reported_at",
            "elapsed_minutes",
            "within_30_minutes",
            "root_cause",
            "rca",
            "recovery_verification",
            "response_actions",
            "regulatory_report",
            "receipt_no",
        ):
            assert key in data["missing_fields"], key
            assert data["field_status"][key]["status"] == "pending"
        fields = {field["key"]: field for section in data["sections"] for field in section["fields"]}
        assert fields["reported_at"]["value"] is None
        assert fields["reported_at"]["status"] == "pending"
        assert fields["reported_at"]["display"] == "未提供"
        assert fields["regulatory_report"]["value"] is None
        assert fields["detected_at"]["status"] == "provided"
        assert fields["reporting_deadline"]["source"].startswith("derived:")
        checklist = data["mlps_evidence_checklist"]
        assert len(checklist) == 16
        assert all(item["status"] == "pending" for item in checklist)
        assert all("未提供" in item["display_status"] for item in checklist)
        assert data["pending_evidence_ids"] == [f"MLPS-{i:02d}" for i in range(1, 17)]
        assert data["evidence_completeness"] == "incomplete"
        assert data["self_assessment"]["status"] == "pending"
        assert data["self_assessment"]["conclusion"] == "pending"
        assert data["action_items"] == []

        assert "# 银行业重大突发事件快报（30分钟）" in markdown
        assert "MIR-2026-MISSING" in markdown
        assert "核心支付 P1 中断" in markdown
        assert "pending / 未提供" in markdown
        assert "30分钟" in markdown
        assert "等保2.0自评证据清单" in markdown
        assert "MLPS-16" in markdown
        assert "REG-RECEIPT" not in markdown
        assert "结论：pending" in markdown

        assert render_regulatory_report_markdown(build_regulatory_report(row, None, generated_at=generated)) == markdown
        assert build_regulatory_report(row, None, generated_at=generated) == data
    finally:
        db.close()


def test_regulatory_report_complete_evidence_30min_boundary_and_not_auto_pass():
    now = datetime(2026, 12, 20, 1, 0, 0)
    report = _complete_report_mapping(now)
    evidence = _complete_evidence()
    data, markdown = generate_regulatory_report(
        report, evidence, generated_at=datetime(2026, 12, 20, 3, 0, 0)
    )
    timeliness = data["timeliness"]
    assert timeliness["status"] == "on_time"
    assert timeliness["within_30_minutes"] is True
    assert timeliness["elapsed_minutes"] == pytest.approx(30.0)
    assert timeliness["reported_at"] == "2026-12-20T01:30:00Z"
    assert timeliness["reporting_deadline"] == "2026-12-20T01:30:00Z"
    assert data["missing_fields"] == []
    assert len(data["provided_fields"]) == len(data["field_status"])
    fields = {field["key"]: field for section in data["sections"] for field in section["fields"]}
    assert fields["occurred_at"]["value"] == "2026-12-20T01:00:00Z"
    assert fields["commander"]["value"] == "值班指挥 A"
    assert fields["receipt_no"]["value"] == "REG-RECEIPT-0002"
    assert all(field["status"] == "provided" for field in fields.values())

    checklist = data["mlps_evidence_checklist"]
    assert all(item["status"] == "provided" for item in checklist)
    assert all(item["display_status"] == "已提供（待复核）" for item in checklist)
    assert data["pending_evidence_ids"] == []
    assert data["evidence_completeness"] == "complete"
    assert data["self_assessment"]["status"] == "pending"
    assert data["self_assessment"]["conclusion"] == "pending"
    assert data["self_assessment"]["evidence_summary"] == {
        "total": 16,
        "provided": 16,
        "pending": 0,
    }
    closure = next(item for item in checklist if item["id"] == "MLPS-09")
    assert closure["status"] == "provided"
    assert closure["value"]["closed"] == 2
    assert len(data["action_items"]) == 2

    for expected in (
        "银行业重大突发事件快报（30分钟）",
        "MIR-2026-0002",
        "核心支付系统 P1 中断",
        "业务影响范围评估",
        "回滚连接池配置",
        "REG-RECEIPT-0002",
        "MLPS-01",
        "MLPS-16",
        "已提供（待复核）",
        "待人工复核，不自动出具符合性结论",
        "补充连接池容量告警",
        "monitor://alert/pool-001",
    ):
        assert expected in markdown, expected
    assert "结论：pending" in markdown

    overdue = dict(report)
    overdue["reported_at"] = now + timedelta(minutes=31)
    overdue_data = build_regulatory_report(overdue, evidence)
    assert overdue_data["timeliness"]["status"] == "overdue"
    assert overdue_data["timeliness"]["within_30_minutes"] is False
    assert overdue_data["timeliness"]["elapsed_minutes"] == pytest.approx(31.0)

    partial = dict(report)
    broken_actions = [
        {"id": 1, "title": "关闭但无闭环证据", "status": "closed"}
    ]
    partial["action_items_json"] = json.dumps(broken_actions, ensure_ascii=False)
    partial_evidence = dict(evidence)
    partial_evidence.pop("remediation_evidence", None)
    partial_data = build_regulatory_report(partial, partial_evidence)
    closure = next(
        item for item in partial_data["mlps_evidence_checklist"] if item["id"] == "MLPS-09"
    )
    assert closure["status"] == "pending"
    assert "闭环证据" in closure["gap"]
    assert "MLPS-09" in partial_data["pending_evidence_ids"]

    opened = dict(report)
    open_actions = [{"id": 1, "title": "未关闭整改项", "status": "open"}]
    opened["action_items_json"] = json.dumps(open_actions, ensure_ascii=False)
    open_data = build_regulatory_report(opened, evidence)
    closure = next(
        item for item in open_data["mlps_evidence_checklist"] if item["id"] == "MLPS-09"
    )
    assert closure["status"] == "pending"
    assert "未闭环" in closure["gap"]

    bad_order = dict(report)
    bad_order["reported_at"] = now - timedelta(minutes=1)
    bad_order_data = build_regulatory_report(bad_order, evidence)
    assert bad_order_data["timeliness"]["status"] == "invalid"
    assert bad_order_data["timeliness"]["within_30_minutes"] is None
