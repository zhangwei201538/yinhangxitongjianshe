"""Syslog 接收器：UDP/TCP 接入 RFC3164 / RFC5424，批量入库并实时广播。

运行位置：scheduler 进程（`OPS_RUN_COLLECTOR=true` 的进程）。本地单进程模式由
API 进程内的采集生命周期启动；Compose 中由独立 `scheduler` 服务启动。

安全要点：
- 只监听显式开启的端口（默认 5140，非 root 容器不用 514）；
- 来源白名单默认仅允许已纳管资产的 IP，配置 `OPS_SYSLOG_ALLOWED_CIDRS` 后按 CIDR 放行；
- 单条报文最大 8KB（超出截断），单来源令牌桶限速（默认 200 条/秒），
  TCP 并发连接有上限；所有丢弃都计数。
- 解析失败时整行作为 message 保存，绝不静默丢弃。
"""
import asyncio
import ipaddress
import logging
import re
import time
from typing import Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.models.models import ServerAsset, SystemLog
from backend.services.log_federation import project_system_log
from backend.services.log_service import broadcast_log_events, prune_logs_if_needed

logger = logging.getLogger("uvicorn.error")

MAX_MESSAGE_BYTES = 8192  # 单条报文硬上限（需求固定 8KB）
FLUSH_BATCH_SIZE = 500  # 攒够 500 条立即刷写
FLUSH_INTERVAL_SECONDS = 1.0  # 否则最多 1 秒刷写一次
ASSET_REFRESH_SECONDS = 30.0  # 资产 IP→asset 缓存刷新周期
QUEUE_MAX_SIZE = 10000  # 内存队列上限，防止异常流量导致内存膨胀
SOURCE_TAG = "syslog"
TCP_STREAM_LIMIT = MAX_MESSAGE_BYTES * 8  # StreamReader 缓冲上限，超长行将断开连接
TCP_IDLE_TIMEOUT_SECONDS = 60.0  # 半开/静默连接空闲超时，防 Slowloris 占满连接槽
DENIED_WARN_TTL_SECONDS = 60.0  # 同来源拒绝日志节流周期
DENIED_WARN_MAX_ENTRIES = 4096  # 节流字典硬上限，防止扫描源撑爆内存
FLUSH_STOP_TIMEOUT_SECONDS = 5.0  # 停机等待在途 flush 的上界（低于 docker stop 默认 10s）

# RFC5424 severity (PRI % 8)：0-2 紧急/告警/严重 -> CRITICAL，3 -> ERROR，4 -> WARN
_SEVERITY_LEVELS = ("CRITICAL", "CRITICAL", "CRITICAL", "ERROR", "WARN", "INFO", "INFO", "INFO")

_PRI_RE = re.compile(r"^<(\d{1,3})>")
_RFC5424_SD_RE = re.compile(r"(?:-|\[[^\]]*\](?:\[[^\]]*\])*)")
_RFC3164_RE = re.compile(
    r"^(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\s+(?P<host>[^\s]+)\s+(?P<rest>.*)$"
)
_TAG_RE = re.compile(r"^(?P<tag>[A-Za-z0-9_./\-]{1,64})(?:\[[\d:]+\])?:\s*(?P<msg>.*)$")


def level_from_pri(pri: int) -> str:
    """severity（PRI 模 8）映射到现有日志级别。"""
    return _SEVERITY_LEVELS[pri % 8]


def _parse_rfc5424(body: str) -> Optional[Dict[str, Optional[str]]]:
    """解析 `<PRI>1 TIMESTAMP HOST APP PROCID MSGID SD MSG` 的剩余部分。"""
    parts = body.split(None, 6)
    if len(parts) < 6 or not parts[0].isdigit():
        return None
    hostname, app = parts[2], parts[3]
    rest = parts[6] if len(parts) > 6 else ""
    if rest.startswith("["):
        match = _RFC5424_SD_RE.match(rest)
        if not match:
            return None
        message = rest[match.end():].lstrip()
    elif rest.startswith("-"):
        # SD 为 "-" 时 part[6] 形如 "- MSG"；若只有 SD 没有 MSG 则 rest 为空。
        message = rest[1:].lstrip()
    else:
        # 字段不足时把剩余内容当作 MSG（尽力而为，不丢内容）。
        message = rest
    return {
        "hostname": None if not hostname or hostname == "-" else hostname,
        "service": SOURCE_TAG if not app or app == "-" else app,
        "message": message.replace("\ufeff", ""),
    }


def _parse_rfc3164(body: str) -> Optional[Dict[str, Optional[str]]]:
    """解析 `TIMESTAMP HOSTNAME TAG[pid]: MSG` 的剩余部分。"""
    match = _RFC3164_RE.match(body)
    if not match:
        return None
    rest = match.group("rest")
    tag = _TAG_RE.match(rest)
    if tag:
        return {
            "hostname": match.group("host"),
            "service": tag.group("tag"),
            "message": tag.group("msg"),
        }
    return {"hostname": match.group("host"), "service": SOURCE_TAG, "message": rest}


def parse_syslog_message(text: str, source_ip: str = "") -> Dict[str, Optional[str]]:
    """解析一条 syslog 文本；失败时整行作为 message 保存，不丢弃。

    返回字段：level / hostname / service / message / source_ip / parsed。
    """
    original = (text or "").replace("\ufeff", "").rstrip("\r\n")
    pri_match = _PRI_RE.match(original)
    if not pri_match:
        return {
            "level": "INFO",
            "hostname": None,
            "service": SOURCE_TAG,
            "message": original,
            "source_ip": source_ip,
            "parsed": False,
        }

    pri = int(pri_match.group(1))
    level = level_from_pri(pri)
    body = original[pri_match.end():]
    if body.startswith("1 ") or body.startswith("1\t"):
        parsed = _parse_rfc5424(body) or _parse_rfc3164(body)
    else:
        parsed = _parse_rfc3164(body)
    if parsed is None:
        return {
            "level": level,
            "hostname": None,
            "service": SOURCE_TAG,
            "message": original,
            "source_ip": source_ip,
            "parsed": False,
        }
    return {
        "level": level,
        **parsed,
        "source_ip": source_ip,
        "parsed": True,
    }


def truncate_payload(data: bytes) -> Tuple[bytes, bool]:
    """单条报文超过 8KB 时截断（返回截断后字节与是否发生截断）。"""
    if len(data) <= MAX_MESSAGE_BYTES:
        return data, False
    return data[:MAX_MESSAGE_BYTES], True


class TokenBucketLimiter:
    """按来源 IP 的令牌桶限速器（单事件循环内使用，无需加锁）。"""

    def __init__(self, rate_per_second: int, burst: Optional[int] = None, clock: Callable[[], float] = time.monotonic):
        self.rate = max(1, int(rate_per_second))
        self.burst = max(1, int(burst if burst is not None else rate_per_second))
        self._clock = clock
        self._buckets: Dict[str, Tuple[float, float]] = {}

    def allow(self, key: str) -> bool:
        now = self._clock()
        tokens, last = self._buckets.get(key, (float(self.burst), now))
        tokens = min(float(self.burst), tokens + max(0.0, now - last) * self.rate)
        if tokens < 1.0:
            self._buckets[key] = (tokens, now)
            return False
        self._buckets[key] = (tokens - 1.0, now)
        return True

    def prune(self, idle_seconds: float = 60.0) -> None:
        """清理长时间空闲且已回满的桶，避免来源 IP 很多时字典无限增长。"""
        now = self._clock()
        stale = [key for key, (tokens, last) in self._buckets.items() if now - last > idle_seconds and tokens >= self.burst]
        for key in stale:
            self._buckets.pop(key, None)


class _SyslogDatagramProtocol(asyncio.DatagramProtocol):
    def __init__(self, receiver: "SyslogReceiver") -> None:
        self._receiver = receiver

    def datagram_received(self, data: bytes, addr) -> None:
        self._receiver.handle_datagram(data, addr[0])

    def error_received(self, exc: Exception) -> None:  # pragma: no cover - socket-level noise
        logger.debug("Syslog UDP socket error: %s", exc)


def _load_asset_map_from_db() -> Dict[str, Tuple[int, str]]:
    """来源 IP -> (asset_id, hostname)。在线程内创建并关闭自己的 session。"""
    db: Session = SessionLocal()
    try:
        rows = db.query(ServerAsset.id, ServerAsset.ip, ServerAsset.hostname).all()
        return {str(ip): (int(asset_id), str(hostname)) for asset_id, ip, hostname in rows if ip}
    finally:
        db.close()


def _parse_cidrs(values: List[str]) -> list:
    networks = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            logger.warning("[SYSLOG] 忽略非法 CIDR 白名单项: %r", value)
    return networks


class SyslogReceiver:
    """UDP/TCP syslog 接收器，批量写入 SystemLog 并通过 log_service 广播。"""

    def __init__(
        self,
        *,
        asset_provider: Optional[Callable[[], Dict[str, Tuple[int, str]]]] = None,
        allowed_cidrs: Optional[List[str]] = None,
        rate_limit: Optional[int] = None,
        max_tcp_connections: Optional[int] = None,
        bind: Optional[str] = None,
        port: Optional[int] = None,
        flush_interval: float = FLUSH_INTERVAL_SECONDS,
        batch_size: int = FLUSH_BATCH_SIZE,
        queue_size: int = QUEUE_MAX_SIZE,
    ) -> None:
        self._asset_provider = asset_provider or _load_asset_map_from_db
        self._raw_cidrs = list(settings.SYSLOG_ALLOWED_CIDRS if allowed_cidrs is None else allowed_cidrs)
        self._networks = _parse_cidrs(self._raw_cidrs)
        # 配置了白名单但全部非法时按拒绝所有处理（fail closed）。
        self._deny_all = bool(self._raw_cidrs) and not self._networks
        self._limiter = TokenBucketLimiter(settings.SYSLOG_RATE_LIMIT_PER_SOURCE if rate_limit is None else rate_limit)
        self._max_tcp = settings.SYSLOG_MAX_TCP_CONNECTIONS if max_tcp_connections is None else max(1, max_tcp_connections)
        self._bind = settings.SYSLOG_BIND if bind is None else bind
        self._port = settings.SYSLOG_PORT if port is None else port
        self._flush_interval = flush_interval
        self._batch_size = batch_size
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=queue_size)
        self._flush_lock = asyncio.Lock()
        self._asset_map: Dict[str, Tuple[int, str]] = {}
        self._tcp_active = 0
        self._denied_warn_at: Dict[str, float] = {}
        self._tasks: List[asyncio.Task] = []
        self._flush_task: Optional[asyncio.Task] = None
        self._asset_task: Optional[asyncio.Task] = None
        self._stopping = False
        self._udp_transport: Optional[asyncio.DatagramTransport] = None
        self._tcp_server: Optional[asyncio.AbstractServer] = None
        self.udp_port: Optional[int] = None
        self.tcp_port: Optional[int] = None
        self.stats = {
            "received": 0,
            "denied_ip": 0,
            "rate_limited": 0,
            "truncated": 0,
            "malformed": 0,
            "queue_full": 0,
            "tcp_rejected": 0,
            "written": 0,
        }

    # ---- 生命周期 ----
    async def start(self) -> None:
        await self._refresh_assets()
        loop = asyncio.get_running_loop()
        try:
            self._udp_transport, _ = await loop.create_datagram_endpoint(
                lambda: _SyslogDatagramProtocol(self),
                local_addr=(self._bind, self._port),
            )
            self.udp_port = self._udp_transport.get_extra_info("sockname")[1]
        except OSError:
            logger.error("[SYSLOG] UDP 监听失败 %s:%s，已跳过 UDP", self._bind, self._port, exc_info=True)

        try:
            self._tcp_server = await asyncio.start_server(
                self._handle_tcp_client,
                self._bind,
                self._port,
                limit=TCP_STREAM_LIMIT,
            )
            self.tcp_port = self._tcp_server.sockets[0].getsockname()[1]
        except OSError:
            logger.error("[SYSLOG] TCP 监听失败 %s:%s，已跳过 TCP", self._bind, self._port, exc_info=True)

        if self._udp_transport is None and self._tcp_server is None:
            logger.error("[SYSLOG] 接收器未启动：UDP/TCP 均无法绑定 %s:%s", self._bind, self._port)
            return
        logger.info(
            "[SYSLOG] 接收器已启动 bind=%s udp=%s tcp=%s 白名单=%s",
            self._bind,
            self.udp_port,
            self.tcp_port,
            ("CIDR " + ",".join(self._raw_cidrs)) if self._networks else "已纳管资产 IP",
        )
        self._tasks = [
            asyncio.create_task(self._flush_loop()),
            asyncio.create_task(self._asset_refresh_loop()),
        ]
        self._flush_task, self._asset_task = self._tasks

    async def stop(self) -> None:
        # Stop accepting/holding new work, then let an in-flight flush finish
        # before draining the queue one last time.
        self._stopping = True
        if self._asset_task is not None:
            self._asset_task.cancel()
            try:
                await self._asset_task
            except asyncio.CancelledError:
                pass
            self._asset_task = None
        if self._flush_task is not None:
            try:
                await asyncio.wait_for(self._flush_task, timeout=FLUSH_STOP_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                self._flush_task.cancel()
                try:
                    await self._flush_task
                except asyncio.CancelledError:
                    pass
                logger.error("[SYSLOG] 停止时等待 flush 超时，已强制取消")
            self._flush_task = None
        self._tasks = []
        if self._udp_transport is not None:
            self._udp_transport.close()
            self._udp_transport = None
        if self._tcp_server is not None:
            self._tcp_server.close()
            try:
                await self._tcp_server.wait_closed()
            except Exception:
                pass
            self._tcp_server = None
        # Also wait for a manually-triggered flush that holds the lock.
        async with self._flush_lock:
            pass
        try:
            await self.flush()
        except Exception:
            logger.error("[SYSLOG] 停止时刷写队列失败", exc_info=True)
        logger.info(
            "[SYSLOG] 接收器已停止 stats=%s",
            {k: v for k, v in self.stats.items() if v},
        )

    # ---- 来源校验 ----
    def _source_allowed(self, ip: str) -> bool:
        if self._deny_all:
            return False
        if self._networks:
            try:
                address = ipaddress.ip_address(ip)
            except ValueError:
                return False
            return any(address in network for network in self._networks)
        return ip in self._asset_map

    async def _refresh_assets(self) -> None:
        try:
            self._asset_map = await asyncio.to_thread(self._asset_provider)
        except Exception:
            logger.error("[SYSLOG] 刷新资产 IP 映射失败，沿用旧缓存", exc_info=True)

    async def _asset_refresh_loop(self) -> None:
        while True:
            await asyncio.sleep(ASSET_REFRESH_SECONDS)
            self._limiter.prune()
            self._prune_denied_warnings()
            await self._refresh_assets()

    # ---- 接收 ----
    def _prune_denied_warnings(self, now: Optional[float] = None) -> None:
        """Drop expired throttle entries and enforce a hard capacity bound."""
        now = time.monotonic() if now is None else now
        cutoff = now - DENIED_WARN_TTL_SECONDS
        for source_ip, seen_at in list(self._denied_warn_at.items()):
            if seen_at <= cutoff:
                self._denied_warn_at.pop(source_ip, None)
        if len(self._denied_warn_at) >= DENIED_WARN_MAX_ENTRIES:
            # Still full after expiry pruning (active scan): reset rather than
            # grow without bound. Losing throttles only causes extra log lines.
            self._denied_warn_at.clear()

    def _warn_denied(self, source_ip: str, protocol: str) -> None:
        """同来源 60 秒最多告警一次，避免白名单外扫描把日志刷爆。"""
        now = time.monotonic()
        # Only scan the map when it reaches the capacity bound: doing an O(N)
        # sweep for every rejected datagram would itself become a CPU DoS.
        if len(self._denied_warn_at) >= DENIED_WARN_MAX_ENTRIES:
            self._prune_denied_warnings(now)
        last = self._denied_warn_at.get(source_ip)
        if last is not None and now - last < DENIED_WARN_TTL_SECONDS:
            return
        self._denied_warn_at[source_ip] = now
        logger.warning("[SYSLOG] 拒绝白名单外的 %s 来源 ip=%s", protocol, source_ip)

    def _ingest_payload(self, data: bytes, source_ip: str, protocol: str, *, forced_truncated: bool = False) -> None:
        self.stats["received"] += 1
        if not self._source_allowed(source_ip):
            self.stats["denied_ip"] += 1
            self._warn_denied(source_ip, protocol)
            return
        if not self._limiter.allow(source_ip):
            self.stats["rate_limited"] += 1
            return
        payload, truncated = truncate_payload(data)
        if truncated or forced_truncated:
            self.stats["truncated"] += 1
        text = payload.decode("utf-8", errors="replace")
        parsed = parse_syslog_message(text, source_ip=source_ip)
        if not parsed.pop("parsed", True):
            self.stats["malformed"] += 1
        parsed["protocol"] = protocol
        self._enqueue(parsed)

    def handle_datagram(self, data: bytes, source_ip: str) -> None:
        self._ingest_payload(data, source_ip, "udp")

    def _enqueue(self, record: dict) -> None:
        try:
            self._queue.put_nowait(record)
        except asyncio.QueueFull:
            self.stats["queue_full"] += 1

    async def _handle_tcp_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        source_ip = peer[0] if peer else "0.0.0.0"
        if self._tcp_active >= self._max_tcp:
            self.stats["tcp_rejected"] += 1
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return
        self._tcp_active += 1
        try:
            if not self._source_allowed(source_ip):
                self.stats["denied_ip"] += 1
                self._warn_denied(source_ip, "TCP")
                return
            # 换行分帧 + 有界缓冲：任意长度的单行都只保留前 8KB，超出部分丢弃到下一个换行，
            # 既满足“超长报文截断”，也避免恶意的超长行占用内存。
            buffer = b""
            discarding = False
            while True:
                try:
                    # Slowloris: a connection that sends nothing for the idle
                    # window is closed instead of occupying a slot forever.
                    chunk = await asyncio.wait_for(
                        reader.read(4096), timeout=TCP_IDLE_TIMEOUT_SECONDS
                    )
                except asyncio.TimeoutError:
                    break
                if not chunk:
                    if buffer and not discarding:
                        self._ingest_payload(buffer.rstrip(b"\r"), source_ip, "tcp")
                    break
                if discarding:
                    newline = chunk.find(b"\n")
                    if newline == -1:
                        continue
                    buffer = chunk[newline + 1:]
                    discarding = False
                else:
                    buffer += chunk
                while True:
                    newline = buffer.find(b"\n")
                    if newline == -1:
                        if len(buffer) > MAX_MESSAGE_BYTES:
                            # 单条报文超过 8KB：截断保存，剩余字节丢弃到下一个换行。
                            self._ingest_payload(buffer[:MAX_MESSAGE_BYTES], source_ip, "tcp", forced_truncated=True)
                            buffer = b""
                            discarding = True
                        break
                    line = buffer[:newline].rstrip(b"\r")
                    buffer = buffer[newline + 1:]
                    self._ingest_payload(line, source_ip, "tcp")
        except asyncio.CancelledError:
            raise
        except Exception:  # 连接重置等：仅关闭本连接
            pass
        finally:
            self._tcp_active = max(0, self._tcp_active - 1)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    # ---- 批量刷写 ----
    async def _flush_loop(self) -> None:
        last_flush = time.monotonic()
        while not self._stopping:
            await asyncio.sleep(0.2)
            if self._stopping:
                break
            now = time.monotonic()
            if self._queue.qsize() >= self._batch_size or (now - last_flush) >= self._flush_interval:
                await self.flush()
                last_flush = time.monotonic()

    def _drain_queue(self) -> List[dict]:
        records: List[dict] = []
        while True:
            try:
                records.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        return records

    async def flush(self) -> int:
        """把当前队列写入数据库并广播；返回写入条数。"""
        if self._flush_lock.locked():
            return 0
        async with self._flush_lock:
            records = self._drain_queue()
            if not records:
                return 0
            try:
                payloads = await asyncio.to_thread(self._persist_batch, records)
            except Exception:
                logger.error("[SYSLOG] 批量写库失败，丢弃本批 %s 条", len(records), exc_info=True)
                return 0
            if payloads:
                await broadcast_log_events(payloads)
            self.stats["written"] += len(payloads)
            return len(payloads)

    def _persist_batch(self, records: List[dict]) -> List[dict]:
        """工作线程内执行：自建短会话，批量插入并按保留策略修剪。"""
        db: Session = SessionLocal()
        try:
            asset_map = dict(self._asset_map)
            entries: List[SystemLog] = []
            for record in records:
                source_ip = record.get("source_ip") or ""
                asset = asset_map.get(source_ip)
                hostname = (asset[1] if asset else record.get("hostname")) or source_ip or "unknown"
                entries.append(
                    SystemLog(
                        asset_id=asset[0] if asset else None,
                        hostname=str(hostname)[:128],
                        service=str(record.get("service") or SOURCE_TAG)[:64],
                        level=str(record.get("level") or "INFO")[:16],
                        message=record.get("message") or "",
                        source=f"syslog/{record.get('protocol', 'udp')}"[:128],
                        created_at=utc_now(),
                    )
                )
            db.add_all(entries)
            db.commit()
            # 先序列化再修剪：批量删除会让本会话中已删除的 ORM 实例失效，
            # 之后访问属性会触发 ObjectDeletedError。
            payloads = [project_system_log(entry) for entry in entries]
            prune_logs_if_needed(db)
            return payloads
        finally:
            db.close()


async def start_syslog_receiver() -> Optional[SyslogReceiver]:
    """按 OPS_SYSLOG_ENABLED 启动接收器；关闭时返回 None（不监听任何端口）。"""
    if not settings.SYSLOG_ENABLED:
        return None
    receiver = SyslogReceiver()
    await receiver.start()
    return receiver
