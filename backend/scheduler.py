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

from backend.core.config import settings
from backend.core.database import init_db
from backend.services.monitor_service import background_monitor_loop
from backend.services.syslog_service import start_syslog_receiver


async def _run() -> None:
    loop = asyncio.get_running_loop()
    monitor_task = asyncio.create_task(background_monitor_loop())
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
