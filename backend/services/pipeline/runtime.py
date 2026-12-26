from __future__ import annotations

import json
import os
import secrets
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.leases import Lease, LeaseManager
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, PipelineRun, VisualPipeline
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.executors import build_runtime_context
from backend.services.pipeline.support import (
    PipelineLeaseUnavailable,
    assert_live_lease,
    logger,
    memory_lease_allowed,
    run_link_path,
)

_RUN_POOL_LOCK = threading.Lock()
_RUN_EXECUTOR: Optional[ThreadPoolExecutor] = None
_RUN_INFLIGHT_LOCK = threading.Lock()
_RUN_INFLIGHT = 0
_PIPELINE_LEASE_MANAGER: Optional[LeaseManager] = None


def get_pipeline_lease_manager() -> LeaseManager:
    global _PIPELINE_LEASE_MANAGER
    with _RUN_POOL_LOCK:
        if _PIPELINE_LEASE_MANAGER is None:
            _PIPELINE_LEASE_MANAGER = LeaseManager(
                namespace="aether:pipeline",
                owner=f"{socket.gethostname()}:{os.getpid()}",
                allow_memory=memory_lease_allowed(),
            )
        return _PIPELINE_LEASE_MANAGER


def _pipeline_lease_manager_for_owner(owner: Optional[str] = None) -> LeaseManager:
    """Lease manager for this process, or for an owner inherited from a queued Celery task.

    Renew/release compare the stored owner string, so a worker that receives a lease acquired
    by the scheduler must use that same owner value while heartbeating.
    """
    from backend.services import visual_pipeline_service as facade

    default = facade.get_pipeline_lease_manager()
    if owner is None or owner == default.owner:
        return default
    return LeaseManager(namespace="aether:pipeline", owner=owner)


def pipeline_lease_name(run_id: int) -> str:
    return f"run:{run_id}"


def _lease_from_payload(payload: Optional[dict]) -> Optional[Lease]:
    """Rebuild a lease handed over through the Celery message (plain JSON only)."""
    if not isinstance(payload, dict):
        return None
    try:
        return Lease(
            name=str(payload["name"]),
            owner=str(payload["owner"]),
            fencing_token=str(payload["fencing_token"]),
            expires_at=float(payload["expires_at"]),
            acquired_at=float(payload["acquired_at"]),
            backend=str(payload.get("backend") or "redis"),
        )
    except (KeyError, TypeError, ValueError):
        return None


class PipelineLeaseGuard:
    """Owns a pipeline run lease and renews it in a daemon heartbeat thread."""

    def __init__(self, run_id: int, lease: Optional[Lease] = None) -> None:
        self.run_id = run_id
        self.name = pipeline_lease_name(run_id)
        from backend.services import visual_pipeline_service as facade

        self.manager = facade._pipeline_lease_manager_for_owner(lease.owner if lease is not None else None)
        self.ttl_seconds = max(1, int(getattr(settings, "PIPELINE_LEASE_TTL_SECONDS", 30)))
        self.lease = lease or self.manager.acquire(self.name, ttl_seconds=self.ttl_seconds)
        self._valid = self.lease is not None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._state_lock = threading.Lock()

    @property
    def acquired(self) -> bool:
        return self.lease is not None

    @property
    def is_valid(self) -> bool:
        with self._state_lock:
            return self._valid and self.lease is not None

    def start(self) -> None:
        if not self._valid or self.lease is None or self._thread is not None:
            return
        if self.lease.backend == "memory" and not memory_lease_allowed():
            with self._state_lock:
                self._valid = False
            logger.error("[PIPELINE] 非显式单进程开发模式禁用内存租约 run_id=%s", self.run_id)
            return
        # Confirm ownership before the first side effect by rotating to a fresh fencing token.
        # This matters for a lease inherited from a scheduler: the message may have waited in
        # the broker longer than the TTL, and two duplicate messages carry the same old token.
        # Only the first consumer can redeem that token; the loser must not execute anything.
        rotated_token = secrets.token_hex(16)
        try:
            confirmed = self.manager.redeem(
                self.name,
                owner=self.lease.owner,
                fencing_token=self.lease.fencing_token,
                new_fencing_token=rotated_token,
                ttl_seconds=self.ttl_seconds,
            )
        except Exception:  # noqa: BLE001 - a failed probe must not let the run proceed
            confirmed = None
        if not confirmed:
            with self._state_lock:
                self._valid = False
            logger.error("[PIPELINE] 租约预检接管失败（已过期/已被接管/重复消息），拒绝执行 run_id=%s", self.run_id)
            return
        self.lease = confirmed
        interval = max(0.05, self.ttl_seconds / 3.0)

        def _heartbeat() -> None:
            while not self._stop.wait(interval):
                if self.lease is None:
                    return
                renewed = self.manager.renew(
                    self.name, fencing_token=self.lease.fencing_token, ttl_seconds=self.ttl_seconds
                )
                if not renewed:
                    with self._state_lock:
                        self._valid = False
                    logger.error("[PIPELINE] 租约续期失败，停止继续执行 run_id=%s", self.run_id)
                    return

        self._thread = threading.Thread(target=_heartbeat, name=f"pipeline-lease-{self.run_id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.2, min(2.0, self.ttl_seconds / 3.0)))
        if self.lease is not None:
            try:
                self.manager.release(self.name, fencing_token=self.lease.fencing_token)
            except Exception:  # noqa: BLE001 - release failure is logged; TTL still reclaims it
                logger.exception("[PIPELINE] 释放执行租约失败 run_id=%s", self.run_id)
            self.lease = None
        with self._state_lock:
            self._valid = False

    def export_lease(self) -> Optional[dict]:
        """JSON-safe description of the held lease for handoff to a Celery worker."""
        lease = self.lease
        if lease is None:
            return None
        return {
            "name": lease.name,
            "owner": lease.owner,
            "fencing_token": lease.fencing_token,
            "expires_at": lease.expires_at,
            "acquired_at": lease.acquired_at,
            "backend": lease.backend,
        }


def run_queue_limit() -> int:
    """Runs that may wait in the background queue at once; further triggers are refused."""
    return max(1, int(getattr(settings, "PIPELINE_MAX_QUEUED_RUNS", 20)))


def get_inflight_run_count() -> int:
    with _RUN_INFLIGHT_LOCK:
        return _RUN_INFLIGHT


def reserve_run_slot() -> bool:
    """Atomically reserve a queue slot; False means the queue is full."""
    global _RUN_INFLIGHT
    with _RUN_INFLIGHT_LOCK:
        from backend.services import visual_pipeline_service as facade

        if _RUN_INFLIGHT >= facade.run_queue_limit():
            return False
        _RUN_INFLIGHT += 1
        return True


def release_run_slot() -> None:
    global _RUN_INFLIGHT
    with _RUN_INFLIGHT_LOCK:
        if _RUN_INFLIGHT > 0:
            _RUN_INFLIGHT -= 1


def _get_run_executor() -> ThreadPoolExecutor:
    global _RUN_EXECUTOR
    with _RUN_POOL_LOCK:
        if _RUN_EXECUTOR is None:
            _RUN_EXECUTOR = ThreadPoolExecutor(
                max_workers=max(1, int(getattr(settings, "PIPELINE_MAX_CONCURRENT_RUNS", 4))),
                thread_name_prefix="pipeline-run",
            )
        return _RUN_EXECUTOR


def shutdown_pipeline_executor(wait: bool = True) -> None:
    """Stop accepting runs; used on application shutdown."""
    global _RUN_EXECUTOR
    with _RUN_POOL_LOCK:
        executor = _RUN_EXECUTOR
        _RUN_EXECUTOR = None
    if executor is not None:
        executor.shutdown(wait=wait, cancel_futures=True)


def dispatch_pipeline_run(
    run_id: int,
    actor_id: int,
    ctx: Optional[dict] = None,
    *,
    slot_reserved: bool = False,
    lease_guard: Optional[PipelineLeaseGuard] = None,
) -> str:
    """Hand the rest of a run to the background executor.

    The caller must have committed the run (status ``running``) before calling this. A reserved
    queue slot, if any, is released when the run stops executing.

    With ``settings.USE_CELERY`` the run is published to the Celery worker queue. A lease
    already acquired by the recovering scheduler travels with the message, so the queued task
    stays fenced and is not enqueued again on every recovery tick. When Redis/Celery is
    unavailable the local thread pool takes over and the degradation is logged explicitly.
    """
    if bool(getattr(settings, "USE_CELERY", False)):
        try:
            from backend.tasks.celery_app import run_pipeline_run_task

            lease_payload = lease_guard.export_lease() if lease_guard is not None else None
            if lease_payload is None:
                run_pipeline_run_task.delay(run_id, actor_id, ctx)
            else:
                run_pipeline_run_task.delay(run_id, actor_id, ctx, lease_payload)
        except Exception as exc:  # noqa: BLE001 - broker/dependency failure degrades to local pool
            logger.warning(
                "[PIPELINE] Celery/Redis 派发失败 (%s)，降级为本地线程池执行 run_id=%s",
                type(exc).__name__,
                run_id,
            )
        else:
            if slot_reserved:
                # The slot belongs to this process's local queue; the worker is bounded separately.
                release_run_slot()
            logger.info(
                "[PIPELINE] 已交由 Celery Worker 执行 run_id=%s（租约随任务交接=%s）",
                run_id,
                "是" if lease_payload else "否，由 Worker 自行获取",
            )
            return "celery"
    from backend.services import visual_pipeline_service as facade

    facade._get_run_executor().submit(
        facade._run_in_background, run_id, actor_id, ctx, slot_reserved, lease_guard
    )
    return "threadpool"


def _run_in_background(
    run_id: int,
    actor_id: int,
    ctx: Optional[dict],
    slot_reserved: bool,
    lease_guard: Optional[PipelineLeaseGuard] = None,
    lease_payload: Optional[dict] = None,
) -> None:
    from backend.services import visual_pipeline_service as facade

    guard = lease_guard or PipelineLeaseGuard(run_id, lease=_lease_from_payload(lease_payload))
    if not guard.acquired:
        if guard.manager.last_error:
            db = SessionLocal()
            try:
                run = db.query(PipelineRun).filter(PipelineRun.id == run_id, PipelineRun.status == "running").first()
                if run is not None and run.execution_mode == "live":
                    facade.notify_users(
                        db,
                        user_ids=[run.submitted_by],
                        title=f"流水线等待恢复：运行 #{run.id}",
                        content="Redis 执行租约获取失败；未执行 live 副作用，恢复后可续跑。",
                        link_path=run_link_path(run.id),
                    )
                    record_audit(
                        db,
                        username="system",
                        module="PIPELINE",
                        action="pipeline_lease_unavailable",
                        target=f"app:{run.app_id}/run:{run.id}",
                        detail=f"initial lease acquire failed: {guard.manager.last_error}",
                        status="failed",
                        app_id=run.app_id,
                    )
                    db.commit()
            finally:
                db.close()
        logger.info("[PIPELINE] 运行租约由其他 Worker 持有或共享后端不可用，跳过执行 run_id=%s", run_id)
        if slot_reserved:
            release_run_slot()
        return
    guard.start()
    if not guard.is_valid:
        logger.warning("[PIPELINE] 运行租约已失效或无法续期，放弃执行 run_id=%s", run_id)
        guard.stop()
        if slot_reserved:
            release_run_slot()
        return
    db: Session = SessionLocal()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        if run is None or run.status != "running":
            return
        try:
            assert_live_lease(run, guard)
        except PipelineLeaseUnavailable:
            facade.notify_users(
                db,
                user_ids=[run.submitted_by],
                title=f"流水线等待恢复：运行 #{run.id}",
                content="共享 Redis 执行租约不可用；未执行 live 副作用，恢复后将从未完成项续跑。",
                link_path=run_link_path(run.id),
            )
            record_audit(
                db,
                username="system",
                module="PIPELINE",
                action="pipeline_lease_unavailable",
                target=f"app:{run.app_id}/run:{run.id}",
                detail="Redis lease unavailable; live side effects refused and run left recoverable",
                status="failed",
                app_id=run.app_id,
            )
            db.commit()
            return
        actor_obj = db.query(User).filter(User.id == actor_id).first()
        pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
        app_obj = db.query(Application).filter(Application.id == run.app_id).first()
        if actor_obj is None or pipeline is None or app_obj is None:
            raise RuntimeError(
                f"流水线运行缺少关联数据: run_id={run_id}, actor_id={actor_id}, "
                f"pipeline_id={run.pipeline_id}"
            )
        if ctx is None:
            ctx = build_runtime_context(run, app_obj, facade.load_run_steps(db, run.id))
        facade._advance_pipeline_steps(
            db, run=run, pipeline=pipeline, app_obj=app_obj, actor=actor_obj, ctx=ctx, lease_guard=guard
        )
    except HTTPException as exc:
        # A step refused the release; the run is already on record as failed with its reason.
        logger.warning("流水线运行失败 run_id=%s: %s", run_id, exc.detail)
    except PipelineLeaseUnavailable:
        logger.warning("流水线等待共享租约恢复 run_id=%s", run_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("流水线后台执行异常 run_id=%s: %s", run_id, exc, exc_info=True)
        _fail_run_in_fresh_session(run_id, actor_id, exc)
    finally:
        db.close()
        guard.stop()
        if slot_reserved:
            release_run_slot()


def _fail_run_in_fresh_session(run_id: int, actor_id: int, error: object) -> None:
    """Last resort when the background executor itself died: the run must not stay ``running``."""
    from backend.services import visual_pipeline_service as facade

    db: Session = SessionLocal()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id, PipelineRun.status == "running").first()
        if run is None:
            return
        actor_obj = db.query(User).filter(User.id == actor_id).first()
        facade._fail_run(
            db,
            run=run,
            actor_name=actor_obj.username if actor_obj else "system",
            app_id=run.app_id,
            step=None,
            error_line=f"[ERROR] 后台执行异常: {error}",
        )
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.error("流水线运行失败状态写入失败 run_id=%s", run_id, exc_info=True)
    finally:
        db.close()


def mark_interrupted_runs(db: Session) -> int:
    """Fail orphaned runs; runs with a live lease in another worker are left untouched for takeover.

    When Celery is enabled on top of shared Redis, startup must not fail runs merely because
    nobody holds the lease at that instant: the task may still be queued in the broker, and the
    scheduler's recovery loop is the component that re-dispatches runs whose owner lease expired.
    """
    from backend.services import visual_pipeline_service as facade

    if bool(getattr(settings, "USE_CELERY", False)) and facade.state_backend_is_shared():
        logger.info(
            "[PIPELINE] USE_CELERY + 共享 Redis：API 启动不回收 running 运行，"
            "交由 Celery Worker / Scheduler 租约接管恢复"
        )
        return 0
    now = utc_now()
    lease_manager = facade.get_pipeline_lease_manager()
    runs = [
        run
        for run in db.query(PipelineRun).filter(PipelineRun.status == "running").all()
        if not lease_manager.is_held(facade.pipeline_lease_name(run.id))
    ]
    for run in runs:
        run.status = "failed"
        run.finished_at = now
        for st in facade.load_run_steps(db, run.id):
            if st.status == "running":
                st.status = "failed"
                st.finished_at = now
                facade._append_log(st, "[INTERRUPTED] 服务重启，步骤执行被中断；该步骤的结果未知，按失败处理")
                out = facade._safe_json_loads(st.output_json, {})
                if not isinstance(out, dict):
                    out = {}
                out["interrupted"] = True
                st.output_json = json.dumps(out, ensure_ascii=False)
            elif st.status in {"pending", "waiting"}:
                st.status = "skipped"
                st.finished_at = now
    db.commit()
    for run in runs:
        record_audit(
            db,
            username="system",
            module="PIPELINE",
            action="pipeline_run_interrupted",
            target=f"app:{run.app_id}/run:{run.id}",
            detail="服务重启时该运行仍处于 running，已标记为 failed（步骤结果未知）",
            status="failed",
            app_id=run.app_id,
        )
        facade.notify_users(
            db,
            user_ids=[run.submitted_by],
            title=f"发布失败：{facade._app_code(db, run.app_id)} {run.version_ref}",
            content=f"流水线运行 #{run.id} 因服务重启被中断，已标记为失败；请核实后重新发起",
            link_path=facade.run_link_path(run.id),
        )
    if runs:
        db.commit()
    return len(runs)


def recover_expired_pipeline_runs(limit: int = 20, run_ids: Optional[List[int]] = None) -> int:
    """Take over running pipeline rows whose owner lease expired (or no worker exists).

    The Redis NX acquire elects exactly one recovering worker. The new owner gets a
    fresh fencing token and continues from the last committed step; already-succeeded
    steps are skipped by the normal engine, so side effects are not repeated.
    """
    from backend.services import visual_pipeline_service as facade

    db: Session = SessionLocal()
    claimed: list[tuple[PipelineLeaseGuard, int]] = []
    dispatched_guards: list[PipelineLeaseGuard] = []
    try:
        query = db.query(PipelineRun).filter(PipelineRun.status == "running")
        if run_ids is not None:
            clean_ids = [int(item) for item in run_ids if int(item) > 0]
            if not clean_ids:
                return 0
            query = query.filter(PipelineRun.id.in_(clean_ids))
        rows = query.order_by(PipelineRun.id.asc()).limit(max(1, min(limit, 200))).all()
        for run in rows:
            guard = facade.PipelineLeaseGuard(run.id)
            if guard.acquired:
                claimed.append((guard, int(run.submitted_by or 0)))
            else:
                guard.stop()
        db.close()
        db = None  # type: ignore[assignment]
        dispatched = 0
        for guard, actor_id in claimed:
            actor = SessionLocal()
            try:
                actor_exists = actor.get(User, actor_id) is not None if actor_id else False
            finally:
                actor.close()
            if not actor_exists:
                guard.stop()
                continue
            try:
                facade.dispatch_pipeline_run(guard.run_id, actor_id, ctx=None, slot_reserved=False, lease_guard=guard)
                dispatched_guards.append(guard)
                dispatched += 1
            except Exception:
                guard.stop()
                raise
        return dispatched
    finally:
        if db is not None:
            db.close()
        # Guards not dispatched (exception path) still get a chance to release their lease.
        for guard, _actor_id in claimed:
            if guard not in dispatched_guards:
                guard.stop()
