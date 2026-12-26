"""Dedicated telemetry/alert scheduler process with Redis leader election.

Run one or more replicas:
    OPS_RUN_COLLECTOR=true python -m backend.scheduler

Every replica keeps its process/heartbeat probe fresh, but only the holder of the Redis leader
lease runs collection, alert evaluation, retention and other periodic maintenance. Standby
replicas keep trying to acquire the lease; when the leader dies its lease TTL expires and one
standby takes over. Without ``OPS_REDIS_URL`` a process-local lease is used and a warning is
logged: that degraded mode is safe for a single scheduler process only.
"""
import asyncio
import json
import logging
import os
import secrets
import signal
import socket
import threading
import time
from typing import Callable, Optional

from backend.core.config import settings
from backend.core.database import init_db
from backend.core.leases import Lease, LeaseManager
from backend.services.syslog_service import start_syslog_receiver

logger = logging.getLogger("aether.scheduler")


class SchedulerLeaderElector:
    """Lease-based leader election for scheduler replicas.

    Redis: ``SET NX PX`` acquire plus Lua compare-and-renew/release from :class:`LeaseManager`.
    The local validity deadline is enforced before every monitoring tick, so a leader that
    missed its renew (event-loop stall, Redis partition, process freeze) stops acting before
    another replica can take over. With Redis configured but unavailable the elector refuses
    a process-local lease (fail closed) instead of risking two active collectors.
    """

    def __init__(
        self,
        *,
        manager: Optional[LeaseManager] = None,
        name: Optional[str] = None,
        owner: Optional[str] = None,
        ttl_seconds: Optional[int] = None,
        renew_interval_seconds: Optional[float] = None,
        require_redis: Optional[bool] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        configured_ttl = settings.SCHEDULER_LEADER_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        self.ttl_seconds = max(1, int(configured_ttl))
        configured_renew = (
            settings.SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS
            if renew_interval_seconds is None
            else renew_interval_seconds
        )
        # Always renew well inside the TTL even if an operator sets a larger interval.
        self.renew_interval_seconds = max(0.05, min(float(configured_renew), self.ttl_seconds / 3.0))
        self.name = name or settings.SCHEDULER_LEADER_NAME
        self._clock = clock or time.time
        if manager is None:
            manager = LeaseManager(
                namespace=settings.SCHEDULER_LEADER_NAMESPACE,
                owner=owner or f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}",
            )
        self.manager = manager
        self.owner = manager.owner
        # A configured Redis URL makes the shared lock mandatory. A local SQLite/single-process
        # deployment (REDIS_URL empty) keeps the explicit in-process fallback.
        self.require_redis = bool(settings.REDIS_URL) if require_redis is None else bool(require_redis)
        self._lock = threading.RLock()
        self._lease: Optional[Lease] = None
        self._valid_until = 0.0
        self._standby_logged = False
        self._degraded_logged = False
        self._redis_required_logged = False

    @property
    def has_lease(self) -> bool:
        with self._lock:
            return self._lease is not None

    @property
    def is_leader(self) -> bool:
        with self._lock:
            return self._lease is not None and float(self._clock()) < self._valid_until

    def _lose(self, reason: str) -> None:
        had_lease = self._lease is not None
        self._lease = None
        self._valid_until = 0.0
        if had_lease:
            logger.warning("[SCHEDULER] 失去 leader 租约 owner=%s：%s；停止采集/告警并转为热备", self.owner, reason)

    def try_acquire(self) -> bool:
        """Become leader if the lease is free; otherwise remain (or return to) hot standby."""
        with self._lock:
            if self._lease is not None:
                if self.is_leader:
                    return True
                self._lose("本地租约已到期")
            lease = self.manager.acquire(self.name, owner=self.owner, ttl_seconds=self.ttl_seconds)
            if lease is None:
                if not self._standby_logged:
                    logger.info(
                        "[SCHEDULER] 未获得 leader 租约，本副本处于热备（等待持有者失活或释放） owner=%s",
                        self.owner,
                    )
                    self._standby_logged = True
                return False
            if self.require_redis and lease.backend != "redis":
                if not self._redis_required_logged:
                    logger.error(
                        "[SCHEDULER] 已配置 OPS_REDIS_URL 但 Redis 选主不可用，本副本保持备用；"
                        "禁止用进程内锁冒充分布式 leader owner=%s",
                        self.owner,
                    )
                    self._redis_required_logged = True
                try:
                    self.manager.release(self.name, owner=self.owner, fencing_token=lease.fencing_token)
                except Exception:  # noqa: BLE001 - TTL/local cleanup is best effort
                    pass
                return False
            self._lease = lease
            self._valid_until = float(self._clock()) + self.ttl_seconds
            self._standby_logged = False
            self._redis_required_logged = False
            if lease.backend == "memory":
                if not self._degraded_logged:
                    logger.warning(
                        "[SCHEDULER] 未配置 OPS_REDIS_URL：选主降级为进程内租约，仅单进程部署安全；"
                        "多副本部署必须配置共享 Redis"
                    )
                    self._degraded_logged = True
            else:
                logger.info(
                    "[SCHEDULER] 获得分布式 leader 租约 owner=%s ttl=%ss renew=%ss",
                    self.owner,
                    self.ttl_seconds,
                    self.renew_interval_seconds,
                )
            return True

    def renew(self) -> bool:
        """Extend the lease we hold; on failure step down immediately."""
        with self._lock:
            lease = self._lease
            if lease is None:
                return False
            now = float(self._clock())
            if now >= self._valid_until:
                self._lose("本地租约已到期，等待重新选主")
                return False
            try:
                renewed = self.manager.renew(
                    self.name,
                    owner=self.owner,
                    fencing_token=lease.fencing_token,
                    ttl_seconds=self.ttl_seconds,
                )
            except Exception:  # noqa: BLE001 - unexpected client failure is still loss of proof
                logger.exception("[SCHEDULER] leader 租约续期异常 owner=%s", self.owner)
                renewed = False
            if not renewed:
                self._lose("续租失败（租约可能已被接管或 Redis 不可用）")
                return False
            self._valid_until = now + self.ttl_seconds
            return True

    def release(self) -> None:
        """Voluntary handoff on graceful shutdown."""
        with self._lock:
            lease = self._lease
            self._lease = None
            self._valid_until = 0.0
            if lease is None:
                return
            try:
                self.manager.release(self.name, owner=self.owner, fencing_token=lease.fencing_token)
            except Exception:  # noqa: BLE001 - TTL still reclaims after shutdown
                logger.exception("[SCHEDULER] 释放 leader 租约失败 owner=%s", self.owner)
            else:
                logger.info("[SCHEDULER] 已主动释放 leader 租约 owner=%s，热备副本可接管", self.owner)


def build_scheduler_leader_elector() -> SchedulerLeaderElector:
    return SchedulerLeaderElector(require_redis=bool(settings.REDIS_URL))


async def _run() -> None:
    loop = asyncio.get_running_loop()
    heartbeat_file = os.getenv(
        "OPS_SCHEDULER_HEARTBEAT_FILE", str(settings.UPLOAD_DIR / "scheduler_health.json")
    )
    leader = build_scheduler_leader_elector()
    last_ldap_sync = 0.0
    # Run the new maintenance jobs shortly after startup (at most 60s, or one full
    # interval when shorter), then on their configured cadence. They must not delay
    # the first heartbeat/monitor iteration of an existing scheduler.
    _startup = time.monotonic()
    _selfcheck_interval = max(1, int(settings.PLATFORM_SELFCHECK_INTERVAL_SECONDS))
    _expiry_interval = max(1, int(settings.SECRET_EXPIRY_SCAN_INTERVAL_SECONDS))
    last_platform_selfcheck = _startup - _selfcheck_interval + min(_selfcheck_interval, 60)
    last_secret_expiry_scan = _startup - _expiry_interval + min(_expiry_interval, 60)
    heartbeat_state = {"last_attempt_at": None, "last_success_at": None, "consecutive_failures": 0}

    def _touch_heartbeat(*, success: bool = True) -> None:
        try:
            from pathlib import Path

            now = int(time.time())
            heartbeat_state["last_attempt_at"] = now
            if success:
                heartbeat_state["last_success_at"] = now
                heartbeat_state["consecutive_failures"] = 0
            else:
                heartbeat_state["consecutive_failures"] += 1
            target = Path(heartbeat_file)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
            temporary.write_text(json.dumps(heartbeat_state), encoding="utf-8")
            os.replace(temporary, target)
        except OSError:
            logger.exception("scheduler heartbeat write failed")

    async def _monitor_with_heartbeat() -> None:
        nonlocal last_ldap_sync, last_platform_selfcheck, last_secret_expiry_scan
        tick = 0
        standby_poll = max(
            0.1,
            min(float(settings.COLLECT_INTERVAL_SECONDS), float(leader.renew_interval_seconds)),
        )
        while True:
            try:
                if not leader.is_leader:
                    acquired = await asyncio.to_thread(leader.try_acquire)
                    if not acquired or not leader.is_leader:
                        # Standby replicas stay alive and healthy; they simply do no work.
                        _touch_heartbeat()
                        await asyncio.sleep(standby_poll)
                        continue

                from backend.services.log_service import broadcast_log_events
                from backend.services.monitor_service import _run_monitor_iteration

                payload = await asyncio.to_thread(_run_monitor_iteration, tick)
                if not leader.is_leader:
                    # Ownership was lost while the iteration was running: do not fan out or
                    # start any follow-up maintenance with a stale fencing token.
                    _touch_heartbeat()
                    await asyncio.sleep(standby_poll)
                    continue

                # JIT privilege grants are time-boxed independently of API traffic.
                from backend.services.privilege_grants import expire_privilege_grants

                reclaimed = await asyncio.to_thread(expire_privilege_grants)
                if reclaimed:
                    logger.info("自动回收到期 JIT 授权 %s 条", reclaimed)
                from backend.services.visual_pipeline_service import recover_expired_pipeline_runs

                taken_over = await asyncio.to_thread(recover_expired_pipeline_runs)
                if taken_over:
                    logger.info("接管失活流水线运行 %s 条", taken_over)
                from backend.obs_collab.escalation import evaluate_alert_escalations

                escalations = await asyncio.to_thread(evaluate_alert_escalations)
                if escalations.get("new"):
                    logger.info("告警超时自动升级通知 %s 条", escalations["new"])
                # Platform self-monitoring is leader-only like every other
                # maintenance job. The JSON snapshot it writes is what /metrics and
                # platform_alerts channels consume across processes.
                selfcheck_interval = max(1, int(settings.PLATFORM_SELFCHECK_INTERVAL_SECONDS))
                if (
                    leader.is_leader
                    and (time.monotonic() - last_platform_selfcheck) >= selfcheck_interval
                ):
                    from backend.services.platform_selfcheck import run_platform_selfcheck

                    report = await asyncio.to_thread(run_platform_selfcheck, lease_ok=leader.is_leader)
                    last_platform_selfcheck = time.monotonic()
                    if not report.get("ok"):
                        failed = [
                            name
                            for name, result in report.get("probes", {}).items()
                            if result.get("status") == "failed"
                        ]
                        logger.warning("[SELFCHECK] 平台自检异常 probes=%s", ",".join(failed) or "unknown")
                    else:
                        logger.info("[SELFCHECK] 平台自检通过 checked_at=%s", report.get("checked_at"))
                # Expiry ledger scan runs only under the same valid leader lease.
                expiry_interval = max(1, int(settings.SECRET_EXPIRY_SCAN_INTERVAL_SECONDS))
                if (
                    leader.is_leader
                    and (time.monotonic() - last_secret_expiry_scan) >= expiry_interval
                ):
                    from backend.secrets_center.expiry_scan import run_secret_expiry_scan

                    expiry_stats = await asyncio.to_thread(run_secret_expiry_scan)
                    last_secret_expiry_scan = time.monotonic()
                    if expiry_stats.get("alerts_created") or expiry_stats.get("newly_expired"):
                        logger.info(
                            "[SECRETS] 到期扫描新建告警 %s 条、新过期 %s 条",
                            expiry_stats.get("alerts_created", 0),
                            expiry_stats.get("newly_expired", 0),
                        )
                    if expiry_stats.get("audit_error"):
                        logger.error("[SECRETS] 到期扫描审计写入失败：%s", expiry_stats["audit_error"])
                ldap_interval = max(0, int(settings.LDAP_SYNC_INTERVAL_SECONDS))
                if settings.LDAP_ENABLED and ldap_interval and (time.monotonic() - last_ldap_sync) >= ldap_interval:
                    from backend.services.directory_sync import DirectorySyncService, DirectorySyncUnavailable

                    try:
                        directory_report = await asyncio.to_thread(
                            DirectorySyncService(actor="system:ldap-sync").sync
                        )
                        logger.info(
                            "LDAP 目录同步完成：seen=%s disabled=%s updated=%s",
                            directory_report["seen"],
                            directory_report["disabled"],
                            directory_report["updated"],
                        )
                    except DirectorySyncUnavailable as exc:
                        logger.warning("LDAP 目录同步未配置/不可用：%s", exc)
                    last_ldap_sync = time.monotonic()
                tick += 1
                if payload is not None and leader.is_leader:
                    await broadcast_log_events([payload])
                _touch_heartbeat()
                # D-88/D-89: notification retries/digests and workflow timeout/outbox
                # maintenance run after the original monitor heartbeat is written.
                # They stay strictly inside the valid leader lease; a maintenance
                # failure is caught below and marks a failed attempt without letting
                # a standby execute. Keeping the heartbeat before these hooks also
                # preserves the original scheduler cancellation contract.
                if leader.is_leader:
                    from backend.notification_center.runtime import run_notification_cycle

                    notification_stats = await asyncio.to_thread(run_notification_cycle)
                    if any(
                        notification_stats.get(key)
                        for key in (
                            "digests_generated",
                            "digests_attempted",
                            "deliveries_attempted",
                        )
                    ):
                        logger.info(
                            "[NOTIFICATIONS] 摘要生成 %s 条、摘要尝试 %s 条、投递尝试 %s 条、失败 %s 条",
                            notification_stats.get("digests_generated", 0),
                            notification_stats.get("digests_attempted", 0),
                            notification_stats.get("deliveries_attempted", 0),
                            notification_stats.get("digest_failures", 0)
                            + notification_stats.get("deliveries_failed", 0),
                        )
                    from backend.workflow.maintenance import run_workflow_maintenance

                    await asyncio.to_thread(run_workflow_maintenance)
            except asyncio.CancelledError:
                break
            except Exception:
                _touch_heartbeat(success=False)
                logger.exception("monitor loop iteration failed")
            await asyncio.sleep(settings.COLLECT_INTERVAL_SECONDS)

    async def _renew_leadership() -> None:
        # Runs as an independent coroutine so a slow monitor iteration does not let the lease
        # expire; asyncio.to_thread keeps the blocking Redis round-trip off the event loop.
        while True:
            await asyncio.sleep(leader.renew_interval_seconds)
            if leader.has_lease:
                try:
                    await asyncio.to_thread(leader.renew)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("[SCHEDULER] leader 续租任务异常 owner=%s", leader.owner)

    monitor_task = asyncio.create_task(_monitor_with_heartbeat())
    renew_task = asyncio.create_task(_renew_leadership())
    receiver = None
    if settings.SYSLOG_ENABLED:
        receiver = await start_syslog_receiver()

    # docker stop sends SIGTERM to PID 1. Turning it into task cancellation lets
    # the syslog receiver finish its in-flight flush and close its sockets.
    def _request_stop() -> None:
        monitor_task.cancel()
        renew_task.cancel()

    sigterm_installed = False
    if os.name == "posix":
        try:
            loop.add_signal_handler(signal.SIGTERM, _request_stop)
            sigterm_installed = True
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    try:
        await asyncio.gather(monitor_task, renew_task)
    except asyncio.CancelledError:
        logger.info("收到停止信号，正在优雅退出")
    finally:
        if sigterm_installed:
            try:
                loop.remove_signal_handler(signal.SIGTERM)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
        for task in (monitor_task, renew_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(monitor_task, renew_task, return_exceptions=True)
        await asyncio.to_thread(leader.release)
        if receiver is not None:
            await receiver.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # scheduler 是独立进程，同样不得带默认 OPS_SECRET_KEY 运行（会让已存 SSH 凭据可解密）。
    fatal_security_error = settings.fatal_security_error()
    if fatal_security_error:
        logger.error("[SECURITY] %s", fatal_security_error)
        raise SystemExit(1)
    if not settings.RUN_COLLECTOR:
        logger.warning("OPS_RUN_COLLECTOR=false：scheduler 未启用，退出")
        return
    init_db()
    logger.info(
        "AETHER-OPS scheduler started (interval=%ss, syslog=%s, leader_ttl=%ss, leader_renew=%ss)",
        settings.COLLECT_INTERVAL_SECONDS,
        "enabled" if settings.SYSLOG_ENABLED else "disabled",
        settings.SCHEDULER_LEADER_TTL_SECONDS,
        settings.SCHEDULER_LEADER_RENEW_INTERVAL_SECONDS,
    )
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        logger.info("scheduler stopped")


if __name__ == "__main__":
    main()
