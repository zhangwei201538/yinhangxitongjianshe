import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal, engine
from backend.main import app
from backend.models.models import AuditLog, BatchJob, BatchJobResult, ServerAsset
from backend.services import batch_service
from backend.services.batch_service import TERMINAL_JOB_STATUSES


def _admin(client: TestClient) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_batch_concurrency_env_settings_fall_back_on_invalid_values(monkeypatch):
    from backend.core import config

    monkeypatch.setenv("OPS_TEST_BATCH_INVALID", "abc")
    assert config._env_int("OPS_TEST_BATCH_INVALID", 4) == 4
    monkeypatch.setenv("OPS_TEST_BATCH_INVALID", "0")
    assert config._env_int("OPS_TEST_BATCH_INVALID", 4) == 4
    monkeypatch.setenv("OPS_TEST_BATCH_INVALID", "-3")
    assert config._env_int("OPS_TEST_BATCH_INVALID", 4) == 4
    monkeypatch.setenv("OPS_TEST_BATCH_INVALID", " 2 ")
    assert config._env_int("OPS_TEST_BATCH_INVALID", 4) == 2
    monkeypatch.delenv("OPS_TEST_BATCH_INVALID")
    assert config._env_int("OPS_TEST_BATCH_INVALID", 4) == 4


@pytest.fixture()
def batch_env(monkeypatch):
    """Isolate module-level pools/counters and use small, deterministic limits."""
    with batch_service._INFLIGHT_LOCK:
        batch_service._INFLIGHT_JOBS = 0
    monkeypatch.setattr(settings, "USE_CELERY", False)
    monkeypatch.setattr(settings, "BATCH_MAX_CONCURRENT_JOBS", 3)
    monkeypatch.setattr(settings, "BATCH_MAX_CONCURRENT_HOSTS", 4)
    monkeypatch.setattr(settings, "BATCH_MAX_QUEUED_JOBS", 100)
    yield
    batch_service.shutdown_batch_executors(wait=True)
    with batch_service._INFLIGHT_LOCK:
        batch_service._INFLIGHT_JOBS = 0


def _create_assets(count: int, prefix: str):
    db = SessionLocal()
    try:
        assets = [
            ServerAsset(
                hostname=f"{prefix}-node-{i}",
                ip=f"10.88.{i // 240}.{i % 240 + 1}",
                port=22,
                group_name=prefix,
                auth_type="simulated",
                status="online",
            )
            for i in range(count)
        ]
        db.add_all(assets)
        db.commit()
        return [asset.id for asset in assets], [asset.hostname for asset in assets]
    finally:
        db.close()


def _cleanup(job_ids, asset_ids, audit_names=()):
    db = SessionLocal()
    try:
        if job_ids:
            db.query(BatchJobResult).filter(BatchJobResult.job_id.in_(job_ids)).delete(synchronize_session=False)
            db.query(BatchJob).filter(BatchJob.id.in_(job_ids)).delete(synchronize_session=False)
            for job_id in job_ids:
                db.query(AuditLog).filter(
                    AuditLog.module == "BATCH",
                    AuditLog.action.in_(["BATCH_DISPATCH", "BATCH_EXECUTE_DONE", "BATCH_EXECUTE_FAILED"]),
                    AuditLog.target.like(f"Job#{job_id} (%"),
                ).delete(synchronize_session=False)
        if asset_ids:
            db.query(ServerAsset).filter(ServerAsset.id.in_(asset_ids)).delete(synchronize_session=False)
        for name in audit_names:
            db.query(AuditLog).filter(
                AuditLog.action == "BATCH_REJECTED",
                AuditLog.detail.like(f"%{name}%"),
            ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _wait_for_terminal(job_ids, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        db = SessionLocal()
        try:
            rows = db.query(BatchJob.id, BatchJob.status).filter(BatchJob.id.in_(job_ids)).all()
            last = {row[0]: row[1] for row in rows}
        finally:
            db.close()
        if len(last) == len(set(job_ids)) and all(status in TERMINAL_JOB_STATUSES for status in last.values()):
            return last
        time.sleep(0.1)
    raise AssertionError(f"jobs did not reach terminal state: {last}")


def _wait_for_no_inflight(timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while batch_service.get_inflight_job_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert batch_service.get_inflight_job_count() == 0


def _start_running_monitor(prefix: str):
    stop = threading.Event()
    observed = {"max": 0}

    def loop():
        while not stop.is_set():
            db = SessionLocal()
            try:
                count = (
                    db.query(BatchJob)
                    .filter(BatchJob.name.like(f"{prefix}%"), BatchJob.status == "running")
                    .count()
                )
            finally:
                db.close()
            observed["max"] = max(observed["max"], count)
            time.sleep(0.05)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return stop, thread, observed


class _ConcurrencyTracker:
    def __init__(self):
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def enter(self):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)

    def leave(self):
        with self._lock:
            self.active -= 1


def _success_result(snapshot):
    return {
        "asset_id": snapshot["id"],
        "hostname": snapshot["hostname"],
        "ip": snapshot["ip"],
        "status": "success",
        "exit_code": 0,
        "stdout": "ok\n",
        "stderr": "",
        "duration_ms": 1,
    }


def _create_job(client: TestClient, headers: dict, name: str, asset_ids) -> int:
    resp = client.post(
        "/api/v1/batch/jobs",
        headers=headers,
        json={
            "name": name,
            "execution_type": "command",
            "command": "echo ok",
            "target_asset_ids": asset_ids,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["runner"] == "async_pool"
    return resp.json()["id"]


def test_job_pool_bounds_concurrency_and_keeps_api_responsive(batch_env, monkeypatch):
    tracker = _ConcurrencyTracker()

    def slow_runner(snapshot, command, operator="system"):
        tracker.enter()
        try:
            time.sleep(0.3)
            return _success_result(snapshot)
        finally:
            tracker.leave()

    monkeypatch.setattr(batch_service, "_run_on_single_asset", slow_runner)
    prefix = f"conc-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(20, prefix)
        stop, monitor, observed = _start_running_monitor(prefix)
        try:
            for i in range(20):
                job_ids.append(_create_job(client, headers, f"{prefix}{i}", [asset_ids[i]]))

            started = time.perf_counter()
            ready = client.get("/health/ready")
            elapsed = time.perf_counter() - started
            assert ready.status_code == 200
            assert elapsed < 1.0, f"/health/ready blocked for {elapsed:.2f}s"

            statuses = _wait_for_terminal(job_ids)
            assert set(statuses.values()) == {"completed"}
            assert 1 <= tracker.max_active <= 3
            assert tracker.max_active >= 2, "job pool did not execute jobs concurrently"
            assert observed["max"] <= 3

            db = SessionLocal()
            try:
                jobs = db.query(BatchJob).filter(BatchJob.id.in_(job_ids)).all()
                assert all(job.status == "completed" and job.success_count == 1 for job in jobs)
            finally:
                db.close()
        finally:
            stop.set()
            monitor.join(timeout=2)
            _cleanup(job_ids, asset_ids)


def test_job_does_not_hold_db_connection_while_waiting_on_hosts(batch_env, monkeypatch):
    observed = []
    done = threading.Event()
    release = threading.Event()

    def waiting_runner(snapshot, command, operator="system"):
        release.wait(timeout=10)
        try:
            observed.append(engine.pool.checkedout())
            return _success_result(snapshot)
        finally:
            done.set()

    monkeypatch.setattr(batch_service, "_run_on_single_asset", waiting_runner)
    prefix = f"short-session-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(1, prefix)
        job_ids.append(_create_job(client, headers, f"{prefix}job", [asset_ids[0]]))

        # Wait until the post-dispatch request session and the job's short
        # load session have both returned their connections.
        deadline = time.monotonic() + 5
        while engine.pool.checkedout() != 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert engine.pool.checkedout() == 0
        release.set()
        assert done.wait(timeout=10)
        assert observed == [0]
        statuses = _wait_for_terminal(job_ids, timeout=10)
        assert statuses[job_ids[0]] == "completed"
    _cleanup(job_ids, asset_ids)


def test_single_host_exception_is_recorded_without_aborting_job(batch_env, monkeypatch):
    prefix = f"host-fail-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, hostnames = _create_assets(2, prefix)
        failing_hostname = hostnames[1]

        def flaky_runner(snapshot, command, operator="system"):
            if snapshot["hostname"] == failing_hostname:
                raise RuntimeError("simulated host failure")
            return _success_result(snapshot)

        monkeypatch.setattr(batch_service, "_run_on_single_asset", flaky_runner)
        job_ids.append(_create_job(client, headers, f"{prefix}job", asset_ids))

        statuses = _wait_for_terminal(job_ids)
        assert statuses[job_ids[0]] == "partial_failed"
        detail = client.get(f"/api/v1/batch/jobs/{job_ids[0]}", headers=headers).json()
        assert detail["success_count"] == 1
        assert detail["failed_count"] == 1
        assert len(detail["results"]) == 2
        failed = [result for result in detail["results"] if result["status"] == "failed"]
        assert len(failed) == 1
        assert failed[0]["hostname"] == failing_hostname
        assert "simulated host failure" in failed[0]["stderr"]
    _cleanup(job_ids, asset_ids)


def test_task_level_exception_marks_job_failed_with_audit(batch_env, monkeypatch):
    prefix = f"task-fail-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []

    def exploding_orchestrator(snapshots, command, operator="system"):
        raise RuntimeError("simulated orchestration failure")

    monkeypatch.setattr(batch_service, "_execute_on_hosts", exploding_orchestrator)
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(1, prefix)
        job_ids.append(_create_job(client, headers, f"{prefix}job", [asset_ids[0]]))

        statuses = _wait_for_terminal(job_ids)
        assert statuses[job_ids[0]] == "failed"
        _wait_for_no_inflight()
        db = SessionLocal()
        try:
            audit = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == "BATCH_EXECUTE_FAILED",
                    AuditLog.target.like(f"Job#{job_ids[0]} (%"),
                )
                .first()
            )
            assert audit is not None
            assert audit.status == "failed"
        finally:
            db.close()
    _cleanup(job_ids, asset_ids)


def test_audit_failure_after_result_commit_preserves_completed(batch_env, monkeypatch):
    from backend.services.audit_service import record_audit as real_record_audit

    def flaky_record_audit(*args, **kwargs):
        if kwargs.get("action") == "BATCH_EXECUTE_DONE":
            raise RuntimeError("simulated audit failure")
        return real_record_audit(*args, **kwargs)

    monkeypatch.setattr(batch_service, "record_audit", flaky_record_audit)
    monkeypatch.setattr(
        batch_service,
        "_run_on_single_asset",
        lambda snapshot, command, operator="system": _success_result(snapshot),
    )
    prefix = f"audit-fail-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(1, prefix)
        job_ids.append(_create_job(client, headers, f"{prefix}job", [asset_ids[0]]))

        statuses = _wait_for_terminal(job_ids)
        assert statuses[job_ids[0]] == "completed"
        _wait_for_no_inflight()

        detail = client.get(f"/api/v1/batch/jobs/{job_ids[0]}", headers=headers).json()
        assert detail["status"] == "completed"
        assert detail["success_count"] == 1
        assert len(detail["results"]) == 1
        assert detail["results"][0]["status"] == "success"

        db = SessionLocal()
        try:
            job = db.query(BatchJob).filter(BatchJob.id == job_ids[0]).first()
            assert job.status == "completed"
            assert db.query(BatchJobResult).filter(BatchJobResult.job_id == job_ids[0]).count() == 1
            failed_audit = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == "BATCH_EXECUTE_FAILED",
                    AuditLog.target.like(f"Job#{job_ids[0]} (%"),
                )
                .first()
            )
            assert failed_audit is None
        finally:
            db.close()
    _cleanup(job_ids, asset_ids)


def test_queue_limit_rejects_request_without_creating_job(batch_env, monkeypatch):
    monkeypatch.setattr(settings, "BATCH_MAX_CONCURRENT_JOBS", 1)
    monkeypatch.setattr(settings, "BATCH_MAX_CONCURRENT_HOSTS", 1)
    monkeypatch.setattr(settings, "BATCH_MAX_QUEUED_JOBS", 1)

    release = threading.Event()

    def blocked_runner(snapshot, command, operator="system"):
        release.wait(timeout=10)
        return _success_result(snapshot)

    monkeypatch.setattr(batch_service, "_run_on_single_asset", blocked_runner)
    prefix = f"queue-{uuid.uuid4().hex[:8]}-"
    first_name = f"{prefix}first"
    rejected_name = f"{prefix}rejected"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(1, prefix)
        job_ids.append(_create_job(client, headers, first_name, [asset_ids[0]]))

        rejected = client.post(
            "/api/v1/batch/jobs",
            headers=headers,
            json={
                "name": rejected_name,
                "execution_type": "command",
                "command": "echo ok",
                "target_asset_ids": [asset_ids[0]],
            },
        )
        assert rejected.status_code == 503, rejected.text
        assert "队列已满" in rejected.json()["detail"]

        db = SessionLocal()
        try:
            assert db.query(BatchJob).filter(BatchJob.name == rejected_name).count() == 0
            audit = (
                db.query(AuditLog)
                .filter(
                    AuditLog.action == "BATCH_REJECTED",
                    AuditLog.detail.like(f"%{rejected_name}%"),
                )
                .first()
            )
            assert audit is not None
            assert audit.status == "failed"
        finally:
            db.close()

        release.set()
        statuses = _wait_for_terminal(job_ids, timeout=10)
        assert statuses[job_ids[0]] == "completed"
    _cleanup(job_ids, asset_ids, audit_names=[rejected_name])


def test_host_pool_bounds_per_host_concurrency(batch_env, monkeypatch):
    monkeypatch.setattr(settings, "BATCH_MAX_CONCURRENT_HOSTS", 3)
    tracker = _ConcurrencyTracker()

    def slow_host_runner(snapshot, command, operator="system"):
        tracker.enter()
        try:
            time.sleep(0.2)
            return _success_result(snapshot)
        finally:
            tracker.leave()

    monkeypatch.setattr(batch_service, "_run_on_single_asset", slow_host_runner)
    prefix = f"hostpool-{uuid.uuid4().hex[:8]}-"
    job_ids = []
    asset_ids = []
    with TestClient(app) as client:
        headers = _admin(client)
        asset_ids, _ = _create_assets(12, prefix)
        job_ids.append(_create_job(client, headers, f"{prefix}job", asset_ids))

        statuses = _wait_for_terminal(job_ids, timeout=20)
        assert statuses[job_ids[0]] == "completed"
        detail = client.get(f"/api/v1/batch/jobs/{job_ids[0]}", headers=headers).json()
        assert detail["success_count"] == 12
        assert len(detail["results"]) == 12
        assert 2 <= tracker.max_active <= 3
    _cleanup(job_ids, asset_ids)
