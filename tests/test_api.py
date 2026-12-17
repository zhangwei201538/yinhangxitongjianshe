import time
from fastapi.testclient import TestClient

from backend.main import app


def _login(client: TestClient) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def test_full_enterprise_ops_workflow(monkeypatch):
    from backend.core.config import settings
    with TestClient(app) as client:
        # 1. Health & Prometheus /metrics & Frontend index
        assert client.get("/health").status_code == 200
        # Secure default: no OPS_METRICS_TOKEN configured -> the scrape endpoint is closed.
        assert client.get("/metrics").status_code == 403
        assert client.get("/").status_code == 200

        # 2. Auth Login & Me
        token = _login(client)
        headers = {"Authorization": f"Bearer {token}"}
        me = client.get("/api/v1/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["username"] == "admin"

        # 3. Dashboard Overview (KPIs, Timeseries, Topology, Heatmap)
        dash = client.get("/api/v1/dashboard/overview", headers=headers)
        assert dash.status_code == 200
        d = dash.json()
        assert d["kpis"]["total_nodes"] >= 10
        assert len(d["topology"]["nodes"]) >= 10
        assert len(d["heatmap"]["data"]) >= 40

        # 4. CMDB CRUD + Filtering + Health Probe
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={
                "hostname": "test-node-pytest-01",
                "ip": "10.99.0.10",
                "port": 22,
                "group_name": "测试验证集群",
                "tags": ["pytest", "canary"],
                "auth_type": "simulated",
            },
        )
        assert created.status_code == 200, created.text
        asset_id = created.json()["id"]

        filtered = client.get("/api/v1/cmdb/assets?tag=pytest", headers=headers)
        assert filtered.status_code == 200
        assert any(a["id"] == asset_id for a in filtered.json())

        probed = client.post(f"/api/v1/cmdb/assets/{asset_id}/probe", headers=headers)
        assert probed.status_code == 200
        assert probed.json()["reachable"] is True

        # 5. Observability Metrics History & Logs Ingest/Query
        hist = client.get(f"/api/v1/observability/metrics/history?asset_id={asset_id}", headers=headers)
        assert hist.status_code == 200
        assert len(hist.json()) >= 1

        log_post = client.post(
            "/api/v1/observability/logs",
            headers=headers,
            json={
                "hostname": "test-node-pytest-01",
                "service": "pytest-svc",
                "level": "ERROR",
                "message": "Simulated anomaly trace #9981",
            },
        )
        assert log_post.status_code == 200
        log_search = client.get("/api/v1/observability/logs?keyword=9981", headers=headers)
        assert log_search.status_code == 200
        assert len(log_search.json()) >= 1

        # 6. Alerting Rules, Silence, Channels & Test Send
        rule_resp = client.post(
            "/api/v1/alerts/rules",
            headers=headers,
            json={
                "name": "Pytest 磁盘预警",
                "metric": "disk_usage",
                "operator": ">=",
                "threshold": 75.0,
                "severity": "warning",
                "denoise_window_seconds": 120,
            },
        )
        assert rule_resp.status_code == 200
        rule_id = rule_resp.json()["id"]

        sil_resp = client.post(f"/api/v1/alerts/rules/{rule_id}/silence", headers=headers, json={"minutes": 30})
        assert sil_resp.status_code == 200
        assert sil_resp.json()["is_silenced"] is True

        channels = client.get("/api/v1/alerts/channels", headers=headers).json()
        assert len(channels) >= 4
        # The seeded demo channels intentionally use placeholder endpoints. Dry-run
        # delivery is demo-only now, so enable DEMO_MODE for the test-send assertion
        # instead of making a real network request to a fake host.
        monkeypatch.setattr(settings, "SEED_DEMO", True)
        try:
            test_ch = client.post(f"/api/v1/alerts/channels/{channels[0]['id']}/test", headers=headers)
            assert test_ch.status_code == 200
            assert test_ch.json()["ok"] is True
        finally:
            monkeypatch.setattr(settings, "SEED_DEMO", False)

        # 7. Batch Ops Async Execution & Audit
        job_resp = client.post(
            "/api/v1/batch/jobs",
            headers=headers,
            json={
                "name": "Pytest 批量巡检",
                "execution_type": "command",
                "command": "uname -a",
                "target_asset_ids": [1, asset_id],
            },
        )
        assert job_resp.status_code == 200
        job_id = job_resp.json()["id"]

        detail = None
        for _ in range(15):
            time.sleep(0.2)
            detail = client.get(f"/api/v1/batch/jobs/{job_id}", headers=headers).json()
            if detail["status"] in ("completed", "partial_failed", "failed"):
                break
        assert detail is not None
        assert detail["status"] == "completed"
        assert detail["success_count"] == 2
        assert len(detail["results"]) == 2

        # 8. WebSocket Interactive SSH Terminal + Command Audit
        ticket = client.post(
            "/api/v1/auth/ws-ticket",
            headers=headers,
            json={"purpose": "ssh", "asset_id": asset_id},
        ).json()["ticket"]
        with client.websocket_connect(f"/ws/ssh/{asset_id}?ticket={ticket}") as ws:
            banner = ws.receive_text()
            assert "AETHER-OPS WEB SSH TERMINAL" in banner
            ws.send_text("uptime\n")
            output = ""
            for _ in range(20):
                output += ws.receive_text()
                if "load average" in output:
                    break
            assert "load average" in output

        # 9. Security Audit Log Multi-dimensional Search & CSV Export
        audit_ssh = client.get("/api/v1/audit/logs?module=SSH&keyword=uptime", headers=headers)
        assert audit_ssh.status_code == 200
        assert len(audit_ssh.json()) >= 1

        csv_resp = client.get("/api/v1/audit/export", headers=headers)
        assert csv_resp.status_code == 200
        assert "Username,Module,Action" in csv_resp.text

        # Cleanup test records
        assert client.delete(f"/api/v1/alerts/rules/{rule_id}", headers=headers).status_code == 200
        assert client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers).status_code == 200
