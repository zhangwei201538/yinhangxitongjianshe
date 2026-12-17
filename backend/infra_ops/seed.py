"""演示数据：仅在显式开启 OPS_SEED_DEMO 或调用 seed_infra_demo 时写入。"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.infra_ops import (
    DrDrill,
    InfraCluster,
    InfraHost,
    MiddlewareParam,
    NetworkPolicy,
)

DEMO_CLUSTERS = [
    ("CL-CORE", "核心账务集群", "账务批处理与核心数据库"),
    ("CL-PAY", "支付网关集群", "支付网关与开放接口"),
    ("CL-CREDIT", "信贷审批集群", "信贷审批与风控配置"),
    ("CL-PAAS", "单节点 PaaS 集群", "容器实例与边缘路由"),
]

# (hostname, role, cluster_code, ip, idc, env, spec, os, key_state, latency, status, cpu, mem, disk)
DEMO_HOSTS = [
    ("core-batch-01", "核心批处理", "CL-CORE", "10.20.32.21", "张江", "生产", "32C / 256G", "Kylin V10", "trusted", 8, "online", 46, 61, 58),
    ("core-batch-02", "核心批处理", "CL-CORE", "10.20.32.22", "张江", "生产", "32C / 256G", "Kylin V10", "pending", 9, "online", 52, 66, 55),
    ("db-oracle-01", "核心数据库", "CL-CORE", "10.20.33.5", "张江", "生产", "64C / 512G", "Oracle Linux 9", "trusted", 3, "online", 38, 74, 63),
    ("db-oracle-02", "核心数据库", "CL-CORE", "10.21.33.6", "亦庄", "灾备", "64C / 512G", "Oracle Linux 9", "trusted", 21, "online", 22, 48, 41),
    ("mq-rocket-01", "消息队列", "CL-CORE", "10.20.34.7", "张江", "生产", "16C / 64G", "Anolis 23", "trusted", 6, "online", 55, 62, 49),
    ("cache-redis-01", "缓存集群", "CL-CORE", "10.20.35.8", "张江", "生产", "8C / 32G", "Anolis 23", "expired", 5, "degraded", 71, 84, 72),
    ("log-loki-01", "日志汇聚", "CL-CORE", "10.21.37.13", "亦庄", "灾备", "16C / 64G", "Rocky 9.4", "trusted", None, "offline", None, None, None),
    ("app-gw-01", "支付网关", "CL-PAY", "10.20.31.11", "张江", "生产", "16C / 64G", "Rocky 9.4", "trusted", 12, "online", 43, 58, 50),
    ("app-gw-02", "支付网关", "CL-PAY", "10.20.31.12", "张江", "生产", "16C / 64G", "Rocky 9.4", "trusted", 14, "online", 47, 63, 52),
    ("api-gw-stage-01", "开放接口", "CL-PAY", "10.20.36.31", "张江", "预发", "8C / 16G", "Rocky 9.4", "pending", 22, "online", 28, 44, 36),
    ("mon-prom-01", "监控采集", "CL-PAY", "10.20.37.12", "张江", "生产", "8C / 32G", "Rocky 9.4", "trusted", 7, "online", 33, 51, 68),
    ("vpn-jump-01", "运维跳板", "CL-PAY", "10.20.30.2", "张江", "生产", "4C / 8G", "Hardened 9", "trusted", 2, "online", 18, 32, 27),
    ("loan-appr-01", "信贷审批", "CL-CREDIT", "10.20.41.11", "张江", "生产", "16C / 64G", "Kylin V10", "trusted", 7, "online", 41, 57, 46),
    ("loan-appr-02", "信贷审批", "CL-CREDIT", "10.20.41.12", "张江", "生产", "16C / 64G", "Kylin V10", "trusted", 10, "online", 44, 59, 48),
    ("loan-db-01", "信贷数据库", "CL-CREDIT", "10.20.42.5", "张江", "生产", "32C / 128G", "Oracle Linux 9", "trusted", 4, "online", 36, 69, 61),
    ("loan-gw-01", "信贷网关", "CL-CREDIT", "10.21.41.21", "亦庄", "灾备", "8C / 32G", "Kylin V10", "trusted", 19, "online", 25, 42, 39),
    ("reg-harbor-01", "镜像仓库", "CL-PAAS", "10.20.36.9", "张江", "预发", "8C / 32G", "Rocky 9.4", "trusted", 18, "online", 39, 54, 70),
    ("coolify-sh-01", "PaaS 控制节点", "CL-PAAS", "10.20.36.20", "张江", "生产", "16C / 64G", "Rocky 9.4", "trusted", 6, "online", 31, 46, 44),
]

DEMO_MW_PARAMS = [
    ("CL-CORE", "Nginx", "core-gw-01", "生产", "worker_connections", "8192", "连接", "high", "单 worker 最大并发连接数"),
    ("CL-CORE", "Nginx", "core-gw-01", "生产", "keepalive_timeout", "65", "秒", "low", "长连接保持时间"),
    ("CL-CORE", "Tomcat", "core-app-01", "生产", "max_threads", "800", "线程", "high", "HTTP Connector 最大工作线程"),
    ("CL-CORE", "Tomcat", "core-app-01", "生产", "accept_count", "200", "个", "medium", "等待队列长度"),
    ("CL-CORE", "Redis", "cache-redis-01", "生产", "maxclients", "10000", "个", "medium", "最大客户端连接数"),
    ("CL-CORE", "DM8", "db-oracle-01", "生产", "MAX_SESSIONS", "1500", "个", "high", "数据库最大会话数"),
    ("CL-PAY", "Nginx", "app-gw-01", "生产", "worker_connections", "16384", "连接", "high", "单 worker 最大并发连接数"),
    ("CL-PAY", "Kafka", "mq-rocket-01", "生产", "num_partitions", "24", "个", "medium", "清算事件主题分区数"),
    ("CL-CREDIT", "Tomcat", "loan-appr-01", "生产", "max_threads", "600", "线程", "high", "HTTP Connector 最大工作线程"),
]

DEMO_POLICIES = [
    ("CL-CORE", "核心区应用访问达梦主库", "network", "10.20.32.0/24", "10.20.33.5", 5236, "TCP", "allow", 10, "", "仅允许核心批处理网段访问数据库监听端口"),
    ("CL-CORE", "核心应用访问 Redis 缓存", "network", "10.20.32.0/24", "10.20.35.8", 6379, "TCP", "allow", 20, "", "会计缓存访问白名单"),
    ("CL-CORE", "办公网禁止直连数据库", "network", "10.30.0.0/16", "10.20.33.0/24", 5236, "TCP", "deny", 5, "", "办公网段禁止直接访问生产数据库"),
    ("CL-CORE", "batch.bank.internal 网关入口", "gateway", "0.0.0.0/0", "batch-scheduler:8082", 443, "HTTPS", "allow", 100, "内部 CA · 自动续期", "批处理调度平台 HTTPS 入口"),
    ("CL-PAY", "openbank.bank.internal 开放银行入口", "gateway", "0.0.0.0/0", "api-openbank:8080", 443, "HTTPS", "allow", 100, "内部 CA · 自动续期", "开放银行网关入口路由"),
    ("CL-CREDIT", "credit.bank.internal 信贷网关入口", "gateway", "10.20.0.0/16", "loan-score:8088", 443, "HTTPS", "allow", 100, "内部 CA · 双向校验", "仅行内网段可访问信贷审批网关"),
    ("CL-PAAS", "coolify.bank.internal 平台管理入口", "gateway", "10.20.30.0/24", "coolify-sh-01:8000", 443, "HTTPS", "allow", 90, "内部 CA · 双向校验", "仅运维跳板网段可访问容器平台"),
]

DEMO_DRILLS = [
    {
        "cluster_code": "CL-CORE",
        "name": "核心账务同城双活切换演练",
        "mode": "switchover",
        "status": "completed",
        "target_rpo_seconds": 0,
        "target_rto_seconds": 300,
        "actual_rpo_seconds": 0,
        "actual_rto_seconds": 138,
        "created_by": "ops_zw",
        "started_by": "ops_zw",
        "note": "季度例行演练，灾备库提升与流量切换均在窗口内完成。",
        "steps": ["冻结生产写入并校验主备数据一致性", "停止主集群应用与中间件", "提升灾备存储与数据库副本", "切换 DNS / 负载均衡流量至灾备", "验证核心交易与批量对账", "记录演练结论与改进项"],
    },
    {
        "cluster_code": "CL-PAY",
        "name": "支付网关灾备切换预演",
        "mode": "switchover",
        "status": "planned",
        "target_rpo_seconds": 5,
        "target_rto_seconds": 180,
        "actual_rpo_seconds": None,
        "actual_rto_seconds": None,
        "created_by": "admin",
        "started_by": "",
        "note": "待变更评审通过后在周日凌晨窗口执行。",
        "steps": ["冻结生产写入并校验主备数据一致性", "停止主集群应用与中间件", "提升灾备存储与数据库副本", "切换 DNS / 负载均衡流量至灾备", "验证核心交易与批量对账", "记录演练结论与改进项"],
    },
]


def seed_infra_demo(db: Session) -> None:
    """幂等写入基础设施演示数据。"""
    now = utc_now()
    clusters: dict[str, InfraCluster] = {}
    for code, name, desc in DEMO_CLUSTERS:
        row = db.query(InfraCluster).filter(InfraCluster.code == code).first()
        if row is None:
            row = InfraCluster(code=code, name=name, description=desc, created_at=now)
            db.add(row)
            db.flush()
        clusters[code] = row

    for idx, spec in enumerate(DEMO_HOSTS):
        (hostname, role, cluster_code, ip, idc, env, hw, os_info, key_state, latency, status, cpu, mem, disk) = spec
        if db.query(InfraHost).filter(InfraHost.hostname == hostname).first() is not None:
            continue
        db.add(
            InfraHost(
                cluster_id=clusters[cluster_code].id,
                hostname=hostname,
                role=role,
                ip=ip,
                port=22,
                ssh_user="dba" if "db-" in hostname else "ops",
                conn_timeout=15 if "db-" in hostname else 10,
                tofu_policy="auto" if hostname == "app-gw-02" else ("reject" if hostname == "cache-redis-01" else "record"),
                idc=idc,
                env=env,
                spec=hw,
                os_info=os_info,
                key_state=key_state,
                fingerprint=f"{idx:02x}" + ("b41e7c0d8a2f6935e1c4b7d0a9f26e33" * 2)[:30],
                latency_ms=latency,
                status=status,
                cpu_usage=cpu,
                mem_usage=mem,
                disk_usage=disk,
                last_inspected_at=now - timedelta(minutes=idx * 3) if status != "offline" else None,
                created_at=now - timedelta(days=30 + idx),
            )
        )

    for idx, (cluster_code, component, instance, env, key, value, unit, risk, desc) in enumerate(DEMO_MW_PARAMS):
        exists = (
            db.query(MiddlewareParam)
            .filter(
                MiddlewareParam.cluster_id == clusters[cluster_code].id,
                MiddlewareParam.component == component,
                MiddlewareParam.instance == instance,
                MiddlewareParam.env == env,
                MiddlewareParam.param_key == key,
            )
            .first()
        )
        if exists is None:
            db.add(
                MiddlewareParam(
                    cluster_id=clusters[cluster_code].id,
                    component=component,
                    instance=instance,
                    env=env,
                    param_key=key,
                    param_value=value,
                    unit=unit,
                    risk_level=risk,
                    description=desc,
                    updated_by="admin",
                    created_at=now - timedelta(days=idx + 1),
                    updated_at=now - timedelta(hours=idx + 1),
                )
            )

    for idx, (cluster_code, name, kind, source, dest, port, protocol, action, priority, tls, desc) in enumerate(DEMO_POLICIES):
        exists = (
            db.query(NetworkPolicy)
            .filter(NetworkPolicy.cluster_id == clusters[cluster_code].id, NetworkPolicy.name == name)
            .first()
        )
        if exists is None:
            db.add(
                NetworkPolicy(
                    cluster_id=clusters[cluster_code].id,
                    name=name,
                    kind=kind,
                    source=source,
                    destination=dest,
                    port=port,
                    protocol=protocol,
                    action=action,
                    priority=priority,
                    tls_mode=tls,
                    enabled=True,
                    description=desc,
                    updated_by="admin",
                    created_at=now - timedelta(days=idx + 1),
                    updated_at=now - timedelta(hours=idx + 1),
                )
            )

    for idx, item in enumerate(DEMO_DRILLS):
        code = f"DR-2026-{idx + 1:03d}"
        if db.query(DrDrill).filter(DrDrill.code == code).first() is not None:
            continue
        steps = [{"name": s, "status": "done", "at_seconds": (i + 1) * 20} for i, s in enumerate(item["steps"])]
        db.add(
            DrDrill(
                code=code,
                cluster_id=clusters[item["cluster_code"]].id,
                name=item["name"],
                mode=item["mode"],
                status=item["status"],
                target_rpo_seconds=item["target_rpo_seconds"],
                target_rto_seconds=item["target_rto_seconds"],
                actual_rpo_seconds=item["actual_rpo_seconds"],
                actual_rto_seconds=item["actual_rto_seconds"],
                steps_json=__import__("json").dumps(steps, ensure_ascii=False),
                note=item["note"],
                created_by=item["created_by"],
                started_by=item["started_by"],
                started_at=now - timedelta(days=14, minutes=8) if item["status"] == "completed" else None,
                finished_at=now - timedelta(days=14, minutes=5) if item["status"] == "completed" else None,
                created_at=now - timedelta(days=16 + idx),
            )
        )
    db.commit()
