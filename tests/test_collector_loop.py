"""Collector loop behaviour: off-loop execution, concurrent probes, demo broadcast.

Every test uses its own throw-away SQLite database and monkeypatches
`monitor_service.SessionLocal`, so the shared pytest database is never touched.
"""
import asyncio
import contextlib
import threading
import time
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.models.models  # noqa: F401  (register all tables on Base.metadata)
from backend.core.config import settings
from backend.core.database import Base
from backend.models.models import MetricSnapshot, ServerAsset, SystemLog
from backend.services import log_service, monitor_service

OLD_HEARTBEAT = datetime(2025, 1, 1, 0, 0, 0)


@pytest.fixture()
def session_factory(tmp_path):
    """An isolated SQLite database so collector writes stay out of the shared test DB."""
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'collector.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        yield factory
    finally:
        engine.dispose()


async def _run_loop_until(predicate, *, timeout: float = 3.0) -> None:
    """Start the collector loop, wait for `predicate`, then cancel it."""
    task = asyncio.create_task(monitor_service.background_monitor_loop())
    try:
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError("collector loop condition was not reached in time")
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def test_monitor_loop_keeps_the_event_loop_responsive(session_factory, monkeypatch):
    """A 1.2s blocking collector round must not freeze unrelated coroutines."""
    observed_threads: list[threading.Thread] = []

    def slow_collect(_db) -> None:
        observed_threads.append(threading.current_thread())
        time.sleep(1.2)

    monkeypatch.setattr(monitor_service, "collect_cluster_metrics_once", slow_collect)
    monkeypatch.setattr(monitor_service, "SessionLocal", session_factory)
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 10)
    monkeypatch.setattr(monitor_service, "should_emit_demo_log_stream", lambda: False)

    async def scenario() -> float:
        max_lag = 0.0
        task = asyncio.create_task(monitor_service.background_monitor_loop())
        started = time.monotonic()
        try:
            while time.monotonic() - started < 1.5:
                probe_started = time.monotonic()
                await asyncio.sleep(0.01)
                max_lag = max(max_lag, time.monotonic() - probe_started - 0.01)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        return max_lag

    max_lag = asyncio.run(scenario())
    assert observed_threads, "collector never ran"
    assert max_lag < 0.3, f"event loop was blocked for {max_lag:.3f}s"


def test_collector_work_and_session_lifecycle_leave_the_event_loop_thread(session_factory, monkeypatch):
    loop_thread = threading.current_thread()
    collected_on: list[threading.Thread] = []
    sessions_on: list[threading.Thread] = []

    def collect(_db) -> None:
        collected_on.append(threading.current_thread())

    def session_factory_recording_thread():
        sessions_on.append(threading.current_thread())
        return session_factory()

    monkeypatch.setattr(monitor_service, "collect_cluster_metrics_once", collect)
    monkeypatch.setattr(monitor_service, "SessionLocal", session_factory_recording_thread)
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 10)
    monkeypatch.setattr(monitor_service, "should_emit_demo_log_stream", lambda: False)

    asyncio.run(_run_loop_until(lambda: bool(collected_on)))

    assert collected_on and collected_on[0] is not loop_thread
    assert sessions_on and all(thread is not loop_thread for thread in sessions_on)


def test_password_probes_run_concurrently(session_factory, monkeypatch):
    calls: list[tuple[float, float]] = []
    calls_lock = threading.Lock()

    def slow_probe(ip: str, port: int, timeout: float = 1.5) -> bool:
        started = time.monotonic()
        time.sleep(0.4)
        with calls_lock:
            calls.append((started, time.monotonic()))
        return False

    monkeypatch.setattr(monitor_service, "probe_tcp_port", slow_probe)

    with session_factory() as db:
        for index in range(4):
            db.add(
                ServerAsset(
                    hostname=f"unreachable-node-{index}",
                    ip=f"203.0.113.{200 + index}",
                    port=22,
                    auth_type="password",
                )
            )
        db.commit()

    with session_factory() as db:
        started = time.monotonic()
        monitor_service.collect_cluster_metrics_once(db)
        duration = time.monotonic() - started

    assert len(calls) == 4
    assert duration < 1.2, f"four 0.4s probes took {duration:.2f}s (serial would be 1.6s)"
    latest_start = max(call[0] for call in calls)
    earliest_end = min(call[1] for call in calls)
    assert latest_start < earliest_end, "probes never overlapped in time"


def test_offline_and_simulated_assets_keep_their_previous_semantics(session_factory, monkeypatch):
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: False)

    with session_factory() as db:
        db.add(
            ServerAsset(
                hostname="dead-node",
                ip="203.0.113.210",
                port=22,
                auth_type="password",
                status="online",
                last_heartbeat=OLD_HEARTBEAT,
            )
        )
        db.add(
            ServerAsset(
                hostname="simulated-node",
                ip="10.0.0.10",
                auth_type="simulated",
                status="online",
                cpu_usage=40.0,
                mem_usage=50.0,
                disk_usage=60.0,
                disk_io_mbps=2.0,
                net_in_kbps=100.0,
                net_out_kbps=80.0,
                load_avg=1.0,
            )
        )
        db.commit()

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

        dead = db.query(ServerAsset).filter_by(hostname="dead-node").one()
        simulated = db.query(ServerAsset).filter_by(hostname="simulated-node").one()

        assert dead.status == "offline"
        assert dead.last_heartbeat == OLD_HEARTBEAT
        assert db.query(MetricSnapshot).filter_by(hostname="dead-node").count() == 1
        assert simulated.status != "offline"
        assert db.query(MetricSnapshot).filter_by(hostname="simulated-node").count() == 1


def test_demo_log_is_persisted_then_broadcast_on_the_event_loop(session_factory, monkeypatch):
    broadcasts: list[dict] = []

    async def record_broadcast(payload: dict) -> None:
        broadcasts.append(payload)

    monkeypatch.setattr(log_service.log_hub, "broadcast", record_broadcast)
    monkeypatch.setattr(monitor_service, "SessionLocal", session_factory)
    monkeypatch.setattr(monitor_service, "collect_cluster_metrics_once", lambda _db: None)
    monkeypatch.setattr(monitor_service, "purge_old_data", lambda _db: None)
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 10)
    monkeypatch.setattr(settings, "RETENTION_EVERY_TICKS", 1)
    monkeypatch.setattr(settings, "DEMO_MODE", True)

    asyncio.run(_run_loop_until(lambda: bool(broadcasts)))

    with session_factory() as db:
        assert db.query(SystemLog).count() == 1

    assert len(broadcasts) == 1
    assert broadcasts[0]["hostname"] == monitor_service._SAMPLE_STREAM_LOGS[0][0]


def test_demo_log_is_not_emitted_outside_demo_mode(session_factory, monkeypatch):
    broadcasts: list[dict] = []
    iteration_finished = threading.Event()

    async def record_broadcast(payload: dict) -> None:
        broadcasts.append(payload)

    def mark_iteration(_db) -> None:
        iteration_finished.set()

    monkeypatch.setattr(log_service.log_hub, "broadcast", record_broadcast)
    monkeypatch.setattr(monitor_service, "SessionLocal", session_factory)
    monkeypatch.setattr(monitor_service, "collect_cluster_metrics_once", lambda _db: None)
    monkeypatch.setattr(monitor_service, "purge_old_data", mark_iteration)
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 10)
    monkeypatch.setattr(settings, "RETENTION_EVERY_TICKS", 1)
    monkeypatch.setattr(settings, "DEMO_MODE", False)

    async def scenario() -> None:
        task = asyncio.create_task(monitor_service.background_monitor_loop())
        try:
            deadline = time.monotonic() + 3
            while not iteration_finished.is_set() and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert iteration_finished.is_set(), "collector iteration never finished"
            # Let the loop return from the worker and skip the broadcast step.
            await asyncio.sleep(0.05)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    asyncio.run(scenario())

    with session_factory() as db:
        assert db.query(SystemLog).count() == 0
    assert broadcasts == []


def test_iteration_errors_are_logged_and_the_next_round_still_runs(session_factory, monkeypatch):
    calls: list[int] = []
    logged: list[tuple] = []

    def flaky_collect(_db) -> None:
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(monitor_service, "collect_cluster_metrics_once", flaky_collect)
    monkeypatch.setattr(monitor_service, "SessionLocal", session_factory)
    monkeypatch.setattr(monitor_service.logger, "exception", lambda *args, **kwargs: logged.append(args))
    monkeypatch.setattr(monitor_service, "should_emit_demo_log_stream", lambda: False)
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 0.05)

    asyncio.run(_run_loop_until(lambda: len(calls) >= 2))

    assert len(calls) >= 2, "the loop stopped after the first failure"
    assert logged, "logger.exception('monitor loop iteration failed') was never called"
