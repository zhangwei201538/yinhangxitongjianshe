"""D-36: recursive CMDB impact (host/middleware) and pluggable discovery honesty tests."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

import backend.service_portal.service as portal_service
from backend.api.cmdb import router as cmdb_router
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, AppServer
from backend.models.models import ServerAsset, User
from backend.services.audit_service import verify_audit_chain

PASSWORD = "Cmdb-Round3-123!"


def _seed_users(session_local) -> dict[str, int]:
    ids: dict[str, int] = {}
    db = session_local()
    try:
        for username, role in (("admin", "admin"), ("operator", "operator"), ("viewer", "viewer")):
            row = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role=role,
                is_active=True,
            )
            db.add(row)
            db.flush()
            ids[username] = int(row.id)
        db.commit()
    finally:
        db.close()
    return ids


def _login(app_obj, username: str) -> TestClient:
    client = TestClient(app_obj)
    response = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})
    return client


def _cmdb_app(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(cmdb_router)
    ids = _seed_users(session_local)
    return app_obj, session_local, ids


def _seed_impact_graph(session_local, admin_id: int):
    db = session_local()
    try:
        now = utc_now()

        def _app(code, name, tier, department, owner="", ops_owner="", owner_user_id=None):
            row = Application(
                code=code,
                name=name,
                tier=tier,
                department=department,
                owner_username=owner,
                ops_owner_username=ops_owner,
                owner_user_id=owner_user_id,
                status="active",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            db.flush()
            return row

        core = _app("PAY-CORE", "核心支付", "tier1", "零售金融", "pay_owner", "ops_core")
        gateway = _app("PAY-GW", "渠道网关", "tier2", "零售金融", "gw_owner", "ops_gateway")
        channel = _app("MOBILE", "手机银行", "C", "渠道与运营", "mobile_owner")
        risk = _app("RISK", "实时风控", "A", "风险管理", owner_user_id=admin_id)
        bound = _app("BOUND", "绑定直连应用", "C", "零售金融")
        host = ServerAsset(
            hostname="pay-db-01",
            ip="10.30.0.10",
            auth_type="password",
            status="online",
            description="核心支付数据库主机",
        )
        other_asset = ServerAsset(hostname="unrelated-01", ip="10.30.0.99", auth_type="password", status="online")
        db.add_all([host, other_asset])
        db.flush()
        db.add(AppServer(app_id=int(bound.id), server_id=int(host.id), env="prod", role_label="app"))
        db.commit()
        return {
            "core": int(core.id),
            "gateway": int(gateway.id),
            "channel": int(channel.id),
            "risk": int(risk.id),
            "bound": int(bound.id),
            "host_id": int(host.id),
            "other_asset_id": int(other_asset.id),
        }
    finally:
        db.close()


def _register_edges(client: TestClient, ids: dict[str, int]) -> None:
    edges = [
        {
            "source_type": "application",
            "source_id": ids["core"],
            "source_name": "PAY-CORE",
            "target_type": "host",
            "target_id": "pay-db-01",
            "target_name": "pay-db-01",
            "relation_type": "runs_on",
            "criticality": "critical",
        },
        {
            "source_type": "application",
            "source_id": ids["gateway"],
            "source_name": "PAY-GW",
            "target_type": "application",
            "target_id": ids["core"],
            "target_name": "PAY-CORE",
            "relation_type": "calls",
            "criticality": "high",
        },
        {
            "source_type": "application",
            "source_id": ids["channel"],
            "source_name": "MOBILE",
            "target_type": "application",
            "target_id": ids["gateway"],
            "target_name": "PAY-GW",
            "relation_type": "calls",
            "criticality": "medium",
        },
        {
            "source_type": "application",
            "source_id": ids["core"],
            "source_name": "PAY-CORE",
            "target_type": "middleware",
            "target_id": "mw-redis-01",
            "target_name": "mw-redis-01",
            "relation_type": "uses",
            "criticality": "high",
        },
        {
            "source_type": "application",
            "source_id": ids["risk"],
            "source_name": "RISK",
            "target_type": "middleware",
            "target_id": "mw-redis-01",
            "target_name": "mw-redis-01",
            "relation_type": "uses",
            "criticality": "critical",
        },
    ]
    for edge in edges:
        response = client.post("/api/v1/cmdb/dependencies", json=edge)
        assert response.status_code == 201, response.text


def test_topology_impact_returns_recursive_financial_product_lines_tiers_owners_and_bindings(
    isolated_api_factory,
):
    app_obj, session_local, ids = _cmdb_app(isolated_api_factory)
    graph = _seed_impact_graph(session_local, ids["admin"])
    with _login(app_obj, "admin") as admin, _login(app_obj, "viewer") as viewer:
        _register_edges(admin, graph)
        host_response = admin.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"]}
        )
        assert host_response.status_code == 200, host_response.text
        host_body = host_response.json()
        assert host_body["node"]["type"] == "host"
        assert host_body["node"]["hostname"] == "pay-db-01"
        assert host_body["node"]["asset_id"] == graph["host_id"]
        host_apps = {item["code"]: item for item in host_body["affected_applications"]}
        assert set(host_apps) == {"PAY-CORE", "BOUND", "PAY-GW", "MOBILE"}
        assert "RISK" not in host_apps
        assert host_apps["PAY-CORE"]["depth"] == 1
        assert host_apps["BOUND"]["depth"] == 1
        assert host_apps["PAY-GW"]["depth"] == 2
        assert host_apps["MOBILE"]["depth"] == 3
        assert host_apps["PAY-CORE"]["tier"] == "A" and host_apps["PAY-CORE"]["classification"] == "core"
        assert host_apps["PAY-CORE"]["owner_username"] == "pay_owner"
        assert host_apps["PAY-CORE"]["ops_owner_username"] == "ops_core"
        assert host_apps["PAY-CORE"]["product_line"] == "零售金融"
        assert host_apps["PAY-CORE"]["owners"]["business"] == "pay_owner"
        assert host_apps["PAY-GW"]["tier"] == "B" and host_apps["PAY-GW"]["classification"] == "important"
        assert host_apps["MOBILE"]["via_relation"] == "calls"
        assert host_apps["BOUND"]["via_origin"] == "app_server_binding"
        assert host_apps["MOBILE"]["path"] == ["手机银行", "渠道网关", "核心支付", "pay-db-01"]
        assert host_body["highest_tier"] == "A"
        assert host_body["highest_classification"] == "core"
        assert host_body["affected_count"] == 4
        lines = {line["product_line"]: line for line in host_body["affected_product_lines"]}
        assert set(lines) == {"零售金融", "渠道与运营"}
        assert lines["零售金融"]["application_count"] == 3
        assert lines["零售金融"]["highest_tier"] == "A"
        assert lines["零售金融"]["owners"]["business"] == ["gw_owner", "pay_owner"]
        assert lines["零售金融"]["owners"]["ops"] == ["ops_core", "ops_gateway"]
        assert lines["渠道与运营"]["owners"]["business"] == ["mobile_owner"]

        generic_host = viewer.get("/api/v1/cmdb/topology/impact", params={"id": str(graph["host_id"])})
        assert generic_host.status_code == 200
        assert {item["code"] for item in generic_host.json()["affected_applications"]} == set(host_apps)
        for params in (
            {"node_id": str(graph["host_id"])},
            {"node_id": "pay-db-01"},
            {"id": "pay-db-01"},
        ):
            same = viewer.get("/api/v1/cmdb/topology/impact", params=params)
            assert same.status_code == 200, (params, same.text)
            assert same.json()["affected_count"] == 4
        by_hostname_fqdn = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"], "node_type": "host"}
        )
        assert by_hostname_fqdn.status_code == 200

        middleware = viewer.get("/api/v1/cmdb/topology/impact", params={"node_id": "mw-redis-01"})
        assert middleware.status_code == 200, middleware.text
        mid_body = middleware.json()
        assert mid_body["node"]["type"] == "middleware"
        mid_apps = {item["code"]: item for item in mid_body["affected_applications"]}
        assert set(mid_apps) == {"PAY-CORE", "RISK", "PAY-GW", "MOBILE"}
        assert mid_apps["PAY-CORE"]["depth"] == 1
        assert mid_apps["PAY-CORE"]["via_relation"] == "uses"
        assert mid_apps["RISK"]["depth"] == 1
        assert mid_apps["RISK"]["product_line"] == "风险管理"
        assert mid_apps["RISK"]["owner_username"] == "admin"
        assert mid_apps["RISK"]["owners"]["business"] == "admin"
        assert mid_apps["PAY-GW"]["depth"] == 2 and mid_apps["MOBILE"]["depth"] == 3
        assert mid_body["highest_tier"] == "A"
        mid_lines = {line["product_line"]: line for line in mid_body["affected_product_lines"]}
        assert set(mid_lines) == {"零售金融", "风险管理", "渠道与运营"}
        assert mid_lines["风险管理"]["owners"]["business"] == ["admin"]
        explicit_mid = viewer.get(
            "/api/v1/cmdb/topology/impact",
            params={"node_type": "middleware", "node_id": "mw-redis-01"},
        )
        assert explicit_mid.status_code == 200
        assert {item["code"] for item in explicit_mid.json()["affected_applications"]} == set(mid_apps)

        # A dependency cycle must not duplicate apps or loop forever.
        cycle = admin.post(
            "/api/v1/cmdb/dependencies",
            json={
                "source_type": "application",
                "source_id": graph["core"],
                "source_name": "PAY-CORE",
                "target_type": "application",
                "target_id": graph["gateway"],
                "target_name": "PAY-GW",
                "relation_type": "calls",
                "criticality": "medium",
            },
        )
        assert cycle.status_code == 201, cycle.text
        after_cycle = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"]}
        ).json()
        assert after_cycle["affected_count"] == 4
        assert len({item["code"] for item in after_cycle["affected_applications"]}) == 4
        assert {item["code"]: item["depth"] for item in after_cycle["affected_applications"]}["PAY-CORE"] == 1

        # Existing /cmdb/impact endpoint stays backwards compatible.
        legacy = admin.get(
            "/api/v1/cmdb/impact", params={"node_type": "host", "node_id": "pay-db-01"}
        )
        assert legacy.status_code == 200
        assert {item["code"] for item in legacy.json()["affected_applications"]} >= {"PAY-CORE", "PAY-GW"}
        standalone = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["other_asset_id"]}
        )
        assert standalone.status_code == 200
        assert standalone.json()["affected_count"] == 0
        assert standalone.json()["affected_product_lines"] == []
        assert standalone.json()["highest_tier"] is None
        assert standalone.json()["highest_classification"] is None


def test_topology_impact_rejects_missing_ambiguous_unknown_and_invalid_params(isolated_api_factory):
    app_obj, session_local, ids = _cmdb_app(isolated_api_factory)
    graph = _seed_impact_graph(session_local, ids["admin"])
    with _login(app_obj, "viewer") as viewer:
        assert viewer.get("/api/v1/cmdb/topology/impact").status_code == 400
        assert viewer.get(
            "/api/v1/cmdb/topology/impact",
            params={"asset_id": graph["host_id"], "node_id": "pay-db-01"},
        ).status_code == 400
        assert viewer.get("/api/v1/cmdb/topology/impact", params={"asset_id": 999999}).status_code == 404
        assert viewer.get(
            "/api/v1/cmdb/topology/impact", params={"node_id": "no-such-middleware"}
        ).status_code == 404
        assert viewer.get(
            "/api/v1/cmdb/topology/impact", params={"node_type": "host", "node_id": "no-such-host"}
        ).status_code == 404
        assert viewer.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"], "node_type": "middleware"}
        ).status_code == 400
        assert viewer.get(
            "/api/v1/cmdb/topology/impact", params={"node_id": "x", "node_type": "invalid-type"}
        ).status_code == 400
    without_token = TestClient(app_obj)
    assert without_token.get("/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"]}).status_code == 401


def test_discovery_unconfigured_is_explicit_zero_and_requires_operator(isolated_api_factory, monkeypatch):
    monkeypatch.delenv("OPS_K8S_DISCOVERY_URL", raising=False)
    monkeypatch.delenv("OPS_PROMETHEUS_DISCOVERY_URL", raising=False)
    app_obj, session_local, _ids = _cmdb_app(isolated_api_factory)
    with _login(app_obj, "operator") as operator, _login(app_obj, "viewer") as viewer:
        providers = viewer.get("/api/v1/cmdb/discovery/providers")
        assert providers.status_code == 200
        by_name = {entry["provider"]: entry for entry in providers.json()["providers"]}
        assert by_name["k8s"]["configured"] is False
        assert by_name["prometheus"]["configured"] is False
        assert by_name["k8s"]["missing_config"] == ["OPS_K8S_DISCOVERY_URL"]
        assert by_name["prometheus"]["missing_config"] == ["OPS_PROMETHEUS_DISCOVERY_URL"]
        assert "token" not in json.dumps(by_name).lower()
        for provider in ("k8s", "prometheus"):
            response = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": provider})
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "unconfigured"
            assert body["provider"] == provider
            assert body["created"] == body["updated"] == body["discovered"] == 0
            assert body["missing_config"]
            assert body["items"] == []
        path_call = operator.post("/api/v1/cmdb/discovery/k8s/sync")
        assert path_call.status_code == 200 and path_call.json()["status"] == "unconfigured"
        assert viewer.post("/api/v1/cmdb/discovery/sync", json={"provider": "k8s"}).status_code == 403
        assert operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "unknown-provider"}).status_code == 400
        assert operator.post(
            "/api/v1/cmdb/discovery/sync", json={"provider": "k8s", "extra": True}
        ).status_code == 422
    with session_local() as db:
        assert db.query(ServerAsset).count() == 0
    without_token = TestClient(app_obj)
    assert without_token.post("/api/v1/cmdb/discovery/sync", json={"provider": "k8s"}).status_code == 401


class _FakeProvider(portal_service.DiscoveryProvider):
    name = "fake-d36"
    required_env = ("OPS_FAKE_D36_URL",)

    def __init__(self):
        self.node_status = "online"
        self.fail = False

    def fetch(self):
        if self.fail:
            raise portal_service.DiscoveryFetchError("测试发现源不可用")
        return [
            portal_service.DiscoveredAsset(
                hostname="fake-node-1",
                ip="10.50.0.8",
                status=self.node_status,
                group_name="Fake 集群",
                region="shanghai",
                tags=("discovered:fake-d36",),
                description="插件发现节点",
            ),
            portal_service.DiscoveredAsset(
                hostname="manual-host",
                ip="10.50.0.9",
                status="offline",
                tags=("discovered:fake-d36",),
            ),
        ]


def test_discovery_plugin_sync_is_idempotent_dry_run_safe_and_never_overwrites_manual_assets(
    isolated_api_factory, monkeypatch
):
    app_obj, session_local, _ids = _cmdb_app(isolated_api_factory)
    monkeypatch.setenv("OPS_FAKE_D36_URL", "http://fake-discovery.invalid")
    provider = _FakeProvider()
    monkeypatch.setitem(portal_service._DISCOVERY_REGISTRY, "fake-d36", provider)
    with session_local() as db:
        db.add(
            ServerAsset(
                hostname="manual-host",
                ip="10.50.0.99",
                auth_type="password",
                status="online",
                group_name="人工纳管",
                tags=json.dumps(["manual-curated"], ensure_ascii=False),
                description="手工维护资产",
            )
        )
        db.commit()
    with _login(app_obj, "operator") as operator:
        listed = operator.get("/api/v1/cmdb/discovery/providers").json()["providers"]
        provider_status = next(entry for entry in listed if entry["provider"] == "fake-d36")
        assert provider_status["configured"] is True and provider_status["status"] == "configured"
        dry = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "fake-d36", "dry_run": True})
        assert dry.status_code == 200, dry.text
        assert dry.json()["status"] == "success"
        assert dry.json()["dry_run"] is True
        assert dry.json()["created"] == 1 and dry.json()["skipped_manual"] == 1
        with session_local() as db:
            assert db.query(ServerAsset).count() == 1
        first = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "fake-d36"})
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["status"] == "success"
        assert first_body["discovered"] == 2 and first_body["created"] == 1
        assert first_body["updated"] == 0 and first_body["skipped_manual"] == 1
        assert first_body["failed"] == 0
        with session_local() as db:
            rows = {row.hostname: row for row in db.query(ServerAsset).all()}
            assert set(rows) == {"manual-host", "fake-node-1"}
            created = rows["fake-node-1"]
            assert created.auth_type == "password"
            assert created.ip == "10.50.0.8" and created.status == "online"
            assert created.cpu_usage == 0.0 and created.mem_usage == 0.0 and created.disk_usage == 0.0
            assert created.last_heartbeat is None
            assert created.group_name == "Fake 集群" and created.region == "shanghai"
            tags = json.loads(created.tags)
            assert "managed-by:fake-d36" in tags
            manual = rows["manual-host"]
            assert manual.auth_type == "password"
            assert manual.ip == "10.50.0.99" and manual.status == "online"
            assert manual.group_name == "人工纳管"
            assert json.loads(manual.tags) == ["manual-curated"]
        provider.node_status = "offline"
        second = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "fake-d36"})
        assert second.status_code == 200
        assert second.json()["status"] == "success"
        assert second.json()["created"] == 0 and second.json()["updated"] == 1
        assert second.json()["unchanged"] == 0 and second.json()["skipped_manual"] == 1
        with session_local() as db:
            rows = {row.hostname: row for row in db.query(ServerAsset).all()}
            assert rows["fake-node-1"].status == "offline"
            assert rows["manual-host"].status == "online"
            assert db.query(ServerAsset).count() == 2
        third = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "fake-d36"})
        assert third.json()["status"] == "success"
        assert third.json()["unchanged"] == 1 and third.json()["updated"] == 0
        assert third.json()["skipped_manual"] == 1
        provider.fail = True
        failed = operator.post("/api/v1/cmdb/discovery/sync", json={"provider": "fake-d36"})
        assert failed.status_code == 200
        assert failed.json()["status"] == "failed"
        assert failed.json()["created"] == 0 and failed.json()["updated"] == 0
        assert "不可用" in failed.json()["message"]
        with session_local() as db:
            assert db.query(ServerAsset).count() == 2
    with session_local() as db:
        assert verify_audit_chain(db)["ok"] is True


def test_builtin_k8s_and_prometheus_providers_parse_real_payload_shapes(isolated_api_factory, monkeypatch):
    app_obj, session_local, _ids = _cmdb_app(isolated_api_factory)
    calls = []

    def fake_http_get_json(url, *, headers=None, ssl_context=None):
        calls.append((url, dict(headers or {})))
        if url.endswith("/api/v1/nodes"):
            return {
                "items": [
                    {
                        "metadata": {
                            "name": "k8s-node-1",
                            "labels": {"topology.kubernetes.io/region": "cn-east-1"},
                        },
                        "status": {
                            "addresses": [{"type": "InternalIP", "address": "10.60.0.5"}],
                            "conditions": [{"type": "Ready", "status": "True"}],
                            "nodeInfo": {"osImage": "Ubuntu 24.04", "kubeletVersion": "v1.31.0"},
                        },
                    }
                ]
            }
        if url.endswith("/api/v1/targets"):
            return {
                "status": "success",
                "data": {
                    "activeTargets": [
                        {"labels": {"instance": "10.60.0.6:9100", "job": "node-exporter"}, "health": "up"},
                        {"labels": {"instance": "prom-node-b:9100", "job": "node"}, "health": "down"},
                    ]
                },
            }
        raise AssertionError(f"unexpected discovery URL {url}")

    monkeypatch.setattr(portal_service, "_http_get_json", fake_http_get_json)
    monkeypatch.setenv("OPS_K8S_DISCOVERY_URL", "https://k8s.example.test:6443")
    monkeypatch.setenv("OPS_K8S_DISCOVERY_TOKEN", "unit-test-token")
    monkeypatch.setenv("OPS_PROMETHEUS_DISCOVERY_URL", "http://prometheus.example.test:9090")
    with _login(app_obj, "admin") as admin:
        k8s = admin.post("/api/v1/cmdb/discovery/sync", json={"provider": "k8s"})
        assert k8s.status_code == 200, k8s.text
        assert k8s.json()["status"] == "success" and k8s.json()["created"] == 1
        prom = admin.post("/api/v1/cmdb/discovery/prometheus/sync")
        assert prom.status_code == 200, prom.text
        assert prom.json()["status"] == "success" and prom.json()["discovered"] == 2
        assert prom.json()["created"] == 2
    assert calls[0][0] == "https://k8s.example.test:6443/api/v1/nodes"
    assert calls[0][1]["Authorization"] == "Bearer unit-test-token"
    assert calls[1][0] == "http://prometheus.example.test:9090/api/v1/targets"
    with session_local() as db:
        rows = {row.hostname: row for row in db.query(ServerAsset).all()}
        assert set(rows) == {"k8s-node-1", "10.60.0.6", "prom-node-b"}
        k8s_asset = rows["k8s-node-1"]
        assert k8s_asset.ip == "10.60.0.5" and k8s_asset.status == "online"
        assert k8s_asset.region == "cn-east-1" and k8s_asset.os_info == "Ubuntu 24.04"
        assert k8s_asset.auth_type == "password" and k8s_asset.cpu_usage == 0.0
        prom_up = rows["10.60.0.6"]
        assert prom_up.ip == "10.60.0.6" and prom_up.status == "online"
        assert any("prometheus:job=node-exporter" in tag for tag in json.loads(prom_up.tags))
        prom_down = rows["prom-node-b"]
        assert prom_down.ip == "" and prom_down.status == "offline"
        assert verify_audit_chain(db)["ok"] is True


# ---------------------------------------------------------------------------
# D-45: graph mode for the A-30 business impact topology tab (shared contract C2)
# ---------------------------------------------------------------------------


def _register_cluster_edge(client: TestClient, ids: dict[str, int]) -> None:
    response = client.post(
        "/api/v1/cmdb/dependencies",
        json={
            "source_type": "application",
            "source_id": ids["core"],
            "source_name": "PAY-CORE",
            "target_type": "cluster",
            "target_id": "cluster-pay-01",
            "target_name": "支付生产集群",
            "relation_type": "runs_on",
            "criticality": "high",
        },
    )
    assert response.status_code == 201, response.text


def test_topology_graph_mode_returns_nodes_links_and_impacted_scope(isolated_api_factory):
    app_obj, session_local, ids = _cmdb_app(isolated_api_factory)
    graph = _seed_impact_graph(session_local, ids["admin"])
    with _login(app_obj, "admin") as admin, _login(app_obj, "viewer") as viewer:
        _register_edges(admin, graph)
        _register_cluster_edge(admin, graph)

        response = viewer.get("/api/v1/cmdb/topology/impact", params={"mode": "graph"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "graph"
        assert body["data_source"] == "cmdb_dependency_graph"
        assert body["focus_node_id"] is None
        assert isinstance(body["nodes"], list) and body["nodes"]

        node_ids = {item["id"] for item in body["nodes"]}
        assert f"application:{graph['core']}" in node_ids
        assert f"application:{graph['gateway']}" in node_ids
        assert f"host:{graph['host_id']}" in node_ids
        assert "middleware:mw-redis-01" in node_ids
        assert "cluster:cluster-pay-01" in node_ids
        assert all(item["category"] in {"application", "host", "middleware", "cluster"} for item in body["nodes"])
        assert all(item["node_type"] == item["category"] for item in body["nodes"])
        host_node = next(item for item in body["nodes"] if item["id"] == f"host:{graph['host_id']}")
        assert host_node["hostname"] == "pay-db-01" and host_node["asset_id"] == graph["host_id"]
        app_node = next(item for item in body["nodes"] if item["id"] == f"application:{graph['core']}")
        assert app_node["name"] == "核心支付" and app_node["product_line"] == "零售金融"
        assert app_node["tier"] == "A"

        assert body["links"], body
        link_sources = {value for link in body["links"] for value in (link["source"], link["target"])}
        assert link_sources <= node_ids
        assert any(
            link["source"] == f"application:{graph['core']}"
            and link["target"] == f"host:{graph['host_id']}"
            and link["relation_type"] == "runs_on"
            and link["criticality"] == "critical"
            for link in body["links"]
        )

        focused = viewer.get(
            "/api/v1/cmdb/topology/impact",
            params={"mode": "graph", "focus": f"host:{graph['host_id']}"},
        )
        assert focused.status_code == 200, focused.text
        focused_body = focused.json()
        assert focused_body["focus_node_id"] == f"host:{graph['host_id']}"
        assert focused_body["impacted_node_ids"][0] == f"host:{graph['host_id']}"
        assert f"application:{graph['core']}" in focused_body["impacted_node_ids"]
        assert f"application:{graph['gateway']}" in focused_body["impacted_node_ids"]
        assert set(focused_body["impacted_business_lines"]) >= {"零售金融", "渠道与运营"}

        empty_focus = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"mode": "graph", "focus": ""}
        )
        assert empty_focus.status_code == 200, empty_focus.text
        empty_body = empty_focus.json()
        assert empty_body["focus_node_id"] is None
        assert {item["id"] for item in empty_body["nodes"]} == node_ids
        assert empty_body["impacted_node_ids"] == [] and empty_body["impacted_business_lines"] == []

        unknown = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"mode": "graph", "focus": "host:999999"}
        )
        assert unknown.status_code == 404, unknown.text
        assert unknown.json() == {"detail": "拓扑节点不存在"}

    unauthenticated = TestClient(app_obj)
    assert unauthenticated.get(
        "/api/v1/cmdb/topology/impact", params={"mode": "graph"}
    ).status_code == 401


def test_topology_graph_mode_empty_database_returns_empty_graph(isolated_api_factory):
    app_obj, session_local, _ids = _cmdb_app(isolated_api_factory)
    with _login(app_obj, "viewer") as viewer:
        response = viewer.get("/api/v1/cmdb/topology/impact", params={"mode": "graph"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["mode"] == "graph"
        assert body["nodes"] == [] and body["links"] == []
        assert body["impacted_node_ids"] == [] and body["impacted_business_lines"] == []
        assert body["focus_node_id"] is None
        assert body["data_source"] == "cmdb_dependency_graph"


def test_topology_graph_mode_keeps_legacy_behavior_without_or_with_other_mode(isolated_api_factory):
    app_obj, session_local, ids = _cmdb_app(isolated_api_factory)
    graph = _seed_impact_graph(session_local, ids["admin"])
    with _login(app_obj, "viewer") as viewer:
        legacy = viewer.get(
            "/api/v1/cmdb/topology/impact", params={"asset_id": graph["host_id"]}
        )
        assert legacy.status_code == 200, legacy.text
        legacy_body = legacy.json()
        assert "nodes" not in legacy_body and "impacted_node_ids" not in legacy_body
        assert "affected_applications" in legacy_body

        other_mode = viewer.get(
            "/api/v1/cmdb/topology/impact",
            params={"mode": "legacy", "asset_id": graph["host_id"]},
        )
        assert other_mode.status_code == 200, other_mode.text
        assert other_mode.json() == legacy_body
