import json
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import NotificationChannel
from backend.services import alert_service

MASK = "******"


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_channel(client: TestClient, headers: dict, name: str, config: dict, channel_type: str = "dingtalk") -> int:
    resp = client.post(
        "/api/v1/alerts/channels",
        headers=headers,
        json={"name": name, "channel_type": channel_type, "config": config, "enabled": True},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _channel_config(channel_id: int) -> dict:
    db = SessionLocal()
    try:
        channel = db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first()
        assert channel is not None
        return json.loads(channel.config_json or "{}")
    finally:
        db.close()


def _channel_enabled(channel_id: int) -> bool:
    db = SessionLocal()
    try:
        return db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first().enabled
    finally:
        db.close()


def _response_config(client: TestClient, headers: dict, channel_id: int) -> dict:
    channels = client.get("/api/v1/alerts/channels", headers=headers).json()
    return next(channel for channel in channels if channel["id"] == channel_id)["config"]


def _update(client: TestClient, headers: dict, channel_id: int, config: dict):
    return client.put(f"/api/v1/alerts/channels/{channel_id}", headers=headers, json={"config": config})


def test_channel_update_preserves_unmentioned_and_masked_config():
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"channel-merge-{uuid.uuid4().hex[:8]}"
        channel_id = _create_channel(
            client,
            headers,
            name,
            {"webhook_url": "https://hook.example/x", "secret": "S3cret"},
        )
        try:
            listed = _response_config(client, headers, channel_id)
            assert listed["webhook_url"] == MASK
            assert listed["secret"] == MASK

            # Only webhook_url is sent (masked): secret must survive.
            resp = _update(client, headers, channel_id, {"webhook_url": MASK})
            assert resp.status_code == 200, resp.text
            stored = _channel_config(channel_id)
            assert stored["secret"] == "S3cret"
            assert stored["webhook_url"] == "https://hook.example/x"
            assert _channel_enabled(channel_id) is True
            assert _response_config(client, headers, channel_id)["secret"] == MASK

            # Only secret is sent: webhook_url must survive, secret replaced.
            resp = _update(client, headers, channel_id, {"secret": "NewSecret"})
            assert resp.status_code == 200, resp.text
            stored = _channel_config(channel_id)
            assert stored["secret"] == "NewSecret"
            assert stored["webhook_url"] == "https://hook.example/x"
            assert _response_config(client, headers, channel_id)["secret"] == MASK

            # Blank sensitive input means "keep stored credential" (never overwrite with empty).
            resp = _update(client, headers, channel_id, {"secret": ""})
            assert resp.status_code == 200, resp.text
            stored = _channel_config(channel_id)
            assert stored["secret"] == "NewSecret"
            assert "secret" in stored
            assert stored["webhook_url"] == "https://hook.example/x"

            # Empty config object is a no-op.
            resp = _update(client, headers, channel_id, {})
            assert resp.status_code == 200, resp.text
            assert _channel_config(channel_id) == stored
        finally:
            assert client.delete(f"/api/v1/alerts/channels/{channel_id}", headers=headers).status_code == 200


def test_channel_update_rejects_null_nested_and_oversized_config():
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"channel-invalid-{uuid.uuid4().hex[:8]}"
        channel_id = _create_channel(client, headers, name, {"webhook_url": "https://hook.example/x"})
        try:
            assert _update(client, headers, channel_id, {"secret": None}).status_code == 422
            assert _update(client, headers, channel_id, {"x": {"nested": 1}}).status_code == 422
            assert _update(client, headers, channel_id, {"blob": "a" * 9000}).status_code == 422
            assert _channel_config(channel_id) == {"webhook_url": "https://hook.example/x"}
        finally:
            assert client.delete(f"/api/v1/alerts/channels/{channel_id}", headers=headers).status_code == 200


def test_channel_update_rejects_top_level_nulls():
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"channel-null-fields-{uuid.uuid4().hex[:8]}"
        channel_id = _create_channel(client, headers, name, {"webhook_url": "https://hook.example/x"})
        try:
            for field in ("name", "config", "enabled"):
                resp = client.put(
                    f"/api/v1/alerts/channels/{channel_id}",
                    headers=headers,
                    json={field: None},
                )
                assert resp.status_code == 422, resp.text
                assert "不允许为 null" in resp.text
            stored = _channel_config(channel_id)
            assert stored == {"webhook_url": "https://hook.example/x"}
            assert _channel_enabled(channel_id) is True
        finally:
            assert client.delete(f"/api/v1/alerts/channels/{channel_id}", headers=headers).status_code == 200


def test_email_empty_sender_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])
    captured = {}

    class _FakeSMTP:
        def __init__(self, host, port, *, resolved_ip=None, timeout=None, **kwargs):
            captured["host"] = host
            captured["port"] = port
            captured["resolved_ip"] = resolved_ip

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def sendmail(self, sender, recipients, message):
            captured["sender"] = sender
            captured["message"] = message

    monkeypatch.setattr(alert_service, "_PinnedSMTP_SSL", _FakeSMTP)
    channel = NotificationChannel(
        name="email-default-sender",
        channel_type="email",
        config_json=json.dumps(
            {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "recipients": ["ops@example.com"],
                "sender": "",
            }
        ),
    )
    ok, detail = alert_service.dispatch_notification(channel, "title", "message")
    assert ok is True
    assert detail == "SMTP OK"
    assert captured["sender"] == "alert@aether-ops.io"
    assert captured["host"] == "smtp.example.com"
    assert captured["resolved_ip"] == "93.184.216.34"


def test_channel_create_rejects_nested_and_oversized_config():
    with TestClient(app) as client:
        headers = _admin(client)
        base_name = f"channel-create-invalid-{uuid.uuid4().hex[:8]}"

        nested = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": f"{base_name}-nested", "channel_type": "webhook", "config": {"x": {"nested": 1}}},
        )
        assert nested.status_code == 422

        oversized = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": f"{base_name}-big", "channel_type": "webhook", "config": {"blob": "a" * 9000}},
        )
        assert oversized.status_code == 422
