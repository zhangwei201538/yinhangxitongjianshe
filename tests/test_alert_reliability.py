import base64
import hashlib
import hmac
import inspect
import json
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import AlertEvent, AlertRule, NotificationChannel, ServerAsset
from backend.services import alert_service
from backend.services.alert_service import dispatch_notification, evaluate_alert_rules


@pytest.fixture(autouse=True)
def _public_dns_for_dispatch_tests(monkeypatch):
    """SSRF guard resolves DNS; tests fake a public address so no real resolver/proxy is hit."""
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])


def _admin(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _valid_rule_payload(name: str, **overrides) -> dict:
    payload = {
        "name": name,
        "metric": "cpu_usage",
        "operator": ">=",
        "threshold": 85.0,
        "severity": "warning",
        "target_group": "ALL",
        "denoise_window_seconds": 180,
        "enabled": False,
        "channel_ids": [],
    }
    payload.update(overrides)
    return payload


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("response body is not JSON")
        return self._payload


# ---------- A1: schema enum / field validation ----------
@pytest.mark.parametrize("field,value", [("metric", "hostname"), ("operator", "banana"), ("severity", "fatal")])
def test_create_rule_rejects_invalid_enum(field, value):
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"invalid-{field}-{uuid.uuid4().hex[:8]}"
        resp = client.post("/api/v1/alerts/rules", headers=headers, json=_valid_rule_payload(name, **{field: value}))
        assert resp.status_code == 422, resp.text


@pytest.mark.parametrize("field,value", [("metric", "hostname"), ("operator", "banana"), ("severity", "fatal")])
def test_update_rule_rejects_invalid_enum(field, value):
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"update-invalid-{field}-{uuid.uuid4().hex[:8]}"
        created = client.post("/api/v1/alerts/rules", headers=headers, json=_valid_rule_payload(name))
        assert created.status_code == 200, created.text
        rule_id = created.json()["id"]
        try:
            resp = client.put(f"/api/v1/alerts/rules/{rule_id}", headers=headers, json={field: value})
            assert resp.status_code == 422, resp.text
        finally:
            assert client.delete(f"/api/v1/alerts/rules/{rule_id}", headers=headers).status_code == 200


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 129},
        {"target_group": "g" * 65},
        {"denoise_window_seconds": -1},
    ],
)
def test_create_rule_rejects_invalid_field_values(overrides):
    with TestClient(app) as client:
        headers = _admin(client)
        payload = _valid_rule_payload(f"invalid-fields-{uuid.uuid4().hex[:8]}")
        payload.update(overrides)
        resp = client.post("/api/v1/alerts/rules", headers=headers, json=payload)
        assert resp.status_code == 422, resp.text


def test_rule_rejects_non_finite_threshold():
    with TestClient(app) as client:
        headers = _admin(client)
        payload = _valid_rule_payload(f"nan-{uuid.uuid4().hex[:8]}", threshold=float("nan"))
        # NaN is not valid standard JSON; send the Python-json spelling explicitly so
        # the rejection is exercised at the Pydantic layer, not the HTTP parser.
        body = json.dumps(payload)
        resp = client.post(
            "/api/v1/alerts/rules",
            headers={**headers, "Content-Type": "application/json"},
            content=body,
        )
        assert resp.status_code == 422, resp.text


# ---------- A1 (follow-up): explicit nulls are never valid on update ----------
_UPDATE_FIELDS = [
    "name",
    "metric",
    "operator",
    "threshold",
    "severity",
    "target_group",
    "denoise_window_seconds",
    "enabled",
    "channel_ids",
]


@pytest.mark.parametrize("field", _UPDATE_FIELDS)
def test_update_rule_rejects_explicit_null_and_keeps_rule_unchanged(field):
    with TestClient(app) as client:
        headers = _admin(client)
        name = f"null-{field}-{uuid.uuid4().hex[:8]}"
        created = client.post("/api/v1/alerts/rules", headers=headers, json=_valid_rule_payload(name))
        assert created.status_code == 200, created.text
        rule_id = created.json()["id"]
        try:
            before = next(
                rule for rule in client.get("/api/v1/alerts/rules", headers=headers).json() if rule["id"] == rule_id
            )
            resp = client.put(f"/api/v1/alerts/rules/{rule_id}", headers=headers, json={field: None})
            assert resp.status_code == 422, resp.text
            assert "不允许为 null" in resp.text
            after = next(
                rule for rule in client.get("/api/v1/alerts/rules", headers=headers).json() if rule["id"] == rule_id
            )
            assert after == before
        finally:
            assert client.delete(f"/api/v1/alerts/rules/{rule_id}", headers=headers).status_code == 200


# ---------- A2/A3: per-rule isolation + explicit metric mapping ----------
def test_bad_rule_is_isolated_other_rules_still_fire_and_api_reports_skip(monkeypatch):
    monkeypatch.setattr(alert_service, "dispatch_notification", lambda ch, title, msg: (False, "stubbed"))
    with TestClient(app) as client:
        headers = _admin(client)
        group = f"alert-iso-{uuid.uuid4().hex[:8]}"
        db = SessionLocal()
        try:
            asset = ServerAsset(
                hostname=f"iso-{group}",
                ip="10.94.0.1",
                group_name=group,
                cpu_usage=99.0,
                status="online",
            )
            bad = AlertRule(
                name=f"bad-metric-{group}",
                metric="hostname",
                operator=">=",
                threshold=0.0,
                severity="warning",
                target_group=group,
                enabled=True,
            )
            good = AlertRule(
                name=f"good-cpu-{group}",
                metric="cpu_usage",
                operator=">=",
                threshold=80.0,
                severity="warning",
                target_group=group,
                enabled=True,
                denoise_window_seconds=180,
            )
            db.add_all([asset, bad, good])
            db.commit()
            bad_id, good_id, asset_id = bad.id, good.id, asset.id

            events, skipped = evaluate_alert_rules(db)
            assert skipped, "the malformed rule must be reported as skipped"
            assert any(item["rule_id"] == bad_id and item["rule_name"] == bad.name for item in skipped)
            assert any(ev.rule_id == good_id and ev.asset_id == asset_id for ev in events)

            resp = client.post("/api/v1/alerts/evaluate", headers=headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert isinstance(body["triggered_count"], int)
            assert any(item["rule_id"] == bad_id for item in body["skipped_rules"])
        finally:
            db.query(AlertEvent).filter(AlertEvent.asset_id == asset_id).delete()
            db.query(AlertRule).filter(AlertRule.id.in_([bad_id, good_id])).delete()
            db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete()
            db.commit()
            db.close()


def test_bad_rule_value_error_logs_one_line_without_traceback(monkeypatch):
    monkeypatch.setattr(alert_service, "dispatch_notification", lambda ch, title, msg: (False, "stubbed"))
    assert alert_service.logger.name == "uvicorn.error"
    calls = []

    def fake_error(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(alert_service.logger, "error", fake_error)
    group = f"alert-log-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        asset = ServerAsset(
            hostname=f"log-{group}", ip="10.93.0.1", group_name=group, cpu_usage=50.0, status="online"
        )
        rule = AlertRule(
            name=f"bad-log-{group}",
            metric="hostname",
            operator=">=",
            threshold=0.0,
            severity="warning",
            target_group=group,
            enabled=True,
        )
        db.add_all([asset, rule])
        db.commit()
        rule_id, asset_id = rule.id, asset.id

        _events, skipped = evaluate_alert_rules(db)
        assert any(item["rule_id"] == rule_id for item in skipped)

        matched = [record for record in calls if "已跳过该规则" in str(record[0])]
        assert len(matched) == 1
        args, kwargs = matched[0]
        assert args[1] == rule_id and args[2] == rule.name
        assert kwargs.get("exc_info") in (None, False)
    finally:
        db.query(AlertEvent).filter(AlertEvent.asset_id == asset_id).delete()
        db.query(AlertRule).filter(AlertRule.id == rule_id).delete()
        db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete()
        db.commit()
        db.close()


def test_bad_rule_other_error_keeps_traceback(monkeypatch):
    monkeypatch.setattr(alert_service, "dispatch_notification", lambda ch, title, msg: (False, "stubbed"))
    calls = []

    def fake_error(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(alert_service.logger, "error", fake_error)
    group = f"alert-db-{uuid.uuid4().hex[:8]}"
    sentinel_threshold = 12345.0
    original_compare = alert_service._compare

    def flaky_compare(value, operator, threshold):
        if threshold == sentinel_threshold:
            raise RuntimeError("simulated internal failure")
        return original_compare(value, operator, threshold)

    monkeypatch.setattr(alert_service, "_compare", flaky_compare)
    db = SessionLocal()
    try:
        hostname = f"db-{group}"
        asset = ServerAsset(hostname=hostname, ip="10.92.0.1", group_name=group, cpu_usage=50.0, status="online")
        rule = AlertRule(
            name=f"db-error-{group}",
            metric="cpu_usage",
            operator=">=",
            threshold=sentinel_threshold,
            severity="warning",
            target_group=group,
            enabled=True,
        )
        db.add_all([asset, rule])
        db.commit()
        rule_id, asset_id = rule.id, asset.id

        _events, skipped = evaluate_alert_rules(db)
        assert any(item["rule_id"] == rule_id for item in skipped)

        matched = [record for record in calls if "已跳过该规则" in str(record[0])]
        assert len(matched) == 1
        args, kwargs = matched[0]
        assert args[1] == rule_id and args[2] == rule.name
        assert kwargs.get("exc_info") is True
    finally:
        db.query(AlertEvent).filter(AlertEvent.asset_id == asset_id).delete()
        db.query(AlertRule).filter(AlertRule.id == rule_id).delete()
        db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete()
        db.commit()
        db.close()


# ---------- B5: HTTP result interpretation ----------
@pytest.mark.parametrize("channel_type", ["dingtalk", "wecom", "webhook"])
@pytest.mark.parametrize(
    "status,payload,json_error,expected_ok,expected_detail",
    [
        (200, {"errcode": 310000, "errmsg": "sign not match"}, False, False, "errcode=310000"),
        (200, {"errcode": 0, "errmsg": "ok"}, False, True, "HTTP 200"),
        (200, {"status": "ok"}, False, True, "HTTP 200"),  # non-robot JSON: 2xx is success
        (500, {"errcode": 500, "errmsg": "internal"}, False, False, "HTTP 500"),
        (200, None, True, True, "HTTP 200"),  # non-JSON body: 2xx is success
    ],
)
def test_http_dispatch_requires_2xx_and_errcode_zero(
    monkeypatch, channel_type, status, payload, json_error, expected_ok, expected_detail
):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(
        alert_service,
        "_post_json_pinned",
        lambda url, body, *, scheme, hostname, port, ip, fallback_ips=(): _FakeResponse(
            status, payload, json_error=json_error
        ),
    )
    channel = NotificationChannel(
        name=f"http-{channel_type}",
        channel_type=channel_type,
        config_json=json.dumps({"webhook_url": "https://example.com/hooks/ops"}),
    )
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is expected_ok
    assert expected_detail in detail


# ---------- B7: DingTalk signing ----------
def test_dingtalk_secret_adds_timestamp_and_valid_sign(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(url)
        return _FakeResponse(200, {"errcode": 0, "errmsg": "ok"})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    secret = "SEC-test-signing"
    channel = NotificationChannel(
        name="dingtalk-signed",
        channel_type="dingtalk",
        config_json=json.dumps(
            {
                "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=demo-token",
                "secret": secret,
            }
        ),
    )
    ok, _ = dispatch_notification(channel, "title", "message")
    assert ok is True
    assert len(calls) == 1
    query = parse_qs(urlparse(calls[0]).query)
    assert "timestamp" in query and "sign" in query
    timestamp, sign = query["timestamp"][0], query["sign"][0]
    expected = base64.b64encode(
        hmac.new(secret.encode("utf-8"), f"{timestamp}\n{secret}".encode("utf-8"), hashlib.sha256).digest()
    ).decode("utf-8")
    assert sign == expected


def test_dingtalk_without_secret_does_not_add_signature(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(url)
        return _FakeResponse(200, {"errcode": 0, "errmsg": "ok"})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    channel = NotificationChannel(
        name="dingtalk-plain",
        channel_type="dingtalk",
        config_json=json.dumps({"webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=demo-token"}),
    )
    ok, _ = dispatch_notification(channel, "title", "message")
    assert ok is True
    query = parse_qs(urlparse(calls[0]).query)
    assert "timestamp" not in query and "sign" not in query


# ---------- B6: simulation is demo-only; .internal is a real address ----------
def test_non_demo_missing_targets_fail_with_reason(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    webhook = NotificationChannel(name="no-url", channel_type="webhook", config_json="{}")
    ok, detail = dispatch_notification(webhook, "title", "message")
    assert ok is False
    assert "URL" in detail

    email = NotificationChannel(name="no-smtp", channel_type="email", config_json=json.dumps({"smtp_host": ""}))
    ok, detail = dispatch_notification(email, "title", "message")
    assert ok is False
    assert "SMTP" in detail


def test_demo_mode_simulates_missing_targets(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    webhook = NotificationChannel(name="demo-no-url", channel_type="webhook", config_json="{}")
    ok, detail = dispatch_notification(webhook, "title", "message")
    assert ok is True and "模拟" in detail

    email = NotificationChannel(name="demo-no-smtp", channel_type="email", config_json=json.dumps({"smtp_host": ""}))
    ok, detail = dispatch_notification(email, "title", "message")
    assert ok is True and "模拟" in detail


def test_private_resolved_target_is_blocked_outside_demo(monkeypatch):
    """SSRF guard: even a hostname that resolves to loopback is rejected."""
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["127.0.0.1"])
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(url)
        return _FakeResponse(200, {"errcode": 0, "errmsg": "ok"})

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    channel = NotificationChannel(
        name="internal-hook",
        channel_type="webhook",
        config_json=json.dumps({"url": "https://hooks.aether-ops.internal/alert-receiver"}),
    )
    ok, detail = dispatch_notification(channel, "title", "message")
    assert ok is False
    assert calls == []
    assert "不允许" in detail


def test_dispatch_signature_stays_compatible():
    params = list(inspect.signature(dispatch_notification).parameters)
    assert params == ["channel", "title", "message"]
