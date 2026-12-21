import asyncio
import json
import logging
import random
import socket
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait as _futures_wait
from typing import Optional

import psutil
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.models.models import MetricSnapshot, ServerAsset
from backend.services.alert_service import evaluate_alert_rules
from backend.services.batch_service import reap_stale_batch_jobs, _asset_snapshot
from backend.services.log_service import append_log, broadcast_log_events, log_hub, serialize_log
from backend.services.remote_metrics import collect_remote_metrics
from backend.services.retention_service import purge_old_data

logger = logging.getLogger("uvicorn.error")

# Upper bound for simultaneous TCP reachability probes in one collection round.
PROBE_CONCURRENCY_LIMIT = 16

# 远程采集失败（认证/超时/主机密钥不匹配等）时，同一资产最多 10 分钟记录一条告警日志。
_REMOTE_METRICS_LOG_INTERVAL_SECONDS = 600
_remote_metrics_log_at: dict = {}
_remote_metrics_log_lock = threading.Lock()


def _should_log_remote_failure(asset_id: int) -> bool:
    """按资产节流远程采集失败日志：同一资产 10 分钟内最多记一条。"""
    now = time.monotonic()
    with _remote_metrics_log_lock:
        last = _remote_metrics_log_at.get(asset_id)
        if last is not None and now - last < _REMOTE_METRICS_LOG_INTERVAL_SECONDS:
            return False
        _remote_metrics_log_at[asset_id] = now
        return True


def reset_remote_failure_log_throttle() -> None:
    """清空远程采集失败日志节流状态（测试隔离用）。"""
    with _remote_metrics_log_lock:
        _remote_metrics_log_at.clear()

_prev_net = psutil.net_io_counters()
_prev_disk = psutil.disk_io_counters()
_prev_ts = time.time()
_prev_lock = threading.Lock()

# Reused bounded pool for remote SSH collection. Creating a fresh pool every
# collection tick leaks one worker thread per stuck Paramiko call forever; a
# single long-lived pool caps the damage at REMOTE_METRICS_CONCURRENCY workers.
_REMOTE_POOL_LOCK = threading.Lock()
_REMOTE_POOL: Optional[ThreadPoolExecutor] = None
_REMOTE_POOL_WORKERS: Optional[int] = None


def _get_remote_metrics_executor() -> ThreadPoolExecutor:
    global _REMOTE_POOL, _REMOTE_POOL_WORKERS
    with _REMOTE_POOL_LOCK:
        workers = max(1, int(settings.REMOTE_METRICS_CONCURRENCY))
        if _REMOTE_POOL is None or _REMOTE_POOL_WORKERS != workers:
            if _REMOTE_POOL is not None:
                _REMOTE_POOL.shutdown(wait=False)
            _REMOTE_POOL = ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="remote-metrics"
            )
            _REMOTE_POOL_WORKERS = workers
        return _REMOTE_POOL


def reset_remote_metrics_executor() -> None:
    """Drop the shared remote-metrics pool (test isolation / runtime reset)."""
    global _REMOTE_POOL, _REMOTE_POOL_WORKERS
    with _REMOTE_POOL_LOCK:
        pool = _REMOTE_POOL
        _REMOTE_POOL = None
        _REMOTE_POOL_WORKERS = None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def _escape_label(value) -> str:
    return str(value or "").replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def get_prometheus_metrics_bytes() -> bytes:
    """Render metrics from the database at request time.

    The collector may run in a separate scheduler process, so per-process gauge objects
    cannot be the source of truth. Reading current asset rows makes /metrics correct and
    identical on every API worker.
    """
    db: Session = SessionLocal()
    try:
        assets = db.query(ServerAsset).order_by(ServerAsset.id.asc()).all()
    finally:
        db.close()

    rows = []
    for asset in assets:
        labels = (
            f'hostname="{_escape_label(asset.hostname)}",'
            f'group="{_escape_label(asset.group_name)}",'
            f'region="{_escape_label(asset.region)}"'
        )
        rows.append((labels, asset))

    lines = [
        "# HELP aether_node_cpu_usage_percent Node CPU usage percentage",
        "# TYPE aether_node_cpu_usage_percent gauge",
    ]
    for labels, asset in rows:
        lines.append(f"aether_node_cpu_usage_percent{{{labels}}} {float(asset.cpu_usage or 0):.4f}")

    lines += [
        "# HELP aether_node_memory_usage_percent Node memory usage percentage",
        "# TYPE aether_node_memory_usage_percent gauge",
    ]
    for labels, asset in rows:
        lines.append(f"aether_node_memory_usage_percent{{{labels}}} {float(asset.mem_usage or 0):.4f}")

    lines += [
        "# HELP aether_node_disk_usage_percent Node disk usage percentage",
        "# TYPE aether_node_disk_usage_percent gauge",
    ]
    for labels, asset in rows:
        lines.append(f"aether_node_disk_usage_percent{{{labels}}} {float(asset.disk_usage or 0):.4f}")

    lines += [
        "# HELP aether_node_load_avg_1m Node 1-minute load average",
        "# TYPE aether_node_load_avg_1m gauge",
    ]
    for labels, asset in rows:
        lines.append(f"aether_node_load_avg_1m{{{labels}}} {float(asset.load_avg or 0):.4f}")

    lines += [
        "# HELP aether_node_up Node online status (1=up, 0=down)",
        "# TYPE aether_node_up gauge",
    ]
    for labels, asset in rows:
        lines.append(f"aether_node_up{{{labels}}} {0 if asset.status == 'offline' else 1}")

    # D-51/D-56: persisted self-check health plus read-only storage gauges. Imported
    # lazily so monitor service startup has no dependency on optional evidence paths.
    from backend.services.platform_selfcheck import render_platform_selfcheck_metrics
    from backend.services.storage_usage import render_storage_dir_metrics
    from backend.secrets_center.metrics import render_secret_metrics_lines

    lines.extend(render_platform_selfcheck_metrics())
    lines.extend(render_storage_dir_metrics())
    lines.extend(render_secret_metrics_lines())
    return ("\n".join(lines) + "\n").encode("utf-8")


def probe_tcp_port(ip: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except Exception:
        return False


def _collect_local_host_metrics() -> dict:
    global _prev_net, _prev_disk, _prev_ts
    with _prev_lock:
        now_ts = time.time()
        elapsed = max(0.5, now_ts - _prev_ts)

        cur_net = psutil.net_io_counters()
        cur_disk = psutil.disk_io_counters()

        net_in_kbps = 0.0
        net_out_kbps = 0.0
        if cur_net is not None and _prev_net is not None:
            net_in_kbps = round(
                max(0.0, (cur_net.bytes_recv - _prev_net.bytes_recv) / 1024.0 / elapsed), 1
            )
            net_out_kbps = round(
                max(0.0, (cur_net.bytes_sent - _prev_net.bytes_sent) / 1024.0 / elapsed), 1
            )
        disk_io_mbps = 0.0
        if cur_disk is not None and _prev_disk is not None:
            disk_bytes = (cur_disk.read_bytes - _prev_disk.read_bytes) + (
                cur_disk.write_bytes - _prev_disk.write_bytes
            )
            disk_io_mbps = round(max(0.0, disk_bytes / (1024.0 * 1024.0) / elapsed), 2)

        _prev_net = cur_net
        _prev_disk = cur_disk
        _prev_ts = now_ts

    cpu = round(psutil.cpu_percent(interval=None), 1)
    mem = round(psutil.virtual_memory().percent, 1)
    disk = round(psutil.disk_usage("/").percent, 1)
    try:
        load = round(psutil.getloadavg()[0], 2) if hasattr(psutil, "getloadavg") else 0.5
    except (OSError, RuntimeError, AttributeError):
        load = 0.5

    return {
        "cpu_usage": cpu,
        "mem_usage": mem,
        "disk_usage": disk,
        "disk_io_mbps": max(disk_io_mbps, 1.2),
        "net_in_kbps": max(net_in_kbps, 12.5),
        "net_out_kbps": max(net_out_kbps, 8.4),
        "load_avg": load,
    }


def _compute_status(cpu: float, mem: float, disk: float, is_offline: bool = False) -> str:
    if is_offline:
        return "offline"
    if cpu >= 90 or mem >= 90 or disk >= 92:
        return "critical"
    if cpu >= 80 or mem >= 82 or disk >= 85:
        return "warning"
    return "online"


def _apply_remote_metrics(asset: ServerAsset, metrics: dict) -> None:
    """把远程采集结果写回资产。

    速率类指标（cpu/disk_io/net）为 None 表示首次采样或计数器回绕，保持旧值不伪造；
    单次采样即得的指标（mem/disk/load）为 None 表示字段缺失，同样保持旧值。
    硬件事实（os_info/cpu_cores/memory_gb/disk_gb）只在字段为空或 0 时回填，
    绝不覆盖用户手动填写的值。
    """
    for key in ("cpu_usage", "mem_usage", "disk_usage", "disk_io_mbps", "net_in_kbps", "net_out_kbps", "load_avg"):
        value = metrics.get(key)
        if value is not None:
            setattr(asset, key, value)

    os_info = metrics.get("os_info")
    if os_info and not (asset.os_info or "").strip():
        asset.os_info = str(os_info)[:128]
    cpu_cores = metrics.get("cpu_cores")
    if cpu_cores and not (asset.cpu_cores and asset.cpu_cores > 0):
        asset.cpu_cores = int(cpu_cores)
    memory_gb = metrics.get("memory_gb")
    if memory_gb and not (asset.memory_gb and asset.memory_gb > 0):
        asset.memory_gb = float(memory_gb)
    disk_gb = metrics.get("disk_gb")
    if disk_gb and not (asset.disk_gb and asset.disk_gb > 0):
        asset.disk_gb = float(disk_gb)

    asset.status = _compute_status(asset.cpu_usage, asset.mem_usage, asset.disk_usage)
    asset.last_heartbeat = utc_now()


def _sanitize_probe_error(raw: Optional[str]) -> Optional[str]:
    """把底层 SSH/TCP 异常收敛成可对外展示的中文原因，不暴露内部网络细节。"""
    if not raw:
        return None
    lowered = str(raw).lower()
    if "主机密钥不匹配" in str(raw):
        return "SSH 主机密钥不匹配，已拒绝连接（可能存在中间人攻击）"
    if "strict" in lowered and "known_hosts" in lowered:
        return "未知主机（strict 模式），已拒绝连接"
    if "authentication" in lowered or "认证" in str(raw):
        return "SSH 认证失败（用户名/密码或私钥被拒绝）"
    if "timed out" in lowered or "timeout" in lowered or "超时" in str(raw):
        return "SSH 连接或命令执行超时"
    if "connection refused" in lowered or "no valid connections" in lowered:
        return "SSH 连接被拒绝"
    if "unable to connect" in lowered or "connection" in lowered:
        return "SSH 连接失败"
    return "远程指标采集失败（详情见调度器日志）"


def probe_single_asset(
    db: Session,
    asset: ServerAsset,
    *,
    reachable: Optional[bool] = None,
    remote_metrics: Optional[dict] = None,
    remote_error: Optional[str] = None,
    commit: bool = True,
) -> dict:
    """Actively probes a single server asset and updates its live telemetry.

    `reachable` lets a caller (the collection round) pass in an already-known TCP
    probe result so the network call is not repeated. Omit it and this function
    probes on its own, which keeps the CMDB probe endpoints behaving as before.

    `remote_metrics` / `remote_error` carry an already-completed remote SSH collection
    result (computed off-thread on an asset snapshot). When both are omitted and the
    asset is a reachable password/key asset with OPS_REMOTE_METRICS_ENABLED on, this
    function collects remote metrics itself (used by the CMDB probe endpoints).
    """
    now = utc_now()
    error: Optional[str] = None
    if asset.auth_type == "local":
        metrics = _collect_local_host_metrics()
        asset.cpu_usage = metrics["cpu_usage"]
        asset.mem_usage = metrics["mem_usage"]
        asset.disk_usage = metrics["disk_usage"]
        asset.disk_io_mbps = metrics["disk_io_mbps"]
        asset.net_in_kbps = metrics["net_in_kbps"]
        asset.net_out_kbps = metrics["net_out_kbps"]
        asset.load_avg = metrics["load_avg"]
        asset.status = _compute_status(asset.cpu_usage, asset.mem_usage, asset.disk_usage)
        asset.last_heartbeat = now
        reachable = True
    elif asset.auth_type in ("password", "key"):
        if reachable is None:
            reachable = probe_tcp_port(asset.ip, asset.port, timeout=1.5)
        if not reachable:
            asset.status = "offline"
            error = "TCP 端口不可达（连接超时）"
        elif remote_metrics is not None:
            # 采集循环已在工作线程完成 SSH 采集，这里只负责写回与快照
            _apply_remote_metrics(asset, remote_metrics)
        elif remote_error is not None:
            # SSH 认证失败/超时/解析失败/主机密钥不匹配：状态置 unknown，
            # 保留上一次指标，不伪造数值。
            asset.status = "unknown"
            error = _sanitize_probe_error(remote_error)
            if _should_log_remote_failure(asset.id):
                logger.warning("远程指标采集失败 host=%s ip=%s: %s", asset.hostname, asset.ip, remote_error)
        elif settings.REMOTE_METRICS_ENABLED:
            # CMDB 手动探测路径：现场做一次远程 SSH 采集（阻塞，仅单资产）
            metrics, remote_failure = collect_remote_metrics(_asset_snapshot(asset))
            if remote_failure is None and metrics is not None:
                _apply_remote_metrics(asset, metrics)
            else:
                asset.status = "unknown"
                error = _sanitize_probe_error(remote_failure)
                if _should_log_remote_failure(asset.id):
                    logger.warning(
                        "远程指标采集失败 host=%s ip=%s: %s", asset.hostname, asset.ip, remote_failure
                    )
        else:
            # 开关关闭：保持原有行为，仅 TCP 探活 + 心跳
            asset.status = _compute_status(asset.cpu_usage, asset.mem_usage, asset.disk_usage)
            asset.last_heartbeat = now
    else:
        # Simulated enterprise cluster node: realistic telemetry drift
        if asset.status == "offline":
            reachable = False
        else:
            reachable = True
            asset.cpu_usage = round(max(4.0, min(98.5, asset.cpu_usage + random.uniform(-3.5, 3.5))), 1)
            asset.mem_usage = round(max(12.0, min(97.5, asset.mem_usage + random.uniform(-1.8, 1.8))), 1)
            asset.disk_usage = round(max(10.0, min(96.0, asset.disk_usage + random.uniform(-0.15, 0.2))), 1)
            asset.disk_io_mbps = round(max(2.0, asset.disk_io_mbps * random.uniform(0.88, 1.12)), 1)
            asset.net_in_kbps = round(max(100.0, asset.net_in_kbps * random.uniform(0.88, 1.12)), 1)
            asset.net_out_kbps = round(max(80.0, asset.net_out_kbps * random.uniform(0.88, 1.12)), 1)
            asset.load_avg = round(max(0.1, asset.load_avg + random.uniform(-0.25, 0.25)), 2)
            asset.status = _compute_status(asset.cpu_usage, asset.mem_usage, asset.disk_usage)
            asset.last_heartbeat = now

    # Persist time-series snapshot
    snap = MetricSnapshot(
        asset_id=asset.id,
        hostname=asset.hostname,
        cpu_usage=asset.cpu_usage,
        mem_usage=asset.mem_usage,
        disk_usage=asset.disk_usage,
        disk_io_mbps=asset.disk_io_mbps,
        net_in_kbps=asset.net_in_kbps,
        net_out_kbps=asset.net_out_kbps,
        load_avg=asset.load_avg,
        recorded_at=now,
    )
    db.add(snap)
    if commit:
        db.commit()
    return {
        "asset_id": asset.id,
        "hostname": asset.hostname,
        "ip": asset.ip,
        "reachable": reachable,
        "status": asset.status,
        "cpu_usage": asset.cpu_usage,
        "mem_usage": asset.mem_usage,
        "disk_usage": asset.disk_usage,
        "load_avg": asset.load_avg,
        # 与前端约定的可选错误字段：成功为 None，失败为脱敏后的具体原因。
        "error": error,
    }


def _probe_reachability(assets: list) -> dict:
    """Probe every password/key asset concurrently.

    These are pure network calls (no session access), so they run in a bounded
    worker pool; DB writes happen afterwards on the caller's thread/session.
    The result maps asset position in `assets` to reachability.
    """
    targets = [
        (position, asset)
        for position, asset in enumerate(assets)
        if asset.auth_type in ("password", "key")
    ]
    if not targets:
        return {}

    results: dict = {}
    workers = min(PROBE_CONCURRENCY_LIMIT, len(targets))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="asset-probe") as pool:
        futures = {
            pool.submit(probe_tcp_port, asset.ip, asset.port, 1.5): position
            for position, asset in targets
        }
        for future in as_completed(futures):
            position = futures[future]
            try:
                results[position] = bool(future.result())
            except Exception:  # pragma: no cover - probe_tcp_port already swallows failures
                results[position] = False
    return results


def _collect_remote_metrics_pool(snapshots: list) -> dict:
    """并发执行远程 SSH 采集。

    入参是 (asset_id, 资产快照 dict) 列表；工作线程内不使用任何 DB session，
    只调用纯网络/解析逻辑。返回 {asset_id: (metrics 或 None, 错误摘要或 None)}。
    并发上限 OPS_REMOTE_METRICS_CONCURRENCY（默认 16）；单机超时由
    OPS_REMOTE_METRICS_TIMEOUT 控制。整轮等待有界（并发上限 + 超时），
    超时的资产跳过本轮，保证一轮采集耗时不超过采集间隔。
    """
    if not snapshots:
        return {}
    results: dict = {}
    workers = min(settings.REMOTE_METRICS_CONCURRENCY, len(snapshots))
    # 等待上界：任务数/并发数向上取整批 * 单机超时，再加少量调度余量。
    # 正常情况下任务远早于此返回；只有所有主机都卡死时才等到上界。
    timeout = settings.REMOTE_METRICS_TIMEOUT * ((len(snapshots) + workers - 1) // workers) + 2.0
    deadline = time.monotonic() + timeout
    # Reuse one bounded pool: a stuck Paramiko call keeps its worker, but no new
    # threads are created for every 5-second round (which would leak forever).
    # Futures that have not started by the deadline are cancelled; running ones
    # finish naturally and their results are discarded for this round.
    executor = _get_remote_metrics_executor()
    futures = {
        executor.submit(collect_remote_metrics, snapshot): asset_id
        for asset_id, snapshot in snapshots
    }
    pending = set(futures)
    try:
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = _futures_wait(list(pending), timeout=remaining, return_when=FIRST_COMPLETED)
            for future in done:
                asset_id = futures[future]
                try:
                    results[asset_id] = future.result()
                except Exception as exc:  # pragma: no cover - collect_remote_metrics 已兜底
                    results[asset_id] = (None, f"远程指标采集线程异常: {exc}")
        # 超时的资产跳过本轮：标记为失败（调用方置 unknown，保留旧指标）。
        for future in pending:
            future.cancel()
            results[futures[future]] = (None, f"远程指标采集超时（>{settings.REMOTE_METRICS_TIMEOUT}s），跳过本轮")
    finally:
        for future in futures:
            future.cancel()
    return results


def probe_assets_concurrently(db: Session, assets: list) -> list:
    """有界并发探测一批资产，复用远程采集的并发策略；DB 写入仍在主线程 batch 提交。"""
    reachability = _probe_reachability(assets)
    remote_results: dict = {}
    if settings.REMOTE_METRICS_ENABLED:
        snapshots = [
            (asset.id, _asset_snapshot(asset))
            for position, asset in enumerate(assets)
            if asset.auth_type in ("password", "key") and reachability.get(position)
        ]
        remote_results = _collect_remote_metrics_pool(snapshots)

    results: list = []
    for position, asset in enumerate(assets):
        if (
            settings.REMOTE_METRICS_ENABLED
            and asset.auth_type in ("password", "key")
            and reachability.get(position)
        ):
            metrics, error = remote_results.get(asset.id, (None, "远程采集结果缺失"))
            results.append(
                probe_single_asset(
                    db, asset, reachable=True, remote_metrics=metrics, remote_error=error, commit=False
                )
            )
        else:
            results.append(
                probe_single_asset(db, asset, reachable=reachability.get(position), commit=False)
            )
    db.commit()
    return results


def collect_cluster_metrics_once(db: Session):
    assets = db.query(ServerAsset).all()
    # 网络探活/远程采集并发执行；所有资产的结果在主 session 内一次性提交，
    # 避免每台资产一次 commit（慢盘/多资产时显著减少事务开销）。
    probe_assets_concurrently(db, assets)
    evaluate_alert_rules(db)


_SAMPLE_STREAM_LOGS = [
    ("k8s-master-sh-01", "kube-apiserver", "INFO", "Watch cache synced for resource=deployments.apps in 3.8ms", "/var/log/kubernetes/apiserver.log"),
    ("edge-gw-sz-01", "openresty", "INFO", "Upstream pool healthcheck OK: 16/16 backend pods active, p95=11ms", "/var/log/nginx/access.log"),
    ("db-pg-primary-01", "postgresql-16", "INFO", "Streaming replication lag to standby-02: 0.4ms (WAL LSN 4A/91F0C8)", "/var/log/postgresql/pg.log"),
    ("gpu-infer-bj-01", "triton-server", "INFO", "Batch inference throughput=482 req/s, GPU memory alloc=364GB/640GB", "/var/log/triton/server.log"),
    ("k8s-worker-sh-02", "kubelet", "WARN", "Container memory pressure rising on pod/payment-engine-7d9f (79.4%)", "/var/log/syslog"),
    ("iot-hardware-gw-03", "emqx-broker", "INFO", "Telemetry frame ingested from 128 rack sensors, CRC32 verified", "/var/log/iot/mqtt.log"),
    ("gpu-train-bj-02", "pytorch-ddp", "WARN", "NCCL AllReduce ring latency spike: 4.9ms on InfiniBand mlx5_0", "/var/log/nvidia/nccl.log"),
    ("db-redis-cluster-02", "redis-server", "INFO", "Keyspace hit ratio=99.42%, connected_clients=1248, ops/sec=64200", "/var/log/redis/redis.log"),
]


def should_emit_demo_log_stream() -> bool:
    """The synthetic live-log stream is demo data and follows OPS_SEED_DEMO."""
    return bool(settings.SEED_DEMO)


def _run_monitor_iteration(tick: int) -> Optional[dict]:
    """Run one collection round in a worker thread with its own DB session.

    SQLAlchemy sessions are not thread-safe, so the session is created, used and
    closed entirely inside this worker. The serialized demo log is returned instead
    of broadcast here: WebSocket fan-out must happen back on the event loop.
    """
    db = SessionLocal()
    try:
        collect_cluster_metrics_once(db)
        payload: Optional[dict] = None
        # Synthetic log stream is demo-only; non-demo installs must not accrue
        # fabricated log history just because the scheduler is running.
        if should_emit_demo_log_stream():
            host, service_name, level, message, source = _SAMPLE_STREAM_LOGS[tick % len(_SAMPLE_STREAM_LOGS)]
            payload = serialize_log(append_log(db, host, service_name, level, message, source))
        if (tick + 1) % settings.RETENTION_EVERY_TICKS == 0:
            purge_old_data(db)
        try:
            reap_stale_batch_jobs(db)
        except Exception:
            logger.exception("stale batch job watchdog failed")
        return payload
    finally:
        db.close()


async def background_monitor_loop():
    """Periodic background telemetry collector, alert evaluator, and live log stream emitter.

    All blocking work (DB session lifecycle, probes, notifications with their 5s
    timeouts, retention pruning) runs in a worker thread so a few unreachable hosts
    cannot freeze the HTTP/WebSocket event loop in single-process deployments.
    """
    tick = 0
    while True:
        try:
            payload = await asyncio.to_thread(_run_monitor_iteration, tick)
            tick += 1
            if payload is not None:
                # 跨进程场景走 Redis 频道；无 Redis 时退化为本进程 hub。
                await broadcast_log_events([payload])
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("monitor loop iteration failed")
        await asyncio.sleep(settings.COLLECT_INTERVAL_SECONDS)
