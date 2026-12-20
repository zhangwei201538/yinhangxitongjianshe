"""傻瓜式可视化流水线编排与执行引擎（含同单职责分离 SoD 门禁 + 本地模拟演练模式）。

步骤的实际执行在 ``backend.services.executors``：引擎只负责排序、门禁与记录，不替任何步骤编造结果。
"""
from __future__ import annotations

from copy import deepcopy
import json
import logging
import os
import secrets
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.leases import Lease, LeaseManager
from backend.core.state_store import state_backend_is_shared
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import (
    AppPermission,
    Application,
    ImageRecord,
    Notification,
    PipelineRun,
    PipelineStepRun,
    ReleaseBundle,
    VisualPipeline,
)
from backend.models.models import User
from backend.services.audit_service import record_audit
from backend.services.command_guard import assess_command
from backend.services.executors import (
    EXECUTOR_SIMULATION,
    build_runtime_context,
    get_executor,
    not_configured_outcome,
    safe_json_loads,
)
from backend.services.executors.base import manual_output
from backend.services.release_bundle_service import (
    _redact_secrets_in_text,
    freeze_release_bundle,
    redact_change_doc,
    run_qa_secondary_diff,
    serialize_release_bundle,
)

logger = logging.getLogger("uvicorn.error")

VALID_EXECUTION_MODES = {"simulation", "live"}

# 回滚只对已结束的发布单开放：进行中的发布应先取消，等待门禁的发布应由门禁方处理。
ROLLBACKABLE_RUN_STATUSES = {"succeeded", "failed"}

# 步骤尚未结束时可能处于的状态；取消或中断时这些步骤会被标记为 skipped。
UNFINISHED_STEP_STATUSES = {"pending", "waiting", "running"}

# These steps produce the image records a run is built on; without them a run needs an existing one.
IMAGE_PRODUCING_STEP_TYPES = {"push_dev_image", "promote_image"}


def pipeline_live_enabled() -> bool:
    """Platform switch for real execution. Off by default: a pipeline can only run as a drill."""
    return bool(getattr(settings, "PIPELINE_LIVE_ENABLED", False))


def run_link_path(run_id: int) -> str:
    return f"/dev-release?tab=pipeline&run={run_id}"


def notify_users(
    db: Session, *, user_ids, title: str, content: str = "", link_path: str, category: str = "pipeline"
) -> None:
    """Queue in-app notifications; they are persisted by the caller's next commit."""
    now = utc_now()
    for user_id in sorted({uid for uid in user_ids if uid}):
        db.add(
            Notification(
                user_id=user_id,
                category=category,
                title=title[:200],
                content=(content or "")[:1000],
                link_path=link_path,
                is_read=False,
                created_at=now,
            )
        )


def app_role_member_ids(db: Session, app_id: int, role: str, *, exclude=()) -> List[int]:
    """Active holders of a role on the application, minus the users in ``exclude``."""
    now = utc_now()
    excluded = set(exclude)
    rows = (
        db.query(AppPermission.user_id)
        .filter(
            AppPermission.app_id == app_id,
            AppPermission.role == role,
            AppPermission.is_active == True,  # noqa: E712
            or_(AppPermission.expires_at.is_(None), AppPermission.expires_at > now),
        )
        .distinct()
        .all()
    )
    return [row[0] for row in rows if row[0] is not None and row[0] not in excluded]


def _app_code(db: Session, app_id: int) -> str:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    return app_obj.code if app_obj else str(app_id)


# ---- 后台执行池 ---------------------------------------------------------------------------------
# 运行在后台线程里执行：请求只负责创建发布单或处理门禁，然后立即返回。
# 每一步结束都提交一次，进度与日志因此随时可读，取消也能在步骤之间生效。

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
                namespace="aether:pipeline", owner=f"{socket.gethostname()}:{os.getpid()}"
            )
        return _PIPELINE_LEASE_MANAGER


def _pipeline_lease_manager_for_owner(owner: Optional[str] = None) -> LeaseManager:
    """Lease manager for this process, or for an owner inherited from a queued Celery task.

    Renew/release compare the stored owner string, so a worker that receives a lease acquired
    by the scheduler must use that same owner value while heartbeating.
    """
    default = get_pipeline_lease_manager()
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
        self.manager = _pipeline_lease_manager_for_owner(lease.owner if lease is not None else None)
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
        if _RUN_INFLIGHT >= run_queue_limit():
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
        executor.shutdown(wait=wait, cancel_futures=False)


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
    _get_run_executor().submit(_run_in_background, run_id, actor_id, ctx, slot_reserved, lease_guard)
    return "threadpool"


def _run_in_background(
    run_id: int,
    actor_id: int,
    ctx: Optional[dict],
    slot_reserved: bool,
    lease_guard: Optional[PipelineLeaseGuard] = None,
    lease_payload: Optional[dict] = None,
) -> None:
    guard = lease_guard or PipelineLeaseGuard(run_id, lease=_lease_from_payload(lease_payload))
    if not guard.acquired:
        logger.info("[PIPELINE] 运行租约由其他 Worker 持有，跳过重复执行 run_id=%s", run_id)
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
        actor_obj = db.query(User).filter(User.id == actor_id).first()
        pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
        app_obj = db.query(Application).filter(Application.id == run.app_id).first()
        if actor_obj is None or pipeline is None or app_obj is None:
            raise RuntimeError(f"流水线运行缺少关联数据: run_id={run_id}, actor_id={actor_id}, pipeline_id={run.pipeline_id}")
        if ctx is None:
            ctx = build_runtime_context(run, app_obj, load_run_steps(db, run.id))
        _advance_pipeline_steps(
            db, run=run, pipeline=pipeline, app_obj=app_obj, actor=actor_obj, ctx=ctx, lease_guard=guard
        )
    except HTTPException as exc:
        # A step refused the release; the run is already on record as failed with its reason.
        logger.warning("流水线运行失败 run_id=%s: %s", run_id, exc.detail)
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
    db: Session = SessionLocal()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id, PipelineRun.status == "running").first()
        if run is None:
            return
        actor_obj = db.query(User).filter(User.id == actor_id).first()
        _fail_run(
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
    if bool(getattr(settings, "USE_CELERY", False)) and state_backend_is_shared():
        logger.info(
            "[PIPELINE] USE_CELERY + 共享 Redis：API 启动不回收 running 运行，交由 Celery Worker / Scheduler 租约接管恢复"
        )
        return 0
    now = utc_now()
    lease_manager = get_pipeline_lease_manager()
    runs = [
        run
        for run in db.query(PipelineRun).filter(PipelineRun.status == "running").all()
        if not lease_manager.is_held(pipeline_lease_name(run.id))
    ]
    for run in runs:
        run.status = "failed"
        run.finished_at = now
        for st in load_run_steps(db, run.id):
            if st.status == "running":
                st.status = "failed"
                st.finished_at = now
                _append_log(st, "[INTERRUPTED] 服务重启，步骤执行被中断；该步骤的结果未知，按失败处理")
                out = _safe_json_loads(st.output_json, {})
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
        notify_users(
            db,
            user_ids=[run.submitted_by],
            title=f"发布失败：{_app_code(db, run.app_id)} {run.version_ref}",
            content=f"流水线运行 #{run.id} 因服务重启被中断，已标记为失败；请核实后重新发起",
            link_path=run_link_path(run.id),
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
            guard = PipelineLeaseGuard(run.id)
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
                dispatch_pipeline_run(guard.run_id, actor_id, ctx=None, slot_reserved=False, lease_guard=guard)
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


# 步骤配置白名单：只收录引擎真正读取的键。尚未生效的配置项不入表——不提供"看着可配、实际无效"的开关。
# 接入新的执行器时在这里登记它读取的键，校验、默认值与前端目录都由这一处生成。
STEP_CONFIG_SCHEMAS: Dict[str, Dict[str, dict]] = {
    "git_build": {
        "build_tool": {"type": "enum", "values": ["docker", "tarball"], "default": "docker"},
        "hotfix": {"type": "bool", "default": False},
    },
    "push_dev_image": {
        "target_env": {"type": "enum", "values": ["dev"], "default": "dev"},
    },
    "ai_doc_audit": {
        "target_env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "preprod"},
    },
    "promote_image": {
        "source_env": {"type": "enum", "values": ["dev", "preprod"], "default": "dev"},
        "target_env": {"type": "enum", "values": ["preprod", "prod"], "default": "preprod"},
    },
    "qa_verify_and_freeze": {
        "target_env": {"type": "enum", "values": ["preprod"], "default": "preprod"},
    },
    "ops_approval": {
        "target_env": {"type": "enum", "values": ["prod"], "default": "prod"},
    },
    "paas_or_batch_deploy": {
        "deploy_mode": {"type": "enum", "values": ["paas_rolling", "batch_ssh"], "default": "paas_rolling"},
        "target_env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "prod"},
        "hotfix": {"type": "bool", "default": False},
        # Only a global admin may set or change a deploy command: it runs on real hosts.
        "deploy_command": {"type": "text", "max_length": 2000, "default": ""},
        "batch_ratio": {"type": "int", "min_value": 1, "max_value": 100, "default": 100},
        "health_check_port": {"type": "int", "min_value": 1, "max_value": 65535, "default": None},
    },
    "publish_announcement": {
        "env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "prod"},
        "severity": {"type": "enum", "values": ["info", "warning", "critical"], "default": "info"},
    },
}

# 晋级只能逐级进行：目标环境决定唯一合法的来源环境。
PROMOTION_SOURCE_ENVS = {"preprod": "dev", "prod": "preprod"}

# 可点选积木步骤目录（前端零手写 YAML，直接点选/排序积木块）
STEP_CATALOG: List[dict] = [
    {
        "step_type": "git_build",
        "label": "代码拉取与制品构建",
        "category": "build",
        "role_hint": "dev",
        "description": "拉取 Git 源码并完成容器镜像/程序包构建，生成版本制品摘要。",
    },
    {
        "step_type": "push_dev_image",
        "label": "推送开发镜像 (dev)",
        "category": "registry",
        "role_hint": "dev",
        "description": "将构建镜像登记至开发环境 (dev) 镜像仓库并锁定 SHA256 Digest。",
    },
    {
        "step_type": "ai_doc_audit",
        "label": "AI 变更文档与变量预审",
        "category": "audit",
        "role_hint": "dev",
        "description": "对照平台分层变量与 CMDB 资产对变更文档执行自动预审与风险提示。",
    },
    {
        "step_type": "promote_image",
        "label": "三环境镜像晋级",
        "category": "registry",
        "role_hint": "dev/ops",
        "description": "严格保持 SHA256 Digest 不变，按 dev→preprod 或 preprod→prod 晋级镜像。",
    },
    {
        "step_type": "qa_verify_and_freeze",
        "label": "测试二次比对签核与冻结发布包",
        "category": "gate",
        "role_hint": "qa",
        "is_gate": True,
        "gate_type": "qa",
        "description": "测试角色执行文档二次比对、签核并冻结不可篡改 ReleaseBundle（强制 SoD）。",
    },
    {
        "step_type": "ops_approval",
        "label": "运维生产发布审批",
        "category": "gate",
        "role_hint": "ops",
        "is_gate": True,
        "gate_type": "ops",
        "description": "运维角色复核冻结发布包并审批生产变更窗口（强制与开发/测试三权分立 SoD）。",
    },
    {
        "step_type": "paas_or_batch_deploy",
        "label": "PaaS 容器 / 批量主机部署",
        "category": "deploy",
        "role_hint": "ops",
        "description": "按生效变量与锁定镜像/程序介质执行部署；演练模式只演示流程，真实部署取决于平台是否已接入对应执行器。",
    },
    {
        "step_type": "publish_announcement",
        "label": "自动发布应用变更公告",
        "category": "notify",
        "role_hint": "ops",
        "description": "发布完成后自动在应用工作台生成变更公告并记录发布包与镜像溯源；演练运行生成的公告会标明未实际部署。",
    },
]

for _item in STEP_CATALOG:
    _schema = STEP_CONFIG_SCHEMAS[_item["step_type"]]
    _item["default_config"] = {k: r["default"] for k, r in _schema.items() if r["default"] not in (False, None, "")}
    _item["config_schema"] = _schema

STEP_CATALOG_MAP: Dict[str, dict] = {item["step_type"]: item for item in STEP_CATALOG}

# 预置 3 套银行标准流水线模板（无需手写 YAML）
BANK_PIPELINE_TEMPLATES: List[dict] = [
    {
        "template_key": "bank_paas_standard",
        "name": "银行标准容器发布流水线",
        "description": "适用于核心/渠道 PaaS 容器应用：开发构建推 dev → AI 文档预审 → 晋级 preprod → 测试二次比对签核冻结 → 运维审批晋级 prod 滚动部署 → 自动发布公告。",
        "recommended_tier": "tier1",
        "stages": [
            {
                "name": "阶段 1：开发构建与推库",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "拉取代码并构建镜像",
                        "config": {"build_tool": "docker"},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "推送开发镜像仓库 (dev)",
                        "config": {"target_env": "dev"},
                    },
                ],
            },
            {
                "name": "阶段 2：AI 预审与准生产晋级",
                "steps": [
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "AI 变更文档参数预审",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：测试签核与冻结发布包",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试二次比对签核与冻结",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 4：运维审批与生产发布",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维生产发布审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "PaaS 生产滚动部署",
                        "config": {"deploy_mode": "paas_rolling", "target_env": "prod"},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "自动发布应用变更公告",
                        "config": {"env": "prod", "severity": "info"},
                    },
                ],
            },
        ],
    },
    {
        "template_key": "bank_vm_middleware_upgrade",
        "name": "传统虚机/中间件升级流水线",
        "description": "适用于传统虚拟机集群与中间件升级：构建介质与基准镜像 → 文档预审 → 准生产验收冻结 → 运维窗口审批 → 批量 SSH 分批升级 → 自动公告。",
        "recommended_tier": "tier2",
        "stages": [
            {
                "name": "阶段 1：介质构建与基线入库",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "打包升级程序介质",
                        "config": {"build_tool": "tarball"},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "登记开发基线制品 (dev)",
                        "config": {"target_env": "dev"},
                    },
                ],
            },
            {
                "name": "阶段 2：配置核验与预发演练",
                "steps": [
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "非 PaaS 节点变量预审",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "制品晋级至准生产 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：测试验收签核",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试二次比对与介质冻结",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 4：运维窗口审批与批量升级",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维变更窗口审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "制品晋级至生产 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "批量 SSH 虚机分批升级",
                        "config": {"deploy_mode": "batch_ssh", "target_env": "prod"},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "发布中间件升级完成公告",
                        "config": {"env": "prod", "severity": "warning"},
                    },
                ],
            },
        ],
    },
    {
        "template_key": "bank_hotfix_fasttrack",
        "name": "紧急热修复流水线",
        "description": "适用于生产 P0/P1 故障紧急热修复：保留完整三环境晋级与三权分立 SoD 门禁，精简演练步骤实现快速受控上线。",
        "recommended_tier": "tier1",
        "stages": [
            {
                "name": "阶段 1：热修复快速构建",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "热修复分支快速构建",
                        "config": {"build_tool": "docker", "hotfix": True},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "推送热修复镜像 (dev)",
                        "config": {"target_env": "dev"},
                    },
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "热修复参数快速校验",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "快速晋级准生产 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 2：测试紧急签核与冻结",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试紧急验证与冻结包签核",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：运维应急审批与发布",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维应急审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级生产 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "热修复生产快速部署",
                        "config": {"deploy_mode": "paas_rolling", "target_env": "prod", "hotfix": True},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "发布热修复上线通告",
                        "config": {"env": "prod", "severity": "critical"},
                    },
                ],
            },
        ],
    },
]

BANK_TEMPLATES_MAP: Dict[str, dict] = {t["template_key"]: t for t in BANK_PIPELINE_TEMPLATES}


def list_pipeline_templates() -> dict:
    return {
        "templates": deepcopy(BANK_PIPELINE_TEMPLATES),
        "step_catalog": deepcopy(STEP_CATALOG),
    }


def _validate_step_config(step_type: str, raw_cfg: Any, *, where: str) -> dict:
    """Reject keys the engine does not read and values outside the allowed set; fill in defaults."""
    schema = STEP_CONFIG_SCHEMAS[step_type]
    cfg = dict(raw_cfg)
    unknown = sorted(str(k) for k in cfg if k not in schema)
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{where} ({step_type}) 含不支持的配置键: {', '.join(unknown)}；"
                f"允许的键: {', '.join(schema)}"
            ),
        )
    for key, rule in schema.items():
        if key not in cfg:
            cfg[key] = rule["default"]
            continue
        value = cfg[key]
        rule_type = rule["type"]
        if rule_type == "bool":
            if not isinstance(value, bool):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} ({step_type}) 配置 {key} 必须为布尔值",
                )
            continue
        if rule_type == "int":
            if value is None and rule.get("default", 0) is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not (
                rule["min_value"] <= value <= rule["max_value"]
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"{where} ({step_type}) 配置 {key} 必须为 {rule['min_value']} 到 "
                        f"{rule['max_value']} 之间的整数"
                    ),
                )
            continue
        if rule_type == "text":
            if not isinstance(value, str) or len(value) > rule["max_length"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} ({step_type}) 配置 {key} 必须为不超过 {rule['max_length']} 字的文本",
                )
            if key == "deploy_command" and value.strip():
                # A deploy command runs unattended: it cannot be one the batch engine would hold
                # back for an interactive confirmation, nor one it refuses outright.
                level, reasons = assess_command(value)
                if level != "ok":
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"{where} 部署命令不可用：" + "；".join(reasons),
                    )
            cfg[key] = value.strip()
            continue
        norm = str(value).strip().lower()
        if norm not in rule["values"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"{where} ({step_type}) 配置 {key} 不支持取值: {value}；"
                    f"允许值: {', '.join(rule['values'])}"
                ),
            )
        cfg[key] = norm
    if step_type == "promote_image" and PROMOTION_SOURCE_ENVS.get(cfg["target_env"]) != cfg["source_env"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{where} 晋级路径不合法: {cfg['source_env']} -> {cfg['target_env']}；"
                "仅支持 dev -> preprod 或 preprod -> prod"
            ),
        )
    return cfg


def validate_and_normalize_stages(stages: Any) -> List[dict]:
    """Validate structured JSON stages/steps definition (no YAML)."""
    if not isinstance(stages, list) or len(stages) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="流水线 stages 必须为非空阶段数组",
        )
    normalized: List[dict] = []
    for s_idx, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] 必须为对象",
            )
        stage_name = str(stage.get("name") or f"阶段 {s_idx + 1}").strip()
        raw_steps = stage.get("steps")
        if not isinstance(raw_steps, list) or len(raw_steps) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] ({stage_name}) 必须包含至少一个步骤",
            )
        norm_steps: List[dict] = []
        for st_idx, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"stages[{s_idx}].steps[{st_idx}] 必须为对象",
                )
            step_type = str(step.get("step_type") or "").strip()
            if step_type not in STEP_CATALOG_MAP:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"不支持的积木步骤类型: {step_type}，允许值: {', '.join(sorted(STEP_CATALOG_MAP))}",
                )
            where = f"stages[{s_idx}].steps[{st_idx}]"
            step_name = str(step.get("step_name") or STEP_CATALOG_MAP[step_type]["label"]).strip()
            raw_cfg = step.get("config")
            if raw_cfg is not None and not isinstance(raw_cfg, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{where} 的 config 必须为对象",
                )
            cfg = _validate_step_config(step_type, raw_cfg or {}, where=where)
            norm_steps.append(
                {
                    "step_type": step_type,
                    "step_name": step_name,
                    "config": cfg,
                }
            )
        normalized.append({"name": stage_name, "steps": norm_steps})
    return normalized


def resolve_stages_from_input(
    *,
    template_key: Optional[str],
    stages: Optional[List[dict]],
) -> tuple[str, List[dict]]:
    tpl_key = (template_key or "").strip()
    if stages is not None:
        return tpl_key, validate_and_normalize_stages(stages)
    if tpl_key:
        tpl = BANK_TEMPLATES_MAP.get(tpl_key)
        if tpl is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"未知的银行流水线模板: {tpl_key}，可选: {', '.join(sorted(BANK_TEMPLATES_MAP))}",
            )
        # 模板与自定义 stages 走同一套校验：模板不可能绕过配置白名单。
        return tpl_key, validate_and_normalize_stages(deepcopy(tpl["stages"]))
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="创建流水线必须指定 template_key 或自定义 stages 结构",
    )


_safe_json_loads = safe_json_loads


def _stage_step_config_map(stages: List[dict]) -> Dict[tuple[int, int], dict]:
    mapping: Dict[tuple[int, int], dict] = {}
    for s_idx, stage in enumerate(stages):
        for st_idx, step in enumerate(stage.get("steps", [])):
            mapping[(s_idx, st_idx)] = step.get("config") or {}
    return mapping


def load_run_steps(db: Session, run_id: int) -> List[PipelineStepRun]:
    """Steps of a run in execution order."""
    return (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run_id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )


def _append_log(step: PipelineStepRun, line: str) -> None:
    step.logs = (step.logs + "\n" if step.logs else "") + line


def _finish_step(step: PipelineStepRun, step_status: str) -> None:
    step.status = step_status
    step.finished_at = utc_now()


def _fail_step(step: PipelineStepRun, error_line: str) -> None:
    _append_log(step, error_line)
    _finish_step(step, "failed")


def _fail_run(
    db: Session,
    *,
    run: PipelineRun,
    actor_name: str,
    app_id: int,
    step: Optional[PipelineStepRun],
    error_line: str,
) -> None:
    """Persist a failed run together with the step that caused it, and leave an audit trail.

    Everything the earlier steps did is kept: the record must show how far the run got, not just
    that it failed. The run executes in the background, so this audit is the caller-facing trace.
    """
    if step is not None and step.status != "failed":
        _fail_step(step, error_line)
    try:
        db.refresh(run)
    except Exception:  # noqa: BLE001 - the run row may not be persisted yet
        pass
    # A run the user cancelled stays cancelled; the failed step explains how it ended.
    if run.status == "running":
        run.status = "failed"
    run.finished_at = run.finished_at or utc_now()
    if run.status == "failed":
        notify_users(
            db,
            user_ids=[run.submitted_by],
            title=f"发布失败：{_app_code(db, app_id)} {run.version_ref}",
            content=f"流水线运行 #{run.id} 失败：{error_line}",
            link_path=run_link_path(run.id),
        )
    db.commit()
    record_audit(
        db,
        username=actor_name,
        module="PIPELINE",
        action="pipeline_run_failed",
        target=f"app:{app_id}/run:{run.id}",
        detail=f"step={step.step_name if step is not None else '-'}; {error_line}"[:1000],
        status="failed",
        app_id=app_id,
    )


def _execute_single_step(
    db: Session,
    *,
    run: PipelineRun,
    step: PipelineStepRun,
    step_config: dict,
    app_obj: Application,
    actor: User,
    ctx: dict,
) -> None:
    """Run one non-gate step through its executor and record exactly what happened, nothing more.

    Raises when the step fails (after recording it) so the engine can fail the run.
    """
    step.status = "running"
    step.actor_user_id = actor.id
    step.started_at = step.started_at or utc_now()
    # Commit before executing: the step is visibly in progress, and no write lock is held while
    # an executor runs, so a cancel can be recorded while the step is still going.
    db.commit()

    mode = run.execution_mode or "simulation"
    executor = get_executor(step.step_type, mode)
    if executor is None:
        # Nothing can run this step here. Say so and fail it; never invent a success.
        outcome = not_configured_outcome(step.step_type, mode)
    else:
        try:
            outcome = executor(db, run=run, step_config=step_config, app_obj=app_obj, actor=actor, ctx=ctx)
        except HTTPException as exc:
            _fail_step(step, f"[ERROR] {exc.detail}")
            raise
        except Exception as exc:  # noqa: BLE001
            _fail_step(step, f"[ERROR] {exc}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"流水线步骤 {step.step_name} 执行失败: {exc}",
            ) from exc

    step.logs = (step.logs + "\n" if step.logs else "") + outcome.logs
    step.output_json = json.dumps(outcome.output, ensure_ascii=False)
    if outcome.status != "succeeded":
        _finish_step(step, "failed")
        db.commit()
        raise HTTPException(
            status_code=outcome.failure_status,
            detail=outcome.failure_detail or outcome.logs.splitlines()[-1],
        )
    _finish_step(step, "succeeded")
    # One transaction per step: progress and logs are readable as the run goes along.
    db.commit()


def _advance_pipeline_steps(
    db: Session,
    *,
    run: PipelineRun,
    pipeline: VisualPipeline,
    app_obj: Application,
    actor: User,
    ctx: dict,
    lease_guard: Optional[PipelineLeaseGuard] = None,
) -> PipelineRun:
    """Execute the run's remaining steps until a gate, the end, a failure or a stop request."""
    stages = _safe_json_loads(pipeline.stages_json, [])
    cfg_map = _stage_step_config_map(stages)
    steps = load_run_steps(db, run.id)

    for step in steps:
        if lease_guard is not None and not lease_guard.is_valid:
            # Fencing: once ownership is lost, never execute another side effect.
            logger.warning("[PIPELINE] 租约已失效，当前 Worker 停止推进 run_id=%s", run.id)
            return run
        # Re-read what another session may have changed: a cancel while a step was executing.
        db.refresh(run)
        if run.status != "running":
            return run
        db.refresh(step)
        if step.status in {"succeeded", "skipped"}:
            continue

        if step.step_type == "qa_verify_and_freeze":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            existing_out = _safe_json_loads(step.output_json, {})
            if ctx.get("package_media") and "pending_package_media" not in existing_out:
                existing_out["pending_package_media"] = ctx["package_media"]
            step.output_json = json.dumps(manual_output(existing_out), ensure_ascii=False)
            _append_log(step, "[GATE] 等待测试角色 (QA) 执行文档二次比对、签核并冻结发布包（强制 SoD）")
            run.status = "waiting_qa"
            notify_users(
                db,
                user_ids=app_role_member_ids(db, run.app_id, "qa", exclude={run.submitted_by}),
                title=f"发布单待测试签核：{app_obj.code} {run.version_ref}",
                content=f"流水线运行 #{run.id} 已通过前置步骤，等待测试签核并冻结发布包",
                link_path=run_link_path(run.id),
            )
            db.commit()
            db.refresh(run)
            return run

        if step.step_type == "ops_approval":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            step.output_json = json.dumps(manual_output(_safe_json_loads(step.output_json, {})), ensure_ascii=False)
            _append_log(step, "[GATE] 等待运维角色 (Ops) 审批冻结发布包并触发生产部署（强制 SoD）")
            run.status = "waiting_approval"
            notify_users(
                db,
                user_ids=app_role_member_ids(
                    db, run.app_id, "ops", exclude={run.submitted_by, run.qa_signed_by}
                ),
                title=f"发布单待运维审批：{app_obj.code} {run.version_ref}",
                content=f"流水线运行 #{run.id} 已完成测试签核并冻结发布包，等待运维审批后执行生产部署",
                link_path=run_link_path(run.id),
            )
            db.commit()
            db.refresh(run)
            return run

        if lease_guard is not None and not lease_guard.is_valid:
            logger.warning("[PIPELINE] 租约在步骤执行前失效，当前 Worker 停止推进 run_id=%s", run.id)
            return run
        step_cfg = cfg_map.get((step.stage_index, step.step_index), {})
        try:
            _execute_single_step(
                db,
                run=run,
                step=step,
                step_config=step_cfg,
                app_obj=app_obj,
                actor=actor,
                ctx=ctx,
            )
        except HTTPException as exc:
            _fail_run(
                db, run=run, actor_name=actor.username, app_id=run.app_id, step=step, error_line=f"[ERROR] {exc.detail}"
            )
            raise
        except Exception as exc:  # noqa: BLE001
            _fail_run(db, run=run, actor_name=actor.username, app_id=run.app_id, step=step, error_line=f"[ERROR] {exc}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"流水线步骤 {step.step_name} 执行失败: {exc}",
            ) from exc

    db.refresh(run)
    if lease_guard is not None and not lease_guard.is_valid:
        logger.warning("[PIPELINE] 租约在终态提交前失效，由新 owner 接管 run_id=%s", run.id)
        return run
    if run.status != "running":
        # Stopped after its last step finished; the recorded state stands.
        return run
    run.status = "succeeded"
    run.finished_at = utc_now()
    notify_users(
        db,
        user_ids=[run.submitted_by],
        title=f"发布完成：{app_obj.code} {run.version_ref}",
        content=f"流水线运行 #{run.id} 已成功完成，可在运行详情查看步骤结果与发布包",
        link_path=run_link_path(run.id),
    )
    db.commit()
    db.refresh(run)
    return run


# ---- SoD Enforcement (Review Focus #2) -------------------------------------------------------

def enforce_sod_for_qa(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人绝对不可兼任测试签核人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行测试签核（即使拥有全局 admin 或多角色权限）",
        )


def enforce_sod_for_ops(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人与测试签核人均不可兼任生产审批发布人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行生产审批发布（即使拥有全局 admin 或多角色权限）",
        )
    if run.qa_signed_by is not None and actor.id == run.qa_signed_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：测试签核人不可对同一发布单执行生产审批发布（即使拥有全局 admin 或多角色权限）",
        )


# ---- Public Service Functions ----------------------------------------------------------------

def create_pipeline_run(
    db: Session,
    *,
    pipeline: VisualPipeline,
    version_ref: str,
    change_summary: str,
    change_doc: str,
    actor: User,
    image_tag: Optional[str] = None,
    git_commit: Optional[str] = None,
    package_media: Optional[List[dict]] = None,
    preprod_image_id: Optional[int] = None,
) -> tuple[PipelineRun, dict]:
    """Put a new run and its step rows on record. Nothing is executed here.

    A pipeline that neither builds nor promotes an image must be given one that already exists in
    preprod (built outside the pipeline); the QA gate then verifies and freezes that artifact.
    """
    ver_norm = (version_ref or "").strip()
    if not ver_norm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="version_ref 不能为空")

    app_obj = db.query(Application).filter(Application.id == pipeline.app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    stages = _safe_json_loads(pipeline.stages_json, [])
    if not stages:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="流水线未配置任何执行阶段")

    step_types = {step.get("step_type") for stage in stages for step in stage.get("steps", [])}
    produces_image = bool(step_types & IMAGE_PRODUCING_STEP_TYPES)
    attached_image: Optional[ImageRecord] = None
    if preprod_image_id is not None:
        if produces_image:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="该流水线会自行构建或晋级镜像，运行以它自己的镜像为准，触发时不可指定 preprod_image_id",
            )
        attached_image = db.query(ImageRecord).filter(
            ImageRecord.id == preprod_image_id,
            ImageRecord.app_id == pipeline.app_id,
            ImageRecord.env == "preprod",
        ).first()
        if attached_image is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="preprod_image_id 必须是本应用已登记在准生产 (preprod) 的镜像记录",
            )
    elif not produces_image and (pipeline.execution_mode or "simulation") == "live":
        # A real deployment has nothing to deploy otherwise; refuse now instead of at the gate.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该流水线没有构建或晋级镜像的步骤，触发真实执行时必须指定 preprod_image_id",
        )

    now = utc_now()
    run = PipelineRun(
        pipeline_id=pipeline.id,
        app_id=pipeline.app_id,
        version_ref=ver_norm,
        change_summary=(change_summary or "").strip(),
        change_doc=change_doc or "",
        status="running",
        execution_mode=pipeline.execution_mode or "simulation",
        submitted_by=actor.id,
        started_at=now,
        preprod_image_id=attached_image.id if attached_image else None,
    )
    db.add(run)
    db.flush()

    for s_idx, stage in enumerate(stages):
        for st_idx, step_def in enumerate(stage.get("steps", [])):
            step_run = PipelineStepRun(
                run_id=run.id,
                stage_index=s_idx,
                step_index=st_idx,
                step_type=step_def["step_type"],
                step_name=step_def["step_name"],
                status="pending",
                logs="",
                output_json="{}",
            )
            db.add(step_run)
    db.flush()

    ctx = {
        "app_code": app_obj.code,
        "image_name": attached_image.image_name if attached_image else app_obj.code,
        "image_tag": (image_tag or ver_norm).strip(),
        "git_commit": (
            git_commit
            or (attached_image.git_commit if attached_image else None)
            or f"sim-{run.id:04d}"
        ).strip(),
        "image_digest": attached_image.image_digest if attached_image else "",
        "package_media": package_media or [],
    }
    # Nothing has executed yet: the run is on record as ``running`` and the caller hands it to
    # the background executor with ``dispatch_pipeline_run(run.id, actor.id, ctx)``.
    db.commit()
    db.refresh(run)
    return run, ctx


def qa_signoff_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
    change_doc_override: Optional[str] = None,
    package_media_override: Optional[List[dict]] = None,
) -> tuple[PipelineRun, dict]:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_qa(run, actor)

    if run.status != "waiting_qa":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待测试签核 (waiting_qa) 阶段",
        )
    if run.preprod_image_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="发布单缺少准生产 (preprod) 镜像记录，无法执行测试签核与冻结",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = load_run_steps(db, run.id)
    qa_step = next((s for s in steps if s.step_type == "qa_verify_and_freeze" and s.status == "waiting"), None)
    if qa_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待签核的测试门禁步骤")

    ctx = build_runtime_context(run, app_obj, steps)
    effective_doc = change_doc_override if change_doc_override is not None else (run.change_doc or "")
    effective_media = (
        package_media_override
        if package_media_override is not None
        else ctx.get("package_media")
    )

    # 1. Execute QA secondary diff directly against platform variables & CMDB assets
    diff_report = run_qa_secondary_diff(
        db,
        app_id=run.app_id,
        change_doc=effective_doc,
        version_ref=run.version_ref,
        target_env="preprod",
    )
    if diff_report["verdict"] == "BLOCK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="测试文档二次比对结论为 BLOCK（存在参数不一致、缺失或冲突），请修正后再签核",
        )

    # 2. Freeze immutable ReleaseBundle with 3 mandatory sections
    bundle = freeze_release_bundle(
        db,
        app_id=run.app_id,
        version_ref=run.version_ref,
        image_record_id=run.preprod_image_id,
        change_summary=run.change_summary or "",
        change_doc=effective_doc,
        qa_user=actor,
        package_media=effective_media,
    )

    run.bundle_id = bundle.id
    run.qa_signed_by = actor.id
    qa_step.status = "succeeded"
    qa_step.actor_user_id = actor.id
    qa_step.finished_at = utc_now()
    qa_step.logs = (
        (qa_step.logs + "\n" if qa_step.logs else "")
        + f"[QA-SIGNOFF] 测试人 {actor.username} 签核通过，二次比对结论={diff_report['verdict']}\n"
        + f"[QA-SIGNOFF] 已冻结发布包 bundle_id={bundle.id}, bundle_sha256={bundle.bundle_sha256}\n"
        + (f"[QA-SIGNOFF] 签核备注：{comment.strip()}" if comment and comment.strip() else "")
    ).strip()
    qa_step.output_json = json.dumps(
        manual_output(
            {
                "bundle_id": bundle.id,
                "bundle_sha256": bundle.bundle_sha256,
                "qa_diff_verdict": diff_report["verdict"],
                "qa_signed_by": actor.username,
                "comment": (comment or "").strip(),
            }
        ),
        ensure_ascii=False,
    )

    # The gate is done; the rest of the run executes in the background.
    run.status = "running"
    db.commit()
    db.refresh(run)
    return run, ctx


def ops_approve_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
) -> tuple[PipelineRun, dict]:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_ops(run, actor)

    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待运维审批 (waiting_approval) 阶段",
        )
    if run.bundle_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="缺少经测试签核的冻结发布包，禁止运维审批与生产发布",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = load_run_steps(db, run.id)
    ops_step = next((s for s in steps if s.step_type == "ops_approval" and s.status == "waiting"), None)
    if ops_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待审批的运维门禁步骤")

    ctx = build_runtime_context(run, app_obj, steps)
    run.ops_approved_by = actor.id
    ops_step.status = "succeeded"
    ops_step.actor_user_id = actor.id
    ops_step.finished_at = utc_now()
    ops_step.logs = (
        (ops_step.logs + "\n" if ops_step.logs else "")
        + f"[OPS-APPROVE] 运维人 {actor.username} 审批通过（SoD 三权分立校验通过），开始执行生产晋级与部署"
        + (f"\n[OPS-APPROVE] 审批意见：{comment.strip()}" if comment and comment.strip() else "")
    )
    ops_step.output_json = json.dumps(
        manual_output(
            {
                "ops_approved_by": actor.username,
                "bundle_id": run.bundle_id,
                "comment": (comment or "").strip(),
            }
        ),
        ensure_ascii=False,
    )

    # Production promotion and deployment execute in the background.
    run.status = "running"
    db.commit()
    db.refresh(run)
    return run, ctx


def abandon_pipeline_run(db: Session, *, run: PipelineRun, actor_name: str, reason: str) -> None:
    """Fail a run that is on record as ``running`` but could not be handed to the executor."""
    if run.status != "running":
        return
    _fail_run(db, run=run, actor_name=actor_name, app_id=run.app_id, step=None, error_line=f"[ERROR] {reason}")


def _skip_unfinished_steps(steps: List[PipelineStepRun], now) -> None:
    for st in steps:
        if st.status in UNFINISHED_STEP_STATUSES:
            st.status = "skipped"
            st.finished_at = now


def rollback_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    reason: str = "",
) -> PipelineRun:
    if run.status == "rolled_back":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该发布单已处于回滚 (rolled_back) 状态",
        )
    now = utc_now()
    run.status = "rolled_back"
    run.finished_at = now

    # Mark any pending/waiting steps as skipped and annotate rollback log on last active step
    steps = load_run_steps(db, run.id)
    _skip_unfinished_steps(steps, now)
    if steps:
        tail = steps[-1]
        tail.logs = (
            (tail.logs + "\n" if tail.logs else "")
            + f"[ROLLBACK] 运维 {actor.username} 执行回滚，原因：{(reason or '人工触发应急回滚').strip()}"
        )
    db.commit()
    db.refresh(run)
    return run


def cancel_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    reason: str = "",
) -> PipelineRun:
    """Stop a run that is still executing.

    Steps that have not started are skipped. A step in flight is left to finish on its host
    (its effect cannot be undone from here); the run stops after it.
    """
    if run.status != "running":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"当前发布单状态为 {run.status}，仅进行中 (running) 的发布单可取消",
        )
    now = utc_now()
    run.status = "cancelled"
    run.finished_at = now

    steps = load_run_steps(db, run.id)
    step_in_flight = any(st.status == "running" for st in steps)
    for st in steps:
        if st.status in {"pending", "waiting"}:
            st.status = "skipped"
            st.finished_at = now
    # Note the cancel on a step nobody else is writing to: the engine appends to the step in flight.
    note = f"[CANCEL] {actor.username} 取消运行，原因：{(reason or '').strip() or '未填写'}"
    if step_in_flight:
        note += "；正在执行的步骤结束后停止，其后步骤不再执行"
    target = next((st for st in reversed(steps) if st.status != "running"), None)
    if target is not None:
        _append_log(target, note)
    notify_users(
        db,
        user_ids=[run.submitted_by],
        title=f"发布已取消：{_app_code(db, run.app_id)} {run.version_ref}",
        content=f"{actor.username} 取消了流水线运行 #{run.id}，原因：{(reason or '').strip() or '未填写'}",
        link_path=run_link_path(run.id),
    )
    db.commit()
    db.refresh(run)
    return run


# ---- Serialization Helpers -------------------------------------------------------------------

def serialize_pipeline(pipeline: VisualPipeline, app_obj: Optional[Application] = None) -> dict:
    return {
        "id": pipeline.id,
        "app_id": pipeline.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "name": pipeline.name,
        "description": pipeline.description or "",
        "template_key": pipeline.template_key or "",
        "stages": _safe_json_loads(pipeline.stages_json, []),
        "execution_mode": pipeline.execution_mode or "simulation",
        "created_by": pipeline.created_by or "",
        "created_at": utc_iso_z(pipeline.created_at),
        "updated_at": utc_iso_z(pipeline.updated_at),
    }


def mask_prod_targets(output: dict) -> dict:
    """Hide which production hosts a deployment step touched; needs prod access to see them."""
    masked = dict(output)
    if "target_servers" in masked:
        masked["target_servers"] = []
        masked["target_servers_restricted"] = True
    if isinstance(masked.get("batches"), list):
        batches = []
        for batch in masked["batches"]:
            if not isinstance(batch, dict) or "hosts" not in batch:
                batches.append(batch)
                continue
            item = dict(batch)
            item["hosts"] = []
            item["hosts_restricted"] = True
            health = item.get("health_check")
            if isinstance(health, dict) and health.get("failed_hosts"):
                health = dict(health)
                health["failed_hosts"] = []
                item["health_check"] = health
            batches.append(item)
        masked["batches"] = batches
    return masked


def serialize_step_run(
    step: PipelineStepRun, user_map: Optional[Dict[int, str]] = None, *, mask_targets: bool = False
) -> dict:
    output = _safe_json_loads(step.output_json, {})
    if not isinstance(output, dict):
        output = {}
    if mask_targets:
        output = mask_prod_targets(output)
    executor = str(output.get("executor") or "")
    return {
        "id": step.id,
        "run_id": step.run_id,
        "stage_index": step.stage_index,
        "step_index": step.step_index,
        "step_type": step.step_type,
        "step_name": step.step_name,
        "status": step.status,
        "logs": step.logs or "",
        "output": output,
        # How the step was carried out: simulation | live | manual | not_configured ("" = never ran).
        "simulated": bool(output.get("simulated")) or executor == EXECUTOR_SIMULATION,
        "executor": executor,
        "actor_user_id": step.actor_user_id,
        "actor_username": (user_map or {}).get(step.actor_user_id, "") if step.actor_user_id else "",
        "started_at": utc_iso_z(step.started_at),
        "finished_at": utc_iso_z(step.finished_at),
    }


def _was_interrupted(steps: List[PipelineStepRun]) -> bool:
    """A run stopped by a process restart; the flag sits on the step that was executing."""
    for st in steps:
        out = _safe_json_loads(st.output_json, {})
        if isinstance(out, dict) and out.get("interrupted"):
            return True
    return False


def serialize_pipeline_run(
    db: Session,
    run: PipelineRun,
    *,
    include_steps: bool = True,
    include_bundle: bool = True,
    allowed_actions: Optional[List[str]] = None,
    bundle_visible: bool = True,
    prod_targets_visible: bool = True,
) -> dict:
    """Serialize a run.

    ``allowed_actions`` and the two visibility flags are decided by the API layer, which knows the
    caller: without preprod access the frozen bundle is withheld (``bundle_restricted``), without
    prod access the production hosts of a deployment step are withheld.
    """
    user_ids = {uid for uid in (run.submitted_by, run.qa_signed_by, run.ops_approved_by) if uid is not None}
    steps: List[PipelineStepRun] = []
    if include_steps:
        steps = load_run_steps(db, run.id)
        for st in steps:
            if st.actor_user_id is not None:
                user_ids.add(st.actor_user_id)
    interrupted = _was_interrupted(steps or load_run_steps(db, run.id)) if (include_steps or run.status == "failed") else False

    user_map: Dict[int, str] = {}
    if user_ids:
        for u in db.query(User).filter(User.id.in_(list(user_ids))).all():
            user_map[u.id] = u.username

    bundle_payload = None
    if include_bundle and run.bundle_id is not None and bundle_visible:
        bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == run.bundle_id).first()
        if bundle is not None:
            bundle_payload = serialize_release_bundle(bundle)
    bundle_restricted = run.bundle_id is not None and not bundle_visible

    redacted_doc = redact_change_doc(db, run.app_id, run.change_doc or "")
    redacted_summary = _redact_secrets_in_text(db, run.app_id, run.change_summary or "")

    result = {
        "id": run.id,
        "pipeline_id": run.pipeline_id,
        "app_id": run.app_id,
        "version_ref": run.version_ref,
        "change_summary": redacted_summary,
        "change_doc": redacted_doc,
        "status": run.status,
        "execution_mode": run.execution_mode or "simulation",
        "interrupted": interrupted,
        "allowed_actions": list(allowed_actions or []),
        "submitted_by": run.submitted_by,
        "submitted_by_username": user_map.get(run.submitted_by, "") if run.submitted_by else "",
        "qa_signed_by": run.qa_signed_by,
        "qa_signed_by_username": user_map.get(run.qa_signed_by, "") if run.qa_signed_by else "",
        "ops_approved_by": run.ops_approved_by,
        "ops_approved_by_username": user_map.get(run.ops_approved_by, "") if run.ops_approved_by else "",
        "dev_image_id": run.dev_image_id,
        "preprod_image_id": run.preprod_image_id,
        "prod_image_id": run.prod_image_id,
        "bundle_id": run.bundle_id,
        "bundle_restricted": bundle_restricted,
        "announcement_id": run.announcement_id,
        "started_at": utc_iso_z(run.started_at),
        "finished_at": utc_iso_z(run.finished_at),
    }
    if include_steps:
        result["steps"] = [
            serialize_step_run(s, user_map, mask_targets=not prod_targets_visible) for s in steps
        ]
    if include_bundle:
        result["release_bundle"] = bundle_payload
    return result
