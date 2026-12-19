"""Round-6 hardening tests: SSRF, Paramiko deadline, dashboard count, UTC Z,
schema validation, probe error passthrough, local subprocess bounds, batch terminal
guard, remote-pool deadline, state-store hygiene and migration locking."""
import asyncio
import json
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models.models  # noqa: F401
from backend.api.batch import _serialize_job
from backend.core.config import settings
from backend.core.database import Base, SessionLocal
from backend.core.migrations import run_migrations
from backend.core.security import LoginRateLimiter
from backend.core.state_store import MemoryStateStore, reset_state_store_for_tests
from backend.core.time_utils import utc_iso_z, utc_now
from backend.main import app
from backend.models.models import (
    AlertEvent,
    AlertRule,
    BatchJob,
    BatchJobResult,
    NotificationChannel,
    ServerAsset,
    SystemLog,
)
from backend.services import alert_service, batch_service, monitor_service, ssh_service
from backend.services.log_service import serialize_log


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# ---------- P0: SSRF ----------


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"errcode": 0, "errmsg": "ok"}

    def json(self):
        return self._payload


def _webhook_channel(url="https://hooks.example.com/ops"):
    return NotificationChannel(
        name=_unique("ssrf-ch"),
        channel_type="webhook",
        config_json=json.dumps({"webhook_url": url}),
    )


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.20",
        "169.254.169.254",
        "100.64.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "224.0.0.1",
        "240.0.0.1",
    ],
)
def test_webhook_private_loopback_metadata_addresses_are_blocked(monkeypatch, address):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: [address])
    calls = []
    monkeypatch.setattr(
        alert_service,
        "_post_json_pinned",
        lambda *args, **kwargs: calls.append(args) or _FakeResponse(),
    )

    ok, detail = alert_service.dispatch_notification(_webhook_channel(), "t", "m")
    assert ok is False
    assert calls == []
    assert "不允许" in detail
    assert address not in detail


def test_smtp_private_address_is_blocked(monkeypatch, caplog):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["10.1.2.3"])
    channel = NotificationChannel(
        name=_unique("ssrf-mail"),
        channel_type="email",
        config_json=json.dumps({"smtp_host": "mail.example.com", "smtp_port": 465}),
    )
    ok, detail = alert_service.dispatch_notification(channel, "t", "m")
    assert ok is False
    assert "不允许" in detail
    assert "10.1.2.3" not in detail


def test_webhook_rejects_non_http_scheme(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])
    ok, detail = alert_service.dispatch_notification(_webhook_channel("ftp://hooks.example.com/x"), "t", "m")
    assert ok is False
    assert "https" in detail


def test_webhook_public_target_is_sent_without_redirects(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])
    calls = []

    def fake_post(url, payload, *, scheme, hostname, port, ip, fallback_ips=()):
        calls.append(
            {"url": url, "scheme": scheme, "hostname": hostname, "port": port, "ip": ip}
        )
        return _FakeResponse()

    monkeypatch.setattr(alert_service, "_post_json_pinned", fake_post)
    ok, detail = alert_service.dispatch_notification(_webhook_channel(), "t", "m")
    assert ok is True
    # The request is handed off with the validated address pinned; the helper
    # rewrites the URL netloc to the IP (covered by the test below).
    assert calls[0]["url"] == "https://hooks.example.com/ops"
    assert calls[0]["hostname"] == "hooks.example.com"
    assert calls[0]["ip"] == "93.184.216.34"


def test_pinned_post_preserves_host_and_sni(monkeypatch):
    captured = {}

    class _FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def post(self, url, *, json, headers, extensions):
            captured.update(url=url, headers=headers, extensions=extensions, json=json)
            return _FakeResponse()

    monkeypatch.setattr(alert_service.httpx, "Client", _FakeClient)
    resp = alert_service._post_json_pinned(
        "https://hooks.example.com:8443/ops?token=abc",
        {"x": 1},
        scheme="https",
        hostname="hooks.example.com",
        port=8443,
        ip="93.184.216.34",
    )
    assert resp.status_code == 200
    assert captured["url"] == "https://93.184.216.34:8443/ops?token=abc"
    assert captured["headers"] == {"Host": "hooks.example.com:8443"}
    assert captured["extensions"] == {"sni_hostname": "hooks.example.com"}
    assert captured["client_kwargs"]["follow_redirects"] is False


def test_email_sender_and_title_strip_crlf_and_string_recipients(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])
    captured = {}

    class _FakeSMTP:
        def __init__(self, host, port, *, resolved_ip, timeout=None, **kwargs):
            captured["host"] = host
            captured["port"] = port
            captured["resolved_ip"] = resolved_ip

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def sendmail(self, sender, recipients, message):
            captured["sender"] = sender
            captured["recipients"] = recipients
            captured["message"] = message

    monkeypatch.setattr(alert_service, "_PinnedSMTP_SSL", _FakeSMTP)
    channel = NotificationChannel(
        name=_unique("email-crlf"),
        channel_type="email",
        config_json=json.dumps(
            {
                "smtp_host": "smtp.example.com",
                "smtp_port": 465,
                "sender": "ops@example.com\r\nBcc: evil@example.com",
                "recipients": "a@example.com, b@example.com",
            }
        ),
    )
    ok, detail = alert_service.dispatch_notification(
        channel, "alert\r\nBcc: evil@example.com", "body"
    )
    assert ok is True and detail == "SMTP OK"
    assert captured["resolved_ip"] == "93.184.216.34"
    assert "\r" not in captured["sender"] and "\n" not in captured["sender"]
    assert captured["recipients"] == ["a@example.com", "b@example.com"]
    assert "\r\nBcc:" not in captured["message"]


def test_dns_failure_detail_is_sanitized(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)

    def broken_resolver(host, port):
        raise socket.gaierror("internal resolver 10.0.0.53 refused")

    monkeypatch.setattr(alert_service, "_resolve_host_addresses", broken_resolver)
    ok, detail = alert_service.dispatch_notification(_webhook_channel(), "t", "m")
    assert ok is False
    assert "10.0.0.53" not in detail
    assert "resolver" not in detail


def test_socket_exception_detail_is_sanitized(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["93.184.216.34"])

    def exploding_post(*args, **kwargs):
        raise RuntimeError("connect to 10.9.8.7:6379 refused")

    monkeypatch.setattr(alert_service, "_post_json_pinned", exploding_post)
    ok, detail = alert_service.dispatch_notification(_webhook_channel(), "t", "m")
    assert ok is False
    assert detail == "发送失败（RuntimeError）"
    assert "10.9.8.7" not in detail


def test_channel_test_api_returns_sanitized_detail(monkeypatch):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(alert_service, "_resolve_host_addresses", lambda host, port: ["10.9.8.7"])
    name = _unique("ssrf-api")
    db = SessionLocal()
    try:
        channel = NotificationChannel(
            name=name,
            channel_type="webhook",
            config_json=json.dumps({"webhook_url": "https://internal.example/hook"}),
        )
        db.add(channel)
        db.commit()
        channel_id = channel.id
    finally:
        db.close()

    try:
        with TestClient(app) as client:
            headers = _admin(client)
            resp = client.post(f"/api/v1/alerts/channels/{channel_id}/test", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is False
        assert "不允许" in body["detail"]
        assert "10.9.8.7" not in body["detail"]
    finally:
        db = SessionLocal()
        try:
            db.query(NotificationChannel).filter(NotificationChannel.id == channel_id).delete()
            db.commit()
        finally:
            db.close()


def test_decrypt_invalid_token_raises_and_logs_error(caplog):
    import logging

    import pytest

    from backend.core.crypto import CredentialDecryptionError, decrypt_text

    with caplog.at_level(logging.ERROR, logger="uvicorn.error"):
        with pytest.raises(CredentialDecryptionError):
            decrypt_text("enc:v1:not-a-valid-fernet-token")
    assert any("凭据解密失败" in record.getMessage() for record in caplog.records)


# ---------- P1: Paramiko deadline / bounded output ----------


class _DeadlineChannel:
    def __init__(self):
        self.closed = False

    def exec_command(self, command):
        self.command = command

    def settimeout(self, timeout):
        pass

    def recv_ready(self):
        return False

    def recv_stderr_ready(self):
        return False

    def exit_status_ready(self):
        return False

    def recv_exit_status(self):
        return 0

    def close(self):
        self.closed = True


class _DeadlineTransport:
    def __init__(self, channel):
        self.channel = channel

    def is_active(self):
        return True

    def open_session(self, timeout=None):
        return self.channel


class _DeadlineClient:
    def __init__(self):
        self.channel = _DeadlineChannel()

    def get_transport(self):
        return _DeadlineTransport(self.channel)


def test_paramiko_bounded_exec_times_out_and_closes_channel():
    client = _DeadlineClient()
    started = time.monotonic()
    with pytest.raises(ssh_service.SSHCommandTimeout):
        ssh_service.exec_command_bounded(client, "sleep 999", timeout=0.15)
    assert time.monotonic() - started < 2.0
    assert client.channel.closed is True


class _BufferedChannel:
    def __init__(self, stdout: bytes, stderr: bytes = b"", exit_code: int = 0):
        self.stdout = bytearray(stdout)
        self.stderr = bytearray(stderr)
        self.exit_code = exit_code
        self.closed = False

    def exec_command(self, command):
        pass

    def settimeout(self, timeout):
        pass

    def recv_ready(self):
        return bool(self.stdout)

    def recv(self, size):
        chunk = bytes(self.stdout[:size])
        del self.stdout[:size]
        return chunk

    def recv_stderr_ready(self):
        return bool(self.stderr)

    def recv_stderr(self, size):
        chunk = bytes(self.stderr[:size])
        del self.stderr[:size]
        return chunk

    def exit_status_ready(self):
        return not self.stdout and not self.stderr

    def recv_exit_status(self):
        return self.exit_code

    def close(self):
        self.closed = True


def test_paramiko_bounded_exec_caps_output_buffers():
    channel = _BufferedChannel(b"a" * 5000, b"b" * 5000)
    client = type(
        "C",
        (),
        {
            "get_transport": lambda self: type(
                "T",
                (),
                {
                    "is_active": lambda self: True,
                    "open_session": lambda self, timeout=None: channel,
                },
            )()
        },
    )()
    _, stdout, stderr = ssh_service.exec_command_bounded(
        client, "cmd", timeout=2, max_stdout=100, max_stderr=50
    )
    assert len(stdout) == 100
    assert len(stderr) == 50


# ---------- P1: local subprocess bounds ----------


def test_local_exec_bounds_output_and_kills_timeout():
    code, out, err = batch_service._execute_local("echo hardening-ok", timeout=5)
    assert code == 0
    assert "hardening-ok" in out

    cmd = f'"{sys.executable}" -c "import time; time.sleep(10)"'
    started = time.monotonic()
    code, _out, err = batch_service._execute_local(cmd, timeout=0.5)
    duration = time.monotonic() - started
    assert code == 124
    assert duration < 5.0
    assert "超时" in err


# ---------- P1: batch terminal-state guard ----------


@pytest.fixture()
def isolated_factory(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'batch.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(batch_service, "SessionLocal", factory)
    try:
        yield factory
    finally:
        engine.dispose()


def test_persist_results_does_not_overwrite_terminal_job(isolated_factory):
    with isolated_factory() as db:
        job = BatchJob(
            name="terminal-job",
            command="echo x",
            target_asset_ids="[]",
            status="failed",
            total_targets=1,
            operator="admin",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    context = {"id": job_id, "name": "terminal-job", "command": "echo x", "operator": "admin", "total_targets": 1}
    results = [
        {"asset_id": None, "hostname": "h", "ip": "1.2.3.4", "status": "success", "exit_code": 0,
         "stdout": "ok", "stderr": "", "duration_ms": 1}
    ]
    batch_service._persist_job_results(context, results, 1)

    with isolated_factory() as db:
        job = db.query(BatchJob).filter(BatchJob.id == job_id).one()
        assert job.status == "failed"  # watchdog 的终态不被覆盖
        assert db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).count() == 0


def test_persist_results_updates_running_job(isolated_factory):
    with isolated_factory() as db:
        job = BatchJob(
            name="running-job", command="echo x", target_asset_ids="[]", status="running",
            total_targets=1, operator="admin",
        )
        db.add(job)
        db.commit()
        job_id = job.id

    context = {"id": job_id, "name": "running-job", "command": "echo x", "operator": "admin", "total_targets": 1}
    results = [
        {"asset_id": None, "hostname": "h", "ip": "1.2.3.4", "status": "success", "exit_code": 0,
         "stdout": "ok", "stderr": "", "duration_ms": 1}
    ]
    batch_service._persist_job_results(context, results, 1)
    with isolated_factory() as db:
        job = db.query(BatchJob).filter(BatchJob.id == job_id).one()
        assert job.status == "completed"
        assert job.success_count == 1
        assert db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).count() == 1


# ---------- P1: remote pool strict deadline ----------


def test_remote_metrics_pool_returns_before_slow_worker(monkeypatch):
    monkeypatch.setattr(settings, "REMOTE_METRICS_TIMEOUT", 1)
    monkeypatch.setattr(settings, "REMOTE_METRICS_CONCURRENCY", 1)

    def slow_collect(snapshot):
        time.sleep(5)
        return (None, "late")

    monkeypatch.setattr(monitor_service, "collect_remote_metrics", slow_collect)
    started = time.monotonic()
    result = monitor_service._collect_remote_metrics_pool([(1, {"id": 1})])
    duration = time.monotonic() - started
    assert duration < 4.5  # deadline = 1*1 + 2s; must not wait for shutdown(wait=True)
    assert result[1][0] is None
    assert "超时" in result[1][1]


# ---------- P1: state store / limiter / migration lock ----------


def test_memory_state_store_caps_entries_and_expires():
    store = MemoryStateStore()
    store.MAX_ENTRIES = 3
    for index in range(10):
        store.set(f"k{index}", "1")
    store._cleanup()
    assert len(store._values) <= 3

    store.set("expired", "1", ttl_seconds=0.01)
    time.sleep(0.02)
    assert store.get("expired") is None


def test_login_rate_limiter_resolves_store_dynamically(monkeypatch):
    store = MemoryStateStore()
    from backend.core import security

    monkeypatch.setattr(security, "get_state_store", lambda: store)
    limiter = LoginRateLimiter(3, 60)  # no explicit store
    limiter.record_failure("ip|user")
    assert store.window_count("login:fails:ip|user", 60) == 1


def test_run_migrations_serializes_file_sqlite_and_is_idempotent(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'mig.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE metric_snapshots (id INTEGER PRIMARY KEY, asset_id INTEGER)"))
        conn.execute(text("CREATE TABLE audit_logs (id INTEGER PRIMARY KEY, module VARCHAR(32), created_at DATETIME)"))
        conn.execute(text("CREATE TABLE alert_rules (id INTEGER PRIMARY KEY, name VARCHAR(128))"))
    first = run_migrations(engine)
    assert first
    assert run_migrations(engine) == []
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM schema_migrations")).scalar() == len(first)
    engine.dispose()


# ---------- P2: dashboard count / UTC Z / schema / probe error ----------


def test_dashboard_reports_full_firing_count_and_dispatch_status():
    marker = _unique("dash")
    db = SessionLocal()
    try:
        for index in range(20):
            db.add(
                AlertEvent(
                    rule_name=f"{marker}-{index}",
                    hostname=f"{marker}-h{index}",
                    severity="warning",
                    metric="cpu_usage",
                    current_value=90.0,
                    threshold=80.0,
                    message="firing",
                    status="firing",
                    dispatch_status="已分发: test(OK)",
                    fired_at=utc_now(),
                )
            )
        db.commit()
        firing_total = db.query(AlertEvent).filter(AlertEvent.status == "firing").count()
    finally:
        db.close()

    try:
        with TestClient(app) as client:
            headers = _admin(client)
            body = client.get("/api/v1/dashboard/overview", headers=headers).json()
        assert body["kpis"]["firing_alerts_count"] == firing_total
        assert body["stats"]["firing_alerts_count"] == firing_total
        assert len(body["firing_alerts"]) <= 15
        assert all("dispatch_status" in item for item in body["firing_alerts"])
    finally:
        db = SessionLocal()
        try:
            db.query(AlertEvent).filter(AlertEvent.rule_name.like(f"{marker}-%")).delete(
                synchronize_session=False
            )
            db.commit()
        finally:
            db.close()


def test_api_utc_timestamps_end_with_z():
    with TestClient(app) as client:
        headers = _admin(client)
        events = client.get("/api/v1/alerts/events", headers=headers).json()
        assert events and all(item["fired_at"].endswith("Z") for item in events if item["fired_at"])

        audits = client.get("/api/v1/audit/logs", headers=headers).json()
        assert audits and all(item["created_at"].endswith("Z") for item in audits if item["created_at"])

        created = client.post(
            "/api/v1/observability/logs",
            headers=headers,
            json={"hostname": _unique("z-host"), "service": "z", "level": "INFO", "message": "z"},
        )
        assert created.status_code == 200, created.text
        assert created.json()["created_at"].endswith("Z")

    job = BatchJob(
        id=1, name="z", command="echo", target_asset_ids="[]", status="completed",
        total_targets=0, success_count=0, failed_count=0, operator="x", duration_ms=0,
        created_at=utc_now(), finished_at=utc_now(),
    )
    serialized = _serialize_job(job)
    assert serialized["created_at"].endswith("Z")
    assert serialized["finished_at"].endswith("Z")

    log = SystemLog(hostname="h", service="s", level="INFO", message="m", created_at=utc_now())
    assert serialize_log(log)["created_at"].endswith("Z")
    assert utc_iso_z(None) is None


def test_asset_update_schema_validation_and_explicit_null():
    name = _unique("schema-asset")
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={"hostname": name, "ip": "10.99.252.1", "auth_type": "simulated"},
        )
        assert created.status_code == 200, created.text
        asset_id = created.json()["id"]
        try:
            for payload in ({"port": 0}, {"port": 70000}, {"hostname": ""}, {"hostname": "x" * 129}, {"ip": None}):
                resp = client.put(f"/api/v1/cmdb/assets/{asset_id}", headers=headers, json=payload)
                assert resp.status_code == 422, (payload, resp.text)
        finally:
            assert client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers).status_code == 200


def test_channel_type_schema_validation():
    name = _unique("schema-ch")
    with TestClient(app) as client:
        headers = _admin(client)
        bad = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": name, "channel_type": "ftp", "config": {}},
        )
        assert bad.status_code == 422, bad.text
        created = client.post(
            "/api/v1/alerts/channels",
            headers=headers,
            json={"name": name, "channel_type": "WEBHOOK", "config": {"webhook_url": "https://example.com/x"}},
        )
        assert created.status_code == 200, created.text
        channel_id = created.json()["id"]
        try:
            assert created.json()["channel_type"] == "webhook"
            update = client.put(
                f"/api/v1/alerts/channels/{channel_id}", headers=headers, json={"channel_type": "smtp"}
            )
            assert update.status_code == 422, update.text
        finally:
            assert client.delete(f"/api/v1/alerts/channels/{channel_id}", headers=headers).status_code == 200


def test_probe_returns_sanitized_error_and_password_asset_starts_unknown(monkeypatch):
    hostname = _unique("probe")
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={
                "hostname": hostname,
                "ip": "10.99.253.1",
                "auth_type": "password",
                "ssh_password": "secret",
            },
        )
        assert created.status_code == 200, created.text
        body = created.json()
        asset_id = body["id"]
        assert body["status"] == "unknown"
        assert body["cpu_usage"] == 0.0
        try:
            monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: False)
            resp = client.post(f"/api/v1/cmdb/assets/{asset_id}/probe", headers=headers)
            assert resp.status_code == 200, resp.text
            result = resp.json()
            assert result["error"].startswith("TCP 端口不可达")
            assert result["status"] == "offline"

            monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
            monkeypatch.setattr(
                monitor_service, "collect_remote_metrics", lambda snap: (None, "Authentication failed.")
            )
            resp = client.post(f"/api/v1/cmdb/assets/{asset_id}/probe", headers=headers)
            assert resp.status_code == 200, resp.text
            result = resp.json()
            assert result["status"] == "unknown"
            assert "SSH 认证失败" in result["error"]
            assert "Authentication failed" not in result["error"]
        finally:
            assert client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers).status_code == 200


def test_probe_success_returns_none_error():
    name = _unique("probe-ok")
    with TestClient(app) as client:
        headers = _admin(client)
        created = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={"hostname": name, "ip": "10.99.254.1", "auth_type": "simulated"},
        )
        assert created.status_code == 200, created.text
        asset_id = created.json()["id"]
        try:
            resp = client.post(f"/api/v1/cmdb/assets/{asset_id}/probe", headers=headers)
            assert resp.status_code == 200, resp.text
            assert resp.json()["error"] is None
        finally:
            assert client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers).status_code == 200


# ---------- P1-10: compose deployment config ----------


def test_compose_forwards_remote_metrics_and_ws_revalidate_and_loopback_prometheus():
    import yaml

    root = Path(__file__).resolve().parent.parent
    compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))
    scheduler_env = compose["services"]["scheduler"]["environment"]
    for key in (
        "OPS_REMOTE_METRICS_ENABLED",
        "OPS_REMOTE_METRICS_TIMEOUT",
        "OPS_REMOTE_METRICS_CONCURRENCY",
    ):
        assert key in scheduler_env
    assert "OPS_WS_REVALIDATE_SECONDS" in compose["services"]["aether-api"]["environment"]
    assert "127.0.0.1:9090:9090" in compose["services"]["prometheus"]["ports"]


# ---------- P2: alert commit-before-dispatch ----------


def test_alert_event_is_committed_before_external_dispatch(isolated_factory, monkeypatch):
    alert_service.clear_pending_alert_state()
    with isolated_factory() as db:
        asset = ServerAsset(
            hostname=_unique("notify-node"), ip="10.99.255.1", group_name=_unique("notify-group"),
            cpu_usage=95.0, mem_usage=10.0, disk_usage=10.0, status="online",
        )
        db.add(asset)
        db.commit()
        channel = NotificationChannel(
            name=_unique("notify-ch"), channel_type="webhook",
            config_json=json.dumps({"webhook_url": "https://hooks.example.com/ops"}),
        )
        db.add(channel)
        db.commit()
        rule = AlertRule(
            name=_unique("notify-rule"), metric="cpu_usage", operator=">=", threshold=90.0,
            severity="warning", target_group=asset.group_name, enabled=True,
            denoise_window_seconds=0, channel_ids=json.dumps([channel.id]),
        )
        db.add(rule)
        db.commit()

    observed = {}

    def fake_dispatch(ch, title, message):
        # 另一个会话必须已经能看到 firing 事件（证明通知发生在 commit 之后）。
        with isolated_factory() as other:
            event = (
                other.query(AlertEvent)
                .filter(AlertEvent.rule_name.like("notify-rule-%"))
                .order_by(AlertEvent.id.desc())
                .first()
            )
            observed["visible"] = event is not None and event.status == "firing"
        return True, "HTTP 200"

    monkeypatch.setattr(alert_service, "dispatch_notification", fake_dispatch)
    with isolated_factory() as db:
        events, skipped = alert_service.evaluate_alert_rules(db)
    assert skipped == []
    assert events and observed.get("visible") is True
    alert_service.clear_pending_alert_state()
