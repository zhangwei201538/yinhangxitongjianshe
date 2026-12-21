"""D-55 / C3: Feishu real webhook delivery and honest SMS provider SPI."""

import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import NotificationChannel
from backend.services import alert_service
from backend.services.alert_service import (
    dispatch_notification,
    register_sms_provider,
    unregister_sms_provider,
)

MASK = "******"


@pytest.fixture(autouse=True)
def _isolated_channel_defaults(monkeypatch):
    """No DNS, demo-success or ambient SMS configuration leaks between tests."""
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "SMS_PROVIDER", "")
    monkeypatch.setattr(settings, "SMS_API_KEY", "")
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", [])
    monkeypatch.setattr(settings, "ALLOW_INSECURE_WEBHOOK_DEV", False)


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _channel(ctype: str, config: dict, name: str | None = None) -> NotificationChannel:
    return NotificationChannel(
        name=name or f"round5-{ctype}-{uuid.uuid4().hex[:8]}",
        channel_type=ctype,
        config_json=json.dumps(config, ensure_ascii=False),
    )


def _sms_config(provider: str = "round5-sms", phone: str = "13800138000", template: str = "TPL_ALERT_001") -> dict:
    return {"provider": provider, "phone": phone, "template": template}


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _stored_channel(channel_id: int) -> tuple[str, dict]:
    db = SessionLocal()
    try:
        channel = db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).first()
        assert channel is not None
        return channel.channel_type, json.loads(channel.config_json or "{}")
    finally:
        db.close()


def _delete_channel(client: TestClient, headers: dict, channel_id: int) -> None:
    resp = client.delete(f"/api/v1/alerts/channels/{channel_id}", headers=headers)
    assert resp.status_code == 200, resp.text


def test_feishu_success_posts_text_payload_and_accepts_any_2xx(monkeypatch):
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(
            {
                "url": url,
                "payload": payload,
                "scheme": scheme,
                "hostname": hostname,
                "port": port,
                "ip": ip,
                "fallback_ips": fallback_ips,
            }
        )
        # C3 defines HTTP 2xx as success; business fields in a 200 body do not override it.
        return _FakeResponse(200, {"code": 19001, "msg": "body ignored for 2xx"})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    channel = _channel(
        "feishu",
        {"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/feishu-real-token-42"},
    )
    ok, detail = dispatch_notification(channel, "CPU 告警", "节点 cpu_usage=95%")
    assert ok is True
    assert detail == "HTTP 200"
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == "https://open.feishu.cn/open-apis/bot/v2/hook/feishu-real-token-42"
    assert call["payload"] == {
        "msg_type": "text",
        "content": {"text": "CPU 告警\n节点 cpu_usage=95%"},
    }
    assert call["scheme"] == "https"
    assert call["hostname"] == "open.feishu.cn"
    assert call["port"] == 443
    assert call["ip"] == "93.184.216.34"


def test_feishu_secret_signs_body_with_official_hmac_algorithm(monkeypatch):
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append({"url": url, "payload": payload})
        return _FakeResponse(200, {"code": 0, "msg": "success"})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    monkeypatch.setattr(alert_service.time, "time", lambda: 1700000000.75)
    secret = "FeishuBotSecret42"
    channel = _channel(
        "feishu",
        {
            "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/feishu-real-token-43",
            "secret": secret,
        },
    )
    ok, detail = dispatch_notification(channel, "标题", "正文")
    assert ok is True, detail
    assert len(calls) == 1
    payload = calls[0]["payload"]
    timestamp = "1700000000"
    expected = base64.b64encode(
        hmac.new(f"{timestamp}\n{secret}".encode(), digestmod=hashlib.sha256).digest()
    ).decode("utf-8")
    assert payload["msg_type"] == "text"
    assert payload["content"] == {"text": "标题\n正文"}
    assert payload["timestamp"] == timestamp
    assert payload["sign"] == expected
    assert "sign=" not in calls[0]["url"]


def test_feishu_non_2xx_fails_and_transient_5xx_is_retried(monkeypatch):
    host = f"feishu{str(uuid.uuid4().int)[:12]}.example.com"
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(url)
        return _FakeResponse(503, {"code": 503})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    monkeypatch.setattr(alert_service.time, "sleep", lambda _seconds: None)
    channel = _channel("feishu", {"webhook_url": f"https://{host}/open-apis/bot/v2/hook/token-1"})
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert detail == "HTTP 503"
    assert len(calls) == 2

    host_400 = f"feishubad{str(uuid.uuid4().int)[:12]}.example.com"
    calls_400 = []

    def fake_post_400(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls_400.append(url)
        return _FakeResponse(400, {"code": 400})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post_400)
    channel_400 = _channel("feishu", {"webhook_url": f"https://{host_400}/open-apis/bot/v2/hook/token-2"})
    ok_400, detail_400 = dispatch_notification(channel_400, "title", "message")
    assert ok_400 is False
    assert detail_400 == "HTTP 400"
    assert len(calls_400) == 1


def test_feishu_placeholder_and_invalid_config_are_rejected_by_api(monkeypatch):
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", [])
    base_name = f"round5-feishu-invalid-{uuid.uuid4().hex[:8]}"
    cases = [
        ({}, "webhook_url"),
        ({"secret": "only-secret"}, "webhook_url"),
        ({"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/demo_token"}, "占位"),
        ({"webhook_url": "https://hooks.internal/feishu"}, "占位"),
        ({"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxx"}, "占位"),
        ({"webhook_url": "http://open.feishu.cn/open-apis/bot/v2/hook/real-token"}, "https"),
        ({"webhook_url": "https:///missing-host"}, "webhook_url"),
    ]
    with TestClient(app) as client:
        headers = _admin(client)
        for index, (config, expected) in enumerate(cases):
            resp = client.post(
                "/api/v1/alerts/channels",
                headers=headers,
                json={
                    "name": f"{base_name}-{index}",
                    "channel_type": "feishu",
                    "config": config,
                },
            )
            assert resp.status_code == 422, (config, resp.text)
            assert expected in resp.text, (config, resp.text)

        db = SessionLocal()
        try:
            assert db.query(NotificationChannel).filter(NotificationChannel.name.like(f"{base_name}-%")).count() == 0
        finally:
            db.close()


def test_feishu_placeholder_never_uses_demo_simulation(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    calls = []
    monkeypatch.setattr(
        alert_service,
        "_post_json_pinned",
        lambda *args, **kwargs: calls.append((args, kwargs)) or _FakeResponse(200),
    )
    for url in (
        "https://open.feishu.cn/open-apis/bot/v2/hook/demo_feishu",
        "https://open.feishu.cn/open-apis/bot/v2/hook/demo",
        "https://demo.internal/open-apis/bot/v2/hook/token",
        "https://open.feishu.cn/open-apis/bot/v2/hook/your-webhook",
        "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxx",
        "https://open.feishu.cn.invalid/open-apis/bot/v2/hook/real-token",
    ):
        ok, detail = dispatch_notification(_channel("feishu", {"webhook_url": url}), "title", "message")
        assert ok is False, url
        assert "占位" in detail
    assert calls == []


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:127.0.0.1"])
def test_feishu_reuses_ssrf_guard_and_never_posts_to_blocked_addresses(monkeypatch, address):
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: [address])
    calls = []
    monkeypatch.setattr(
        alert_service,
        "_post_json_pinned",
        lambda *args, **kwargs: calls.append((args, kwargs)) or _FakeResponse(200),
    )
    channel = _channel(
        "feishu",
        {"webhook_url": "https://feishu-guard.example.com/open-apis/bot/v2/hook/real-token"},
    )
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert "不允许" in detail, detail
    assert calls == []


def test_feishu_reuses_explicit_allowlist_for_private_proxy(monkeypatch):
    monkeypatch.setattr(settings, "WEBHOOK_ALLOWED_HOSTS", ["feishu-proxy.corp"])
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["10.20.30.40"])
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append({"scheme": scheme, "hostname": hostname, "port": port, "ip": ip})
        return _FakeResponse(204)

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    channel = _channel(
        "feishu",
        {"webhook_url": "https://feishu-proxy.corp:8443/open-apis/bot/v2/hook/real-token"},
    )
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is True, detail
    assert detail == "HTTP 204"
    assert calls == [{"scheme": "https", "hostname": "feishu-proxy.corp", "port": 8443, "ip": "10.20.30.40"}]


def test_sms_unconfigured_fails_config_validation_and_dispatch(monkeypatch):
    provider = f"round5-sms-{uuid.uuid4().hex[:8]}"
    base_name = f"round5-sms-unconfigured-{uuid.uuid4().hex[:8]}"

    with TestClient(app) as client:
        headers = _admin(client)
        resp = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": f"{base_name}-no-provider", "channel_type": "sms", "config": _sms_config(provider)},
        )
        assert resp.status_code == 422, resp.text
        assert "OPS_SMS_PROVIDER" in resp.text and "未配置" in resp.text

        monkeypatch.setattr(settings, "SMS_PROVIDER", provider)
        monkeypatch.setattr(settings, "SMS_API_KEY", "")
        resp = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": f"{base_name}-no-key", "channel_type": "sms", "config": _sms_config(provider)},
        )
        assert resp.status_code == 422, resp.text
        assert "OPS_SMS_API_KEY" in resp.text and "未配置" in resp.text

        db = SessionLocal()
        try:
            assert db.query(NotificationChannel).filter(NotificationChannel.name.like(f"{base_name}-%")).count() == 0
        finally:
            db.close()

    # Legacy demo simulation must never turn an unconfigured SMS channel into a success.
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    channel = _channel("sms", _sms_config(provider))
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert "OPS_SMS_API_KEY" in detail

    monkeypatch.setattr(settings, "SMS_PROVIDER", "")
    monkeypatch.setattr(settings, "SMS_API_KEY", "")
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert "OPS_SMS_PROVIDER" in detail

    ok_missing_fields, detail_missing_fields = dispatch_notification(
        _channel("sms", {"provider": provider}), "title", "message"
    )
    assert ok_missing_fields is False
    assert "phone" in detail_missing_fields and "template" in detail_missing_fields


def test_sms_provider_mismatch_fails_validation_and_dispatch(monkeypatch):
    monkeypatch.setattr(settings, "SMS_PROVIDER", "aliyun-round5")
    monkeypatch.setattr(settings, "SMS_API_KEY", "sms-key-round5")
    channel = _channel("sms", _sms_config("tencent-round5"))
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert "不一致" in detail and "OPS_SMS_PROVIDER" in detail

    with TestClient(app) as client:
        headers = _admin(client)
        resp = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={
                "name": f"round5-sms-mismatch-{uuid.uuid4().hex[:8]}",
                "channel_type": "sms",
                "config": _sms_config("tencent-round5"),
            },
        )
        assert resp.status_code == 422, resp.text
        assert "不一致" in resp.text


def test_sms_configured_without_provider_spi_is_honestly_unsent(monkeypatch):
    provider = f"unregistered-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(settings, "SMS_PROVIDER", provider)
    monkeypatch.setattr(settings, "SMS_API_KEY", "sms-key-round5")
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    name = f"round5-sms-no-spi-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": name, "channel_type": "sms", "config": _sms_config(provider)},
        )
        assert created.status_code == 200, created.text
        channel_id = created.json()["id"]
        try:
            assert created.json()["channel_type"] == "sms"
            assert created.json()["config"]["phone"] == MASK
            tested = client.post(f"/api/v1/alerts/channels/{channel_id}/test", headers=headers)
            assert tested.status_code == 200, tested.text
            body = tested.json()
            assert body["ok"] is False
            assert "未接入" in body["detail"] and "未发送" in body["detail"]
        finally:
            _delete_channel(client, headers, channel_id)


def test_sms_injected_provider_spi_success_and_explicit_failure(monkeypatch):
    provider = f"round5-spi-{uuid.uuid4().hex[:8]}"
    captured = []

    def fake_provider(message):
        captured.append(message)
        return True, "SMS accepted"

    register_sms_provider(provider, fake_provider)
    try:
        monkeypatch.setattr(settings, "SMS_PROVIDER", provider)
        monkeypatch.setattr(settings, "SMS_API_KEY", "sms-secret-round5")
        channel = _channel(
            "sms",
            {"provider": provider.upper(), "phone": "+8613800138000", "template": "TPL_REAL"},
        )
        ok, detail = dispatch_notification(channel, "告警标题", "告警正文")
        assert ok is True
        assert detail == "SMS accepted"
        assert len(captured) == 1
        message = captured[0]
        assert message.provider == provider
        assert message.phone == "+8613800138000"
        assert message.template == "TPL_REAL"
        assert message.text == "告警标题\n告警正文"
        assert message.api_key == "sms-secret-round5"
        assert "sms-secret-round5" not in repr(message)

        register_sms_provider(provider, lambda _message: (False, "供应商余额不足"))
        ok_failed, detail_failed = dispatch_notification(channel, "标题", "正文")
        assert ok_failed is False
        assert detail_failed == "供应商余额不足"

        register_sms_provider(provider, lambda _message: (True,))  # malformed SPI return
        ok_malformed, detail_malformed = dispatch_notification(channel, "标题", "正文")
        assert ok_malformed is False
        assert "返回格式无效" in detail_malformed
    finally:
        unregister_sms_provider(provider)

    monkeypatch.setattr(settings, "SMS_PROVIDER", provider)
    ok_after_removal, detail_after_removal = dispatch_notification(channel, "标题", "正文")
    assert ok_after_removal is False
    assert "未接入" in detail_after_removal


def test_feishu_sms_enum_mask_merge_and_blank_sensitive_fields(monkeypatch):
    provider = f"round5-mask-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(settings, "SMS_PROVIDER", provider)
    monkeypatch.setattr(settings, "SMS_API_KEY", "sms-key-round5")
    feishu_url = "https://open.feishu.cn/open-apis/bot/v2/hook/feishu-mask-real-token"
    feishu_secret = "FeishuMaskSecret!"
    phone = "13900139000"
    created_ids: list[int] = []
    with TestClient(app) as client:
        headers = _admin(client)
        try:
            feishu_resp = client.post(
                "/api/v1/alerts/channels",
                headers=headers,
                json={
                    "name": f"round5-feishu-mask-{uuid.uuid4().hex[:8]}",
                    "channel_type": "FEISHU",
                    "config": {"webhook_url": feishu_url, "secret": feishu_secret},
                },
            )
            assert feishu_resp.status_code == 200, feishu_resp.text
            feishu_body = feishu_resp.json()
            feishu_id = feishu_body["id"]
            created_ids.append(feishu_id)
            assert feishu_body["channel_type"] == "feishu"
            assert feishu_body["config"] == {"webhook_url": MASK, "secret": MASK}
            assert feishu_secret not in feishu_resp.text and "feishu-mask-real-token" not in feishu_resp.text
            assert _stored_channel(feishu_id) == (
                "feishu",
                {"webhook_url": feishu_url, "secret": feishu_secret},
            )

            masked_update = client.put(
                f"/api/v1/alerts/channels/{feishu_id}",
                headers=headers,
                json={"config": {"webhook_url": MASK, "secret": ""}},
            )
            assert masked_update.status_code == 200, masked_update.text
            assert _stored_channel(feishu_id)[1] == {"webhook_url": feishu_url, "secret": feishu_secret}

            rotate = client.put(
                f"/api/v1/alerts/channels/{feishu_id}",
                headers=headers,
                json={"config": {"webhook_url": MASK, "secret": "RotatedFeishuSecret"}},
            )
            assert rotate.status_code == 200, rotate.text
            assert rotate.json()["config"] == {"webhook_url": MASK, "secret": MASK}
            assert _stored_channel(feishu_id)[1] == {
                "webhook_url": feishu_url,
                "secret": "RotatedFeishuSecret",
            }

            sms_resp = client.post(
                "/api/v1/alerts/channels",
                headers=headers,
                json={
                    "name": f"round5-sms-mask-{uuid.uuid4().hex[:8]}",
                    "channel_type": "SMS",
                    "config": {"provider": provider.upper(), "phone": phone, "template": "TPL_MASK"},
                },
            )
            assert sms_resp.status_code == 200, sms_resp.text
            sms_body = sms_resp.json()
            sms_id = sms_body["id"]
            created_ids.append(sms_id)
            assert sms_body["channel_type"] == "sms"
            assert sms_body["config"]["phone"] == MASK
            assert sms_body["config"]["provider"] == provider.upper()
            assert sms_body["config"]["template"] == "TPL_MASK"
            assert phone not in sms_resp.text
            assert _stored_channel(sms_id)[1]["phone"] == phone

            masked_sms_update = client.put(
                f"/api/v1/alerts/channels/{sms_id}",
                headers=headers,
                json={"config": {"phone": MASK, "template": "TPL_MASK_NEW"}},
            )
            assert masked_sms_update.status_code == 200, masked_sms_update.text
            stored_type, stored_sms = _stored_channel(sms_id)
            assert stored_type == "sms"
            assert stored_sms["phone"] == phone
            assert stored_sms["template"] == "TPL_MASK_NEW"
            assert stored_sms["provider"] == provider.upper()

            blank_phone_update = client.put(
                f"/api/v1/alerts/channels/{sms_id}",
                headers=headers,
                json={"config": {"phone": ""}},
            )
            assert blank_phone_update.status_code == 200, blank_phone_update.text
            assert _stored_channel(sms_id)[1]["phone"] == phone
        finally:
            for channel_id in created_ids:
                _delete_channel(client, headers, channel_id)


def test_channel_type_switch_validation_is_atomic():
    name = f"round5-switch-{uuid.uuid4().hex[:8]}"
    original = {"webhook_url": "https://hooks.example.com/round5-switch"}
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": name, "channel_type": "webhook", "config": original},
        )
        assert created.status_code == 200, created.text
        channel_id = created.json()["id"]
        try:
            rejected = client.put(
                f"/api/v1/alerts/channels/{channel_id}",
                headers=headers,
                json={"channel_type": "sms"},
            )
            assert rejected.status_code == 422, rejected.text
            assert "SMS" in rejected.text and "provider" in rejected.text
            assert _stored_channel(channel_id) == ("webhook", original)
        finally:
            _delete_channel(client, headers, channel_id)


def test_sms_env_example_compose_and_settings_contract():
    root = Path(__file__).resolve().parent.parent
    example = (root / ".env.example").read_text(encoding="utf-8")
    assert "OPS_SMS_PROVIDER=\n" in example
    assert "OPS_SMS_API_KEY=\n" in example

    compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))
    for service_name in ("aether-api", "celery-worker", "scheduler"):
        environment = compose["services"][service_name]["environment"]
        assert environment["OPS_SMS_PROVIDER"] == "${OPS_SMS_PROVIDER:-}", service_name
        assert environment["OPS_SMS_API_KEY"] == "${OPS_SMS_API_KEY:-}", service_name

    env = os.environ.copy()
    env["OPS_SMS_PROVIDER"] = "  Aliyun "
    env["OPS_SMS_API_KEY"] = " sms-key-from-env "
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "from backend.core.config import settings as s; print(s.SMS_PROVIDER); print(s.SMS_API_KEY)",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip().splitlines()[-2:] == ["aliyun", "sms-key-from-env"]
