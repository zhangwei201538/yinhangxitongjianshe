import json
import logging
import platform
import random
import threading
from contextlib import contextmanager
from datetime import timedelta

import psutil
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.models.models import (
    AlertEvent,
    AlertRule,
    AuditLog,
    MetricSnapshot,
    NotificationChannel,
    OpsSeedLock,
    ServerAsset,
    SystemLog,
)
from backend.release_audit.seed import (
    ensure_release_audit_settings,
    ensure_standard_pipelines,
    seed_release_audit_demo,
)
from backend.services.account_bootstrap import bootstrap_account_security
from backend.services.bank_seed_service import seed_bank_platform_data

logger = logging.getLogger("uvicorn.error")
_SEED_PROCESS_LOCK = threading.RLock()


def _safe_load_avg(default: float = 0.8) -> float:
    try:
        return round(psutil.getloadavg()[0], 2) if hasattr(psutil, "getloadavg") else default
    except (OSError, RuntimeError, AttributeError):
        return default


@contextmanager
def _acquire_seed_lock(db: Session):
    """Serialize first-start seeding across threads/processes.

    PostgreSQL holds a SELECT ... FOR UPDATE row lock on a dedicated connection;
    SQLite uses the in-process writer lock. The lock row is always cleared.
    """
    owner = f"{platform.node()}:{threading.get_ident()}"
    with _SEED_PROCESS_LOCK:
        bind = db.get_bind()
        dialect = bind.dialect.name if bind is not None else ""
        if dialect == "postgresql":
            from sqlalchemy import text

            engine = bind.engine if hasattr(bind, "engine") else bind
            lock_conn = engine.connect()
            try:
                lock_conn.execute(
                    text(
                        "CREATE TABLE IF NOT EXISTS ops_seed_lock ("
                        "id INTEGER PRIMARY KEY, acquired_at TIMESTAMP NULL, owner VARCHAR(128) NULL)"
                    )
                )
                lock_conn.execute(text("INSERT INTO ops_seed_lock (id) VALUES (1) ON CONFLICT (id) DO NOTHING"))
                lock_conn.commit()
                lock_conn.execute(text("SELECT id FROM ops_seed_lock WHERE id=1 FOR UPDATE"))
                lock_conn.execute(
                    text("UPDATE ops_seed_lock SET acquired_at=CURRENT_TIMESTAMP, owner=:o WHERE id=1"),
                    {"o": owner},
                )
                yield
            finally:
                try:
                    lock_conn.execute(text("UPDATE ops_seed_lock SET acquired_at=NULL, owner=NULL WHERE id=1"))
                    lock_conn.commit()
                finally:
                    lock_conn.close()
        else:
            row = db.query(OpsSeedLock).filter(OpsSeedLock.id == 1).first()
            if row is None:
                row = OpsSeedLock(id=1)
                db.add(row)
            try:
                row.acquired_at = utc_now()
                row.owner = owner
                db.commit()
                yield
            finally:
                row = db.query(OpsSeedLock).filter(OpsSeedLock.id == 1).first()
                if row is not None:
                    row.acquired_at = None
                    row.owner = None
                    db.commit()


DEMO_ASSET_HOSTNAMES = (
    "control-plane-local",
    "k8s-master-sh-01",
    "k8s-worker-sh-02",
    "gpu-infer-bj-01",
    "gpu-train-bj-02",
    "db-pg-primary-01",
    "db-redis-cluster-02",
    "edge-gw-sz-01",
    "iot-hardware-gw-03",
    "backup-nas-hz-01",
)
DEMO_CHANNEL_NAMES = (
    "SRE 钉钉机器人群",
    "运维值班企业微信",
    "通用 Webhook 回调",
    "值班告警邮件组",
)
DEMO_RULE_NAMES = (
    "CPU 负载严重超限 (>90%)",
    "CPU 使用率预警 (>82%)",
    "内存水位紧急告警 (>88%)",
    "磁盘空间容量预警 (>80%)",
    "节点心跳失联 / 离线检测",
)


def warn_existing_demo_artifacts(db: Session) -> None:
    """Non-demo mode: report (never delete/modify) recognizable demo fixtures."""
    asset_count = db.query(ServerAsset).filter(ServerAsset.hostname.in_(DEMO_ASSET_HOSTNAMES)).count()
    channel_count = db.query(NotificationChannel).filter(NotificationChannel.name.in_(DEMO_CHANNEL_NAMES)).count()
    rule_count = db.query(AlertRule).filter(AlertRule.name.in_(DEMO_RULE_NAMES)).count()
    if asset_count or channel_count or rule_count:
        logger.warning(
            "[DEMO-DATA] 非演示模式检测到遗留演示数据：资产 %s/%s、通知渠道 %s/%s、告警规则 %s/%s。"
            "非演示模式不会自动删除或修改这些数据；请通过 CMDB 与告警中心手动清理，"
            "并确认相关通知渠道已停用。系统日志与审计表无可识别标识，不做自动判断。",
            asset_count,
            len(DEMO_ASSET_HOSTNAMES),
            channel_count,
            len(DEMO_CHANNEL_NAMES),
            rule_count,
            len(DEMO_RULE_NAMES),
        )


def _seed_initial_data_unlocked(db: Session):
    # 1. Account bootstrap / default-credential elimination (runs on every startup; idempotent).
    bootstrap_account_security(db)
    # Release-audit settings are configuration defaults, not demo business data.
    ensure_release_audit_settings()
    ensure_standard_pipelines(db)

    # Non-demo installations start empty. Never fill business tables just because they are
    # empty, and never delete/modify demo data that already exists.
    if not settings.SEED_DEMO:
        warn_existing_demo_artifacts(db)
        return

    # 2. Server Assets (1 Real Local Host + 9 Enterprise Cluster Nodes)
    if db.query(ServerAsset).count() == 0:
        local_mem = round(psutil.virtual_memory().total / (1024**3), 1)
        local_disk = round(psutil.disk_usage("/").total / (1024**3), 1)
        local_cpu = psutil.cpu_count(logical=True) or 4
        local_os = f"{platform.system()} {platform.release()} {platform.machine()}"

        initial_nodes = [
            {
                "hostname": "control-plane-local",
                "ip": "127.0.0.1",
                "port": 22,
                "ssh_user": "root",
                "auth_type": "local",
                "group_name": "管控核心集群",
                "region": "本地节点-RealHost",
                "os_info": local_os,
                "cpu_cores": local_cpu,
                "memory_gb": local_mem,
                "disk_gb": local_disk,
                "tags": ["local", "real-psutil", "control-plane", "fastapi"],
                "status": "online",
                "cpu_usage": round(psutil.cpu_percent(interval=0.1), 1),
                "mem_usage": round(psutil.virtual_memory().percent, 1),
                "disk_usage": round(psutil.disk_usage("/").percent, 1),
                "disk_io_mbps": 18.4,
                "net_in_kbps": 1420.5,
                "net_out_kbps": 980.2,
                "load_avg": _safe_load_avg(0.8),
                "services_json": json.dumps({"aether-api": "up", "prometheus-exporter": "up", "audit-engine": "up"}),
                "description": "当前宿主机实时采集节点（Psutil 真实硬件指标 + 本地安全 PTY 终端）",
            },
            {
                "hostname": "k8s-master-sh-01",
                "ip": "10.20.1.11",
                "group_name": "K8s 容器集群",
                "region": "华东-上海-AZ1",
                "os_info": "Ubuntu 22.04.4 LTS x86_64",
                "cpu_cores": 32,
                "memory_gb": 128.0,
                "disk_gb": 2048.0,
                "tags": ["k8s", "master", "demo-workload", "etcd"],
                "status": "online",
                "cpu_usage": 42.3,
                "mem_usage": 58.6,
                "disk_usage": 46.2,
                "disk_io_mbps": 65.2,
                "net_in_kbps": 8420.0,
                "net_out_kbps": 6120.5,
                "load_avg": 2.15,
                "services_json": json.dumps({"kube-apiserver": "up", "etcd": "up", "coredns": "up"}),
                "description": "上海生产环境 Kubernetes 控制面主节点",
            },
            {
                "hostname": "k8s-worker-sh-02",
                "ip": "10.20.1.12",
                "group_name": "K8s 容器集群",
                "region": "华东-上海-AZ1",
                "os_info": "Ubuntu 22.04.4 LTS x86_64",
                "cpu_cores": 64,
                "memory_gb": 256.0,
                "disk_gb": 4096.0,
                "tags": ["k8s", "worker", "demo-workload", "high-mem"],
                "status": "warning",
                "cpu_usage": 86.7,
                "mem_usage": 79.4,
                "disk_usage": 61.8,
                "disk_io_mbps": 142.8,
                "net_in_kbps": 21450.3,
                "net_out_kbps": 18340.1,
                "load_avg": 7.82,
                "services_json": json.dumps({"kubelet": "up", "containerd": "up", "envoy-proxy": "up"}),
                "description": "高频微服务承载计算节点（CPU 高负载预警）",
            },
            {
                "hostname": "gpu-infer-bj-01",
                "ip": "10.30.8.21",
                "group_name": "AI 算力集群",
                "region": "华北-北京-AZ2",
                "os_info": "Ubuntu 22.04 LTS / CUDA 12.4",
                "cpu_cores": 96,
                "memory_gb": 512.0,
                "disk_gb": 8192.0,
                "tags": ["gpu", "a100", "inference", "ai-core"],
                "status": "online",
                "cpu_usage": 64.5,
                "mem_usage": 71.2,
                "disk_usage": 53.0,
                "disk_io_mbps": 310.4,
                "net_in_kbps": 45200.0,
                "net_out_kbps": 39100.0,
                "load_avg": 4.95,
                "services_json": json.dumps({"triton-server": "up", "dcgm-exporter": "up", "vllm-engine": "up"}),
                "description": "8x A100 模型推理节点，挂载高速 NVMe 阵列",
            },
            {
                "hostname": "gpu-train-bj-02",
                "ip": "10.30.8.22",
                "group_name": "AI 算力集群",
                "region": "华北-北京-AZ2",
                "os_info": "Ubuntu 22.04 LTS / CUDA 12.4",
                "cpu_cores": 96,
                "memory_gb": 512.0,
                "disk_gb": 8192.0,
                "tags": ["gpu", "h800", "training", "rdma"],
                "status": "critical",
                "cpu_usage": 94.2,
                "mem_usage": 91.5,
                "disk_usage": 72.1,
                "disk_io_mbps": 520.9,
                "net_in_kbps": 88210.0,
                "net_out_kbps": 79400.0,
                "load_avg": 12.4,
                "services_json": json.dumps({"pytorch-ddp": "up", "nccl-rdma": "up", "node-exporter": "up"}),
                "description": "分布式大模型训练节点，当前处于满载训练态",
            },
            {
                "hostname": "db-pg-primary-01",
                "ip": "10.20.4.101",
                "group_name": "数据库与存储集群",
                "region": "华东-上海-AZ1",
                "os_info": "Rocky Linux 9.3 x86_64",
                "cpu_cores": 32,
                "memory_gb": 256.0,
                "disk_gb": 10240.0,
                "tags": ["database", "postgresql", "primary", "ssd"],
                "status": "online",
                "cpu_usage": 38.1,
                "mem_usage": 68.9,
                "disk_usage": 76.4,
                "disk_io_mbps": 245.0,
                "net_in_kbps": 15200.0,
                "net_out_kbps": 19400.0,
                "load_avg": 3.12,
                "services_json": json.dumps({"postgresql-16": "up", "pgbouncer": "up", "patroni": "up"}),
                "description": "核心交易 PostgreSQL 主库节点",
            },
            {
                "hostname": "db-redis-cluster-02",
                "ip": "10.20.4.102",
                "group_name": "数据库与存储集群",
                "region": "华东-上海-AZ1",
                "os_info": "Rocky Linux 9.3 x86_64",
                "cpu_cores": 16,
                "memory_gb": 128.0,
                "disk_gb": 1024.0,
                "tags": ["cache", "redis", "cluster", "low-latency"],
                "status": "online",
                "cpu_usage": 29.4,
                "mem_usage": 64.2,
                "disk_usage": 31.5,
                "disk_io_mbps": 41.2,
                "net_in_kbps": 32100.0,
                "net_out_kbps": 34500.0,
                "load_avg": 1.65,
                "services_json": json.dumps({"redis-server": "up", "redis-exporter": "up"}),
                "description": "分布式高速缓存集群主分片",
            },
            {
                "hostname": "edge-gw-sz-01",
                "ip": "10.40.2.5",
                "group_name": "边缘网关集群",
                "region": "华南-深圳-AZ1",
                "os_info": "Debian 12 Bookworm",
                "cpu_cores": 16,
                "memory_gb": 32.0,
                "disk_gb": 512.0,
                "tags": ["gateway", "nginx", "waf", "edge"],
                "status": "online",
                "cpu_usage": 31.8,
                "mem_usage": 44.0,
                "disk_usage": 28.9,
                "disk_io_mbps": 22.7,
                "net_in_kbps": 54200.0,
                "net_out_kbps": 51800.0,
                "load_avg": 1.92,
                "services_json": json.dumps({"openresty": "up", "waf-engine": "up", "keepalived": "up"}),
                "description": "华南区高并发入口 WAF 与流量调度网关",
            },
            {
                "hostname": "iot-hardware-gw-03",
                "ip": "10.40.9.88",
                "group_name": "边缘网关集群",
                "region": "华南-深圳-AZ2",
                "os_info": "Ubuntu 22.04 ARM64",
                "cpu_cores": 8,
                "memory_gb": 16.0,
                "disk_gb": 256.0,
                "tags": ["iot", "arm64", "hardware-sensor", "mqtt"],
                "status": "online",
                "cpu_usage": 24.6,
                "mem_usage": 51.3,
                "disk_usage": 40.2,
                "disk_io_mbps": 12.1,
                "net_in_kbps": 6800.0,
                "net_out_kbps": 4200.0,
                "load_avg": 0.94,
                "services_json": json.dumps({"emqx-broker": "up", "modbus-bridge": "up", "telegraf": "up"}),
                "description": "软硬一体化机房动环与工控传感网关",
            },
            {
                "hostname": "backup-nas-hz-01",
                "ip": "10.20.9.200",
                "group_name": "数据库与存储集群",
                "region": "华东-杭州-DR",
                "os_info": "Rocky Linux 9.3 x86_64",
                "cpu_cores": 16,
                "memory_gb": 64.0,
                "disk_gb": 32768.0,
                "tags": ["storage", "backup", "dr", "ceph"],
                "status": "offline",
                "cpu_usage": 0.0,
                "mem_usage": 0.0,
                "disk_usage": 82.5,
                "disk_io_mbps": 0.0,
                "net_in_kbps": 0.0,
                "net_out_kbps": 0.0,
                "load_avg": 0.0,
                "services_json": json.dumps({"ceph-osd": "down", "rsyncd": "down"}),
                "description": "异地容灾归档存储节点（模拟断连以触发离线告警演示）",
            },
        ]

        assets = []
        for item in initial_nodes:
            tags = item.pop("tags")
            asset = ServerAsset(**item, tags=json.dumps(tags, ensure_ascii=False))
            assets.append(asset)
        db.add_all(assets)
        db.commit()

        # 3. Seed Historical Metric Snapshots (last 24 points)
        now = utc_now()
        snapshots = []
        for asset in assets:
            base_cpu = asset.cpu_usage
            base_mem = asset.mem_usage
            for i in range(24, 0, -1):
                ts = now - timedelta(seconds=i * 15)
                if asset.status == "offline":
                    cpu, mem, net_in, net_out, io_mb = 0.0, 0.0, 0.0, 0.0, 0.0
                else:
                    cpu = max(3.0, min(99.0, round(base_cpu + random.uniform(-6.5, 6.5), 1)))
                    mem = max(10.0, min(98.0, round(base_mem + random.uniform(-3.0, 3.0), 1)))
                    net_in = max(50.0, round(asset.net_in_kbps * random.uniform(0.82, 1.18), 1))
                    net_out = max(50.0, round(asset.net_out_kbps * random.uniform(0.82, 1.18), 1))
                    io_mb = max(1.0, round(asset.disk_io_mbps * random.uniform(0.75, 1.25), 1))
                snapshots.append(
                    MetricSnapshot(
                        asset_id=asset.id,
                        hostname=asset.hostname,
                        cpu_usage=cpu,
                        mem_usage=mem,
                        disk_usage=asset.disk_usage,
                        disk_io_mbps=io_mb,
                        net_in_kbps=net_in,
                        net_out_kbps=net_out,
                        load_avg=asset.load_avg,
                        recorded_at=ts,
                    )
                )
        db.add_all(snapshots)
        db.commit()

    # 4. Notification Channels
    if db.query(NotificationChannel).count() == 0:
        channels = [
            NotificationChannel(
                name="SRE 钉钉机器人群",
                channel_type="dingtalk",
                config_json=json.dumps(
                    {
                        "webhook_url": "https://oapi.dingtalk.com/robot/send?access_token=demo_token",
                        "secret": "SEC_DEMO",
                    }
                ),
                enabled=True,
            ),
            NotificationChannel(
                name="运维值班企业微信",
                channel_type="wecom",
                config_json=json.dumps(
                    {"webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=demo_key"}
                ),
                enabled=True,
            ),
            NotificationChannel(
                name="通用 Webhook 回调",
                channel_type="webhook",
                config_json=json.dumps({"url": "https://hooks.aether-ops.internal/alert-receiver", "method": "POST"}),
                enabled=True,
            ),
            NotificationChannel(
                name="值班告警邮件组",
                channel_type="email",
                config_json=json.dumps(
                    {"smtp_host": "smtp.aether-ops.internal", "smtp_port": 465, "recipients": ["oncall@aether-ops.io"]}
                ),
                enabled=True,
            ),
        ]
        db.add_all(channels)
        db.commit()

    # 5. Alert Rules
    if db.query(AlertRule).count() == 0:
        ch_ids = [c.id for c in db.query(NotificationChannel).all()]
        rules = [
            AlertRule(
                name="CPU 负载严重超限 (>90%)",
                metric="cpu_usage",
                operator=">=",
                threshold=90.0,
                severity="critical",
                target_group="ALL",
                denoise_window_seconds=180,
                enabled=True,
                channel_ids=json.dumps(ch_ids[:2]),
            ),
            AlertRule(
                name="CPU 使用率预警 (>82%)",
                metric="cpu_usage",
                operator=">=",
                threshold=82.0,
                severity="warning",
                target_group="ALL",
                denoise_window_seconds=240,
                enabled=True,
                channel_ids=json.dumps(ch_ids[:1]),
            ),
            AlertRule(
                name="内存水位紧急告警 (>88%)",
                metric="mem_usage",
                operator=">=",
                threshold=88.0,
                severity="critical",
                target_group="ALL",
                denoise_window_seconds=180,
                enabled=True,
                channel_ids=json.dumps(ch_ids),
            ),
            AlertRule(
                name="磁盘空间容量预警 (>80%)",
                metric="disk_usage",
                operator=">=",
                threshold=80.0,
                severity="warning",
                target_group="数据库与存储集群",
                denoise_window_seconds=600,
                enabled=True,
                channel_ids=json.dumps(ch_ids[2:]),
            ),
            AlertRule(
                name="节点心跳失联 / 离线检测",
                metric="offline",
                operator="==",
                threshold=1.0,
                severity="critical",
                target_group="ALL",
                denoise_window_seconds=300,
                enabled=True,
                channel_ids=json.dumps(ch_ids),
            ),
        ]
        db.add_all(rules)
        db.commit()

    # 6. Initial Alert Events
    if db.query(AlertEvent).count() == 0:
        gpu_node = db.query(ServerAsset).filter(ServerAsset.hostname == "gpu-train-bj-02").first()
        k8s_node = db.query(ServerAsset).filter(ServerAsset.hostname == "k8s-worker-sh-02").first()
        nas_node = db.query(ServerAsset).filter(ServerAsset.hostname == "backup-nas-hz-01").first()
        now = utc_now()
        events = []
        if gpu_node:
            events.append(
                AlertEvent(
                    rule_name="CPU 负载严重超限 (>90%)",
                    asset_id=gpu_node.id,
                    hostname=gpu_node.hostname,
                    severity="critical",
                    metric="cpu_usage",
                    current_value=94.2,
                    threshold=90.0,
                    message="[CRITICAL] gpu-train-bj-02 CPU 使用率达到 94.2% (阈值 >= 90.0%)",
                    status="firing",
                    dispatch_status="已分发: SRE 钉钉机器人群, 运维值班企业微信",
                    fired_at=now - timedelta(minutes=3),
                )
            )
        if nas_node:
            events.append(
                AlertEvent(
                    rule_name="节点心跳失联 / 离线检测",
                    asset_id=nas_node.id,
                    hostname=nas_node.hostname,
                    severity="critical",
                    metric="offline",
                    current_value=1.0,
                    threshold=1.0,
                    message="[CRITICAL] backup-nas-hz-01 节点心跳超时失联，Ceph OSD 服务不可达",
                    status="firing",
                    dispatch_status="已分发: SRE 钉钉机器人群, 值班告警邮件组",
                    fired_at=now - timedelta(minutes=8),
                )
            )
        if k8s_node:
            events.append(
                AlertEvent(
                    rule_name="CPU 使用率预警 (>82%)",
                    asset_id=k8s_node.id,
                    hostname=k8s_node.hostname,
                    severity="warning",
                    metric="cpu_usage",
                    current_value=86.7,
                    threshold=82.0,
                    message="[WARNING] k8s-worker-sh-02 CPU 使用率达到 86.7% (阈值 >= 82.0%)",
                    status="firing",
                    dispatch_status="已分发: SRE 钉钉机器人群",
                    fired_at=now - timedelta(minutes=12),
                )
            )
        db.add_all(events)
        db.commit()

    # 7. Seed System Logs
    if db.query(SystemLog).count() == 0:
        now = utc_now()
        sample_logs = [
            (
                "control-plane-local",
                "aether-api",
                "INFO",
                "AETHER-OPS 管控引擎启动完成，Prometheus 指标端点 /metrics 已就绪",
                "/var/log/aether-ops/api.log",
            ),
            (
                "k8s-master-sh-01",
                "kube-apiserver",
                "INFO",
                "Pod scheduling latency p99=14.2ms, cluster quorum healthy (3/3 etcd members)",
                "/var/log/kubernetes/apiserver.log",
            ),
            (
                "k8s-worker-sh-02",
                "kubelet",
                "WARN",
                "Node CPU throttling detected on namespace=order-service, current usage 86.7%",
                "/var/log/syslog",
            ),
            (
                "gpu-train-bj-02",
                "nccl-rdma",
                "ERROR",
                "GPU-04 thermal throttling warning: temp=84C, memory utilization 91.5%",
                "/var/log/nvidia/dcgm.log",
            ),
            (
                "db-pg-primary-01",
                "postgresql-16",
                "INFO",
                "Checkpoint complete: wrote 4128 buffers (2.5%); WAL archive sync OK",
                "/var/log/postgresql/pg.log",
            ),
            (
                "edge-gw-sz-01",
                "waf-engine",
                "WARN",
                "Blocked 42 SQLi/XSS probe packets from 185.220.101.x within 10s window",
                "/var/log/nginx/waf.log",
            ),
            (
                "backup-nas-hz-01",
                "ceph-osd",
                "CRITICAL",
                "Heartbeat timeout exceeded (30s) for host 10.20.9.200; marking node OFFLINE",
                "/var/log/ceph/osd.log",
            ),
            (
                "iot-hardware-gw-03",
                "modbus-bridge",
                "INFO",
                "Rack-A03 PDU power draw=4.2kW, intake temp=21.8C, humidity=45%",
                "/var/log/iot/sensor.log",
            ),
        ]
        for idx, (host, svc, lvl, msg, src) in enumerate(sample_logs):
            db.add(
                SystemLog(
                    hostname=host,
                    service=svc,
                    level=lvl,
                    message=msg,
                    source=src,
                    created_at=now - timedelta(seconds=(len(sample_logs) - idx) * 20),
                )
            )
        db.commit()

    # 8. Seed Audit Logs
    if db.query(AuditLog).count() == 0:
        now = utc_now()
        audits = [
            AuditLog(
                username="system",
                module="SYSTEM",
                action="INIT_CLUSTER",
                target="AETHER-OPS",
                detail="初始化默认集群资产 (10台) 与告警规则引擎 (5条)",
                client_ip="127.0.0.1",
                status="success",
                created_at=now - timedelta(minutes=30),
            ),
            AuditLog(
                username="admin",
                module="AUTH",
                action="USER_LOGIN",
                target="admin",
                detail="管理员通过 JWT 认证登录管控中心",
                client_ip="10.20.0.10",
                status="success",
                created_at=now - timedelta(minutes=25),
            ),
            AuditLog(
                username="ops-demo",
                module="CMDB",
                action="PROBE_HEALTH",
                target="K8s 容器集群",
                detail="执行集群批量健康状态与端口存活探测",
                client_ip="10.20.0.18",
                status="success",
                created_at=now - timedelta(minutes=15),
            ),
            AuditLog(
                username="admin",
                module="ALERT",
                action="UPDATE_RULE",
                target="CPU 负载严重超限 (>90%)",
                detail="调整降噪窗口为 180 秒并绑定钉钉与企业微信通知渠道",
                client_ip="10.20.0.10",
                status="success",
                created_at=now - timedelta(minutes=5),
            ),
        ]
        db.add_all(audits)
        db.commit()

    # 9. Release-audit demo fixtures (only in explicit demo mode).
    seed_release_audit_demo(db)

    # 10. Bank unified ops platform baseline packages & sample apps/wiki (demo mode only).
    seed_bank_platform_data(db)

    # 11. 独立子系统演示数据（仅显式演示模式；非演示安装保持空表）。
    from backend.infra_ops.seed import seed_infra_demo
    from backend.itsm_hub.demo_seed import seed_itsm_stage_a_demo
    from backend.obs_collab.seed import seed_obs_demo

    seed_infra_demo(db)
    seed_obs_demo(db)
    # 12. 阶段 A（v38/v39）可识别演示数据；仅在已通过 OPS_SEED_DEMO 的显式演示分支调用。
    seed_itsm_stage_a_demo(db)


def seed_initial_data(db: Session):
    with _acquire_seed_lock(db):
        _seed_initial_data_unlocked(db)
