"""基础设施与运维中心 (bank-infra-ops) API、RBAC 与审计测试。"""

import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.infra_ops.main import app as infra_app
from backend.infra_ops.main import create_infra_app
from backend.infra_ops.seed import DEMO_CLUSTERS, DEMO_HOSTS, seed_infra_demo
from backend.models.infra_ops import (
    DrDrill,
    HostInspection,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)
from backend.models.models import AuditLog, User


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _user(username: str, role: str, password: str = "Pass1234!") -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    full_name=f"测试{role}",
                    role=role,
                    email=f"{username}@bank.local",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def _make_cluster(client: TestClient, headers: dict, suffix: str) -> int:
    resp = client.post(
        "/api/v1/infra/clusters",
        headers=headers,
        json={"code": f"CL-T-{suffix}", "name": f"测试集群-{suffix}", "description": "pytest"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_infra_demo_seed_is_idempotent():
    db = SessionLocal()
    try:
        seed_infra_demo(db)
        seed_infra_demo(db)
        codes = [c[0] for c in DEMO_CLUSTERS]
        clusters = db.query(InfraCluster).filter(InfraCluster.code.in_(codes)).all()
        assert len(clusters) == 4
        hostnames = [h[0] for h in DEMO_HOSTS]
        hosts = db.query(InfraHost).filter(InfraHost.hostname.in_(hostnames)).count()
        assert hosts == len(DEMO_HOSTS) == 18
        ids = [c.id for c in clusters]
        assert db.query(MiddlewareParam).filter(MiddlewareParam.cluster_id.in_(ids)).count() >= 9
        assert db.query(NetworkPolicy).filter(NetworkPolicy.cluster_id.in_(ids)).count() >= 7
        assert db.query(DrDrill).filter(DrDrill.code.in_(["DR-2026-001", "DR-2026-002"])).count() == 2
    finally:
        db.close()


def test_infra_health_and_auth_required():
    with TestClient(infra_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["service"] == "bank-infra-ops"
        assert client.get("/health/ready").json()["status"] == "ready"
        assert client.get("/api/v1/infra/overview").status_code == 401
        assert client.get("/api/v1/infra/hosts").status_code == 401
        assert client.post("/api/v1/infra/clusters", json={"code": "X", "name": "xx"}).status_code == 401


def test_infra_rbac_and_full_workflow():
    suffix = uuid.uuid4().hex[:8]
    viewer_name = f"infra_viewer_{suffix}"
    operator_name = f"infra_operator_{suffix}"
    _user(viewer_name, "viewer")
    _user(operator_name, "operator")

    with TestClient(infra_app) as client:
        admin = _login(client, "admin", "admin123")
        viewer = _login(client, viewer_name, "Pass1234!")
        operator = _login(client, operator_name, "Pass1234!")

        cluster_id = _make_cluster(client, admin, suffix)

        # viewer: read allowed, all writes denied
        assert client.get("/api/v1/infra/overview", headers=viewer).status_code == 200
        assert client.get("/api/v1/infra/clusters", headers=viewer).status_code == 200
        host_payload = {
            "cluster_id": cluster_id,
            "hostname": f"t-host-{suffix}",
            "role": "测试应用节点",
            "ip": "10.99.0.11",
            "port": 22,
            "ssh_user": "ops",
            "env": "生产",
            "idc": "张江",
            "spec": "8C / 32G",
            "os_info": "Kylin V10",
            "key_state": "trusted",
            "fingerprint": "ab" * 32,
            "status": "online",
        }
        assert client.post("/api/v1/infra/hosts", headers=viewer, json=host_payload).status_code == 403
        assert (
            client.post(
                "/api/v1/infra/hosts/inspect-batch", headers=viewer, json={"cluster_id": cluster_id}
            ).status_code
            == 403
        )

        # operator: host CRUD except delete (admin only)
        created = client.post("/api/v1/infra/hosts", headers=operator, json=host_payload)
        assert created.status_code == 201, created.text
        host = created.json()
        host_id = host["id"]
        assert host["status"] == "online"
        assert client.post("/api/v1/infra/hosts", headers=operator, json=host_payload).status_code == 409
        updated = client.put(
            f"/api/v1/infra/hosts/{host_id}", headers=operator, json={"role": "核心应用节点", "conn_timeout": 20}
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["role"] == "核心应用节点"
        assert updated.json()["conn_timeout"] == 20

        # filtered listing
        listed = client.get(
            "/api/v1/infra/hosts", headers=viewer, params={"cluster_id": cluster_id, "q": f"t-host-{suffix}"}
        )
        assert listed.status_code == 200
        assert [h["hostname"] for h in listed.json()] == [host_payload["hostname"]]

        # inspect single + batch, offline failure
        offline = client.post(
            "/api/v1/infra/hosts",
            headers=operator,
            json={
                **host_payload,
                "hostname": f"t-offline-{suffix}",
                "ip": "10.99.0.12",
                "status": "offline",
                "latency_ms": None,
            },
        )
        assert offline.status_code == 201, offline.text
        offline_id = offline.json()["id"]
        insp = client.post(f"/api/v1/infra/hosts/{host_id}/inspect", headers=operator, json={"live_probe": False})
        assert insp.status_code == 200, insp.text
        assert insp.json()["status"] == "passed"
        assert insp.json()["inspected_by"] == operator_name
        failed = client.post(f"/api/v1/infra/hosts/{offline_id}/inspect", headers=operator)
        assert failed.status_code == 200, failed.text
        assert failed.json()["status"] == "failed"
        assert any("离线" in issue for issue in failed.json()["issues"])
        batch = client.post("/api/v1/infra/hosts/inspect-batch", headers=operator, json={"cluster_id": cluster_id})
        assert batch.status_code == 200, batch.text
        assert batch.json()["total"] == 2
        history = client.get("/api/v1/infra/inspections", headers=viewer, params={"cluster_id": cluster_id})
        assert history.status_code == 200
        assert len(history.json()) >= 3
        assert client.get("/api/v1/infra/hosts", headers=viewer, params={"cluster_id": cluster_id}).json()[0][
            "last_inspected_at"
        ]

        # DR drill: create -> execute -> rollback, invalid transitions
        drill_resp = client.post(
            "/api/v1/infra/dr-drills",
            headers=operator,
            json={
                "cluster_id": cluster_id,
                "name": f"灾备演练-{suffix}",
                "mode": "switchover",
                "target_rpo_seconds": 5,
                "target_rto_seconds": 300,
                "note": "pytest",
            },
        )
        assert drill_resp.status_code == 201, drill_resp.text
        drill = drill_resp.json()
        assert drill["status"] == "planned"
        assert len(drill["steps"]) == 6
        assert client.post(f"/api/v1/infra/dr-drills/{drill['id']}/rollback", headers=operator).status_code == 409
        executed = client.post(f"/api/v1/infra/dr-drills/{drill['id']}/execute", headers=operator)
        assert executed.status_code == 200, executed.text
        ex = executed.json()
        assert ex["status"] == "completed"
        assert ex["actual_rto_seconds"] > 0
        assert ex["started_by"] == operator_name
        assert all(step["status"] == "done" for step in ex["steps"])
        assert client.post(f"/api/v1/infra/dr-drills/{drill['id']}/execute", headers=operator).status_code == 409
        rolled = client.post(f"/api/v1/infra/dr-drills/{drill['id']}/rollback", headers=operator)
        assert rolled.status_code == 200
        assert rolled.json()["status"] == "rolled_back"
        assert rolled.json()["steps"][-1]["name"].startswith("演练回切")
        assert client.post(f"/api/v1/infra/dr-drills/{drill['id']}/execute", headers=operator).status_code == 409
        assert (
            client.post(
                "/api/v1/infra/dr-drills", headers=viewer, json={"cluster_id": cluster_id, "name": "x"}
            ).status_code
            == 403
        )

        # middleware params: create, validation, update, admin-only delete
        param_payload = {
            "cluster_id": cluster_id,
            "component": "Nginx",
            "instance": "t-nginx-01",
            "env": "生产",
            "param_key": "worker_connections",
            "param_value": "8192",
            "unit": "连接",
            "risk_level": "high",
            "description": "pytest",
        }
        assert client.post("/api/v1/infra/middleware-params", headers=viewer, json=param_payload).status_code == 403
        p = client.post("/api/v1/infra/middleware-params", headers=operator, json=param_payload)
        assert p.status_code == 201, p.text
        param_id = p.json()["id"]
        assert client.post("/api/v1/infra/middleware-params", headers=operator, json=param_payload).status_code == 409
        assert (
            client.post(
                "/api/v1/infra/middleware-params",
                headers=operator,
                json={**param_payload, "param_value": "not-a-number"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/infra/middleware-params", headers=operator, json={**param_payload, "param_value": "0"}
            ).status_code
            == 400
        )
        upd = client.put(
            f"/api/v1/infra/middleware-params/{param_id}",
            headers=operator,
            json={"param_value": "16384", "risk_level": "medium"},
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["param_value"] == "16384"
        assert upd.json()["updated_by"] == operator_name
        assert (
            client.put(
                f"/api/v1/infra/middleware-params/{param_id}", headers=viewer, json={"param_value": "1"}
            ).status_code
            == 403
        )
        assert client.delete(f"/api/v1/infra/middleware-params/{param_id}", headers=operator).status_code == 403

        # network / gateway policies
        policy_payload = {
            "cluster_id": cluster_id,
            "name": f"核心应用访问数据库-{suffix}",
            "kind": "network",
            "source": "10.99.0.0/24",
            "destination": "10.99.1.5",
            "port": 5236,
            "protocol": "TCP",
            "action": "allow",
            "priority": 10,
            "description": "pytest",
        }
        assert client.post("/api/v1/infra/network-policies", headers=viewer, json=policy_payload).status_code == 403
        pol = client.post("/api/v1/infra/network-policies", headers=operator, json=policy_payload)
        assert pol.status_code == 201, pol.text
        policy_id = pol.json()["id"]
        assert (
            client.post(
                "/api/v1/infra/network-policies",
                headers=operator,
                json={**policy_payload, "kind": "network", "source": ""},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/infra/network-policies", headers=operator, json={**policy_payload, "action": "drop"}
            ).status_code
            == 400
        )
        assert (
            client.put(f"/api/v1/infra/network-policies/{policy_id}", headers=operator, json={"source": ""}).status_code
            == 400
        )
        toggled = client.put(f"/api/v1/infra/network-policies/{policy_id}", headers=operator, json={"enabled": False})
        assert toggled.status_code == 200 and toggled.json()["enabled"] is False
        gateway = client.post(
            "/api/v1/infra/network-policies",
            headers=operator,
            json={
                **policy_payload,
                "name": f"网关入口-{suffix}",
                "kind": "gateway",
                "source": "0.0.0.0/0",
                "destination": "app:8080",
                "port": 443,
                "protocol": "HTTPS",
                "tls_mode": "内部 CA · 自动续期",
            },
        )
        assert gateway.status_code == 201, gateway.text
        assert (
            client.get(
                "/api/v1/infra/network-policies", headers=viewer, params={"cluster_id": cluster_id, "kind": "gateway"}
            ).json()[0]["tls_mode"]
            == "内部 CA · 自动续期"
        )

        # admin-only deletes
        assert client.delete(f"/api/v1/infra/hosts/{host_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/infra/middleware-params/{param_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/infra/network-policies/{policy_id}", headers=operator).status_code == 403
        assert client.delete(f"/api/v1/infra/middleware-params/{param_id}", headers=admin).status_code == 200
        assert client.delete(f"/api/v1/infra/network-policies/{policy_id}", headers=admin).status_code == 200
        assert client.delete(f"/api/v1/infra/hosts/{host_id}", headers=admin).status_code == 200
        assert (
            client.get("/api/v1/infra/hosts", headers=viewer, params={"cluster_id": cluster_id}).json()[0]["hostname"]
            == f"t-offline-{suffix}"
        )

    # audit trail written to unified audit_logs
    db = SessionLocal()
    try:
        rows = db.query(AuditLog).filter(AuditLog.module == "INFRA").all()
        actions = {
            row.action for row in rows if row.username == operator_name or suffix in row.target or suffix in row.detail
        }
        for expected in (
            "CREATE_HOST",
            "UPDATE_HOST",
            "INSPECT_HOST",
            "CREATE_DR_DRILL",
            "EXECUTE_DR_DRILL",
            "ROLLBACK_DR_DRILL",
            "CREATE_MW_PARAM",
            "UPDATE_MW_PARAM",
            "CREATE_NETWORK_POLICY",
            "UPDATE_NETWORK_POLICY",
            "DELETE_HOST",
        ):
            assert expected in actions, f"missing INFRA audit action {expected}"
        # host 被删除时其巡检记录级联清理；离线主机仍保留单机 + 批量两条记录。
        assert db.query(HostInspection).filter(HostInspection.cluster_id == cluster_id).count() >= 2
    finally:
        db.close()


def _write_dist(base, marker: str) -> None:
    (base / "assets").mkdir(parents=True, exist_ok=True)
    (base / "index.html").write_text(
        f'<!doctype html><html><body><div id="app"></div><p>{marker}</p>'
        f'<script src="/static/assets/index-{marker}.js"></script></body></html>',
        encoding="utf-8",
    )
    # > 1000 bytes so GZipMiddleware compresses the hashed asset.
    (base / "assets" / f"index-{marker}.js").write_text(
        f"window.__APP__ = {marker!r};\n" + ("// padding line for gzip threshold\n" * 80),
        encoding="utf-8",
    )
    (base / "favicon.ico").write_bytes(b"\x00\x01" + b"x" * 20)


def test_infra_app_mounts_legacy_routes_and_hosts_own_spa(tmp_path):
    dist = tmp_path / "dist-infra"
    _write_dist(dist, "infra")
    app = create_infra_app(dist)
    with TestClient(app) as client:
        # Old infrastructure pages' APIs are exposed (401 without login, never 404/SPA HTML).
        for path in (
            "/api/v1/cmdb/assets",
            "/api/v1/cmdb/meta",
            "/api/v1/batch/jobs",
            "/api/v1/release-audit/assets",
            "/api/v1/apps/my",
            "/api/v1/notifications",
        ):
            resp = client.get(path)
            assert resp.status_code == 401, (path, resp.status_code, resp.text[:80])
        assert client.get("/health").status_code == 200
        assert client.get("/health/ready").status_code == 200
        # Own SPA at / and deep links, no-cache.
        for path in ("/", "/cmdb/assets/42", "/batch?tab=jobs"):
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["cache-control"] == "no-cache"
            assert resp.headers["content-type"].startswith("text/html")
            assert "infra" in resp.text and 'id="app"' in resp.text
        assert client.get("/docs").status_code == 200
        # Hashed asset: gzip inside security middleware + immutable cache.
        asset_path = "/static/assets/index-infra.js"
        plain = client.get(asset_path, headers={"Accept-Encoding": "identity"})
        gz = client.get(asset_path, headers={"Accept-Encoding": "gzip"})
        assert plain.status_code == 200 and gz.status_code == 200
        assert gz.headers["content-encoding"] == "gzip"
        assert gz.content == plain.content == (dist / "assets" / "index-infra.js").read_bytes()
        assert gz.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert "nosniff" in gz.headers["x-content-type-options"]
        assert "default-src 'self'" in gz.headers["content-security-policy"]
        # Unhashed / missing static files keep non-immutable policy.
        idx = client.get("/static/index.html")
        assert idx.status_code == 200 and idx.headers["cache-control"] == "no-cache"
        missing = client.get("/static/assets/does-not-exist.js", headers={"Accept-Encoding": "gzip"})
        assert missing.status_code == 404 and "immutable" not in missing.headers.get("cache-control", "")
        # Excluded prefixes are never swallowed by the SPA fallback.
        for path in ("/api/v1/unknown-endpoint", "/ws/unknown", "/oauth/unknown", "/.well-known/unknown"):
            resp = client.get(path)
            assert resp.status_code == 404, (path, resp.status_code)
            assert "infra" not in resp.text and 'id="app"' not in resp.text
        # /metrics is a real authenticated endpoint, never swallowed by the SPA fallback.
        metrics = client.get("/metrics")
        assert metrics.status_code in {401, 403}
        assert "infra" not in metrics.text and 'id="app"' not in metrics.text
        # WebSocket SSH route is mounted without /api/v1 prefix.
        ws_paths = set()
        for route in app.routes:
            if type(route).__name__ == "_IncludedRouter":
                prefix = getattr(getattr(route, "include_context", None), "prefix", "") or ""
                for child in getattr(getattr(route, "original_router", None), "routes", []):
                    if type(child).__name__ == "APIWebSocketRoute":
                        ws_paths.add(prefix + child.path)
            elif type(route).__name__ == "APIWebSocketRoute":
                ws_paths.add(route.path)
        assert "/ws/ssh/{asset_id}" in ws_paths


def test_infra_app_missing_dist_returns_explicit_build_hint_without_swallowing_api(tmp_path):
    app = create_infra_app(tmp_path / "not-built")
    client = TestClient(app)
    root = client.get("/")
    assert root.status_code == 503
    assert root.headers["content-type"].startswith("text/html")
    assert "前端尚未构建" in root.text and "npm ci" in root.text and "npm run build" in root.text
    static = client.get("/static/assets/index-abc.js")
    assert static.status_code == 503 and "前端尚未构建" in static.text
    api = client.get("/api/v1/infra/overview")
    assert api.status_code == 401
    assert client.get("/api/v1/does-not-exist").status_code == 404


def test_infra_docs_disabled_in_production_and_enabled_in_test(tmp_path, monkeypatch):
    from backend.core.config import settings

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    app = create_infra_app(tmp_path / "dist")
    client = TestClient(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        resp = client.get(path)
        assert resp.status_code == 404, path
        assert "swagger" not in resp.text.lower() and "<html" not in resp.text.lower()
    assert client.get("/api/v1/infra/overview").status_code == 401
    assert client.get("/health").status_code == 200
    monkeypatch.setattr(settings, "DOCS_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    dev_app = create_infra_app(tmp_path / "dist")
    assert TestClient(dev_app).get("/docs").status_code == 200
