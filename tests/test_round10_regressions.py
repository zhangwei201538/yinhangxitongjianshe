"""Round-10 regression tests: dual-stack notification fallback, SSRF pinning
details, per-IP login-spray accounting, schema bounds and audit secret stripping.
"""
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.api.users import PasswordChange, PasswordReset, UserCreate, UserUpdate
from backend.core.config import settings
from backend.core.security import login_ip_limiter, login_limiter
from backend.main import app
from backend.models.models import NotificationChannel
from backend.schemas.schemas import ServerAssetCreate, ServerAssetUpdate
from backend.services import alert_service, terminal_audit
from backend.services.syslog_service import SyslogReceiver


class _FakeResponse:
    status_code = 200

    def json(self):
        return {"errcode": 0, "errmsg": "ok"}


def _install_http_client(monkeypatch, *, failing_markers=()):
    captured = {"client_kwargs": [], "requests": []}

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"].append(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def post(self, url, *, json, headers, extensions):
            captured["requests"].append(
                {"url": url, "headers": headers, "extensions": extensions, "payload": json}
            )
            for marker in failing_markers:
                if marker in url:
                    raise httpx.ConnectError("Network is unreachable")
            return _FakeResponse()

    monkeypatch.setattr(alert_service.httpx, "Client", FakeClient)
    return captured


# ---------- Alert dispatch: multi-IP validation and fallback ----------


def test_validate_public_target_returns_ipv4_first_and_all_addresses(monkeypatch):
    monkeypatch.setattr(
        alert_service,
        "_resolve_host_addresses",
        lambda host, port: ["2001:4860:4860::8888", "93.184.216.34", "93.184.216.34"],
    )
    ok, reason, ips = alert_service._validate_public_target("hooks.example.com", 443, "Webhook")
    assert ok is True and reason == ""
    assert ips == ["93.184.216.34", "2001:4860:4860::8888"]


def test_validate_public_target_rejects_if_any_address_is_private(monkeypatch):
    monkeypatch.setattr(
        alert_service,
        "_resolve_host_addresses",
        lambda host, port: ["93.184.216.34", "10.0.0.5"],
    )
    ok, reason, ips = alert_service._validate_public_target("hooks.example.com", 443, "Webhook")
    assert ok is False and ips is None
    assert "不允许" in reason


def test_post_json_falls_back_to_remaining_validated_ip(monkeypatch):
    captured = _install_http_client(monkeypatch, failing_markers=("[2001:db8::1]",))
    resp = alert_service._post_json_pinned(
        "https://hooks.example.com/ops",
        {"x": 1},
        scheme="https",
        hostname="hooks.example.com",
        port=443,
        ip="2001:db8::1",
        fallback_ips=("93.184.216.34",),
    )
    assert resp.status_code == 200
    assert [item["url"] for item in captured["requests"]] == [
        "https://[2001:db8::1]/ops",
        "https://93.184.216.34/ops",
    ]
    # Every attempt keeps the original Host/SNI and never consults proxy env vars.
    for request in captured["requests"]:
        assert request["headers"] == {"Host": "hooks.example.com"}
        assert request["extensions"] == {"sni_hostname": "hooks.example.com"}
    for kwargs in captured["client_kwargs"]:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False


def test_post_json_does_not_retry_after_read_timeout(monkeypatch):
    """A ReadTimeout means the peer may already have received the POST; never resend."""
    requests = []

    class TimeoutClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def post(self, url, *, json, headers, extensions):
            requests.append(url)
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(alert_service.httpx, "Client", TimeoutClient)
    with pytest.raises(httpx.ReadTimeout):
        alert_service._post_json_pinned(
            "https://hooks.example.com/ops",
            {"x": 1},
            scheme="https",
            hostname="hooks.example.com",
            port=443,
            ip="93.184.216.34",
            fallback_ips=("2001:4860:4860::8888",),
        )
    assert len(requests) == 1


def test_post_json_brackets_literal_ipv6_host_header(monkeypatch):
    captured = _install_http_client(monkeypatch)
    alert_service._post_json_pinned(
        "https://[2001:4860:4860::8888]:8443/hook",
        {"x": 1},
        scheme="https",
        hostname="2001:4860:4860::8888",
        port=8443,
        ip="2001:4860:4860::8888",
    )
    assert captured["requests"][0]["headers"] == {"Host": "[2001:4860:4860::8888]:8443"}


def test_pinned_url_preserves_basic_auth_userinfo():
    url = alert_service._pinned_url(
        "https://ops:p%40ssword@hooks.example.com/alert?x=1#frag",
        "https",
        "93.184.216.34",
        443,
    )
    assert url == "https://ops:p%40ssword@93.184.216.34/alert?x=1"


def test_dispatch_passes_all_validated_addresses_to_fallback(monkeypatch):
    monkeypatch.setattr(settings, "DEMO_MODE", False)
    monkeypatch.setattr(
        alert_service,
        "_resolve_host_addresses",
        lambda host, port: ["2001:4860:4860::8888", "93.184.216.34"],
    )
    captured = {}

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        captured.update(ip=ip, fallback_ips=list(fallback_ips))
        return _FakeResponse()

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    channel = NotificationChannel(
        name=f"dual-stack-{uuid.uuid4().hex[:8]}",
        channel_type="webhook",
        config_json=json.dumps({"webhook_url": "https://hooks.example.com/ops"}),
    )
    ok, detail = alert_service.dispatch_notification(channel, "title", "message")
    assert ok is True
    assert captured["ip"] == "93.184.216.34"
    assert captured["fallback_ips"] == ["2001:4860:4860::8888"]


def test_pinned_smtp_socket_falls_back_to_the_next_validated_ip(monkeypatch):
    attempts = []

    def fake_get_socket(self, host, port, timeout):
        attempts.append(host)
        if ":" in host:
            raise OSError("Network is unreachable")
        return object()

    monkeypatch.setattr(alert_service.smtplib.SMTP_SSL, "_get_socket", fake_get_socket)
    server = object.__new__(alert_service._PinnedSMTP_SSL)
    server._resolved_ips = ["2001:db8::5", "93.184.216.34"]
    socket = server._get_socket("smtp.example.com", 465, 5)
    assert attempts == ["2001:db8::5", "93.184.216.34"]
    assert socket is not None


# ---------- Per-IP login spray budget ----------


def test_successful_login_does_not_clear_per_ip_spray_budget(monkeypatch):
    monkeypatch.setattr(login_ip_limiter, "max_failures", 3)
    login_ip_limiter.reset("testclient")
    login_limiter.reset("testclient|admin")
    tag = uuid.uuid4().hex[:6]
    try:
        with TestClient(app) as client:
            for index in range(2):
                assert client.post(
                    "/api/v1/auth/login",
                    json={"username": f"spray-{tag}-{index}", "password": "bad"},
                ).status_code == 401
            # Logging into a valid low-privilege account must not erase the
            # aggregate per-IP budget that is protecting against spraying.
            assert client.post(
                "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
            ).status_code == 200
            assert client.post(
                "/api/v1/auth/login",
                json={"username": f"spray-{tag}-last", "password": "bad"},
            ).status_code == 401
            blocked = client.post(
                "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
            )
            assert blocked.status_code == 429
    finally:
        login_ip_limiter.reset("testclient")
        login_limiter.reset("testclient|admin")


# ---------- Schema length/boundary validation ----------


@pytest.mark.parametrize(
    "factory",
    [
        lambda: UserCreate(username="bounded", password="x" * 257),
        lambda: UserCreate(username="bounded", full_name="x" * 129),
        lambda: UserCreate(username="bounded", email="x" * 129),
        lambda: UserUpdate(full_name="x" * 129),
        lambda: UserUpdate(email="x" * 129),
        lambda: PasswordReset(new_password="x" * 257),
        lambda: PasswordChange(old_password="x" * 257, new_password="valid123"),
        lambda: PasswordChange(old_password="valid123", new_password="x" * 257),
        lambda: ServerAssetCreate(hostname="h", ip="1.2.3.4", cpu_cores=-1),
        lambda: ServerAssetCreate(hostname="h", ip="1.2.3.4", ssh_user="u" * 65),
        lambda: ServerAssetCreate(hostname="h", ip="1.2.3.4", group_name="g" * 65),
        lambda: ServerAssetCreate(hostname="h", ip="1.2.3.4", region="r" * 65),
        lambda: ServerAssetCreate(hostname="h", ip="1.2.3.4", os_info="o" * 129),
        lambda: ServerAssetUpdate(hostname="h", cpu_cores=-1),
        lambda: ServerAssetUpdate(hostname="h", ssh_user="u" * 65),
        lambda: ServerAssetUpdate(hostname="h", group_name="g" * 65),
        lambda: ServerAssetUpdate(hostname="h", region="r" * 65),
        lambda: ServerAssetUpdate(hostname="h", os_info="o" * 129),
    ],
)
def test_schema_rejects_oversize_and_negative_fields(factory):
    with pytest.raises(ValidationError):
        factory()


# ---------- Audit env sanitisation ----------


def test_url_credentials_without_username_are_removed_by_value():
    env = terminal_audit.sanitize_exec_env(
        {
            "CACHE_DSN": "redis://:s3cret@redis.internal:6379/0",
            "NOTIFY_URL": "https://user:pass@hooks.example.com/ops",
            "SAFE_DSN": "redis://redis.internal:6379/0",
            "PATH": "/usr/bin",
        }
    )
    assert set(env) == {"SAFE_DSN", "PATH"}
    assert env["PATH"] == "/usr/bin"


# ---------- Syslog denied-warning pruning bound ----------


def test_denied_warning_scan_runs_only_at_capacity(monkeypatch):
    receiver = SyslogReceiver(asset_provider=lambda: {}, allowed_cidrs=[])
    pruned = []
    monkeypatch.setattr(receiver, "_prune_denied_warnings", lambda now=None: pruned.append(now))

    receiver._warn_denied("1.2.3.4", "udp")
    assert pruned == []

    monkeypatch.setattr("backend.services.syslog_service.DENIED_WARN_MAX_ENTRIES", 2)
    receiver._denied_warn_at["2.2.2.2"] = 0.0
    receiver._denied_warn_at["3.3.3.3"] = 0.0
    receiver._warn_denied("4.4.4.4", "udp")
    assert len(pruned) == 1
