import json

from fastapi.testclient import TestClient

from backend.main import app


def _login(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_auth_config_is_public_and_gated_by_demo_mode(monkeypatch):
    from backend.core.config import settings

    with TestClient(app) as client:
        resp = client.get("/api/v1/auth/config")
        assert resp.status_code == 200
        config = resp.json()
        assert config["demo_mode"] is False
        assert config["aam_enabled"] is False
        assert config["aam_required"] is False
        assert config["local_login_enabled"] is True

        monkeypatch.setattr(settings, "SEED_DEMO", True)
        resp = client.get("/api/v1/auth/config")
        assert resp.json()["demo_mode"] is True


def test_ssh_accepts_typed_input_and_resize_frames():
    with TestClient(app) as client:
        headers = _login(client)
        sim_id = next(
            a["id"] for a in client.get("/api/v1/cmdb/assets", headers=headers).json() if a["auth_type"] == "simulated"
        )
        ticket = client.post(
            "/api/v1/auth/ws-ticket",
            headers=headers,
            json={"purpose": "ssh", "asset_id": sim_id},
        ).json()["ticket"]

        with client.websocket_connect(f"/ws/ssh/{sim_id}?ticket={ticket}") as ws:
            banner = ws.receive_text()
            assert "AETHER-OPS WEB SSH TERMINAL" in banner

            ws.send_text(json.dumps({"type": "resize", "cols": 132, "rows": 43}))
            ws.send_text(json.dumps({"type": "input", "data": "uptime\r"}))

            output = ""
            for _ in range(30):
                output += ws.receive_text()
                if "load average" in output:
                    break
            assert "load average" in output

        # Command audit must still record the command delivered through typed frames.
        audit = client.get("/api/v1/audit/logs?module=SSH&keyword=uptime", headers=headers)
        assert audit.status_code == 200
        assert len(audit.json()) >= 1
