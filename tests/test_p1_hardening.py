import asyncio
import json
import time
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.core.database import SessionLocal
from backend.core.state_store import MemoryStateStore, get_state_store
from backend.main import app
from backend.models.models import AuditLog, ServerAsset
from backend.schemas.schemas import LogCreate, ServerAssetCreate
from backend.services import log_service
from backend.api.audit import _parse_filter_time


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


# ---------- state store: revocation keys survive eviction ----------
def test_memory_store_never_evicts_revocation_or_epoch_keys():
    store = MemoryStateStore()
    store.MAX_ENTRIES = 3
    store.set("auth:revoked:jti-1", "1", ttl_seconds=300)
    store.set("auth:user_epoch:admin", "7")
    store.set("auth:revoked_sid:sid-1", "1", ttl_seconds=300)
    for index in range(20):
        store.set(f"ordinary:{index}", "1")
        store._cleanup()
    assert store.get("auth:revoked:jti-1") == "1"
    assert store.get("auth:user_epoch:admin") == "7"
    assert store.get("auth:revoked_sid:sid-1") == "1"


def test_get_state_store_is_singleton_under_concurrency(monkeypatch):
    from backend.core import state_store as state_store_mod

    calls = []

    def slow_build():
        calls.append(1)
        time.sleep(0.05)
        return MemoryStateStore()

    monkeypatch.setattr(state_store_mod, "build_state_store", slow_build)
    state_store_mod.reset_state_store_for_tests()
    import threading

    results = []
    threads = [threading.Thread(target=lambda: results.append(get_state_store())) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert all(item is results[0] for item in results)
    state_store_mod.reset_state_store_for_tests()


# ---------- audit timezone ----------
def test_audit_time_filter_normalizes_offsets_and_rejects_invalid():
    assert _parse_filter_time("2026-01-01T08:00:00+08:00", "start_time") == datetime(2026, 1, 1, 0, 0, 0)
    assert _parse_filter_time("2026-01-01T00:00:00Z", "start_time") == datetime(2026, 1, 1, 0, 0, 0)
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        _parse_filter_time("not-a-time", "start_time")
    assert exc.value.status_code == 400


def test_audit_api_returns_400_for_invalid_time_filter():
    with TestClient(app) as client:
        headers = _admin(client)
        assert client.get("/api/v1/audit/logs?start_time=nonsense", headers=headers).status_code == 400
        assert (
            client.get(
                "/api/v1/audit/export?end_time=2026-99-99T99:99:99",
                headers=headers,
            ).status_code
            == 400
        )


def test_audit_offset_time_range_matches_naive_utc_row():
    marker = f"tz-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            AuditLog(
                username="admin",
                module="SYSTEM",
                action="PERMISSION_CHECK",
                target=marker,
                detail=marker,
                client_ip="127.0.0.1",
                status="success",
                created_at=datetime(2026, 1, 1, 0, 0, 0),
            )
        )
        db.commit()
    finally:
        db.close()
    try:
        with TestClient(app) as client:
            headers = _admin(client)
            rows = client.get(
                "/api/v1/audit/logs",
                headers=headers,
                params={
                    "keyword": marker,
                    "start_time": "2026-01-01T08:00:00+08:00",
                    "end_time": "2026-01-01T08:00:00+08:00",
                },
            ).json()
            assert any(row["target"] == marker for row in rows)
    finally:
        db = SessionLocal()
        try:
            db.query(AuditLog).filter(AuditLog.target == marker).delete()
            db.commit()
        finally:
            db.close()


# ---------- dashboard averages ignore unknown telemetry ----------
def test_dashboard_averages_exclude_unknown_status_nodes():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from backend.api import dashboard as dashboard_api
    from backend.core.database import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        with factory() as db:
            db.add_all(
                [
                    ServerAsset(hostname="dash-online", ip="203.0.113.201", status="online", cpu_usage=10.0, mem_usage=10.0, disk_usage=10.0),
                    ServerAsset(hostname="dash-unknown", ip="203.0.113.202", status="unknown", cpu_usage=90.0, mem_usage=90.0, disk_usage=90.0),
                    ServerAsset(hostname="dash-offline", ip="203.0.113.203", status="offline", cpu_usage=50.0, mem_usage=50.0, disk_usage=50.0),
                ]
            )
            db.commit()
            kpis = dashboard_api.get_dashboard_overview(db=db, _=None)["kpis"]
        # online=10, unknown=90 (excluded), offline=50 (excluded from cpu/mem)
        assert kpis["avg_cpu"] == 10.0
        assert kpis["avg_mem"] == 10.0
        # disk average excludes only unknown -> (10 + 50) / 2
        assert kpis["avg_disk"] == 30.0
        assert kpis["unknown_nodes"] == 1
    finally:
        engine.dispose()


# ---------- schema bounds ----------
def test_asset_metrics_reject_negative_and_non_finite_values():
    with pytest.raises(ValidationError):
        ServerAssetCreate(hostname="h", ip="1.2.3.4", memory_gb=-1.0)
    with pytest.raises(ValidationError):
        ServerAssetCreate(hostname="h", ip="1.2.3.4", disk_gb=float("inf"))
    with pytest.raises(ValidationError):
        LogCreate(message="m" * 9000)


# ---------- SPA exclusions / CSP host ----------
def test_spa_fallback_does_not_match_bare_api_ws_static_paths():
    with TestClient(app) as client:
        for path in ("/api", "/ws", "/static"):
            response = client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert 'id="app"' not in response.text


def test_csp_ignores_malformed_host_header():
    with TestClient(app) as client:
        response = client.get("/health", headers={"host": "evil.example.com; script-src *"})
        csp = response.headers.get("content-security-policy", "")
        assert "evil.example.com" not in csp
        assert "script-src *" not in csp


# ---------- log hub broadcast isolation ----------
def test_log_hub_broadcast_does_not_head_of_line_block():
    barrier = asyncio.Event()
    entered = {"count": 0}

    class FakeWs:
        def __init__(self, name: str):
            self.name = name
            self.received = []

        async def send_text(self, text: str) -> None:
            entered["count"] += 1
            if entered["count"] == 2:
                barrier.set()
            # Only a concurrent implementation can reach the barrier while the
            # other send is still in flight.
            await asyncio.wait_for(barrier.wait(), timeout=1.0)
            self.received.append(text)

    first = FakeWs("first")
    second = FakeWs("second")
    hub = log_service.LogStreamHub()
    hub._connections = {first, second}

    async def scenario():
        started = time.monotonic()
        await hub.broadcast({"hello": "world"})
        return time.monotonic() - started

    duration = asyncio.run(scenario())
    assert barrier.is_set()
    assert duration < 0.5
    assert first.received == [json.dumps({"hello": "world"}, ensure_ascii=False)]
    assert second.received == first.received
    assert hub._connections == {first, second}


def test_log_hub_broadcast_drops_a_stalled_connection(monkeypatch):
    monkeypatch.setattr(log_service, "LOG_BROADCAST_TIMEOUT_SECONDS", 0.1)

    class FakeWs:
        def __init__(self, stall: bool):
            self.stall = stall
            self.received = []

        async def send_text(self, text: str) -> None:
            if self.stall:
                await asyncio.sleep(5)
                return
            self.received.append(text)

    healthy = FakeWs(False)
    stalled = FakeWs(True)
    hub = log_service.LogStreamHub()
    hub._connections = {healthy, stalled}

    async def scenario():
        started = time.monotonic()
        await hub.broadcast({"hello": "world"})
        return time.monotonic() - started

    duration = asyncio.run(scenario())
    assert duration < 0.5
    assert healthy.received == [json.dumps({"hello": "world"}, ensure_ascii=False)]
    assert hub._connections == {healthy}
