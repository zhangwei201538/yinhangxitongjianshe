"""Dedicated telemetry/alert scheduler process.

Run exactly one instance:
    OPS_RUN_COLLECTOR=true python -m backend.scheduler

API processes start with OPS_RUN_COLLECTOR=false (default), so scaling the API to multiple
workers/replicas never duplicates metric collection or alert evaluation.
"""
import asyncio
import logging
import os
import signal
import time

from backend.core.config import settings
from backend.core.database import init_db
from backend.services.syslog_service import start_syslog_receiver


async def _run() -> None:
    loop = asyncio.get_running_loop()
    heartbeat_file = os.getenv("OPS_SCHEDULER_HEARTBEAT_FILE", "/tmp/aether-scheduler-heartbeat")

    def _touch_heartbeat() -> None:
        try:
            from pathlib import Path

            Path(heartbeat_file).write_text(str(int(time.time())), encoding="utf-8")
        except OSError:
            logging.getLogger("aether.scheduler").exception("scheduler heartbeat write failed")

    async def _monitor_with_heartbeat() -> None:
        nonlocal last_ldap_sync
        tick = 0
        while True:
            try:
                from backend.services.log_service import broadcast_log_events
                from backend.services.monitor_service import _run_monitor_iteration

                payload = await asyncio.to_thread(_run_monitor_iteration, tick)
                # JIT privilege grants are time-boxed independently of API traffic.
                from backend.services.privilege_grants import expire_privilege_grants

                reclaimed = await asyncio.to_thread(expire_privilege_grants)
                if reclaimed:
                    logging.getLogger("aether.scheduler").info("自动回收到期 JIT 授权 %s 条", reclaimed)
                from backend.services.visual_pipeline_service import recover_expired_pipeline_runs

                taken_over = await asyncio.to_thread(recover_expired_pipeline_runs)
                if taken_over:
                    logging.getLogger("aether.scheduler").info("接管失活流水线运行 %s 条", taken_over)
                from backend.obs_collab.escalation import evaluate_alert_escalations

                escalations = await asyncio.to_thread(evaluate_alert_escalations)
                if escalations.get("new"):
                    logging.getLogger("aether.scheduler").info(
                        "告警超时自动升级通知 %s 条", escalations["new"]
                    )
                ldap_interval = max(0, int(settings.LDAP_SYNC_INTERVAL_SECONDS))
                if settings.LDAP_ENABLED and ldap_interval and (time.monotonic() - last_ldap_sync) >= ldap_interval:
                    from backend.services.directory_sync import DirectorySyncService, DirectorySyncUnavailable

                    try:
                        directory_report = await asyncio.to_thread(DirectorySyncService(actor="system:ldap-sync").sync)
                        logging.getLogger("aether.scheduler").info(
                            "LDAP 目录同步完成：seen=%s disabled=%s updated=%s",
                            directory_report["seen"],
                            directory_report["disabled"],
                            directory_report["updated"],
                        )
                    except DirectorySyncUnavailable as exc:
                        logging.getLogger("aether.scheduler").warning("LDAP 目录同步未配置/不可用：%s", exc)
                    last_ldap_sync = time.monotonic()
                tick += 1
                if payload is not None:
                    await broadcast_log_events([payload])
                _touch_heartbeat()
            except asyncio.CancelledError:
                break
            except Exception:
                _touch_heartbeat()
                logging.getLogger("aether.scheduler").exception("monitor loop iteration failed")
            await asyncio.sleep(settings.COLLECT_INTERVAL_SECONDS)

    last_ldap_sync = 0.0
    monitor_task = asyncio.create_task(_monitor_with_heartbeat())
    receiver = None
    if settings.SYSLOG_ENABLED:
        receiver = await start_syslog_receiver()

    # docker stop sends SIGTERM to PID 1. Turning it into task cancellation lets
    # the syslog receiver finish its in-flight flush and close its sockets.
    def _request_stop() -> None:
        monitor_task.cancel()

    sigterm_installed = False
    if os.name == "posix":
        try:
            loop.add_signal_handler(signal.SIGTERM, _request_stop)
            sigterm_installed = True
        except (NotImplementedError, RuntimeError, ValueError):
            pass
    try:
        await monitor_task
    except asyncio.CancelledError:
        logging.getLogger("aether.scheduler").info("收到停止信号，正在优雅退出")
    finally:
        if sigterm_installed:
            try:
                loop.remove_signal_handler(signal.SIGTERM)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
        if receiver is not None:
            await receiver.stop()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("aether.scheduler")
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
        "AETHER-OPS scheduler started (interval=%ss, syslog=%s)",
        settings.COLLECT_INTERVAL_SECONDS,
        "enabled" if settings.SYSLOG_ENABLED else "disabled",
    )
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        logger.info("scheduler stopped")


if __name__ == "__main__":
    main()
