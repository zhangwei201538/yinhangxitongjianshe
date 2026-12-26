"""D-70/D-71 execution reliability regressions using only temporary infrastructure."""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.api import batch as batch_api
from backend.core.config import settings
from backend.core.database import Base
from backend.core.leases import LeaseManager
from backend.core.time_utils import utc_now
from backend.models.bank_platform import (
    Application,
    AppServer,
    ImageRecord,
    PipelineRun,
    PipelineStepRun,
    ReleaseBundle,
    VisualPipeline,
)
from backend.models.models import BatchJob, BatchJobResult, ServerAsset, User
from backend.services import batch_service, paas_integration_service
from backend.services.executors import batch_deploy
from backend.services.pipeline import runtime
from backend.services.pipeline.support import (
    PipelineLeaseUnavailable,
    assert_live_lease,
    memory_lease_allowed,
)

pytestmark = pytest.mark.shared_database


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """A file-backed temporary SQLite database shared by short worker sessions."""
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'round7_execution.db').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 5},
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            ServerAsset.__table__,
            BatchJob.__table__,
            BatchJobResult.__table__,
            Application.__table__,
            AppServer.__table__,
            ImageRecord.__table__,
            ReleaseBundle.__table__,
            VisualPipeline.__table__,
            PipelineRun.__table__,
            PipelineStepRun.__table__,
        ],
    )
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(batch_service, "SessionLocal", factory)
    monkeypatch.setattr(batch_service, "record_audit", lambda *args, **kwargs: None)
    try:
        yield factory, engine
    finally:
        batch_service.shutdown_batch_executors(wait=True)
        with batch_service._INFLIGHT_LOCK:
            batch_service._INFLIGHT_JOBS = 0
        engine.dispose()


def _asset(asset_id: int, *, auth_type: str = "simulated") -> ServerAsset:
    return ServerAsset(
        id=asset_id,
        hostname=f"round7-host-{asset_id}",
        ip=f"192.0.2.{asset_id}",
        port=22,
        ssh_user="root",
        auth_type=auth_type,
        status="online",
    )


def _job(job_id: int, target_ids: list[int], *, status: str = "pending") -> BatchJob:
    return BatchJob(
        id=job_id,
        name=f"round7-job-{job_id}",
        execution_type="command",
        command="echo round7",
        target_asset_ids=json.dumps(target_ids),
        status=status,
        total_targets=len(target_ids),
        operator="round7-admin",
        created_at=utc_now(),
    )


def _result(snapshot: dict, *, status: str = "success") -> dict:
    return {
        "asset_id": snapshot["id"],
        "hostname": snapshot["hostname"],
        "ip": snapshot["ip"],
        "status": status,
        "exit_code": 0 if status == "success" else 1,
        "stdout": "round7-ok" if status == "success" else "",
        "stderr": "" if status == "success" else "round7 failed",
        "duration_ms": 1,
    }


def _fake_hosts(calls: list[int]):
    def execute(snapshots, command, operator="system", on_result=None):
        results = []
        for snapshot in snapshots:
            calls.append(snapshot["id"])
            result = _result(snapshot)
            if on_result is not None:
                on_result(result)
            results.append(result)
        return results

    return execute


class _BrokenRedis:
    def set(self, *args, **kwargs):
        raise OSError("round7 Redis unavailable")

    def eval(self, *args, **kwargs):
        raise OSError("round7 Redis unavailable")

    def get(self, *args, **kwargs):
        raise OSError("round7 Redis unavailable")


class _BrokenSharedStore:
    shared = True

    def redis_client(self):
        return _BrokenRedis()


def test_redis_outage_fail_closed_for_two_workers():
    namespace = f"round7:{uuid.uuid4().hex}"
    managers = [
        LeaseManager(
            store=_BrokenSharedStore(),
            namespace=namespace,
            owner=f"worker-{index}",
            allow_memory=False,
        )
        for index in range(2)
    ]
    side_effects = []

    for manager in managers:
        lease = manager.acquire("live-run", ttl_seconds=1)
        assert lease is None
        if lease is not None:  # pragma: no cover - documents the protected side-effect boundary
            side_effects.append(manager.owner)

    assert side_effects == []
    assert managers[0].renew(
        "live-run", owner="worker-0", fencing_token="old", ttl_seconds=1
    ) is False
    assert managers[1].redeem(
        "live-run",
        owner="worker-1",
        fencing_token="old",
        new_fencing_token="new",
        ttl_seconds=1,
    ) is None


def test_memory_lease_is_explicit_and_never_authorizes_live_side_effects(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_MEMORY_LEASE", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "USE_CELERY", False)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    assert memory_lease_allowed() is True

    monkeypatch.setattr(settings, "REDIS_URL", "redis://round7.invalid/0")
    assert memory_lease_allowed() is False
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(settings, "USE_CELERY", True)
    assert memory_lease_allowed() is False
    monkeypatch.setattr(settings, "USE_CELERY", False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    assert memory_lease_allowed() is False

    run = SimpleNamespace(id=7, execution_mode="live")
    memory_guard = SimpleNamespace(
        is_valid=True,
        lease=SimpleNamespace(backend="memory"),
    )
    with pytest.raises(PipelineLeaseUnavailable):
        assert_live_lease(run, memory_guard)
    with pytest.raises(PipelineLeaseUnavailable):
        assert_live_lease(run, None)

    redis_guard = SimpleNamespace(
        is_valid=True,
        lease=SimpleNamespace(backend="redis"),
    )
    assert_live_lease(run, redis_guard)


def _seed_live_run(factory) -> int:
    with factory() as db:
        actor = User(id=1, username="round7-admin", password_hash="x", role="admin")
        app = Application(id=1, code="ROUND7", name="Round7", coolify_app_uuid="")
        pipeline = VisualPipeline(id=1, app_id=1, name="round7", stages_json="[]")
        run = PipelineRun(
            id=1,
            pipeline_id=1,
            app_id=1,
            version_ref="v1",
            status="running",
            execution_mode="live",
            submitted_by=1,
        )
        db.add_all([actor, app, pipeline, run])
        db.commit()
        return run.id


def test_live_redis_outage_is_recoverable_and_emits_alert(temp_db, monkeypatch):
    factory, _engine = temp_db
    run_id = _seed_live_run(factory)
    monkeypatch.setattr(runtime, "SessionLocal", factory)
    monkeypatch.setattr(settings, "ALLOW_MEMORY_LEASE", False)
    monkeypatch.setattr(
        runtime,
        "_PIPELINE_LEASE_MANAGER",
        LeaseManager(
            store=_BrokenSharedStore(),
            namespace=f"round7:{uuid.uuid4().hex}",
            owner="worker-a",
            allow_memory=False,
        ),
    )
    notifications = []
    audits = []
    monkeypatch.setattr(
        "backend.services.visual_pipeline_service.notify_users",
        lambda *args, **kwargs: notifications.append(kwargs),
    )
    monkeypatch.setattr(runtime, "record_audit", lambda *args, **kwargs: audits.append(kwargs))
    monkeypatch.setattr(
        "backend.services.visual_pipeline_service._advance_pipeline_steps",
        lambda *args, **kwargs: pytest.fail("live side effects ran without a Redis lease"),
    )

    runtime._run_in_background(run_id, 1, None, False)

    with factory() as db:
        assert db.get(PipelineRun, run_id).status == "running"
    assert notifications or audits, "the recoverable Redis outage must be observable"


def test_host_resume_after_crash_skips_committed_host(temp_db, monkeypatch):
    factory, _engine = temp_db
    with factory() as db:
        db.add_all([_asset(1), _asset(2), _job(1, [1, 2])])
        db.commit()

    first_snapshot = {
        "id": 1,
        "hostname": "round7-host-1",
        "ip": "192.0.2.1",
    }

    def crash_after_first_host(*args, **kwargs):
        batch_service._persist_host_result(1, _result(first_snapshot))
        raise KeyboardInterrupt("simulated worker crash")

    monkeypatch.setattr(batch_service, "_execute_on_hosts", crash_after_first_host)
    with pytest.raises(KeyboardInterrupt, match="simulated worker crash"):
        batch_service.execute_batch_job_sync(1)

    calls = []
    monkeypatch.setattr(batch_service, "_execute_on_hosts", _fake_hosts(calls))
    batch_service.execute_batch_job_sync(1, resume=True, claim_stale_seconds=0)

    assert calls == [2]
    with factory() as db:
        job = db.get(BatchJob, 1)
        rows = (
            db.query(BatchJobResult)
            .filter_by(job_id=1)
            .order_by(BatchJobResult.asset_id)
            .all()
        )
        assert job.status == "completed"
        assert (job.success_count, job.failed_count) == (2, 0)
        assert [row.asset_id for row in rows] == [1, 2]


def test_concurrent_resume_claims_each_host_only_once(temp_db, monkeypatch):
    factory, _engine = temp_db
    with factory() as db:
        job = _job(1, [1], status="running")
        job.claim_token = "round7-stale-claim"
        job.claimed_at = utc_now() - timedelta(hours=1)
        db.add_all([_asset(1), job])
        db.commit()

    calls = []
    calls_lock = threading.Lock()
    start = threading.Barrier(2)

    def execute_without_duplicate_call(snapshots, command, operator="system", on_result=None):
        results = []
        for snapshot in snapshots:
            result = _result(snapshot)
            if on_result is not None:
                on_result(result)
            results.append(result)
        return results

    def slow_with_results(snapshots, command, operator="system", on_result=None):
        with calls_lock:
            calls.extend(snapshot["id"] for snapshot in snapshots)
        # Keep the first worker busy while the second recovery worker starts.
        time.sleep(0.25)
        return execute_without_duplicate_call(snapshots, command, operator, on_result)

    monkeypatch.setattr(batch_service, "_execute_on_hosts", slow_with_results)

    def recover():
        start.wait()
        batch_service.execute_batch_job_sync(1, resume=True, claim_stale_seconds=30)

    workers = [threading.Thread(target=recover) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
        assert not worker.is_alive()

    assert calls == [1], "a running job needs an atomic recovery claim, not check-then-resume"


def _seed_batch_deploy(factory):
    with factory() as db:
        actor = User(id=1, username="round7-admin", password_hash="x", role="admin")
        app = Application(id=1, code="ROUND7", name="Round7")
        image = ImageRecord(
            id=1,
            app_id=1,
            env="prod",
            registry_url="https://registry.example.invalid",
            image_name="round7/app",
            image_tag="v1",
            image_digest="sha256:" + "a" * 64,
        )
        bundle = ReleaseBundle(
            id=1,
            app_id=1,
            version_ref="v1",
            image_record_id=1,
            image_digest=image.image_digest,
            bundle_sha256="b" * 64,
        )
        pipeline = VisualPipeline(id=1, app_id=1, name="round7", stages_json="[]")
        run = PipelineRun(
            id=1,
            pipeline_id=1,
            app_id=1,
            version_ref="v1",
            status="running",
            execution_mode="live",
            submitted_by=1,
            bundle_id=1,
        )
        db.add_all(
            [
                actor,
                app,
                image,
                bundle,
                pipeline,
                run,
                _asset(1, auth_type="local"),
                _asset(2, auth_type="local"),
            ]
        )
        db.flush()
        db.add_all(
            [
                AppServer(id=1, app_id=1, server_id=1, env="staging"),
                AppServer(id=2, app_id=1, server_id=2, env="staging"),
            ]
        )
        step = PipelineStepRun(
            id=1,
            run_id=1,
            stage_index=0,
            step_index=0,
            step_type="paas_or_batch_deploy",
            step_name="round7 deploy",
            status="running",
            output_json="{}",
        )
        db.add(step)
        db.commit()


def test_batch_deploy_crash_reuses_first_committed_batch(temp_db, monkeypatch):
    factory, _engine = temp_db
    _seed_batch_deploy(factory)
    with factory() as db:
        run = db.get(PipelineRun, 1)
        app = db.get(Application, 1)
        actor = db.get(User, 1)
        step = db.get(PipelineStepRun, 1)
        guard = SimpleNamespace(is_valid=True, lease=SimpleNamespace(backend="redis"))
        ctx = {"_lease_guard": guard, "_pipeline_step": step}
        config = {
            "deploy_mode": "batch_ssh",
            "target_env": "staging",
            "deploy_command": "echo {version}",
            "batch_ratio": 50,
        }
        calls = []
        monkeypatch.setattr(batch_service, "_execute_on_hosts", _fake_hosts(calls))
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True)
        real_save_progress = batch_deploy._save_progress
        crashed = False

        def save_then_crash(db_arg, ctx_arg, output):
            nonlocal crashed
            real_save_progress(db_arg, ctx_arg, output)
            if output.get("batches") and not crashed:
                crashed = True
                raise KeyboardInterrupt("simulated crash after batch checkpoint")

        monkeypatch.setattr(batch_deploy, "_save_progress", save_then_crash)
        with pytest.raises(KeyboardInterrupt, match="after batch checkpoint"):
            batch_deploy.live_batch_deploy(
                db, run=run, step_config=config, app_obj=app, actor=actor, ctx=ctx
            )

        monkeypatch.setattr(batch_deploy, "_save_progress", real_save_progress)
        outcome = batch_deploy.live_batch_deploy(
            db, run=run, step_config=config, app_obj=app, actor=actor, ctx=ctx
        )

        assert outcome.status == "succeeded"
        assert calls == [1, 2], "the committed first batch must not be replayed"
        assert outcome.output["summary"] == {
            "targets": 2,
            "deployed": 2,
            "failed": 0,
            "not_run": 0,
        }
        assert db.query(BatchJob).count() == 2


@pytest.mark.parametrize(
    ("dispatch_uuid", "poll_statuses", "expected_status", "expected_health", "expected_http"),
    [
        ("dep-round7", ["queued", "succeeded"], "succeeded", "succeeded", None),
        ("dep-round7", ["failed"], "failed", "failed", 502),
        ("", [], "failed", "dispatch_failed", 502),
        ("dep-round7", ["queued"], "failed", "timeout", 504),
    ],
)
def test_coolify_status_matrix(
    monkeypatch,
    dispatch_uuid,
    poll_statuses,
    expected_status,
    expected_health,
    expected_http,
):
    triggered = []
    polled = []

    def trigger(db, app_uuid):
        triggered.append(app_uuid)
        return {"deployment_uuid": dispatch_uuid, "message": "accepted"}

    def poll(db, app_uuid, deployment_uuid):
        polled.append(deployment_uuid)
        status = poll_statuses[min(len(polled) - 1, len(poll_statuses) - 1)]
        return {"deployment_uuid": deployment_uuid, "status": status}

    monkeypatch.setattr(paas_integration_service, "trigger_coolify_deploy", trigger)
    monkeypatch.setattr(paas_integration_service, "get_coolify_deployment", poll)
    monkeypatch.setattr(batch_deploy.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(settings, "COOLIFY_DEPLOY_POLL_SECONDS", 0)
    monkeypatch.setattr(
        settings,
        "COOLIFY_DEPLOY_TIMEOUT_SECONDS",
        0 if expected_http == 504 else 30,
    )
    step = SimpleNamespace(output_json="{}")
    db = SimpleNamespace(commit=lambda: None)
    run = SimpleNamespace(id=1, execution_mode="live", version_ref="v1")
    guard = SimpleNamespace(is_valid=True, lease=SimpleNamespace(backend="redis"))

    outcome = batch_deploy.live_batch_deploy(
        db,
        run=run,
        step_config={"deploy_mode": "paas_rolling", "target_env": "staging"},
        app_obj=SimpleNamespace(coolify_app_uuid="coolify-round7"),
        actor=SimpleNamespace(username="round7-admin", role="admin"),
        ctx={"_lease_guard": guard, "_pipeline_step": step},
    )

    assert triggered == ["coolify-round7"]
    assert outcome.status == expected_status
    assert outcome.output["health_check"] == expected_health
    if expected_http is not None:
        assert outcome.failure_status == expected_http
    if expected_http is None:
        assert len(polled) == 2
    if not dispatch_uuid:
        assert polled == []


def _api_request(asset_id: int, name: str):
    return batch_api.BatchJobCreateWithChange(
        name=name,
        execution_type="command",
        command="echo round7",
        target_asset_ids=[asset_id],
    )


def _api_context(monkeypatch):
    monkeypatch.setattr(batch_api, "record_audit", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        batch_api,
        "evaluate_prod_gate",
        lambda *args, **kwargs: SimpleNamespace(evaluated=True, change_no="CR-ROUND7"),
    )
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    user = SimpleNamespace(username="round7-admin", role="admin")
    return request, user


def test_two_broker_failures_persist_failed_and_return_503(temp_db, monkeypatch):
    factory, _engine = temp_db
    with factory() as db:
        db.add(_asset(1))
        db.commit()
    request, user = _api_context(monkeypatch)
    monkeypatch.setattr(settings, "USE_CELERY", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")

    def broker_down(_job_id):
        raise OSError("round7 broker down")

    monkeypatch.setattr("backend.tasks.celery_app.run_batch_job_task.delay", broker_down)
    monkeypatch.setattr(
        batch_service,
        "_get_job_executor",
        lambda: pytest.fail("broker failure fell back to local execution"),
    )

    for index in range(2):
        with factory() as db:
            with pytest.raises(HTTPException) as caught:
                batch_api.create_and_run_job(
                    _api_request(1, f"round7-broker-{index}"), request, db, user
                )
            assert caught.value.status_code == 503

    with factory() as db:
        jobs = db.query(BatchJob).order_by(BatchJob.id).all()
        assert len(jobs) == 2
        assert [job.status for job in jobs] == ["failed", "failed"]
        assert all(job.finished_at is not None for job in jobs)
    assert batch_service.get_inflight_job_count() == 0


def test_celery_path_enforces_capacity_before_creating_job(temp_db, monkeypatch):
    factory, _engine = temp_db
    with factory() as db:
        db.add(_asset(1))
        db.commit()
    request, user = _api_context(monkeypatch)
    monkeypatch.setattr(settings, "USE_CELERY", True)
    monkeypatch.setattr(settings, "BATCH_MAX_QUEUED_JOBS", 1)
    assert batch_service.reserve_batch_slot() is True
    try:
        with factory() as db:
            with pytest.raises(HTTPException) as caught:
                batch_api.create_and_run_job(_api_request(1, "round7-full"), request, db, user)
            assert caught.value.status_code == 503
    finally:
        batch_service.release_batch_slot()

    with factory() as db:
        assert db.query(BatchJob).count() == 0


def test_watchdog_loses_race_to_completed_job_without_audit(temp_db, monkeypatch):
    factory, engine = temp_db
    with factory() as db:
        job = _job(1, [1], status="running")
        job.created_at = utc_now() - timedelta(hours=1)
        db.add(job)
        db.commit()

    audits = []
    monkeypatch.setattr(batch_service, "record_audit", lambda *args, **kwargs: audits.append(kwargs))
    completed = False

    def complete_before_watchdog_update(conn, cursor, statement, parameters, context, executemany):
        nonlocal completed
        if completed or not statement.lstrip().upper().startswith("UPDATE BATCH_JOBS"):
            return
        completed = True
        with factory() as other:
            other.query(BatchJob).filter_by(id=1, status="running").update(
                {
                    BatchJob.status: "completed",
                    BatchJob.success_count: 1,
                    BatchJob.failed_count: 0,
                    BatchJob.finished_at: utc_now(),
                },
                synchronize_session=False,
            )
            other.commit()

    event.listen(engine, "before_cursor_execute", complete_before_watchdog_update)
    try:
        with factory() as db:
            assert batch_service.reap_stale_batch_jobs(db, timeout_seconds=60) == 0
    finally:
        event.remove(engine, "before_cursor_execute", complete_before_watchdog_update)

    assert completed is True
    assert audits == []
    with factory() as db:
        job = db.get(BatchJob, 1)
        assert job.status == "completed"
        assert (job.success_count, job.failed_count) == (1, 0)


def test_missing_target_is_explicit_failure_and_counts_all_targets(temp_db, monkeypatch):
    factory, _engine = temp_db
    with factory() as db:
        db.add_all([_asset(1), _asset(2), _job(1, [1, 2])])
        db.commit()
        db.delete(db.get(ServerAsset, 2))
        db.commit()

    calls = []
    monkeypatch.setattr(batch_service, "_execute_on_hosts", _fake_hosts(calls))
    batch_service.execute_batch_job_sync(1)

    assert calls == [1]
    with factory() as db:
        job = db.get(BatchJob, 1)
        rows = db.query(BatchJobResult).filter_by(job_id=1).order_by(BatchJobResult.id).all()
        assert job.status == "partial_failed"
        assert job.total_targets == 2
        assert (job.success_count, job.failed_count) == (1, 1)
        assert len(rows) == 2
        missing = next(row for row in rows if row.asset_id is None)
        assert missing.hostname == "missing:2"
        assert missing.status == "failed"
        assert missing.exit_code == 404
        assert "已删除或不存在" in missing.stderr
