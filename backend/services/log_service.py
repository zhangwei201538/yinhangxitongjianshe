import asyncio
import json
import logging
from datetime import datetime
from typing import List, Optional, Set

from fastapi import WebSocket
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.state_store import get_redis_client
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import SystemLog

logger = logging.getLogger("uvicorn.error")

# Redis pub/sub channel used to forward live log events from the scheduler process
# (where syslog is received) to every API process holding WebSocket clients.
LOG_REDIS_CHANNEL = "aether:logs:live"
LOG_BROADCAST_TIMEOUT_SECONDS = 2.0


class LogStreamHub:
    """Manages active WebSocket clients subscribed to real-time log streams."""

    def __init__(self):
        self._connections: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._connections.add(ws)

    def disconnect(self, ws: WebSocket):
        self._connections.discard(ws)

    async def broadcast(self, payload: dict):
        if not self._connections:
            return
        text = json.dumps(payload, ensure_ascii=False)

        async def _send(ws: WebSocket) -> Optional[WebSocket]:
            try:
                # One slow/disconnected client must not head-of-line block the rest.
                await asyncio.wait_for(ws.send_text(text), timeout=LOG_BROADCAST_TIMEOUT_SECONDS)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(*(_send(ws) for ws in list(self._connections)))
        for stale in results:
            if stale is not None:
                self._connections.discard(stale)


log_hub = LogStreamHub()


def serialize_log(log: SystemLog) -> dict:
    return {
        "id": log.id,
        "asset_id": log.asset_id,
        "hostname": log.hostname,
        "service": log.service,
        "level": log.level,
        "message": log.message,
        "source": log.source,
        "created_at": utc_iso_z(log.created_at) or utc_iso_z(utc_now()),
    }


def prune_logs_if_needed(db: Session) -> int:
    """Keep the log table bounded by OPS_MAX_LOG_ENTRIES; returns deleted row count.

    Shared by single-log ingestion and the syslog batch writer so a high-rate source
    cannot outrun the periodic retention pass.
    """
    total = db.query(SystemLog).count()
    if total <= settings.MAX_LOG_ENTRIES:
        return 0
    overflow = total - settings.MAX_LOG_ENTRIES
    old_ids = [r[0] for r in db.query(SystemLog.id).order_by(SystemLog.id.asc()).limit(overflow).all()]
    if not old_ids:
        return 0
    db.query(SystemLog).filter(SystemLog.id.in_(old_ids)).delete(synchronize_session=False)
    db.commit()
    return len(old_ids)


def append_log(
    db: Session,
    hostname: str,
    service: str,
    level: str,
    message: str,
    source: str = "/var/log/syslog",
    asset_id: Optional[int] = None,
) -> SystemLog:
    entry = SystemLog(
        asset_id=asset_id,
        hostname=hostname,
        service=service,
        level=level.upper(),
        message=message,
        source=source,
        created_at=utc_now(),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)

    # Keep table bounded (same policy as retention_service).
    prune_logs_if_needed(db)

    return entry


async def append_and_broadcast_log(
    db: Session,
    hostname: str,
    service: str,
    level: str,
    message: str,
    source: str = "/var/log/syslog",
    asset_id: Optional[int] = None,
) -> dict:
    entry = append_log(db, hostname, service, level, message, source, asset_id)
    data = serialize_log(entry)
    await broadcast_log_events([data])
    return data


async def broadcast_log_events(payloads: List[dict]) -> None:
    """Broadcast syslog batches to WebSocket clients.

    With Redis configured the batch is published on a pub/sub channel; the API
    process relay (`log_relay_loop`) fans it out to its local connections, which
    is required because scheduler and API run in different processes. Without
    Redis we fall back to the in-process hub (single-process local mode only).
    """
    if not payloads:
        return
    client = get_redis_client()
    if client is not None:
        try:
            message = json.dumps({"logs": payloads}, ensure_ascii=False)
            await asyncio.to_thread(client.publish, LOG_REDIS_CHANNEL, message)
            return
        except Exception:
            logger.error(
                "[SYSLOG] Redis 日志广播失败，降级为进程内广播（跨进程实时日志不可达）",
                exc_info=True,
            )
    for payload in payloads:
        await log_hub.broadcast(payload)


async def log_relay_loop() -> None:
    """Subscribe to the Redis log channel and forward events to local WS clients.

    Runs in API processes (and the local single-process mode). Without Redis the
    collector broadcasts locally and this relay is never started; operators then
    see only persisted history in multi-process deployments (documented).
    """
    client = get_redis_client()
    if client is None:
        logger.warning(
            "[SYSLOG] 未配置 Redis：跨进程实时日志转发不可用，API 仅能查看已入库的历史日志"
        )
        return
    while True:
        pubsub = client.pubsub(ignore_subscribe_messages=True)
        try:
            await asyncio.to_thread(pubsub.subscribe, LOG_REDIS_CHANNEL)
            while True:
                message = await asyncio.to_thread(pubsub.get_message, timeout=1.0)
                if not message or message.get("type") != "message":
                    continue
                try:
                    body = json.loads(message.get("data") or "{}")
                except (TypeError, ValueError):
                    continue
                payloads = body.get("logs") if isinstance(body, dict) else None
                if isinstance(payloads, list):
                    for payload in payloads:
                        await log_hub.broadcast(payload)
                elif isinstance(body, dict) and "hostname" in body:
                    # 兼容直接发布单条日志的旧格式
                    await log_hub.broadcast(body)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.error("[SYSLOG] Redis 日志订阅异常，2 秒后重试", exc_info=True)
            await asyncio.sleep(2.0)
        finally:
            try:
                await asyncio.to_thread(pubsub.close)
            except Exception:
                pass
