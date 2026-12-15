"""Default settings and optional demo fixtures for the release-audit module."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.release_audit import (
    ReleaseAuditAsset,
    ReleaseAuditKnowledge,
    ReleaseAuditPipeline,
    ReleaseStandardPipeline,
)
from backend.release_audit.db import ReleaseAuditDatabase


DEMO_RELEASE_DATE = "2026-12-20"

DEFAULT_STANDARD_PIPELINES: list[dict] = [
    {
        "name": "模测标准流水线 · 应用变更",
        "pipeline_type": "mock_test",
        "description": "应用版本进入模测环境的标准步骤：检出、构建、模测部署、冒烟检查与发布审核。",
        "requires_approval": False,
        "stages": [
            {"key": "checkout", "name": "代码检出", "description": "拉取分支与构建参数", "duration_ms": 250},
            {"key": "build", "name": "构建打包", "description": "编译、单元测试与制品归档", "duration_ms": 350},
            {"key": "deploy_mock", "name": "模测环境部署", "description": "部署到模测环境并替换版本", "duration_ms": 400},
            {"key": "smoke", "name": "冒烟与健康检查", "description": "接口冒烟、日志与关键指标检查", "duration_ms": 300},
            {"key": "audit", "name": "发布审核", "description": "执行配置一致性与红线审核", "duration_ms": 250},
        ],
    },
    {
        "name": "模测标准流水线 · 中间件变更",
        "pipeline_type": "mock_test",
        "description": "用于 Kafka、ZooKeeper、NOS 等中间件配置变更的模测验证。",
        "requires_approval": False,
        "stages": [
            {"key": "config_check", "name": "参数校验", "description": "校验配置项、容量与依赖", "duration_ms": 250},
            {"key": "deploy_mock", "name": "模测中间件部署", "description": "下发中间件配置到模测环境", "duration_ms": 400},
            {"key": "connectivity", "name": "连通性与健康检查", "description": "检查节点、分区与连接状态", "duration_ms": 300},
        ],
    },
    {
        "name": "生产标准流水线 · 应用投产",
        "pipeline_type": "production",
        "description": "应用版本投产的标准步骤。部署前必须存在已通过的投产文档审批。",
        "requires_approval": True,
        "stages": [
            {"key": "checkout", "name": "代码检出", "description": "拉取生产发布标签", "duration_ms": 250},
            {"key": "build", "name": "构建打包", "description": "构建可追溯的生产制品", "duration_ms": 350},
            {"key": "change_window", "name": "生产变更窗口", "description": "核对窗口、值守与回滚方案", "duration_ms": 300},
            {"key": "deploy_prod", "name": "生产部署", "description": "按批次发布到生产节点", "duration_ms": 500},
            {"key": "health_check", "name": "生产验证", "description": "健康检查、指标与日志验证", "duration_ms": 350},
        ],
    },
    {
        "name": "生产标准流水线 · 中间件投产",
        "pipeline_type": "production",
        "description": "用于 Kafka、ZooKeeper、存储与负载均衡的生产变更，部署前必须完成投产文档审批。",
        "requires_approval": True,
        "stages": [
            {"key": "capacity_check", "name": "参数与容量校验", "description": "核对连接数、分区、副本与容量余量", "duration_ms": 300},
            {"key": "deploy_prod", "name": "生产中间件部署", "description": "按变更单下发生产配置", "duration_ms": 550},
            {"key": "verify", "name": "生产验证", "description": "节点、VIP、证书与监控验证", "duration_ms": 350},
        ],
    },
]


def ensure_release_audit_settings() -> None:
    ReleaseAuditDatabase.ensure_settings()


def ensure_standard_pipelines(db: Session) -> None:
    """Standard delivery templates are reference configuration, available in every mode."""
    existing = {row.name for row in db.query(ReleaseStandardPipeline.name).all()}
    changed = False
    for item in DEFAULT_STANDARD_PIPELINES:
        if item["name"] in existing:
            continue
        db.add(
            ReleaseStandardPipeline(
                name=item["name"],
                pipeline_type=item["pipeline_type"],
                description=item["description"],
                stages_json=json.dumps(item["stages"], ensure_ascii=False),
                requires_approval=bool(item["requires_approval"]),
                enabled=True,
                created_by="system",
            )
        )
        changed = True
    if changed:
        db.commit()


def _seed_assets(db: Session) -> None:
    ts = utc_now()
    assets = [
        ("cmc_etcd", "payment-core", "db.pool.max_connections", "200", "healthy"),
        ("cmc_etcd", "payment-core", "http.timeout.ms", "3000", "healthy"),
        ("cmc_etcd", "payment-core", "feature.ai_risk_check", "true", "healthy"),
        ("cmc_etcd", "payment-core", "redis.cluster.nodes", "10.20.1.11:6379,10.20.1.12:6379", "healthy"),
        ("cmc_etcd", "payment-core", "log.level", "DEBUG", "warning"),
        ("zk", "payment-core", "/services/payment-core/nodes", "10.20.2.10:8080,10.20.2.11:8080", "healthy"),
        ("zk", "payment-core", "/config/payment-core/lock_timeout", "15s", "healthy"),
        ("kafka", "payment-core", "topic.pay.order.events", "partitions=6,replication=2,retention_hours=168", "healthy"),
        ("kafka", "payment-core", "topic.pay.audit.logs", "partitions=3,replication=2,retention_hours=72", "healthy"),
        ("nos", "payment-core", "bucket.pay-receipts-test", "acl=private,quota=500GB,versioning=on", "healthy"),
        ("nas", "payment-core", "/mnt/nas/payment/export", "rw,nfs4,server=10.20.9.50:/data/pay_export", "healthy"),
        ("slb", "payment-core", "slb-pay-test-01", "vip=10.20.100.10,port=443,backends=2/2_up,health_check=/healthz", "healthy"),
        ("f5", "payment-core", "pool_payment_core_https", "vip=172.16.88.20:443,members=10.20.2.10:8080(UP),10.20.2.11:8080(UP),interval=5s", "healthy"),
        ("domain", "payment-core", "pay-test.corp.local", "A -> 172.16.88.20 (F5 VIP), tls=TLS1.3, cert_expire=2035-06-01", "healthy"),
    ]
    for category, service, key, value, status in assets:
        db.add(
            ReleaseAuditAsset(
                category=category,
                service_name=service,
                release_date=DEMO_RELEASE_DATE,
                item_key=key,
                item_value=value,
                status=status,
                updated_at=ts,
            )
        )


def _seed_pipeline(db: Session) -> None:
    db.add(
        ReleaseAuditPipeline(
            commit_id="a8f31c9",
            branch="release/v2.4.0",
            author="zhangwei",
            service_name="payment-core",
            release_date=DEMO_RELEASE_DATE,
            commit_msg="feat: 升级支付核心连接池与风控开关，更新 Kafka 订单事件分区",
            git_diff=(
                "diff --git a/config/cmc.yaml b/config/cmc.yaml\n"
                "- db.pool.max_connections: 200\n"
                "+ db.pool.max_connections: 500\n"
                "- log.level: DEBUG\n"
                "+ log.level: INFO\n"
                "diff --git a/deploy/kafka.yaml b/deploy/kafka.yaml\n"
                "- partitions: 6\n"
                "+ partitions: 12\n"
            ),
            paas_status="DEPLOYED_TEST_SUCCESS",
            deploy_env="test",
            created_at=utc_now(),
        )
    )


def _seed_knowledge(db: Session) -> None:
    ts = utc_now()
    docs = [
        (
            "生产与准生产日志级别红线规范",
            "参数规范",
            "【红线-01】严禁将核心交易服务 log.level 配置为 DEBUG 上线，必须设置为 INFO 或 WARN，避免大流量下磁盘写满与 ELK 索引暴涨。",
        ),
        (
            "数据库连接池与 CMC/etcd 参数一致性规范",
            "参数规范",
            "【红线-02】发布前必须核对参数文档与测试环境 CMC/etcd 实际生效值完全一致。db.pool.max_connections 变更超过 2 倍时，必须同步评估数据库最大连接数上限并附压测结论。",
        ),
        (
            "Kafka 分区与副本变更规范",
            "中间件规范",
            "【红线-03】Kafka Topic 分区数只能增加不能减少；核心交易 Topic 副本数（replication）生产环境必须 >= 2，测试环境变更分区数必须与部署文档一致。",
        ),
        (
            "SLB / F5 负载均衡与域名校验规范",
            "网络与负载规范",
            "【红线-04】变更涉及 SLB 或 F5 Pool 时，健康检查间隔（interval）不得小于 3 秒，后端节点必须全部处于 UP 状态；域名解析 A 记录必须指向对应 F5/SLB VIP 且 TLS 证书有效。",
        ),
        (
            "NOS 对象存储与 NAS 共享挂载安全规范",
            "存储规范",
            "【红线-05】NOS Bucket 的 ACL 严禁设置为 public-read/public-write，必须为 private；NAS 挂载路径在部署文档与测试环境必须完全匹配，禁止使用 root 裸挂载未知网段。",
        ),
        (
            "Zookeeper 注册中心与配置节点规范",
            "中间件规范",
            "【红线-06】服务注册到 Zookeeper 的节点数必须 >= 2 以满足高可用，单节点部署禁止通过发布审核。",
        ),
    ]
    for title, category, content in docs:
        db.add(ReleaseAuditKnowledge(title=title, category=category, content=content, created_at=ts))


def seed_release_audit_demo(db: Session) -> None:
    """Seed demo fixtures only when the global demo mode is enabled."""
    if db.query(ReleaseAuditAsset).count() == 0:
        _seed_assets(db)
    if db.query(ReleaseAuditPipeline).count() == 0:
        _seed_pipeline(db)
    if db.query(ReleaseAuditKnowledge).count() == 0:
        _seed_knowledge(db)
    db.commit()
