"""Syslog 接收器测试：解析、白名单、限速、批量写库、保留与实时广播。

所有写库用例使用本文件自建的临时 SQLite（monkeypatch syslog_service.SessionLocal），
不触碰 data/ops_center.db 或 .env。
"""
import asyncio
import json
import socket
import uuid
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.models.models  # noqa: F401  (register all tables on Base.metadata)
from backend.core.config import settings
from backend.core.database import Base, SessionLocal
from backend.models.models import ServerAsset, SystemLog
from backend.services import syslog_service
from backend.services.syslog_service import (
    MAX_MESSAGE_BYTES,
    SyslogReceiver,
    TokenBucketLimiter,
    level_from_pri,
    parse_syslog_message,
    start_syslog_receiver,
    truncate_payload,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'syslog.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(syslog_service, "SessionLocal", factory)
    try:
        yield factory
    finally:
        engine.dispose()


# ---------- 解析 ----------


def test_parse_rfc3164():
    parsed = parse_syslog_message(
        "<34>Oct 11 22:14:15 mymachine su[123]: 'su root' failed for lonvick on /dev/pts/8",
        source_ip="10.0.0.8",
    )
    assert parsed["parsed"] is True
    assert parsed["level"] == "CRITICAL"  # PRI 34 -> severity 2
    assert parsed["hostname"] == "mymachine"
    assert parsed["service"] == "su"
    assert parsed["message"] == "'su root' failed for lonvick on /dev/pts/8"
    assert parsed["source_ip"] == "10.0.0.8"


def test_parse_rfc5424_with_structured_data():
    raw = (
        '<165>1 2003-10-11T22:14:15.003Z mymachine.example.com evntslog - ID47 '
        '[exampleSDID@32473 iut="3" eventSource="Application"] BOMAn application event log entry'
    )
    parsed = parse_syslog_message(raw)
    assert parsed["parsed"] is True
    assert parsed["level"] == "INFO"  # PRI 165 -> severity 5
    assert parsed["hostname"] == "mymachine.example.com"
    assert parsed["service"] == "evntslog"
    assert parsed["message"] == "BOMAn application event log entry"


def test_parse_rfc5424_dash_sd_and_no_msg():
    parsed = parse_syslog_message("<14>1 2024-01-01T00:00:00Z host app 1 - - message")
    assert parsed["parsed"] is True
    assert parsed["service"] == "app"
    assert parsed["message"] == "message"
    # SD 只有 "-"、没有 MSG 时也不报错，message 为空
    parsed = parse_syslog_message("<14>1 2024-01-01T00:00:00Z host app 1 - -")
    assert parsed["parsed"] is True
    assert parsed["message"] == ""


@pytest.mark.parametrize(
    "pri,level",
    [(0, "CRITICAL"), (1, "CRITICAL"), (2, "CRITICAL"), (3, "ERROR"), (4, "WARN"), (5, "INFO"), (6, "INFO"), (7, "INFO")],
)
def test_severity_mapping(pri, level):
    assert level_from_pri(pri) == level


@pytest.mark.parametrize(
    "raw,expected_level",
    [
        ("not a syslog line", "INFO"),
        ("<999>garbage with no timestamp", "INFO"),
        # PRI 合法但结构解析失败：整行保存，同时保留由 PRI 推导出的级别
        ("<34>garbage without any timestamp", "CRITICAL"),
    ],
)
def test_malformed_message_is_kept_as_a_whole_line(raw, expected_level):
    parsed = parse_syslog_message(raw, source_ip="10.0.0.9")
    assert parsed["parsed"] is False
    assert parsed["level"] == expected_level
    assert parsed["hostname"] is None
    assert parsed["message"] == raw  # 整行保存，不丢弃
    assert parsed["source_ip"] == "10.0.0.9"


def test_truncate_payload_caps_at_8kb():
    payload, truncated = truncate_payload(b"x" * (MAX_MESSAGE_BYTES + 100))
    assert truncated is True
    assert len(payload) == MAX_MESSAGE_BYTES
    payload, truncated = truncate_payload(b"<14>short")
    assert truncated is False


# ---------- 白名单与限速 ----------


def test_source_whitelist_prefers_configured_cidrs():
    receiver = SyslogReceiver(allowed_cidrs=["10.0.0.0/8", "192.168.1.0/24"])
    assert receiver._source_allowed("10.1.2.3") is True
    assert receiver._source_allowed("192.168.1.9") is True
    assert receiver._source_allowed("127.0.0.1") is False


def test_source_whitelist_defaults_to_managed_asset_ips():
    receiver = SyslogReceiver(asset_provider=lambda: {"10.10.10.5": (7, "web-1")}, allowed_cidrs=[])
    # start() 会加载资产缓存；单元测试里直接注入同样的映射。
    receiver._asset_map = receiver._asset_provider()
    assert receiver._source_allowed("10.10.10.5") is True
    assert receiver._source_allowed("10.10.10.6") is False


def test_source_whitelist_fails_closed_on_invalid_cidrs():
    receiver = SyslogReceiver(allowed_cidrs=["not-a-cidr"])
    assert receiver._source_allowed("10.0.0.1") is False


def test_token_bucket_rate_limit():
    clock = [0.0]
    limiter = TokenBucketLimiter(3, clock=lambda: clock[0])
    assert [limiter.allow("10.0.0.1") for _ in range(3)] == [True, True, True]
    assert limiter.allow("10.0.0.1") is False  # 第 4 条立即丢弃
    clock[0] += 1.0  # 1 秒补充 3 个令牌
    assert limiter.allow("10.0.0.1") is True
    assert limiter.allow("10.0.0.1") is True
    assert limiter.allow("10.0.0.1") is True
    assert limiter.allow("10.0.0.1") is False


# ---------- 批量写库与保留 ----------


def _record(i: int, **overrides) -> dict:
    record = {
        "level": "INFO",
        "hostname": f"unmanaged-{i}",
        "service": "app",
        "message": f"message-{i}",
        "source_ip": "203.0.113.50",
        "protocol": "udp",
    }
    record.update(overrides)
    return record


def test_batch_persist_matches_asset_by_source_ip(session_factory):
    with session_factory() as db:
        asset = ServerAsset(hostname="web-1", ip="10.0.0.8", port=22, auth_type="simulated", status="online")
        db.add(asset)
        db.commit()
        asset_id = asset.id

    asset_map = {"10.0.0.8": (asset_id, "web-1")}
    receiver = SyslogReceiver(asset_provider=lambda: asset_map)
    receiver._asset_map = dict(asset_map)
    payloads = receiver._persist_batch(
        [
            _record(0, source_ip="10.0.0.8", hostname="reported-host"),
            _record(1, source_ip="203.0.113.90", hostname="unknown-host"),
        ]
    )

    assert len(payloads) == 2
    with session_factory() as db:
        matched = db.query(SystemLog).filter_by(hostname="web-1").one()
        assert matched.asset_id == asset_id
        assert matched.message == "message-0"
        unmatched = db.query(SystemLog).filter_by(hostname="unknown-host").one()
        assert unmatched.asset_id is None


def test_batch_persist_uses_source_ip_when_parse_had_no_hostname(session_factory):
    receiver = SyslogReceiver(asset_provider=lambda: {})
    receiver._persist_batch([_record(0, hostname=None, source_ip="198.51.100.7")])
    with session_factory() as db:
        row = db.query(SystemLog).filter_by(asset_id=None).one()
        assert row.hostname == "198.51.100.7"


def test_high_volume_batches_stay_within_max_log_entries(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "MAX_LOG_ENTRIES", 3)
    receiver = SyslogReceiver(asset_provider=lambda: {})
    receiver._persist_batch([_record(i) for i in range(8)])

    with session_factory() as db:
        rows = db.query(SystemLog).order_by(SystemLog.id.asc()).all()
        assert len(rows) == 3
        # 保留的是最新 3 条
        assert [r.message for r in rows] == ["message-5", "message-6", "message-7"]


def test_flush_writes_and_broadcasts_in_one_batch(session_factory, monkeypatch):
    broadcasts: list = []

    async def fake_broadcast(payloads):
        broadcasts.append(payloads)

    monkeypatch.setattr(syslog_service, "broadcast_log_events", fake_broadcast)
    receiver = SyslogReceiver(asset_provider=lambda: {})
    for i in range(3):
        receiver._enqueue(_record(i))

    written = asyncio.run(receiver.flush())
    assert written == 3
    assert len(broadcasts) == 1 and len(broadcasts[0]) == 3
    with session_factory() as db:
        assert db.query(SystemLog).count() == 3


# ---------- 真实 UDP/TCP 接入 ----------


async def _send_udp(port: int, messages: list) -> None:
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: asyncio.DatagramProtocol(),
        remote_addr=("127.0.0.1", port),
    )
    try:
        for message in messages:
            transport.sendto(message.encode("utf-8") if isinstance(message, str) else message)
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)
    finally:
        transport.close()


async def _send_tcp(port: int, lines: list) -> None:
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        for line in lines:
            writer.write(line.encode("utf-8") if isinstance(line, str) else line)
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


def _receiver(**kwargs) -> SyslogReceiver:
    options = dict(
        bind="127.0.0.1",
        port=0,
        allowed_cidrs=["127.0.0.0/8"],
        flush_interval=3600.0,  # 手动 flush，避免测试时序抖动
    )
    options.update(kwargs)
    return SyslogReceiver(**options)


def test_udp_and_tcp_ingest_with_newline_framing(session_factory):
    with session_factory() as db:
        db.add(ServerAsset(hostname="asset-127", ip="127.0.0.1", port=22, auth_type="simulated", status="online"))
        db.commit()

    async def scenario() -> None:
        receiver = _receiver()
        await receiver.start()
        try:
            assert receiver.udp_port and receiver.tcp_port
            await _send_udp(
                receiver.udp_port,
                ["<34>Oct 11 22:14:15 ignored-host su[1]: udp-message"],
            )
            await _send_tcp(
                receiver.tcp_port,
                ["<13>Oct 11 22:14:16 ignored-host app[2]: tcp-message-1\n",
                 "<13>Oct 11 22:14:17 ignored-host app[2]: tcp-message-2\n"],
            )
            await asyncio.sleep(0.25)
            written = await receiver.flush()
            assert written == 3
        finally:
            await receiver.stop()

    asyncio.run(scenario())

    with session_factory() as db:
        rows = db.query(SystemLog).order_by(SystemLog.id.asc()).all()
        assert len(rows) == 3
        # 按来源 IP 命中已纳管资产：hostname/asset_id 来自 CMDB
        assert all(row.hostname == "asset-127" and row.asset_id is not None for row in rows)
        assert [row.message for row in rows] == ["udp-message", "tcp-message-1", "tcp-message-2"]
        assert {row.source for row in rows} == {"syslog/udp", "syslog/tcp"}
        assert [row.level for row in rows] == ["CRITICAL", "INFO", "INFO"]


def test_udp_whitelist_denies_unknown_source(session_factory):
    async def scenario() -> dict:
        receiver = _receiver(allowed_cidrs=["10.0.0.0/8"])
        await receiver.start()
        try:
            await _send_udp(receiver.udp_port, ["<14>Oct 11 22:14:15 host app: should-be-dropped"])
            await asyncio.sleep(0.2)
            await receiver.flush()
            return dict(receiver.stats)
        finally:
            await receiver.stop()

    stats = asyncio.run(scenario())
    assert stats["denied_ip"] >= 1
    with session_factory() as db:
        assert db.query(SystemLog).count() == 0


def test_udp_rate_limit_drops_excess_messages(session_factory):
    async def scenario() -> dict:
        receiver = _receiver(rate_limit=1)
        await receiver.start()
        try:
            await _send_udp(receiver.udp_port, ["<14>Oct 11 22:14:15 host app: burst"] * 5)
            await asyncio.sleep(0.2)
            await receiver.flush()
            return dict(receiver.stats)
        finally:
            await receiver.stop()

    stats = asyncio.run(scenario())
    assert stats["rate_limited"] >= 4
    with session_factory() as db:
        assert db.query(SystemLog).count() <= 1


def test_tcp_oversized_line_is_truncated_and_connection_survives(session_factory):
    long_line = "<14>" + "x" * (MAX_MESSAGE_BYTES * 4)

    async def scenario() -> None:
        receiver = _receiver()
        await receiver.start()
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", receiver.tcp_port)
            try:
                writer.write((long_line + "\n").encode("utf-8"))
                writer.write(b"<14>Oct 11 22:14:15 host app: after-truncate\n")
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
            await asyncio.sleep(0.25)
            await receiver.flush()
        finally:
            await receiver.stop()

    asyncio.run(scenario())

    with session_factory() as db:
        rows = db.query(SystemLog).order_by(SystemLog.id.asc()).all()
        assert len(rows) == 2
        assert len(rows[0].message) == MAX_MESSAGE_BYTES  # 截断而不是整条丢弃
        assert rows[1].message == "after-truncate"  # 连接与后续行仍正常
        assert rows[1].hostname == "host"


def test_tcp_max_connections_is_enforced():
    async def scenario() -> dict:
        receiver = _receiver(max_tcp_connections=1)
        await receiver.start()
        try:
            reader1, writer1 = await asyncio.open_connection("127.0.0.1", receiver.tcp_port)
            await asyncio.sleep(0.1)  # 让第一个连接进入 handler
            reader2, writer2 = await asyncio.open_connection("127.0.0.1", receiver.tcp_port)
            try:
                assert await asyncio.wait_for(reader2.read(1), timeout=1.0) == b""
            finally:
                writer2.close()
            writer1.close()
        finally:
            await receiver.stop()
        return dict(receiver.stats)

    stats = asyncio.run(scenario())
    assert stats["tcp_rejected"] >= 1


def test_receiver_disabled_does_not_listen(monkeypatch):
    monkeypatch.setattr(settings, "SYSLOG_ENABLED", False)
    # 找一个空闲端口，确认关闭状态下没有监听
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(settings, "SYSLOG_PORT", port)
    assert asyncio.run(start_syslog_receiver()) is None
    with socket.socket() as probe:
        probe.settimeout(0.3)
        with pytest.raises(OSError):
            probe.connect(("127.0.0.1", port))


def test_receiver_enabled_binds_and_stops(monkeypatch):
    monkeypatch.setattr(settings, "SYSLOG_ENABLED", True)
    monkeypatch.setattr(settings, "SYSLOG_BIND", "127.0.0.1")
    monkeypatch.setattr(settings, "SYSLOG_PORT", 0)
    monkeypatch.setattr(settings, "SYSLOG_ALLOWED_CIDRS", ["127.0.0.0/8"])
    monkeypatch.setattr(syslog_service, "SessionLocal", SessionLocal)

    async def scenario() -> None:
        receiver = await start_syslog_receiver()
        assert receiver is not None and receiver.udp_port and receiver.tcp_port
        await receiver.stop()

    asyncio.run(scenario())


# ---------- API 筛选（方案 B 的后端保证） ----------


def test_syslog_entries_are_filterable_by_host_service_and_level():
    from fastapi.testclient import TestClient
    from backend.main import app

    marker = uuid.uuid4().hex[:8]
    hostname = f"syslog-host-{marker}"
    service = f"syslog-svc-{marker}"
    db = SessionLocal()
    try:
        db.add_all(
            [
                SystemLog(hostname=hostname, service=service, level="ERROR", message="failure", source="syslog/udp"),
                SystemLog(hostname=hostname, service=service, level="INFO", message="ok", source="syslog/udp"),
                SystemLog(hostname=hostname, service="other", level="ERROR", message="other", source="syslog/udp"),
            ]
        )
        db.commit()
    finally:
        db.close()

    try:
        with TestClient(app) as client:
            login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            resp = client.get(
                "/api/v1/observability/logs",
                params={"hostname": hostname, "service": service, "level": "ERROR"},
                headers=headers,
            )
        assert resp.status_code == 200, resp.text
        rows = resp.json()
        assert len(rows) == 1
        assert rows[0]["message"] == "failure"
        assert rows[0]["hostname"] == hostname and rows[0]["service"] == service
    finally:
        db = SessionLocal()
        try:
            db.query(SystemLog).filter(SystemLog.hostname == hostname).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()


# ---------- Compose 端口/环境变量 ----------


def test_compose_does_not_publish_syslog_ports_by_default():
    compose_path = ROOT / "docker-compose.yml"
    raw = compose_path.read_text(encoding="utf-8")
    compose = yaml.safe_load(raw)
    scheduler = compose["services"]["scheduler"]
    # Secure default: OPS_SYSLOG_ENABLED=false means nothing listens, so the
    # compose file must not publish 5140 unless the operator opts in.
    assert "ports" not in scheduler
    assert "# ports:" in raw
    assert "${OPS_SYSLOG_PORT:-5140}:${OPS_SYSLOG_PORT:-5140}/udp" in raw
    assert "${OPS_SYSLOG_PORT:-5140}:${OPS_SYSLOG_PORT:-5140}/tcp" in raw
    env = scheduler["environment"]
    assert env["OPS_SYSLOG_ENABLED"] == "${OPS_SYSLOG_ENABLED:-false}"
    assert env["OPS_SYSLOG_PORT"] == "${OPS_SYSLOG_PORT:-5140}"
    assert env["OPS_SYSLOG_ALLOWED_CIDRS"] == "${OPS_SYSLOG_ALLOWED_CIDRS:-}"


def test_env_example_and_architecture_document_syslog_settings():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "OPS_SYSLOG_ENABLED=false",
        "OPS_SYSLOG_BIND=127.0.0.1",
        "OPS_SYSLOG_PORT=5140",
        "OPS_SYSLOG_ALLOWED_CIDRS=",
        "OPS_SYSLOG_RATE_LIMIT_PER_SOURCE=200",
        "OPS_SYSLOG_MAX_TCP_CONNECTIONS=64",
    ):
        assert key in env_example
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    for key in ("OPS_SYSLOG_ENABLED", "OPS_SYSLOG_BIND", "OPS_SYSLOG_PORT", "OPS_SYSLOG_ALLOWED_CIDRS", "OPS_SYSLOG_RATE_LIMIT_PER_SOURCE", "OPS_SYSLOG_MAX_TCP_CONNECTIONS"):
        assert key in architecture


def test_operations_documents_rsyslog_forwarding():
    operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    assert "90-aether.conf" in operations
    assert "TCP_Framing" in operations
    assert "5140" in operations

# ---------- P1: denied-warning bound / TCP idle timeout / graceful stop ----------


def test_denied_warning_cache_is_bounded_and_pruned(monkeypatch):
    import time as _time

    monkeypatch.setattr(syslog_service, "DENIED_WARN_MAX_ENTRIES", 4)
    receiver = SyslogReceiver(asset_provider=lambda: {})
    for index in range(50):
        receiver._warn_denied(f"198.51.100.{index}", "udp")
        receiver._prune_denied_warnings()
    assert len(receiver._denied_warn_at) <= 4

    now = _time.monotonic()
    receiver._denied_warn_at = {"expired": now - 120.0, "fresh": now}
    receiver._prune_denied_warnings(now)
    assert "expired" not in receiver._denied_warn_at
    assert "fresh" in receiver._denied_warn_at


def test_tcp_idle_connection_is_closed(monkeypatch):
    monkeypatch.setattr(syslog_service, "TCP_IDLE_TIMEOUT_SECONDS", 0.2)

    async def scenario() -> None:
        receiver = _receiver()
        await receiver.start()
        writer = None
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", receiver.tcp_port)
            # Send nothing: the handler must drop the idle connection by timeout.
            assert await asyncio.wait_for(reader.read(1), timeout=2.0) == b""
        finally:
            if writer is not None:
                writer.close()
                await writer.wait_closed()
            await receiver.stop()

    asyncio.run(scenario())


def test_stop_waits_for_inflight_flush_before_final_drain(monkeypatch):
    import threading as _threading

    receiver = SyslogReceiver(asset_provider=lambda: {})
    receiver._enqueue(_record(1))
    started = _threading.Event()
    release = _threading.Event()

    def slow_persist(records):
        started.set()
        release.wait(timeout=2.0)
        return []

    monkeypatch.setattr(receiver, "_persist_batch", slow_persist)

    async def scenario() -> None:
        flush_task = asyncio.create_task(receiver.flush())
        assert await asyncio.to_thread(started.wait, 1.0)
        stop_task = asyncio.create_task(receiver.stop())
        await asyncio.sleep(0.05)
        assert not stop_task.done(), "stop() returned while a flush was still in flight"
        release.set()
        await flush_task
        await stop_task

    asyncio.run(scenario())
