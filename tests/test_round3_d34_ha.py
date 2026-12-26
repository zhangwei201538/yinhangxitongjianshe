"""D-34: durable Celery pipeline runs, scheduler leader election and HA contracts."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.leases import Lease, LeaseManager
from backend.core.security import hash_password
from backend.core.state_store import MemoryStateStore
from backend.main import app
from backend.models.bank_platform import AppPermission, PipelineRun, PipelineStepRun
from backend.models.models import User
from backend.scheduler import SchedulerLeaderElector
from backend.services import visual_pipeline_service as pipeline_service

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = "Pass1234!"
RUN_PATH = "/api/v1/pipelines/runs/{}"


class _Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _FakeRedis:
    """Minimal Redis stand-in for the SET NX PX + compare-and-renew/release Lua path."""

    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.data: dict[str, tuple[str, float | None]] = {}
        self.down = False

    def _fail_if_down(self) -> None:
        if self.down:
            raise ConnectionError("redis unavailable")

    def _alive(self, key: str) -> str | None:
        item = self.data.get(key)
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and expires_at <= self.clock():
            self.data.pop(key, None)
            return None
        return value

    def set(self, key: str, value: str, nx: bool = False, px: int | None = None, ex: int | None = None):
        self._fail_if_down()
        if nx and self._alive(key) is not None:
            return None
        expires_at = None
        if px is not None:
            expires_at = self.clock() + px / 1000.0
        elif ex is not None:
            expires_at = self.clock() + ex
        self.data[key] = (value, expires_at)
        return True

    def get(self, key: str) -> str | None:
        self._fail_if_down()
        return self._alive(key)

    def eval(self, script: str, numkeys: int, key: str, token: str, owner: str, *args):
        self._fail_if_down()
        raw = self._alive(key)
        if raw is None:
            return 0
        obj = json.loads(raw)
        if obj.get("token") != token or obj.get("owner") != owner:
            return 0
        if "obj.token=ARGV[3]" in script:
            new_token, now, new_expires_at, ttl_ms = args[0], float(args[1]), float(args[2]), int(args[3])
            obj["token"] = new_token
            obj["acquired_at"] = now
            obj["heartbeat_at"] = now
            obj["expires_at"] = new_expires_at
            self.data[key] = (json.dumps(obj, separators=(",", ":")), self.clock() + ttl_ms / 1000.0)
            return 1
        if "pexpire" in script:
            new_expires_at, now, ttl_ms = float(args[0]), float(args[1]), int(args[2])
            obj["expires_at"] = new_expires_at
            obj["heartbeat_at"] = now
            self.data[key] = (json.dumps(obj, separators=(",", ":")), self.clock() + ttl_ms / 1000.0)
            return 1
        if "redis.call('del'" in script:
            self.data.pop(key, None)
            return 1
        raise AssertionError(f"unexpected Lua script: {script[:80]}")


class _SharedStore:
    shared = True

    def __init__(self, client: _FakeRedis) -> None:
        self._client = client

    def redis_client(self) -> _FakeRedis:
        return self._client


def _elector(
    store,
    clock: _Clock,
    owner: str,
    *,
    namespace: str,
    require_redis: bool = True,
    ttl_seconds: int = 10,
    renew_interval_seconds: float = 3,
) -> SchedulerLeaderElector:
    manager = LeaseManager(store=store, clock=clock, namespace=namespace, owner=owner)
    return SchedulerLeaderElector(
        manager=manager,
        name="leader",
        ttl_seconds=ttl_seconds,
        renew_interval_seconds=renew_interval_seconds,
        require_redis=require_redis,
        clock=clock,
    )


def _use_pipeline_redis(monkeypatch) -> LeaseManager:
    """Run pipeline Celery tests against the existing deterministic Redis double."""
    clock = _Clock()
    store = _SharedStore(_FakeRedis(clock))
    namespace = f"test:pipeline:{uuid.uuid4().hex}"
    default = LeaseManager(store=store, clock=clock, namespace=namespace, owner="pipeline-default")

    def _for_owner(owner=None):
        if owner is None or owner == default.owner:
            return default
        return LeaseManager(store=store, clock=clock, namespace=namespace, owner=owner)

    monkeypatch.setattr(pipeline_service, "get_pipeline_lease_manager", lambda: default)
    monkeypatch.setattr(pipeline_service, "_pipeline_lease_manager_for_owner", _for_owner)
    return default


# ---- Pipeline Celery dispatch, lease handoff and checkpoints -----------------------------------


def test_celery_task_is_registered_offline_and_accepts_json_arguments():
    from backend.tasks import celery_app as module

    assert "aether_ops.run_pipeline_run" in module.celery_app.tasks
    assert module.run_pipeline_run_task.name == "aether_ops.run_pipeline_run"
    assert module.celery_app.conf.task_serializer == "json"
    assert module.celery_app.conf.result_serializer == "json"
    assert module.celery_app.conf.accept_content == ["json"]


def test_dispatch_uses_celery_releases_local_slot_and_falls_back_with_explicit_log(monkeypatch, caplog):
    from backend.tasks import celery_app as module

    monkeypatch.setattr(settings, "USE_CELERY", True)
    sent: list[tuple] = []
    monkeypatch.setattr(module.run_pipeline_run_task, "delay", lambda *args: sent.append(args))

    baseline = pipeline_service.get_inflight_run_count()
    assert pipeline_service.reserve_run_slot() is True
    assert pipeline_service.get_inflight_run_count() == baseline + 1
    assert pipeline_service.dispatch_pipeline_run(9001, 17, {"image_tag": "v1"}, slot_reserved=True) == "celery"
    assert sent == [(9001, 17, {"image_tag": "v1"})]
    assert pipeline_service.get_inflight_run_count() == baseline

    submitted: list[tuple] = []

    class _FakeExecutor:
        def submit(self, fn, *args):
            submitted.append((fn, args))
            return object()

    monkeypatch.setattr(pipeline_service, "_get_run_executor", lambda: _FakeExecutor())

    def _broker_down(*_args):
        raise ConnectionError("redis://localhost:6379/0 unreachable")

    monkeypatch.setattr(module.run_pipeline_run_task, "delay", _broker_down)
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        result = pipeline_service.dispatch_pipeline_run(9002, 18, None, slot_reserved=False)
    assert result == "threadpool"
    assert len(submitted) == 1
    assert submitted[0][0] is pipeline_service._run_in_background
    assert submitted[0][1][:3] == (9002, 18, None)
    assert "Celery/Redis 派发失败" in caplog.text
    assert "降级为本地线程池" in caplog.text


def test_inherited_pipeline_lease_is_confirmed_and_an_expired_one_is_rejected(monkeypatch):
    clock = _Clock()
    namespace = f"d34-pipeline-{uuid.uuid4().hex[:8]}"
    store = _SharedStore(_FakeRedis(clock))
    manager = LeaseManager(store=store, clock=clock, namespace=namespace, owner="scheduler-owner")
    monkeypatch.setattr(pipeline_service, "_pipeline_lease_manager_for_owner", lambda _owner=None: manager)

    run_id = int(uuid.uuid4().int % 10_000_000) + 1
    scheduler_lease = manager.acquire(pipeline_service.pipeline_lease_name(run_id), ttl_seconds=10)
    assert scheduler_lease is not None
    payload = {
        "name": scheduler_lease.name,
        "owner": scheduler_lease.owner,
        "fencing_token": scheduler_lease.fencing_token,
        "expires_at": scheduler_lease.expires_at,
        "acquired_at": scheduler_lease.acquired_at,
        "backend": scheduler_lease.backend,
    }
    parsed = pipeline_service._lease_from_payload(payload)
    assert isinstance(parsed, Lease) and parsed.owner == "scheduler-owner"

    worker_guard = pipeline_service.PipelineLeaseGuard(run_id, lease=parsed)
    assert worker_guard.acquired is True
    worker_guard.start()
    assert worker_guard.is_valid is True
    rotated = manager.inspect(pipeline_service.pipeline_lease_name(run_id))
    assert rotated["owner"] == "scheduler-owner"
    assert rotated["token"] != scheduler_lease.fencing_token
    # A duplicate Celery delivery carries the same old token and loses the atomic redemption.
    duplicate_guard = pipeline_service.PipelineLeaseGuard(run_id, lease=parsed)
    duplicate_guard.start()
    assert duplicate_guard.is_valid is False
    duplicate_guard.stop()
    assert manager.inspect(pipeline_service.pipeline_lease_name(run_id))["owner"] == "scheduler-owner"
    worker_guard.stop()
    assert manager.inspect(pipeline_service.pipeline_lease_name(run_id)) is None

    # A message left in the broker past its TTL must not execute anything.
    clock.now += 11
    scheduler_lease = manager.acquire(pipeline_service.pipeline_lease_name(run_id), ttl_seconds=10)
    assert scheduler_lease is not None
    clock.now += 11
    expired = pipeline_service._lease_from_payload(
        {
            "name": scheduler_lease.name,
            "owner": scheduler_lease.owner,
            "fencing_token": scheduler_lease.fencing_token,
            "expires_at": scheduler_lease.expires_at,
            "acquired_at": scheduler_lease.acquired_at,
            "backend": scheduler_lease.backend,
        }
    )
    stale_guard = pipeline_service.PipelineLeaseGuard(run_id, lease=expired)
    stale_guard.start()
    assert stale_guard.is_valid is False
    stale_guard.stop()
    assert pipeline_service._lease_from_payload({"owner": "missing-fields"}) is None


def test_api_startup_does_not_fail_running_runs_when_celery_has_shared_redis(monkeypatch, caplog):
    monkeypatch.setattr(settings, "USE_CELERY", True)
    monkeypatch.setattr(pipeline_service, "state_backend_is_shared", lambda: True)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        assert pipeline_service.mark_interrupted_runs(None) == 0  # type: ignore[arg-type]
    assert "API 启动不回收 running 运行" in caplog.text


# ---- HTTP end-to-end: trigger, QA sign-off and Ops approval all run through the Celery task ----


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _login(client, "admin", "admin123")


def _create_user(username: str) -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role="operator",
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        return user.id
    finally:
        db.close()


def _grant(app_id: int, user_id: int, role: str, envs: str) -> None:
    db = SessionLocal()
    try:
        db.add(
            AppPermission(
                app_id=app_id,
                user_id=user_id,
                role=role,
                envs=envs,
                granted_by="admin",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()


def _ready_pipeline(client: TestClient, suffix: str) -> tuple[int, int, str, str, str]:
    code = f"ha-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"高可用异步测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
        },
    )
    assert resp.status_code == 201, resp.text
    app_id = resp.json()["id"]
    variable = client.post(
        "/api/v1/variables",
        headers=_admin(client),
        json={
            "app_id": app_id,
            "var_type": "paas",
            "level": "common",
            "scope_type": "env",
            "scope_ref": "preprod",
            "key": "JVM_XMX",
            "value": "2g",
        },
    )
    assert variable.status_code == 201, variable.text
    names = (f"ha_dev_{suffix}", f"ha_qa_{suffix}", f"ha_ops_{suffix}")
    for name, role, envs in zip(
        names, ("dev", "qa", "ops"), ("dev,preprod", "preprod", "preprod,prod"), strict=False
    ):
        _grant(app_id, _create_user(name), role, envs)
    pipeline = client.post(
        "/api/v1/pipelines",
        headers=_login(client, names[0]),
        json={
            "app_id": app_id,
            "name": f"HA 异步-{suffix}",
            "template_key": "bank_paas_standard",
            "execution_mode": "simulation",
        },
    )
    assert pipeline.status_code == 201, pipeline.text
    return app_id, pipeline.json()["id"], *names


def test_pipeline_runs_and_resumes_through_celery_task_at_each_gate(monkeypatch):
    from backend.tasks import celery_app as module

    _use_pipeline_redis(monkeypatch)
    monkeypatch.setattr(settings, "USE_CELERY", True)
    queued: list[tuple] = []

    def _enqueue(run_id, actor_id, ctx, lease_payload=None):
        queued.append((run_id, actor_id, ctx, lease_payload))

    monkeypatch.setattr(module.run_pipeline_run_task, "delay", _enqueue)

    def _run_next() -> None:
        assert len(queued) == 1, queued
        run_id, actor_id, ctx, lease_payload = queued.pop(0)
        result = module.run_pipeline_run_task.apply(args=(run_id, actor_id, ctx, lease_payload), throw=True)
        assert result.get()["run_id"] == run_id

    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, qa_name, ops_name = _ready_pipeline(client, suffix)
        dev_headers, qa_headers, ops_headers = (
            _login(client, dev_name),
            _login(client, qa_name),
            _login(client, ops_name),
        )
        baseline_slots = pipeline_service.get_inflight_run_count()
        triggered = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev_headers,
            json={"version_ref": "v1.0.0", "change_summary": "HA 异步测试", "change_doc": "JVM_XMX=2g"},
        )
        assert triggered.status_code == 201, triggered.text
        run_id = triggered.json()["id"]
        assert triggered.json()["status"] == "running"
        assert queued and queued[0][0] == run_id and queued[0][3] is None
        assert pipeline_service.get_inflight_run_count() == baseline_slots

        _run_next()
        detail = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert detail["status"] == "waiting_qa"
        assert [s["status"] for s in detail["steps"]] == [
            "succeeded",
            "succeeded",
            "succeeded",
            "succeeded",
            "waiting",
            "pending",
            "pending",
            "pending",
            "pending",
        ]

        signed = client.post(f"{RUN_PATH.format(run_id)}/qa-signoff", headers=qa_headers, json={"comment": "通过"})
        assert signed.status_code == 200, signed.text
        assert signed.json()["status"] == "running"
        assert queued and queued[0][0] == run_id
        _run_next()
        detail = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert detail["status"] == "waiting_approval"
        assert [s["status"] for s in detail["steps"]][:6] == [
            "succeeded",
            "succeeded",
            "succeeded",
            "succeeded",
            "succeeded",
            "waiting",
        ]

        approved = client.post(
            f"{RUN_PATH.format(run_id)}/ops-approve", headers=ops_headers, json={"comment": "通过"}
        )
        assert approved.status_code == 200, approved.text
        assert queued and queued[0][0] == run_id
        _run_next()
        final = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert final["status"] == "succeeded"
        assert final["prod_image_id"] is not None and final["announcement_id"] is not None
        assert {s["status"] for s in final["steps"]} == {"succeeded"}

        # Step records survive an API process restart and are visible without the old API memory.
        db = SessionLocal()
        try:
            row = db.get(PipelineRun, run_id)
            assert row is not None and row.status == "succeeded"
            assert db.query(PipelineStepRun).filter(PipelineStepRun.run_id == run_id).count() == 9
        finally:
            db.close()


def test_recovery_enqueues_celery_task_with_handed_off_lease_and_skips_duplicate_recovery(monkeypatch):
    from backend.tasks import celery_app as module

    _use_pipeline_redis(monkeypatch)
    monkeypatch.setattr(settings, "USE_CELERY", True)
    queued: list[tuple] = []

    def _enqueue(run_id, actor_id, ctx, lease_payload=None):
        queued.append((run_id, actor_id, ctx, lease_payload))

    monkeypatch.setattr(module.run_pipeline_run_task, "delay", _enqueue)

    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        triggered = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev_headers,
            json={"version_ref": "v2.0.0", "change_summary": "接管测试", "change_doc": "JVM_XMX=2g"},
        )
        assert triggered.status_code == 201, triggered.text
        run_id = triggered.json()["id"]
        assert len(queued) == 1 and queued[0][3] is None

        # The worker has not picked the original message up yet: scheduler recovery claims
        # the run, passes its fresh lease in the message, and does not enqueue it again.
        assert pipeline_service.recover_expired_pipeline_runs(run_ids=[run_id]) == 1
        assert len(queued) == 2
        recovered = queued[1]
        assert recovered[0] == run_id and recovered[3] is not None
        lease_name = pipeline_service.pipeline_lease_name(run_id)
        held = pipeline_service.get_pipeline_lease_manager().inspect(lease_name)
        assert held is not None and held["owner"] == recovered[3]["owner"]
        assert pipeline_service.recover_expired_pipeline_runs(run_ids=[run_id]) == 0
        assert len(queued) == 2

        result = module.run_pipeline_run_task.apply(
            args=(recovered[0], recovered[1], recovered[2], recovered[3]), throw=True
        )
        assert result.get()["run_id"] == run_id
        assert pipeline_service.get_pipeline_lease_manager().inspect(lease_name) is None
        detail = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert detail["status"] == "waiting_qa"
        # A duplicate delivery of the same message carries an already-redeemed token and must
        # not execute any gate or step a second time.
        duplicate = module.run_pipeline_run_task.apply(
            args=(recovered[0], recovered[1], recovered[2], recovered[3]), throw=True
        )
        assert duplicate.get()["run_id"] == run_id
        assert pipeline_service.get_pipeline_lease_manager().inspect(lease_name) is None
        assert client.get(RUN_PATH.format(run_id), headers=dev_headers).json()["status"] == "waiting_qa"


# ---- Scheduler leader election ----------------------------------------------------------------


def test_scheduler_leader_election_is_mutually_exclusive_and_renewal_keeps_standby_out():
    clock = _Clock()
    redis = _FakeRedis(clock)
    store = _SharedStore(redis)
    namespace = f"aether:scheduler:{uuid.uuid4().hex[:8]}"
    leader = _elector(store, clock, "scheduler-a", namespace=namespace, renew_interval_seconds=10)
    standby = _elector(store, clock, "scheduler-b", namespace=namespace)
    # Renew interval converges inside TTL/3 even when configured too large.
    assert leader.renew_interval_seconds == pytest.approx(10 / 3)

    assert leader.try_acquire() is True and leader.is_leader
    assert standby.try_acquire() is False and not standby.is_leader

    clock.now += 4
    assert leader.renew() is True
    clock.now += 7  # t=11, beyond the original t=10 expiry but inside the renewed t=14
    assert leader.is_leader is True
    assert standby.try_acquire() is False
    assert leader.renew() is True
    clock.now += 2
    assert standby.try_acquire() is False
    assert redis.data and leader.manager.inspect("leader")["owner"] == "scheduler-a"

    leader.release()
    assert leader.is_leader is False
    assert leader.manager.inspect("leader") is None
    assert standby.try_acquire() is True and standby.is_leader
    standby.release()


def test_scheduler_failover_when_leader_stops_renewing_fences_the_old_owner():
    clock = _Clock()
    redis = _FakeRedis(clock)
    store = _SharedStore(redis)
    namespace = f"aether:scheduler:{uuid.uuid4().hex[:8]}"
    old = _elector(store, clock, "scheduler-old", namespace=namespace)
    new = _elector(store, clock, "scheduler-new", namespace=namespace)
    assert old.try_acquire() is True
    old_token = old.manager.inspect("leader")["token"]
    assert new.try_acquire() is False

    clock.now += 11  # old leader crashed/froze: no renew before TTL expiry
    assert old.is_leader is False
    assert new.try_acquire() is True and new.is_leader
    new_token = new.manager.inspect("leader")["token"]
    assert new_token != old_token

    # The stale owner cannot renew or release the new leader's lease.
    assert old.renew() is False
    assert old.manager.release("leader", owner="scheduler-old", fencing_token=old_token) is False
    assert old.is_leader is False
    assert new.is_leader is True
    assert old.try_acquire() is False
    clock.now += 3
    assert new.renew() is True
    assert new.manager.inspect("leader")["owner"] == "scheduler-new"
    new.release()


def test_lease_lua_scripts_have_balanced_if_end_blocks():
    """Regression: an extra `end` made every Lua evals fail with ResponseError on real Redis."""
    from backend.core import leases as lease_mod

    for name in ("_RENEW_LUA", "_REDEEM_LUA", "_RELEASE_LUA"):
        script = getattr(lease_mod, name)
        assert script.count("if ") == script.count(" end"), f"{name} has unbalanced if/end blocks"
        assert "end end end" not in script, f"{name} has an extra trailing end"


def test_scheduler_redis_configured_but_unavailable_stays_standby_instead_of_using_memory_lock(caplog):
    clock = _Clock()
    redis = _FakeRedis(clock)
    redis.down = True
    store = _SharedStore(redis)
    namespace = f"aether:scheduler:{uuid.uuid4().hex[:8]}"
    elector = _elector(store, clock, "scheduler-a", namespace=namespace, require_redis=True)
    with caplog.at_level(logging.WARNING, logger="aether.scheduler"):
        assert elector.try_acquire() is False
    assert elector.is_leader is False
    assert "保持备用" in caplog.text
    assert "禁止用进程内锁冒充分布式 leader" in caplog.text


def test_scheduler_runtime_redis_outage_steps_down_and_does_not_claim_local_fallback(caplog):
    clock = _Clock()
    redis = _FakeRedis(clock)
    store = _SharedStore(redis)
    namespace = f"aether:scheduler:{uuid.uuid4().hex[:8]}"
    leader = _elector(store, clock, "scheduler-a", namespace=namespace, require_redis=True)
    standby = _elector(store, clock, "scheduler-b", namespace=namespace, require_redis=True)
    assert leader.try_acquire() is True
    assert standby.try_acquire() is False

    redis.down = True
    clock.now += 3
    with caplog.at_level(logging.WARNING, logger="aether.scheduler"):
        assert leader.renew() is False
        assert leader.is_leader is False
        assert standby.try_acquire() is False
        assert standby.is_leader is False
    assert "失去 leader 租约" in caplog.text
    # No process-local leader exists during the shared-Redis partition.
    assert not leader.is_leader and not standby.is_leader


def test_scheduler_without_redis_uses_explicit_single_process_fallback(caplog):
    clock = _Clock()
    store = MemoryStateStore()
    namespace = f"aether:scheduler:local:{uuid.uuid4().hex[:8]}"
    first = _elector(store, clock, "local-a", namespace=namespace, require_redis=False)
    second = _elector(store, clock, "local-b", namespace=namespace, require_redis=False)
    with caplog.at_level(logging.WARNING, logger="aether.scheduler"):
        assert first.try_acquire() is True
    assert "选主降级为进程内租约" in caplog.text
    assert "仅单进程部署安全" in caplog.text
    assert first.is_leader is True
    assert second.try_acquire() is False
    clock.now += 4
    assert first.renew() is True
    first.release()
    assert second.try_acquire() is True
    second.release()


def test_scheduler_run_loop_acquires_leadership_writes_heartbeat_and_releases_on_shutdown(monkeypatch, tmp_path):
    import backend.obs_collab.escalation as escalation
    import backend.scheduler as scheduler
    import backend.services.monitor_service as monitor_service
    import backend.services.privilege_grants as privilege_grants

    calls: list[int] = []
    heartbeat = tmp_path / "scheduler-heartbeat"
    monkeypatch.setenv("OPS_SCHEDULER_HEARTBEAT_FILE", str(heartbeat))
    monkeypatch.setattr(settings, "COLLECT_INTERVAL_SECONDS", 0.2)
    monkeypatch.setattr(settings, "SCHEDULER_LEADER_TTL_SECONDS", 2)
    monkeypatch.setattr(settings, "SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS", 1)
    monkeypatch.setattr(settings, "LDAP_ENABLED", False)
    monkeypatch.setattr(settings, "SYSLOG_ENABLED", False)
    monkeypatch.setattr(settings, "REDIS_URL", "")
    monkeypatch.setattr(monitor_service, "_run_monitor_iteration", lambda tick: calls.append(tick))
    monkeypatch.setattr(privilege_grants, "expire_privilege_grants", lambda: 0)
    monkeypatch.setattr(pipeline_service, "recover_expired_pipeline_runs", lambda *_a, **_k: 0)
    monkeypatch.setattr(escalation, "evaluate_alert_escalations", lambda: {})

    observer = LeaseManager(namespace=settings.SCHEDULER_LEADER_NAMESPACE, owner="observer")

    async def _scenario() -> None:
        task = asyncio.create_task(scheduler._run())
        deadline = time.monotonic() + 5
        while not calls and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert calls, "scheduler did not run a monitoring iteration"
        held = observer.inspect(settings.SCHEDULER_LEADER_NAME)
        assert held is not None and held["backend"] == "memory"
        task.cancel()
        await task

    asyncio.run(_scenario())
    payload = json.loads(heartbeat.read_text(encoding="utf-8"))
    assert payload["last_attempt_at"] > 0
    assert payload["last_success_at"] == payload["last_attempt_at"]
    assert payload["consecutive_failures"] == 0
    assert observer.inspect(settings.SCHEDULER_LEADER_NAME) is None


# ---- Settings, base Compose, HA Compose and operations contract --------------------------------


def _compose(path: str) -> dict:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def test_d34_settings_defaults_and_environment_overrides():
    from backend.core.config import Settings

    defaults = Settings()
    assert defaults.PIPELINE_MAX_QUEUED_RUNS == 20
    assert defaults.PIPELINE_MAX_CONCURRENT_RUNS == 4
    assert defaults.SCHEDULER_LEADER_NAME == "leader"
    assert defaults.SCHEDULER_LEADER_TTL_SECONDS == 30
    assert defaults.SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS == 10
    assert defaults.SCHEDULER_LEADER_NAMESPACE == "aether:scheduler"

    probe = (
        "import json; from backend.core.config import settings as s; "
        "print(json.dumps({'q': s.PIPELINE_MAX_QUEUED_RUNS, 'c': s.PIPELINE_MAX_CONCURRENT_RUNS, "
        "'n': s.SCHEDULER_LEADER_NAME, 'ttl': s.SCHEDULER_LEADER_TTL_SECONDS, "
        "'renew': s.SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS, "
        "'pool': s.DB_POOL_SIZE, 'overflow': s.DB_MAX_OVERFLOW, "
        "'recycle': s.DB_POOL_RECYCLE, 'timeout': s.DB_POOL_TIMEOUT, 'stmt': s.DB_STATEMENT_TIMEOUT_MS}))"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            (
                "OPS_PIPELINE_MAX_",
                "OPS_SCHEDULER_LEADER_",
                "OPS_DB_",
            )
        )
    }
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "OPS_PIPELINE_MAX_QUEUED_RUNS": "33",
            "OPS_PIPELINE_MAX_CONCURRENT_RUNS": "7",
            "OPS_SCHEDULER_LEADER_NAME": "primary-eu",
            "OPS_SCHEDULER_LEADER_TTL_SECONDS": "45",
            "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS": "12",
            "OPS_DB_POOL_SIZE": "21",
            "OPS_DB_MAX_OVERFLOW": "9",
            "OPS_DB_POOL_RECYCLE": "900",
            "OPS_DB_POOL_TIMEOUT": "15",
            "OPS_DB_STATEMENT_TIMEOUT_MS": "12345",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data == {
        "q": 33,
        "c": 7,
        "n": "primary-eu",
        "ttl": 45,
        "renew": 12,
        "pool": 21,
        "overflow": 9,
        "recycle": 900,
        "timeout": 15,
        "stmt": 12345,
    }


def test_base_compose_env_example_and_operations_expose_d34_contract():
    services = _compose("docker-compose.yml")["services"]
    expected_defaults = {
        "OPS_DB_POOL_SIZE": "4",
        "OPS_DB_MAX_OVERFLOW": "4",
        "OPS_DB_POOL_RECYCLE": "1800",
        "OPS_DB_POOL_TIMEOUT": "30",
        "OPS_DB_STATEMENT_TIMEOUT_MS": "30000",
        "OPS_PIPELINE_LEASE_TTL_SECONDS": "30",
        "OPS_PIPELINE_MAX_QUEUED_RUNS": "20",
        "OPS_PIPELINE_MAX_CONCURRENT_RUNS": "4",
    }
    for name in ("aether-api", "celery-worker", "scheduler"):
        env = services[name]["environment"]
        for key, default in expected_defaults.items():
            assert env[key] == f"${{{key}:-{default}}}", (name, key)

    scheduler_env = services["scheduler"]["environment"]
    api_env = services["aether-api"]["environment"]
    worker_env = services["celery-worker"]["environment"]
    for key in ("CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"):
        assert scheduler_env[key] == api_env[key] == worker_env[key]
    assert scheduler_env["OPS_USE_CELERY"] == "${OPS_USE_CELERY:-true}"
    assert scheduler_env["OPS_RUN_COLLECTOR"] == "true"
    for key, default in {
        "OPS_SCHEDULER_LEADER_NAME": "leader",
        "OPS_SCHEDULER_LEADER_TTL_SECONDS": "30",
        "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS": "10",
    }.items():
        assert scheduler_env[key] == f"${{{key}:-{default}}}"

    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for line in (
        "OPS_USE_CELERY=true",
        "OPS_PIPELINE_LEASE_TTL_SECONDS=30",
        "OPS_PIPELINE_MAX_QUEUED_RUNS=20",
        "OPS_PIPELINE_MAX_CONCURRENT_RUNS=4",
        "OPS_SCHEDULER_LEADER_NAME=leader",
        "OPS_SCHEDULER_LEADER_TTL_SECONDS=30",
        "OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS=10",
        "OPS_DB_POOL_SIZE=4",
        "OPS_DB_MAX_OVERFLOW=4",
        "OPS_DB_POOL_RECYCLE=1800",
        "OPS_DB_POOL_TIMEOUT=30",
        "OPS_DB_STATEMENT_TIMEOUT_MS=30000",
        "POSTGRES_REPLICATION_PASSWORD=replace-with-a-strong-replication-password",
        "POSTGRES_PRIMARY_HOST=pg-primary",
        "POSTGRES_UPSTREAM_HOST=pg-primary",
    ):
        assert line in example, line
    assert example.count("\nOPS_USE_CELERY=") == 1

    operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    for needle in (
        "## 17. 高可用与持久化异步流水线（D-34）",
        "deploy/prod/docker-compose.ha.yml",
        "aether_ops.run_pipeline_run",
        "OPS_SCHEDULER_LEADER_TTL_SECONDS",
        "OPS_PIPELINE_LEASE_TTL_SECONDS",
        "Redis Sentinel",
        "pg_basebackup",
        "pg_promote",
        "sentinel failover aether-master",
        "OPS_DB_POOL_SIZE + OPS_DB_MAX_OVERFLOW",
    ):
        assert needle in operations, needle


def test_ha_compose_covers_postgres_replication_redis_sentinel_and_multi_replica_topology():
    compose = _compose("deploy/prod/docker-compose.ha.yml")
    services = compose["services"]
    for name in (
        "pg-primary",
        "pg-replica",
        "redis-master",
        "redis-replica",
        "redis-sentinel-1",
        "redis-sentinel-2",
        "redis-sentinel-3",
        "redis-router",
        "aether-api-1",
        "aether-api-2",
        "celery-worker-1",
        "celery-worker-2",
        "scheduler-1",
        "scheduler-2",
    ):
        assert name in services, name

    primary = services["pg-primary"]
    primary_cmd = primary["command"][0]
    for needle in (
        "wal_level=replica",
        "max_wal_senders=10",
        "wal_keep_size=256MB",
        "hot_standby=on",
        "max_connections=${POSTGRES_MAX_CONNECTIONS:-300}",
        "CREATE ROLE %I WITH REPLICATION LOGIN PASSWORD",
        "host replication",
    ):
        assert needle in primary_cmd, needle
    replica_cmd = services["pg-replica"]["command"][0]
    assert "pg_basebackup" in replica_cmd and "-Fp -Xs -P -R" in replica_cmd
    assert "$$POSTGRES_UPSTREAM_HOST" in replica_cmd and "POSTGRES_PRIMARY_HOST" not in replica_cmd
    replica_env = services["pg-replica"]["environment"]
    assert replica_env["POSTGRES_UPSTREAM_HOST"] == "${POSTGRES_UPSTREAM_HOST:-pg-primary}"
    assert "POSTGRES_PRIMARY_HOST" not in replica_env
    assert "pg_is_in_recovery()" in services["pg-replica"]["healthcheck"]["test"][1]
    assert "pg_isready" in primary["healthcheck"]["test"][1]
    assert services["pg-replica"]["depends_on"]["pg-primary"]["condition"] == "service_healthy"
    assert "ports" not in primary and "ports" not in services["pg-replica"]

    replica_redis = services["redis-replica"]["command"][2]
    assert "--replicaof redis-master 6379" in replica_redis
    assert "--appendonly yes" in replica_redis
    for idx in (1, 2, 3):
        sentinel = services[f"redis-sentinel-{idx}"]
        cmd = sentinel["command"][0]
        assert "sentinel monitor aether-master $$REDIS_MASTER_HOST 6379 2" in cmd
        assert "sentinel auth-pass aether-master" in cmd
        assert "sentinel down-after-milliseconds aether-master 5000" in cmd
        assert "sentinel failover-timeout aether-master 60000" in cmd
        assert "sentinel parallel-syncs aether-master 1" in cmd
        assert "exec redis-server \"$$conf\" --sentinel" in cmd
        assert "healthcheck" in sentinel
        assert "ports" not in sentinel
    router_cmd = services["redis-router"]["command"][0]
    assert "tcp-check expect string role:master" in router_cmd
    assert "server redis-master redis-master:6379 check" in router_cmd
    assert "server redis-replica redis-replica:6379 check" in router_cmd

    api_names = ("aether-api-1", "aether-api-2")
    worker_names = ("celery-worker-1", "celery-worker-2")
    scheduler_names = ("scheduler-1", "scheduler-2")
    for name in api_names:
        svc = services[name]
        env = svc["environment"]
        assert "container_name" not in svc
        assert env["OPS_RUN_COLLECTOR"] == "false"
        assert env["OPS_USE_CELERY"] == "true"
        assert env["OPS_REDIS_URL"].endswith("@redis-router:6379/2")
        assert env["CELERY_BROKER_URL"].endswith("@redis-router:6379/0")
        assert "/health/ready" in svc["healthcheck"]["test"][1]
        assert "ha_uploads:/app/data/uploads" in svc["volumes"]
        assert "pg-primary" in svc["depends_on"] and "redis-router" in svc["depends_on"]
    for name in worker_names:
        svc = services[name]
        assert "container_name" not in svc
        assert svc["environment"]["OPS_RUN_COLLECTOR"] == "false"
        assert svc["environment"]["OPS_USE_CELERY"] == "true"
        assert "celery" in svc["command"] and "worker" in svc["command"]
        assert "inspect" in svc["healthcheck"]["test"][1]
        assert "ha_uploads:/app/data/uploads" in svc["volumes"]
    for name in scheduler_names:
        svc = services[name]
        env = svc["environment"]
        assert "container_name" not in svc
        assert env["OPS_RUN_COLLECTOR"] == "true"
        assert env["OPS_USE_CELERY"] == "true"
        assert env["CELERY_BROKER_URL"].endswith("@redis-router:6379/0")
        assert env["OPS_SCHEDULER_LEADER_TTL_SECONDS"] == "${OPS_SCHEDULER_LEADER_TTL_SECONDS:-30}"
        assert (
            env["OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS"]
            == "${OPS_SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS:-10}"
        )
        assert env["OPS_PIPELINE_LEASE_TTL_SECONDS"] == "${OPS_PIPELINE_LEASE_TTL_SECONDS:-30}"
        assert "schedule_healthcheck.py" in svc["healthcheck"]["test"][1]
        assert "ha_uploads:/app/data/uploads" in svc["volumes"]

    for name in (*api_names, *worker_names, *scheduler_names):
        env = services[name]["environment"]
        for key, default in {
            "OPS_DB_POOL_SIZE": "4",
            "OPS_DB_MAX_OVERFLOW": "4",
            "OPS_DB_POOL_RECYCLE": "1800",
            "OPS_DB_POOL_TIMEOUT": "30",
            "OPS_DB_STATEMENT_TIMEOUT_MS": "30000",
            "OPS_PIPELINE_MAX_QUEUED_RUNS": "20",
            "OPS_PIPELINE_MAX_CONCURRENT_RUNS": "4",
        }.items():
            assert env[key] == f"${{{key}:-{default}}}", (name, key)
        assert env["OPS_DATABASE_URL"].startswith("postgresql+psycopg://")
        assert "${POSTGRES_PRIMARY_HOST:-pg-primary}" in env["OPS_DATABASE_URL"]
        assert env["OPS_SECRET_KEY"].startswith("${OPS_SECRET_KEY:?")
        assert env["OPS_DATA_KEY"].startswith("${OPS_DATA_KEY:?")
        assert env["OPS_UPLOAD_DIR"] == "/app/data/uploads"

    assert len(compose.get("volumes", {})) >= 8
    text = (ROOT / "deploy" / "prod" / "docker-compose.ha.yml").read_text(encoding="utf-8")
    for forbidden in ("admin123", "replace-with", "change-in-prod", "demo_token"):
        assert forbidden not in text
