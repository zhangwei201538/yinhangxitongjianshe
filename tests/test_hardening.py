import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.crypto import PREFIX
from backend.core.database import SessionLocal
from backend.core.security import create_access_token
from backend.main import app


def _login(client, username, password):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _mk_user(client, admin_h, role="operator"):
    name = f"t{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/users", headers=admin_h, json={"username": name, "password": "Str0ng-pass1", "role": role})
    assert r.status_code == 200, r.text
    return name


def test_token_in_query_string_is_rejected_for_rest():
    with TestClient(app) as client:
        h = _login(client, "admin", "admin123")
        token = h["Authorization"].split()[1]
        assert client.get(f"/api/v1/auth/me?token={token}").status_code == 401


def test_ws_ticket_is_single_use_and_not_a_rest_token():
    with TestClient(app) as client:
        h = _login(client, "admin", "admin123")
        ticket_resp = client.post(
            "/api/v1/auth/ws-ticket", headers=h, json={"purpose": "logs"}
        )
        assert ticket_resp.status_code == 200, ticket_resp.text
        ticket = ticket_resp.json()["ticket"]

        # a ticket cannot authenticate REST calls
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {ticket}"}).status_code == 401

        # first use works, replay fails
        with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={ticket}"):
            pass
        with pytest.raises(Exception):
            with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={ticket}") as ws:
                ws.receive_text()

        # the long-lived access token is not accepted as a WS credential
        token = h["Authorization"].split()[1]
        with pytest.raises(Exception):
            with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={token}") as ws:
                ws.receive_text()


def test_password_change_invalidates_existing_tokens():
    with TestClient(app) as client:
        admin_h = _login(client, "admin", "admin123")
        name = _mk_user(client, admin_h)
        old_h = _login(client, name, "Str0ng-pass1")
        assert client.get("/api/v1/auth/me", headers=old_h).status_code == 200

        r = client.post(
            "/api/v1/users/me/change-password",
            headers=old_h,
            json={"old_password": "Str0ng-pass1", "new_password": "N3w-passw0rd"},
        )
        assert r.status_code == 200
        assert client.get("/api/v1/auth/me", headers=old_h).status_code == 401  # old token dead
        assert client.get("/api/v1/auth/me", headers=_login(client, name, "N3w-passw0rd")).status_code == 200


def test_legacy_token_without_claims_is_rejected():
    with TestClient(app) as client:
        legacy = create_access_token({"sub": "admin", "role": "admin"})
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {legacy}"}).status_code == 401


def test_channel_secrets_masked_encrypted_and_preserved_on_update():
    with TestClient(app) as client:
        h = _login(client, "admin", "admin123")
        name = f"ch-{uuid.uuid4().hex[:8]}"
        cfg = {"smtp_host": "smtp.example.com", "password": "TopSecret!", "recipients": ["a@b.c"]}
        r = client.post("/api/v1/alerts/channels", headers=h, json={"name": name, "channel_type": "email", "config": cfg})
        assert r.status_code == 200, r.text
        body = r.json()
        cid = body["id"]
        assert body["config"]["password"] == "******"
        assert body["config"]["smtp_host"] == "smtp.example.com"

        db = SessionLocal()
        try:
            raw = db.execute(text("SELECT config_json FROM notification_channels WHERE id=:i"), {"i": cid}).scalar()
            assert raw.startswith(PREFIX) and "TopSecret!" not in raw
        finally:
            db.close()

        # echoing the masked placeholder keeps the stored secret
        upd = client.put(
            f"/api/v1/alerts/channels/{cid}",
            headers=h,
            json={"config": {"smtp_host": "smtp2.example.com", "password": "******", "recipients": ["a@b.c"]}},
        )
        assert upd.status_code == 200
        db = SessionLocal()
        try:
            from backend.models.models import NotificationChannel

            ch = db.query(NotificationChannel).get(cid)
            assert '"TopSecret!"' in ch.config_json and "smtp2.example.com" in ch.config_json
        finally:
            db.close()


def test_local_exec_global_switch(monkeypatch):
    from backend.core.config import settings

    with TestClient(app) as client:
        h = _login(client, "admin", "admin123")
        local_id = next(a["id"] for a in client.get("/api/v1/cmdb/assets", headers=h).json() if a["auth_type"] == "local")
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False)
        r = client.post(
            "/api/v1/batch/jobs",
            headers=h,
            json={"name": "x", "execution_type": "command", "command": "id", "target_asset_ids": [local_id]},
        )
        assert r.status_code == 403
        ticket_resp = client.post(
            "/api/v1/auth/ws-ticket",
            headers=h,
            json={"purpose": "ssh", "asset_id": local_id},
        )
        assert ticket_resp.status_code == 403
        ticket = "not-issued"
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/ssh/{local_id}?ticket={ticket}") as ws:
                ws.receive_text()


def test_asset_update_preserves_secret_and_rejects_duplicate_hostname():
    from backend.models.models import ServerAsset

    with TestClient(app) as client:
        h = _login(client, "admin", "admin123")
        h1 = f"node-a-{uuid.uuid4().hex[:6]}"
        h2 = f"node-b-{uuid.uuid4().hex[:6]}"
        r1 = client.post(
            "/api/v1/cmdb/assets",
            headers=h,
            json={"hostname": h1, "ip": "10.9.0.1", "auth_type": "password", "ssh_password": "KeepMeSecret!"},
        )
        r2 = client.post(
            "/api/v1/cmdb/assets",
            headers=h,
            json={"hostname": h2, "ip": "10.9.0.2", "auth_type": "simulated"},
        )
        assert r1.status_code == 200 and r2.status_code == 200
        id1, id2 = r1.json()["id"], r2.json()["id"]

        try:
            # Blank ssh_password on PUT must NOT wipe stored password
            upd = client.put(
                f"/api/v1/cmdb/assets/{id1}",
                headers=h,
                json={"description": "updated", "ssh_password": ""},
            )
            assert upd.status_code == 200
            db = SessionLocal()
            try:
                assert db.get(ServerAsset, id1).ssh_password == "KeepMeSecret!"
            finally:
                db.close()

            # Renaming to an existing hostname returns 409 Conflict (not 500 IntegrityError)
            dup = client.put(f"/api/v1/cmdb/assets/{id2}", headers=h, json={"hostname": h1})
            assert dup.status_code == 409
        finally:
            client.delete(f"/api/v1/cmdb/assets/{id1}", headers=h)
            client.delete(f"/api/v1/cmdb/assets/{id2}", headers=h)


def test_channel_delete_rbac_and_security_headers_and_csv_formula_neutralization():
    from backend.services.audit_service import record_audit

    with TestClient(app) as client:
        admin_h = _login(client, "admin", "admin123")
        op_name = _mk_user(client, admin_h, role="operator")
        op_h = _login(client, op_name, "Str0ng-pass1")

        # Security headers present on responses
        health = client.get("/health")
        assert health.headers.get("X-Content-Type-Options") == "nosniff"
        assert health.headers.get("X-Frame-Options") == "DENY"

        # Channel delete is admin-only
        ch_name = f"del-ch-{uuid.uuid4().hex[:6]}"
        ch = client.post(
            "/api/v1/alerts/channels",
            headers=admin_h,
            json={"name": ch_name, "channel_type": "webhook", "config": {"webhook_url": "https://demo.internal/hook"}},
        ).json()
        assert client.delete(f"/api/v1/alerts/channels/{ch['id']}", headers=op_h).status_code == 403
        assert client.delete(f"/api/v1/alerts/channels/{ch['id']}", headers=admin_h).status_code == 200

        # CSV export includes UTF-8 BOM and neutralizes formula injection
        marker = f"csv-{uuid.uuid4().hex[:6]}"
        db = SessionLocal()
        try:
            record_audit(db, username="admin", module="SYSTEM", action="TEST_CSV", target=f"=CMD|{marker}", detail=f"+1+1 {marker}")
        finally:
            db.close()
        csv_resp = client.get(f"/api/v1/audit/export?keyword={marker}", headers=admin_h)
        assert csv_resp.status_code == 200
        assert csv_resp.text.startswith("\ufeff")
        assert f"'=CMD|{marker}" in csv_resp.text
        assert f"'+1+1 {marker}" in csv_resp.text
