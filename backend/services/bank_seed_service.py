import hashlib
from datetime import timedelta

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.bank_platform import (
    AppAnnouncement,
    Application,
    SoftwarePackage,
    WikiPage,
)


def _demo_sha256(seed_key: str) -> str:
    return hashlib.sha256(f"bank-baseline:{seed_key}".encode("utf-8")).hexdigest()


BANK_BASELINE_PACKAGES = [
    {
        "name": "JDK 8 (OpenJDK 8u422 LTS)",
        "category": "runtime",
        "version": "8u422-b05",
        "os_arch": "linux-x86_64",
        "external_url": "https://repo.bank.internal/baseline/runtime/OpenJDK8U-jdk_x64_linux_8u422b05.tar.gz",
        "file_size": 106_954_752,
        "release_notes": "行内 Java 8 基线运行时，含最新国密/TLS 安全补丁。",
    },
    {
        "name": "JDK 17 (OpenJDK 17.0.12 LTS)",
        "category": "runtime",
        "version": "17.0.12+7",
        "os_arch": "linux-x86_64",
        "external_url": "https://repo.bank.internal/baseline/runtime/OpenJDK17U-jdk_x64_linux_17.0.12_7.tar.gz",
        "file_size": 198_180_864,
        "release_notes": "行内 Spring Boot 3 / 微服务标准 JDK 17 LTS 基线版本。",
    },
    {
        "name": "PyCharm Professional",
        "category": "dev_tool",
        "version": "2024.3.1",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/pycharm-professional-2024.3.1.exe",
        "file_size": 672_399_360,
        "release_notes": "行内 Python 研发与自动化脚本开发 IDE 授权版。",
    },
    {
        "name": "SQLyog Enterprise",
        "category": "dev_tool",
        "version": "13.2.1",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/SQLyog-13.2.1-0.x64Enterprise.exe",
        "file_size": 24_117_248,
        "release_notes": "行内 MySQL/TDSQL 数据库研发与只读审计客户端。",
    },
    {
        "name": "Tpdss 行内开发与发布客户端",
        "category": "dev_tool",
        "version": "5.8.2",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/Tpdss-Client-5.8.2-Setup.exe",
        "file_size": 148_897_792,
        "release_notes": "行内 Tpdss 研发测试协同与制品校验标准客户端。",
    },
    {
        "name": "Xshell Enterprise",
        "category": "dev_tool",
        "version": "8.0.0065",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/Xshell-8.0.0065r.exe",
        "file_size": 52_428_800,
        "release_notes": "行内正版授权 SSH 堡垒机终端工具。",
    },
    {
        "name": "IntelliJ IDEA Ultimate",
        "category": "dev_tool",
        "version": "2024.3.2",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/ideaIU-2024.3.2.exe",
        "file_size": 1_048_576_000,
        "release_notes": "行内 Java 核心系统研发标准 IDE（离线许可证服务器已预置）。",
    },
    {
        "name": "DBeaver Enterprise",
        "category": "dev_tool",
        "version": "24.2.0",
        "os_arch": "windows-x86_64",
        "external_url": "https://repo.bank.internal/baseline/devtools/dbeaver-ee-24.2.0-x86_64-setup.exe",
        "file_size": 162_529_280,
        "release_notes": "支持达梦 DM8 / 人大金仓 / PostgreSQL / Oracle 多源数据库客户端。",
    },
    {
        "name": "Nginx 安全升级包",
        "category": "middleware_patch",
        "version": "1.26.2",
        "os_arch": "linux-x86_64",
        "external_url": "https://repo.bank.internal/patches/middleware/nginx-1.26.2-bank-hardened.tar.gz",
        "file_size": 18_874_368,
        "release_notes": "修复 HTTP/2 CVE 漏洞并内置行内国密 TLS 套件配置模板。",
    },
    {
        "name": "Apache Tomcat 升级包",
        "category": "middleware_patch",
        "version": "9.0.96",
        "os_arch": "linux-noarch",
        "external_url": "https://repo.bank.internal/patches/middleware/apache-tomcat-9.0.96.tar.gz",
        "file_size": 14_680_064,
        "release_notes": "Tomcat 9 基线安全升级包，已关闭默认示例应用与目录列举。",
    },
    {
        "name": "Redis 安全升级包",
        "category": "middleware_patch",
        "version": "7.2.6",
        "os_arch": "linux-x86_64",
        "external_url": "https://repo.bank.internal/patches/middleware/redis-7.2.6-el9-x86_64.tar.gz",
        "file_size": 26_214_400,
        "release_notes": "Redis 7.2 安全基线包，修复 Lua 沙箱漏洞并启用 ACL 审计模板。",
    },
    {
        "name": "Apache Kafka 升级包",
        "category": "middleware_patch",
        "version": "3.7.1",
        "os_arch": "linux-noarch",
        "external_url": "https://repo.bank.internal/patches/middleware/kafka_2.13-3.7.1.tgz",
        "file_size": 124_780_544,
        "release_notes": "Kafka 3.7 KRaft 生产稳定升级包，适配 JDK 17 与 SASL/SCRAM。",
    },
    {
        "name": "达梦数据库 DM8 安全版升级介质",
        "category": "database",
        "version": "8.1.3.140",
        "os_arch": "linux-x86_64",
        "external_url": "nas://nas-repo.bank.internal/database/dm8/dm8_202501_x86_rh7_64_sec.iso",
        "file_size": 2_480_000_000,
        "release_notes": "信创达梦 DM8 全量安装与补丁升级 ISO 介质（NAS 大文件分发）。",
    },
    {
        "name": "人大金仓 KingbaseES V8R6 升级介质",
        "category": "database",
        "version": "V008R006C008B0020",
        "os_arch": "linux-x86_64",
        "external_url": "nas://nas-repo.bank.internal/database/kingbase/KingbaseES_V008R006C008B0020_Lin64_install.iso",
        "file_size": 3_120_000_000,
        "release_notes": "信创人大金仓 V8R6 兼容 Oracle/PG 生产升级介质（NAS 大文件分发）。",
    },
    {
        "name": "东方通 TongWeb 安全补丁包",
        "category": "middleware_patch",
        "version": "7.0.4.9",
        "os_arch": "linux-x86_64",
        "external_url": "https://repo.bank.internal/patches/middleware/TongWeb7.0.4.9_Enterprise_Linux.tar.gz",
        "file_size": 245_366_784,
        "release_notes": "信创东方通 TongWeb 7.0 企业版累积安全补丁与管理台加固包。",
    },
]


SAMPLE_BANK_APPS = [
    {
        "code": "core-ledger",
        "name": "核心账务系统",
        "department": "核心银行科技部",
        "tier": "tier1",
        "description": "负责行内总分账核算、联机交易记账、日终批量清算与监管报送核心链路。",
        "dev_registry": "harbor-dev.bank.internal/core-ledger",
        "preprod_registry": "harbor-pre.bank.internal/core-ledger",
        "prod_registry": "harbor-prod.bank.internal/core-ledger",
        "architecture_mermaid": (
            "flowchart LR\n"
            "  GW[渠道接入网关] --> CORE[核心账务集群]\n"
            "  CORE --> DM8[(达梦 DM8 主备集群)]\n"
            "  CORE --> REDIS[(Redis 会计缓存)]\n"
            "  CORE --> KAFKA[[Kafka 清算事件总线]]\n"
        ),
        "announcements": [
            {
                "title": "【投产窗口】核心账务系统 v2026.04 例行版本变更公告",
                "content": "计划于本周六 02:00-04:00 执行核心账务系统灰度发布与达梦 DM8 参数优化，预计无感切换。",
                "env": "prod",
                "severity": "warning",
                "is_pinned": True,
                "planned_offset_hours": 48,
            },
        ],
        "wiki_pages": [
            {
                "title": "核心账务系统架构与联机链路总览",
                "slug": "core-ledger-overview",
                "category": "overview",
                "content_md": (
                    "# 核心账务系统总览\n\n"
                    "## 业务定位\n"
                    "核心账务系统是全行一类关键业务系统（Tier-1），承载联机记账、日终跑批与会计核算。\n\n"
                    "## 运行基线\n"
                    "- JDK 17 LTS / 东方通 TongWeb 7.0.4.9\n"
                    "- 达梦数据库 DM8 主备高可用集群 + Redis 7.2\n"
                ),
            },
            {
                "title": "核心账务三环境发布与回滚操作手册",
                "slug": "core-ledger-deploy-runbook",
                "category": "runbook",
                "content_md": (
                    "# 核心账务发布与应急回滚手册\n\n"
                    "1. 开发在 `dev` 环境完成镜像构建并提交变量变更清单。\n"
                    "2. 测试在 `preprod` 完成回归验证并签核生成冻结发布包。\n"
                    "3. 运维核对 SHA256 Digest 与变更公告后执行生产发布；异常时按上一冻结包 Digest 一键回滚。\n"
                ),
            },
        ],
    },
    {
        "code": "unified-payment",
        "name": "统一支付网关",
        "department": "支付清算科技部",
        "tier": "tier1",
        "description": "统一对接银联、网联、大小额支付及行内快捷支付渠道的高并发路由与风控网关。",
        "dev_registry": "harbor-dev.bank.internal/unified-payment",
        "preprod_registry": "harbor-pre.bank.internal/unified-payment",
        "prod_registry": "harbor-prod.bank.internal/unified-payment",
        "architecture_mermaid": (
            "flowchart LR\n"
            "  EXT[银联/网联/超级网银] --> NGINX[Nginx 国密前置]\n"
            "  NGINX --> PAY[统一支付网关集群]\n"
            "  PAY --> RISK[实时反欺诈引擎]\n"
            "  PAY --> KB[(人大金仓 V8R6)]\n"
        ),
        "announcements": [
            {
                "title": "【演练通知】统一支付网关双活机房切换演练",
                "content": "周日凌晨 03:00 进行同城双活流量切流演练，请支付组开发与运维值守确认通道成功率。",
                "env": "prod",
                "severity": "info",
                "is_pinned": True,
                "planned_offset_hours": 72,
            },
        ],
        "wiki_pages": [
            {
                "title": "统一支付网关接口规范与错误码手册",
                "slug": "unified-payment-api-spec",
                "category": "api",
                "content_md": (
                    "# 统一支付网关接口规范\n\n"
                    "- 所有外部请求强制走国密 SM2/SM4 报文验签。\n"
                    "- 幂等键 `biz_seq_no` 全局唯一，重试窗口 24 小时。\n"
                    "- 超时阈值：联机代付 5s，通道查询 3s。\n"
                ),
            },
            {
                "title": "统一支付网关 Nginx/Tomcat 升级部署指南",
                "slug": "unified-payment-deploy-guide",
                "category": "deploy",
                "content_md": (
                    "# 统一支付网关部署指南\n\n"
                    "1. 升级前先从「软件与升级包制品库」校验 Nginx 1.26.2 与 Tomcat 9.0.96 SHA256。\n"
                    "2. 采用分批摘流（每次 25% 节点）滚动升级，确认 5xx 为 0 后放行下一批。\n"
                ),
            },
        ],
    },
]


def seed_bank_platform_data(db: Session) -> None:
    """Idempotently seed bank baseline software packages, sample apps, announcements, and wiki."""
    now = utc_now()

    # 1. Seed bank baseline software & patch packages
    existing_pkg_keys = {
        (name, version)
        for name, version in db.query(SoftwarePackage.name, SoftwarePackage.version).all()
    }
    new_packages = []
    for item in BANK_BASELINE_PACKAGES:
        key = (item["name"], item["version"])
        if key in existing_pkg_keys:
            continue
        new_packages.append(
            SoftwarePackage(
                name=item["name"],
                category=item["category"],
                version=item["version"],
                os_arch=item["os_arch"],
                storage_mode="external_url",
                file_path="",
                external_url=item["external_url"],
                file_size=item["file_size"],
                sha256=_demo_sha256(f"{item['name']}:{item['version']}"),
                is_baseline=True,
                status="active",
                release_notes=item["release_notes"],
                uploaded_by="admin",
                created_at=now,
                updated_at=now,
            )
        )
    if new_packages:
        db.add_all(new_packages)
        db.commit()

    # 2. Seed sample bank applications + announcements + wiki pages
    for app_spec in SAMPLE_BANK_APPS:
        app_obj = db.query(Application).filter(Application.code == app_spec["code"]).first()
        if app_obj is None:
            app_obj = Application(
                code=app_spec["code"],
                name=app_spec["name"],
                department=app_spec["department"],
                tier=app_spec["tier"],
                owner_username="admin",
                description=app_spec["description"],
                dev_registry=app_spec["dev_registry"],
                preprod_registry=app_spec["preprod_registry"],
                prod_registry=app_spec["prod_registry"],
                architecture_type="mermaid",
                architecture_mermaid=app_spec["architecture_mermaid"],
                status="active",
                created_by="admin",
                created_at=now,
                updated_at=now,
            )
            db.add(app_obj)
            db.commit()
            db.refresh(app_obj)

        existing_ann_titles = {
            row[0]
            for row in db.query(AppAnnouncement.title)
            .filter(AppAnnouncement.app_id == app_obj.id)
            .all()
        }
        for ann in app_spec["announcements"]:
            if ann["title"] in existing_ann_titles:
                continue
            db.add(
                AppAnnouncement(
                    app_id=app_obj.id,
                    title=ann["title"],
                    content=ann["content"],
                    planned_update_time=now + timedelta(hours=ann["planned_offset_hours"]),
                    env=ann["env"],
                    severity=ann["severity"],
                    is_pinned=ann["is_pinned"],
                    created_by="admin",
                    created_at=now,
                )
            )

        existing_wiki_slugs = {
            row[0]
            for row in db.query(WikiPage.slug).filter(WikiPage.app_id == app_obj.id).all()
        }
        for wp in app_spec["wiki_pages"]:
            if wp["slug"] in existing_wiki_slugs:
                continue
            db.add(
                WikiPage(
                    app_id=app_obj.id,
                    parent_id=None,
                    title=wp["title"],
                    slug=wp["slug"],
                    category=wp["category"],
                    content_md=wp["content_md"],
                    version=1,
                    updated_by="admin",
                    created_at=now,
                    updated_at=now,
                )
            )
        db.commit()
