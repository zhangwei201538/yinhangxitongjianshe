"""Independent P0 security regression suite (AETHER-OPS).

Uses the throw-away SQLite database configured in tests/conftest.py and dedicated
tmp_path engines for upgrade tests. Never touches project data/.
"""

from __future__ import annotations

import csv
import io
import json
import uuid

import paramiko
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from starlette.websockets import WebSocketDisconnect

from backend.api.audit import _safe_csv_cell
from backend.core.config import settings
from backend.core.crypto import PREFIX, decrypt_text
from backend.core.database import SessionLocal
from backend.core.migrations import run_migrations
from backend.core.security import create_access_token
from backend.main import app
from backend.models.models import (
    AlertEvent,
    AuditLog,
    NotificationChannel,
    ServerAsset,
)
from backend.services import alert_service, batch_service
from backend.services.ssh_hostkeys import (
    ConfirmedFingerprintPolicy,
    SSHHostKeyError,
    fingerprint,
)
from backend.services.ssh_service import load_ssh_private_key

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _login(client: TestClient, username: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(
    client: TestClient, admin_headers: dict, role: str, *, password: str = "Str0ng-pass1"
) -> tuple[str, int]:
    username = f"sec-{role}-{uuid.uuid4().hex[:8]}"
    resp = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={"username": username, "password": password, "role": role},
    )
    assert resp.status_code == 200, resp.text
    return username, resp.json()["id"]


def _sim_asset(client: TestClient, headers: dict) -> dict:
    assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
    return next(a for a in assets if a["auth_type"] == "simulated")


def _local_asset(client: TestClient, headers: dict) -> dict:
    assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
    return next(a for a in assets if a["auth_type"] == "local")


def _ws_expect_close(client: TestClient, path: str, code: int) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(path) as ws:
            ws.receive_text()
    assert exc.value.code == code


def _expect_revoked(ws) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        for _ in range(10):
            ws.receive_text()
    assert exc.value.code == 4410


def _ticket(client: TestClient, headers: dict, purpose: str, asset_id=None):
    payload = {"purpose": purpose}
    if asset_id is not None:
        payload["asset_id"] = asset_id
    return client.post("/api/v1/auth/ws-ticket", headers=headers, json=payload)


# ---------------------------------------------------------------------------
# 1. RBAC matrix
# ---------------------------------------------------------------------------


def test_rbac_viewer_operator_admin_matrix():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        _, viewer_id = _create_user(client, admin_h, "viewer")
        _, operator_id = _create_user(client, admin_h, "operator")
        viewer_name = client.get("/api/v1/users", headers=admin_h).json()
        viewer_username = next(u["username"] for u in viewer_name if u["id"] == viewer_id)
        operator_username = next(u["username"] for u in viewer_name if u["id"] == operator_id)
        viewer_h = _headers(_login(client, viewer_username, "Str0ng-pass1"))
        operator_h = _headers(_login(client, operator_username, "Str0ng-pass1"))

        sim = _sim_asset(client, admin_h)
        local = _local_asset(client, admin_h)
        rules = client.get("/api/v1/alerts/rules", headers=admin_h).json()
        rule_id = rules[0]["id"]
        channel_id = client.get("/api/v1/alerts/channels", headers=admin_h).json()[0]["id"]

        # Viewer read permissions.
        for url in (
            "/api/v1/dashboard/overview",
            "/api/v1/cmdb/assets",
            "/api/v1/observability/metrics/history",
            "/api/v1/observability/logs",
            "/api/v1/alerts/events",
            "/api/v1/alerts/rules",
            "/api/v1/batch/jobs",
        ):
            assert client.get(url, headers=viewer_h).status_code == 200, url

        # Viewer cannot read channels/audit or mutate anything (incl. Web SSH).
        for url in (
            "/api/v1/alerts/channels",
            "/api/v1/audit/logs",
            "/api/v1/audit/stats",
            "/api/v1/audit/export",
        ):
            assert client.get(url, headers=viewer_h).status_code == 403, url
        assert _ticket(client, viewer_h, "ssh", sim["id"]).status_code == 403
        assert _ticket(client, viewer_h, "logs").status_code == 200

        marker = f"viewer-{uuid.uuid4().hex[:8]}"
        assert (
            client.post(
                "/api/v1/cmdb/assets",
                headers=viewer_h,
                json={"hostname": marker, "ip": "10.0.0.8", "auth_type": "simulated"},
            ).status_code
            == 403
        )
        assert (
            client.put(f"/api/v1/cmdb/assets/{sim['id']}", headers=viewer_h, json={"description": "x"}).status_code
            == 403
        )
        assert client.delete(f"/api/v1/cmdb/assets/{sim['id']}", headers=viewer_h).status_code == 403
        assert client.post("/api/v1/observability/logs", headers=viewer_h, json={"message": "nope"}).status_code == 403
        assert client.post("/api/v1/alerts/evaluate", headers=viewer_h).status_code == 403
        assert (
            client.post(f"/api/v1/alerts/rules/{rule_id}/silence", headers=viewer_h, json={"minutes": 1}).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/batch/jobs",
                headers=viewer_h,
                json={"command": "id", "target_asset_ids": [sim["id"]]},
            ).status_code
            == 403
        )
        # Global viewer write guard also covers business routers.
        assert (
            client.post(
                "/api/v1/wiki",
                headers=viewer_h,
                json={"app_id": 1, "title": "blocked", "content_md": "x"},
            ).status_code
            == 403
        )

        # Operator gets operational writes, not administrative ones.
        assert client.post(f"/api/v1/cmdb/assets/{sim['id']}/probe", headers=operator_h).status_code == 200
        log_resp = client.post(
            "/api/v1/observability/logs",
            headers=operator_h,
            json={"message": f"operator log {marker}"},
        )
        assert log_resp.status_code == 200, log_resp.text
        assert client.post("/api/v1/alerts/evaluate", headers=operator_h).status_code == 200
        assert (
            client.post(f"/api/v1/alerts/rules/{rule_id}/silence", headers=operator_h, json={"minutes": 0}).status_code
            == 200
        )

        # Fresh event for ack/resolve by operator.
        db = SessionLocal()
        try:
            event = AlertEvent(
                rule_name=f"sec-event-{marker}",
                hostname=sim["hostname"],
                severity="warning",
                metric="cpu_usage",
                message="security rbac test",
                status="firing",
            )
            db.add(event)
            db.commit()
            event_id = event.id
        finally:
            db.close()
        try:
            assert client.post(f"/api/v1/alerts/events/{event_id}/ack", headers=viewer_h).status_code == 403
            assert client.post(f"/api/v1/alerts/events/{event_id}/ack", headers=operator_h).status_code == 200
            assert client.post(f"/api/v1/alerts/events/{event_id}/resolve", headers=operator_h).status_code == 200
        finally:
            db = SessionLocal()
            try:
                db.query(AlertEvent).filter(AlertEvent.id == event_id).delete()
                db.commit()
            finally:
                db.close()

        assert _ticket(client, operator_h, "ssh", sim["id"]).status_code == 200
        assert _ticket(client, operator_h, "logs").status_code == 200
        operator_batch = client.post(
            "/api/v1/batch/jobs",
            headers=operator_h,
            json={"command": "uptime", "target_asset_ids": [sim["id"]]},
        )
        assert operator_batch.status_code == 200, operator_batch.text
        # local execution remains admin-only even when globally enabled.
        assert _ticket(client, operator_h, "ssh", local["id"]).status_code == 403
        assert (
            client.post(
                "/api/v1/batch/jobs",
                headers=operator_h,
                json={"command": "id", "target_asset_ids": [local["id"]]},
            ).status_code
            == 403
        )

        body = {"hostname": f"op-{marker}", "ip": "10.0.0.9", "auth_type": "simulated"}
        assert client.post("/api/v1/cmdb/assets", headers=operator_h, json=body).status_code == 403
        assert (
            client.put(f"/api/v1/cmdb/assets/{sim['id']}", headers=operator_h, json={"description": "x"}).status_code
            == 403
        )
        assert client.delete(f"/api/v1/cmdb/assets/{sim['id']}", headers=operator_h).status_code == 403
        assert (
            client.post(
                "/api/v1/alerts/rules",
                headers=operator_h,
                json={"name": f"op-rule-{marker}", "metric": "cpu_usage"},
            ).status_code
            == 403
        )
        assert (
            client.put(f"/api/v1/alerts/rules/{rule_id}", headers=operator_h, json={"threshold": 99}).status_code == 403
        )
        assert client.delete(f"/api/v1/alerts/rules/{rule_id}", headers=operator_h).status_code == 403
        assert client.get("/api/v1/alerts/channels", headers=operator_h).status_code == 403
        assert (
            client.post(
                "/api/v1/alerts/channels",
                headers=operator_h,
                json={"name": f"op-ch-{marker}", "channel_type": "webhook", "config": {}},
            ).status_code
            == 403
        )
        assert (
            client.put(f"/api/v1/alerts/channels/{channel_id}", headers=operator_h, json={"enabled": True}).status_code
            == 403
        )
        assert client.post(f"/api/v1/alerts/channels/{channel_id}/test", headers=operator_h).status_code == 403
        for url in ("/api/v1/audit/logs", "/api/v1/audit/stats", "/api/v1/audit/export", "/api/v1/users"):
            assert client.get(url, headers=operator_h).status_code == 403, url

        # Admin completes all privileged paths.
        created_asset = client.post("/api/v1/cmdb/assets", headers=admin_h, json=body)
        assert created_asset.status_code == 200, created_asset.text
        aid = created_asset.json()["id"]
        assert (
            client.put(f"/api/v1/cmdb/assets/{aid}", headers=admin_h, json={"description": "admin edit"}).status_code
            == 200
        )
        assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=admin_h).status_code == 200
        created_rule = client.post(
            "/api/v1/alerts/rules",
            headers=admin_h,
            json={"name": f"admin-rule-{marker}", "metric": "cpu_usage"},
        )
        assert created_rule.status_code == 200
        new_rule_id = created_rule.json()["id"]
        assert (
            client.put(f"/api/v1/alerts/rules/{new_rule_id}", headers=admin_h, json={"threshold": 77}).status_code
            == 200
        )
        assert client.delete(f"/api/v1/alerts/rules/{new_rule_id}", headers=admin_h).status_code == 200
        created_ch = client.post(
            "/api/v1/alerts/channels",
            headers=admin_h,
            json={
                "name": f"admin-ch-{marker}",
                "channel_type": "webhook",
                "config": {"url": "https://hooks.example.com/x"},
            },
        )
        assert created_ch.status_code == 200
        cid = created_ch.json()["id"]
        assert client.put(f"/api/v1/alerts/channels/{cid}", headers=admin_h, json={"enabled": False}).status_code == 200
        assert client.delete(f"/api/v1/alerts/channels/{cid}", headers=admin_h).status_code == 200
        assert client.get("/api/v1/audit/logs", headers=admin_h).status_code == 200
        assert client.get("/api/v1/audit/export", headers=admin_h).status_code == 200
        assert client.get("/api/v1/users", headers=admin_h).status_code == 200
        assert _ticket(client, admin_h, "ssh", local["id"]).status_code == 200


# ---------------------------------------------------------------------------
# 2. Account lifecycle, token invalidation and WebSocket revalidation
# ---------------------------------------------------------------------------


def test_password_change_invalidates_old_access_token():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        username, _ = _create_user(client, admin_h, "operator")
        old_h = _headers(_login(client, username, "Str0ng-pass1"))
        assert client.get("/api/v1/auth/me", headers=old_h).status_code == 200
        changed = client.post(
            "/api/v1/users/me/change-password",
            headers=old_h,
            json={"old_password": "Str0ng-pass1", "new_password": "N3w-passw0rd!"},
        )
        assert changed.status_code == 200, changed.text
        assert client.get("/api/v1/auth/me", headers=old_h).status_code == 401
        assert (
            client.get("/api/v1/auth/me", headers=_headers(_login(client, username, "N3w-passw0rd!"))).status_code
            == 200
        )


def test_disable_and_delete_user_reject_rest_and_close_websocket():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        sim = _sim_asset(client, admin_h)

        # Disable an active operator while SSH WS is open.
        disabled_name, disabled_id = _create_user(client, admin_h, "operator")
        disabled_token = _login(client, disabled_name, "Str0ng-pass1")
        disabled_h = _headers(disabled_token)
        t = _ticket(client, disabled_h, "ssh", sim["id"])
        assert t.status_code == 200, t.text
        with client.websocket_connect(f"/ws/ssh/{sim['id']}?ticket={t.json()['ticket']}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
            assert (
                client.put(f"/api/v1/users/{disabled_id}", headers=admin_h, json={"is_active": False}).status_code
                == 200
            )
            _expect_revoked(ws)
        assert client.get("/api/v1/auth/me", headers=disabled_h).status_code == 401
        assert _ticket(client, disabled_h, "logs").status_code == 401

        # Delete another operator while its log stream WS is open.
        deleted_name, deleted_id = _create_user(client, admin_h, "operator")
        deleted_token = _login(client, deleted_name, "Str0ng-pass1")
        deleted_h = _headers(deleted_token)
        t = _ticket(client, deleted_h, "logs")
        assert t.status_code == 200, t.text
        with client.websocket_connect(f"/api/v1/observability/ws/logs?ticket={t.json()['ticket']}") as ws:
            deleted = client.delete(f"/api/v1/users/{deleted_id}", headers=admin_h)
            assert deleted.status_code == 200, deleted.text
            _expect_revoked(ws)
        assert client.get("/api/v1/auth/me", headers=deleted_h).status_code == 401
        assert _ticket(client, deleted_h, "logs").status_code == 401


# ---------------------------------------------------------------------------
# 3. Production configuration, default credentials and migrations
# ---------------------------------------------------------------------------


def test_production_startup_rejects_missing_weak_or_placeholder_keys(monkeypatch):
    strong = "K9x!mV7@qN2#pL5$rT8&wY3*zQ6%A4eH9uJ2sD7f"
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATA_KEY", strong + "data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Str0ng-Pass1")
    monkeypatch.setattr(settings, "SEED_DEMO", False)

    for bad in (
        "",
        "too-short",
        "replace-with-at-least-32-random-bytes",
        "aether-ops-cyberpunk-secret-key-2026-change-in-prod",
    ):
        monkeypatch.setattr(settings, "SECRET_KEY", bad)
        error = settings.fatal_security_error()
        assert error and "OPS_SECRET_KEY" in error

    monkeypatch.setattr(settings, "SECRET_KEY", strong)
    for bad_data in ("", "short", "replace-with-a-separate-random-field-encryption-key"):
        monkeypatch.setattr(settings, "DATA_KEY", bad_data)
        error = settings.fatal_security_error()
        assert error and "OPS_DATA_KEY" in error

    monkeypatch.setattr(settings, "DATA_KEY", strong + "data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "admin123")
    error = settings.fatal_security_error()
    assert error and "OPS_ADMIN_PASS" in error

    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Str0ng-Pass1")
    assert settings.fatal_security_error() is None

    # Lifespan propagates the fatal error instead of starting with weak credentials.
    monkeypatch.setattr(settings, "SECRET_KEY", "")
    with pytest.raises(RuntimeError, match="OPS_SECRET_KEY"):
        with TestClient(app):
            pass


def test_old_sqlite_database_upgrade_is_idempotent_and_encrypts_legacy_rows(tmp_path):
    db_file = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE metric_snapshots (id INTEGER PRIMARY KEY, asset_id INTEGER)"))
        conn.execute(
            text(
                "CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, module VARCHAR(32), "
                "created_at DATETIME, target VARCHAR(256), detail TEXT)"
            )
        )
        conn.execute(text("CREATE TABLE alert_rules (id INTEGER PRIMARY KEY, name VARCHAR(128))"))
        conn.execute(
            text("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64), password_hash VARCHAR(256))")
        )
        conn.execute(
            text(
                "CREATE TABLE server_assets (id INTEGER PRIMARY KEY, hostname VARCHAR(128), "
                "ssh_password TEXT, ssh_key TEXT)"
            )
        )
        conn.execute(text("CREATE TABLE notification_channels (id INTEGER PRIMARY KEY, config_json TEXT)"))
        conn.execute(text("CREATE TABLE batch_jobs (id INTEGER PRIMARY KEY, command TEXT)"))
        conn.execute(
            text("CREATE TABLE batch_job_results (id INTEGER PRIMARY KEY, asset_id INTEGER, stdout TEXT, stderr TEXT)")
        )
        conn.execute(text("INSERT INTO users VALUES (1, 'legacy', 'hash')"))
        conn.execute(text("INSERT INTO server_assets VALUES (1, 'legacy-node', 'Legacy-Pa55!', 'Legacy-Key-Material')"))
        conn.execute(
            text("INSERT INTO notification_channels VALUES (1, :cfg)"),
            {
                "cfg": json.dumps(
                    {"webhook_url": "https://hooks.example.com/x?access_token=LegacyTok", "secret": "LegacySecret"}
                )
            },
        )
        conn.execute(
            text(
                "INSERT INTO audit_logs VALUES (1, 'BATCH', '2026-01-01 00:00:00', 'node', "
                "'mysql --password=LegacyPw token=LegacyTok')"
            )
        )
        conn.execute(text("INSERT INTO batch_jobs VALUES (1, 'curl -H \"Authorization: Bearer LegacyTok\" https://x')"))
        conn.execute(
            text("INSERT INTO batch_job_results VALUES (1, 1, 'password=LegacyPw', 'https://u:LegacyPw@example.com')")
        )

    first = run_migrations(engine)
    assert 15 in first and 16 in first
    assert run_migrations(engine) == []
    with engine.connect() as conn:
        user_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        asset_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(server_assets)"))}
        assert "token_version" in user_cols
        assert "ssh_host_key_fingerprint" in asset_cols
        assert conn.execute(text("SELECT token_version FROM users WHERE id=1")).scalar() == 0
        asset_row = conn.execute(text("SELECT ssh_password, ssh_key FROM server_assets WHERE id=1")).one()
        assert asset_row[0].startswith(PREFIX) and "Legacy-Pa55!" not in asset_row[0]
        assert decrypt_text(asset_row[0]) == "Legacy-Pa55!"
        assert decrypt_text(asset_row[1]) == "Legacy-Key-Material"
        cfg_raw = conn.execute(text("SELECT config_json FROM notification_channels WHERE id=1")).scalar()
        assert cfg_raw.startswith(PREFIX) and "LegacySecret" not in cfg_raw
        assert "LegacySecret" in decrypt_text(cfg_raw)
        audit_text = " ".join(
            str(v) for row in conn.execute(text("SELECT target, detail FROM audit_logs")).all() for v in row
        )
        assert "LegacyPw" not in audit_text and "LegacyTok" not in audit_text
        cmd_raw = conn.execute(text("SELECT command FROM batch_jobs WHERE id=1")).scalar()
        out_raw, err_raw = conn.execute(text("SELECT stdout, stderr FROM batch_job_results WHERE id=1")).one()
        for value in (cmd_raw, out_raw, err_raw):
            assert "LegacyTok" not in value and "LegacyPw" not in value
    engine.dispose()


# ---------------------------------------------------------------------------
# 4. Credential storage and masking
# ---------------------------------------------------------------------------


def test_channel_secrets_are_encrypted_masked_and_blank_update_preserves():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        name = f"sec-channel-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            "/api/v1/alerts/channels",
            headers=admin_h,
            json={
                "name": name,
                "channel_type": "webhook",
                "config": {
                    "webhook_url": "https://hooks.example.com/notify?access_token=TopSecret",
                    "secret": "TopSecret!",
                    "password": "SMTP-Pa55!",
                    "token": "tok-123",
                    "visible": "kept",
                },
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        cid = body["id"]
        try:
            for key in ("webhook_url", "secret", "password", "token"):
                assert body["config"][key] == "******", key
            assert body["config"]["visible"] == "kept"
            assert "TopSecret" not in resp.text and "SMTP-Pa55!" not in resp.text

            db = SessionLocal()
            try:
                raw = db.execute(text("SELECT config_json FROM notification_channels WHERE id=:i"), {"i": cid}).scalar()
                assert raw.startswith(PREFIX)
                for plain in ("TopSecret!", "SMTP-Pa55!", "tok-123", "access_token=TopSecret"):
                    assert plain not in raw
            finally:
                db.close()

            upd = client.put(
                f"/api/v1/alerts/channels/{cid}",
                headers=admin_h,
                json={
                    "config": {
                        "secret": "",
                        "password": "******",
                        "webhook_url": "******",
                        "token": "",
                        "visible": "updated",
                    }
                },
            )
            assert upd.status_code == 200, upd.text
            assert upd.json()["config"]["visible"] == "updated"
            assert upd.json()["config"]["secret"] == "******"

            db = SessionLocal()
            try:
                channel = db.get(NotificationChannel, cid)
                stored = json.loads(channel.config_json)
                assert stored["secret"] == "TopSecret!"
                assert stored["password"] == "SMTP-Pa55!"
                assert stored["token"] == "tok-123"
                assert stored["webhook_url"] == "https://hooks.example.com/notify?access_token=TopSecret"
            finally:
                db.close()
        finally:
            assert client.delete(f"/api/v1/alerts/channels/{cid}", headers=admin_h).status_code == 200


def test_asset_blank_or_masked_credentials_do_not_overwrite_and_api_hides_them():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        hostname = f"sec-asset-{uuid.uuid4().hex[:8]}"
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=admin_h,
            json={
                "hostname": hostname,
                "ip": "10.0.0.44",
                "auth_type": "password",
                "ssh_password": "Asset-Pa55!",
                "ssh_key": "Asset-Private-Key",
            },
        )
        assert created.status_code == 200, created.text
        aid = created.json()["id"]
        assert "ssh_password" not in created.text and "ssh_key" not in created.text
        try:
            upd = client.put(
                f"/api/v1/cmdb/assets/{aid}",
                headers=admin_h,
                json={"description": "edited", "ssh_password": "", "ssh_key": "******"},
            )
            assert upd.status_code == 200, upd.text
            db = SessionLocal()
            try:
                asset = db.get(ServerAsset, aid)
                assert asset.description == "edited"
                assert asset.ssh_password == "Asset-Pa55!"
                assert asset.ssh_key == "Asset-Private-Key"
                raw_pw = db.execute(
                    text("SELECT ssh_password, ssh_key FROM server_assets WHERE id=:i"), {"i": aid}
                ).one()
                assert raw_pw[0].startswith(PREFIX) and raw_pw[1].startswith(PREFIX)
                assert "Asset-Pa55!" not in raw_pw[0]
            finally:
                db.close()
        finally:
            assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=admin_h).status_code == 200


# ---------------------------------------------------------------------------
# 5. SSH host keys and batch command/audit redaction
# ---------------------------------------------------------------------------


def test_unknown_and_changed_ssh_host_keys_are_rejected_and_admin_confirms_fingerprints():
    key_a = paramiko.RSAKey.generate(2048)
    key_b = paramiko.RSAKey.generate(2048)
    fp_a, fp_b = fingerprint(key_a), fingerprint(key_b)

    class _Client:
        def __init__(self):
            self.keys = paramiko.HostKeys()

        def get_host_keys(self):
            return self.keys

    fake = _Client()
    with pytest.raises(SSHHostKeyError) as unknown:
        ConfirmedFingerprintPolicy("", "[node]:2222").missing_host_key(fake, "node", key_a)
    assert unknown.value.reason == "unknown" and unknown.value.actual_fingerprint == fp_a
    assert not fake.keys

    with pytest.raises(SSHHostKeyError) as mismatch:
        ConfirmedFingerprintPolicy(fp_a, "[node]:2222").missing_host_key(fake, "node", key_b)
    assert mismatch.value.reason == "mismatch" and mismatch.value.actual_fingerprint == fp_b
    assert not fake.keys

    ConfirmedFingerprintPolicy(fp_a, "[node]:2222").missing_host_key(fake, "node", key_a)
    assert fake.keys.lookup("[node]:2222")[key_a.get_name()].get_base64() == key_a.get_base64()

    # Batch refuses an unknown host before authentication.
    class _DeniedClient:
        def connect(self, **kwargs):
            raise SSHHostKeyError("unknown", reason="unknown", actual_fingerprint=fp_a)

        def close(self):
            pass

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(batch_service, "create_ssh_client", lambda *a, **k: _DeniedClient())
        asset = ServerAsset(
            hostname="unknown-host",
            ip="127.0.0.1",
            port=2222,
            ssh_user="tester",
            auth_type="password",
            ssh_password="pw",
            ssh_host_key_fingerprint="",
        )
        code, _out, err = batch_service._execute_paramiko_ssh(asset, "echo ok", operator="tester")
        assert code == 255 and "未确认" in err
    finally:
        monkeypatch.undo()

    # Only admin can confirm/pin a fingerprint; changes require explicit confirmation.
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        operator_name, _ = _create_user(client, admin_h, "operator")
        operator_h = _headers(_login(client, operator_name, "Str0ng-pass1"))
        hostname = f"sec-hostkey-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            "/api/v1/cmdb/assets",
            headers=admin_h,
            json={
                "hostname": hostname,
                "ip": "127.0.0.1",
                "port": 2222,
                "auth_type": "password",
                "ssh_password": "pw",
            },
        )
        assert resp.status_code == 200, resp.text
        aid = resp.json()["id"]
        assert resp.json()["ssh_host_key_fingerprint"] == ""
        try:
            assert (
                client.post(
                    f"/api/v1/cmdb/assets/{aid}/host-key/confirm",
                    headers=operator_h,
                    json={"fingerprint": fp_a},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/v1/cmdb/assets/{aid}/host-key/confirm",
                    headers=admin_h,
                    json={"fingerprint": "not-a-fingerprint"},
                ).status_code
                == 400
            )
            confirmed = client.post(
                f"/api/v1/cmdb/assets/{aid}/host-key/confirm",
                headers=admin_h,
                json={"fingerprint": fp_a},
            )
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["ssh_host_key_fingerprint"] == fp_a
            assert (
                client.post(
                    f"/api/v1/cmdb/assets/{aid}/host-key/confirm",
                    headers=admin_h,
                    json={"fingerprint": fp_b},
                ).status_code
                == 409
            )
            changed = client.post(
                f"/api/v1/cmdb/assets/{aid}/host-key/confirm",
                headers=admin_h,
                json={"fingerprint": fp_b, "confirm_change": True},
            )
            assert changed.status_code == 200, changed.text
            assert changed.json()["ssh_host_key_fingerprint"] == fp_b
        finally:
            assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=admin_h).status_code == 200


def test_ssh_private_key_loading_supports_rsa_ecdsa_ed25519_and_rejects_encrypted_keys():
    rsa = paramiko.RSAKey.generate(2048)
    ecdsa = paramiko.ECDSAKey.generate()
    rsa_buf, ecdsa_buf = io.StringIO(), io.StringIO()
    rsa.write_private_key(rsa_buf)
    ecdsa.write_private_key(ecdsa_buf)
    assert isinstance(load_ssh_private_key(rsa_buf.getvalue()), paramiko.RSAKey)
    assert isinstance(load_ssh_private_key(ecdsa_buf.getvalue()), paramiko.ECDSAKey)

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    ed25519_pem = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode("ascii")
    )
    assert isinstance(load_ssh_private_key(ed25519_pem), paramiko.Ed25519Key)

    encrypted_buf = io.StringIO()
    rsa.write_private_key(encrypted_buf, password="key-passphrase")
    with pytest.raises(ValueError, match="加密"):
        load_ssh_private_key(encrypted_buf.getvalue())


def test_batch_command_records_and_ssh_audit_do_not_store_secrets():
    secret = f"Batch-Pa55-{uuid.uuid4().hex[:6]}"
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        sim_id = _sim_asset(client, admin_h)["id"]
        resp = client.post(
            "/api/v1/batch/jobs",
            headers=admin_h,
            json={
                "name": f"sec-batch-{uuid.uuid4().hex[:6]}",
                "command": f"echo password={secret}",
                "target_asset_ids": [sim_id],
            },
        )
        assert resp.status_code == 200, resp.text
        job_id = resp.json()["id"]
        assert secret not in resp.text
        db = SessionLocal()
        try:
            from backend.models.models import BatchJob, BatchJobResult

            job = db.get(BatchJob, job_id)
            assert secret not in job.command
            for row in db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).all():
                assert secret not in row.stdout and secret not in row.stderr
            audits = (
                db.query(AuditLog)
                .filter(AuditLog.action == "BATCH_DISPATCH")
                .order_by(AuditLog.id.desc())
                .limit(5)
                .all()
            )
            assert all(secret not in (a.detail or "") for a in audits)
        finally:
            db.close()

    from backend.services import ssh_service

    marker = f"ssh-audit-{uuid.uuid4().hex[:6]}"
    ssh_service._audit_ssh_cmd("operator", marker, f"export DB_PASSWORD={secret}", "127.0.0.1")
    ssh_service._audit_ssh_cmd("operator", marker, f"mysql -p{secret}", "127.0.0.1")
    ssh_service._audit_ssh_cmd("operator", marker, "ls -la", "127.0.0.1")
    db = SessionLocal()
    try:
        details = [
            row[0]
            for row in db.query(AuditLog.detail)
            .filter(AuditLog.action == "SSH_COMMAND", AuditLog.target == marker)
            .all()
        ]
        assert all(secret not in d for d in details)
        assert any("省略" in d for d in details)
        assert "执行终端指令: ls -la" in details
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. SSRF/SMTP, CORS/docs/metrics, CSV
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.5", "192.168.1.2", "169.254.169.254", "::1", "::ffff:127.0.0.1"],
)
def test_webhook_rejects_loopback_private_linklocal_metadata(monkeypatch, address):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: [address])
    calls = []
    monkeypatch.setattr(alert_service, "_post_json_pinned", lambda *a, **k: calls.append(a))
    channel = NotificationChannel(
        name=f"ssrf-{uuid.uuid4().hex[:8]}",
        channel_type="webhook",
        config_json=json.dumps({"webhook_url": "https://hooks.example.com/ops"}),
    )
    ok, detail = alert_service.dispatch_notification(channel, "t", "m")
    assert ok is False and calls == []
    assert "不允许" in detail and address not in detail


def test_webhook_https_policy_allowlist_redirect_and_smtp_port_rules(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "ALLOW_INSECURE_WEBHOOK_DEV", False)
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", [])
    monkeypatch.setattr(settings, "SMTP_ALLOWED_HOSTS", [])
    monkeypatch.setattr(settings, "SMTP_ALLOWED_PORTS", ["465", "587"])
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])

    assert alert_service._validate_webhook_url("http://hooks.example.com/x")[0] is False
    assert alert_service._validate_webhook_url("https://hooks.example.com/x")[0] is True

    # Explicit local-development switch permits http outside production only.
    monkeypatch.setattr(settings, "ALLOW_INSECURE_WEBHOOK_DEV", True)
    assert alert_service._validate_webhook_url("http://hooks.example.com/x")[0] is True
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert alert_service._validate_webhook_url("http://hooks.example.com/x")[0] is False
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "ALLOW_INSECURE_WEBHOOK_DEV", False)

    # Explicit enterprise allowlist permits only the exact host:port, never metadata/link-local.
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["10.10.0.5"])
    assert alert_service._validate_webhook_url("https://intranet.example:8443/hook")[0] is False
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", ["intranet.example:8443"])
    assert alert_service._validate_webhook_url("https://intranet.example:8443/hook")[0] is True
    assert alert_service._validate_webhook_url("https://intranet.example:9443/hook")[0] is False
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["169.254.169.254"])
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", ["metadata.example"])
    assert alert_service._validate_webhook_url("https://metadata.example/hook")[0] is False

    # Redirects are disabled in the pinned request helper.
    captured = {}

    class _FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            class _Resp:
                status_code = 302
                content = b""

                def json(self):
                    return {}

            return _Resp()

    monkeypatch.setattr(alert_service.httpx, "Client", _FakeClient)
    resp = alert_service._post_json_pinned(
        "https://hooks.example.com/x",
        {"x": 1},
        scheme="https",
        hostname="hooks.example.com",
        port=443,
        ip="93.184.216.34",
    )
    assert resp.status_code == 302
    assert captured["follow_redirects"] is False and captured["trust_env"] is False

    # SMTP: private destination needs allowlist; port must be in allowlist.
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["10.20.30.40"])
    monkeypatch.setattr(settings, "SMTP_ALLOWED_PORTS", ["465"])
    monkeypatch.setattr(settings, "SMTP_ALLOWED_HOSTS", [])
    base_cfg = {"smtp_host": "smtp.internal", "smtp_port": 465, "recipients": ["ops@example.com"]}
    ch = NotificationChannel(name="smtp-rules", channel_type="email", config_json=json.dumps(base_cfg))
    assert alert_service.dispatch_notification(ch, "t", "m")[0] is False
    monkeypatch.setattr(settings, "SMTP_ALLOWED_HOSTS", ["smtp.internal:465"])
    bad_port = NotificationChannel(
        name="smtp-bad-port",
        channel_type="email",
        config_json=json.dumps({**base_cfg, "smtp_port": 25}),
    )
    ok, detail = alert_service.dispatch_notification(bad_port, "t", "m")
    assert ok is False and "端口" in detail


def test_cors_defaults_and_metrics_and_docs_security(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    strong = "K9x!mV7@qN2#pL5$rT8&wY3*zQ6%A4eH9uJ2sD7f"
    monkeypatch.setattr(settings, "SECRET_KEY", strong)
    monkeypatch.setattr(settings, "DATA_KEY", strong + "data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Str0ng-Pass1")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["*"])
    assert "*" in (settings.fatal_security_error() or "")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://ops.example.com"])
    monkeypatch.setattr(settings, "DOCS_ENABLED", True)
    assert settings.docs_enabled() is False
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "admin123")
    monkeypatch.setattr(settings, "METRICS_ALLOWED_IPS", ["10.0.0.0/8"])
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 403
    monkeypatch.setattr(settings, "METRICS_ALLOWED_IPS", [])


def test_csv_formula_injection_escaping():
    for prefix in ("=", "+", "-", "@", "\t", "\r"):
        assert _safe_csv_cell(prefix + "SUM(A1)") == "'" + prefix + "SUM(A1)"

    marker = f"csvsec-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        db = SessionLocal()
        try:
            db.add(
                AuditLog(
                    username="=attacker",
                    module="SYSTEM",
                    action="CSV_SECURITY",
                    target=f"=SUM(A1){marker}",
                    detail=f"+2+2 -- {marker}",
                    client_ip="-1",
                    status="success",
                )
            )
            db.commit()
        finally:
            db.close()
        resp = client.get(f"/api/v1/audit/export?keyword={marker}", headers=admin_h)
        assert resp.status_code == 200
        rows = list(csv.reader(io.StringIO(resp.text.lstrip("\ufeff"))))
        row = next(r for r in rows if marker in r[6])
        assert row[2].startswith("'=")  # username
        assert row[5].startswith("'=")  # target
        assert row[6].startswith("'+")  # detail
        assert row[7].startswith("'-")  # client IP


# ---------------------------------------------------------------------------
# 7. WebSocket tickets and query token rejection
# ---------------------------------------------------------------------------


def test_ws_tickets_are_user_purpose_asset_bound_single_use_and_long_jwt_rejected():
    with TestClient(app) as client:
        admin_h = _headers(_login(client, "admin", "admin123"))
        username, _ = _create_user(client, admin_h, "operator")
        user_token = _login(client, username, "Str0ng-pass1")
        user_h = _headers(user_token)
        assets = client.get("/api/v1/cmdb/assets", headers=user_h).json()
        simulated = [a for a in assets if a["auth_type"] == "simulated"]
        a_id, b_id = simulated[0]["id"], simulated[1]["id"]

        # Legacy query ?token= never authenticates REST.
        assert client.get(f"/api/v1/auth/me?token={user_token}").status_code == 401
        # Long-lived JWT is not a WS ticket.
        _ws_expect_close(client, f"/api/v1/observability/ws/logs?ticket={user_token}", 4401)
        # Signed token for a user that does not exist is rejected at WS connect.
        ghost = create_access_token({"sub": "no-such-ws-user", "role": "admin", "typ": "access"})
        _ws_expect_close(client, f"/api/v1/observability/ws/logs?ticket={ghost}", 4401)
        # No body / no purpose is rejected by REST contract.
        assert client.post("/api/v1/auth/ws-ticket", headers=user_h).status_code == 422
        # logs ticket cannot be used for SSH.
        log_ticket = _ticket(client, user_h, "logs").json()["ticket"]
        _ws_expect_close(client, f"/ws/ssh/{a_id}?ticket={log_ticket}", 4401)

        # SSH ticket is bound to one asset; attempting another asset burns it.
        t1 = _ticket(client, user_h, "ssh", a_id).json()["ticket"]
        _ws_expect_close(client, f"/ws/ssh/{b_id}?ticket={t1}", 4401)
        _ws_expect_close(client, f"/ws/ssh/{a_id}?ticket={t1}", 4401)
        # Fresh ticket works once, replay fails.
        t2 = _ticket(client, user_h, "ssh", a_id).json()["ticket"]
        with client.websocket_connect(f"/ws/ssh/{a_id}?ticket={t2}") as ws:
            assert "AETHER-OPS WEB SSH TERMINAL" in ws.receive_text()
        _ws_expect_close(client, f"/ws/ssh/{a_id}?ticket={t2}", 4401)
