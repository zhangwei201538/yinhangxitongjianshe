#!/usr/bin/env python3
"""Generate docs/DATA_MODEL.md from the live SQLAlchemy metadata plus curated annotations.

Usage:
    python -m backend.scripts.generate_data_model
    python -m backend.scripts.generate_data_model --check
"""
from __future__ import annotations

import argparse
import importlib
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.database import Base  # noqa: E402

DOC_PATH = ROOT / "docs" / "DATA_MODEL.md"

# Import model modules explicitly: importing backend.main would also load routers and the
# active configuration. This generator only needs declarative table metadata.
MODEL_MODULES: tuple[str, ...] = (
    "backend.aam_portal.models",
    "backend.workflow.models",
    "backend.domain_events.models",
    "backend.notification_center.models",
    "backend.master_data.models",
    "backend.models.models",
    "backend.models.bank_platform",
    "backend.models.infra_ops",
    "backend.release_audit.freeze",
    "backend.models.release_audit",
    "backend.itsm_hub.models",
    "backend.itsm_hub.mvp_models",
    "backend.qa_gate.models",
    "backend.models.obs_collab",
    "backend.obs_collab.handover",
    "backend.models.pam",
    "backend.dr_bcm.models",
    "backend.service_portal.models",
    "backend.secrets_center.models",
)

MODULE_LABELS: dict[str, str] = {
    "backend.aam_portal.models": "AAM 身份与治理",
    "backend.workflow.models": "阶段 A 共享工作流",
    "backend.domain_events.models": "阶段 A 领域事件 Outbox",
    "backend.notification_center.models": "阶段 A 通知中心",
    "backend.master_data.models": "阶段 A 主数据登记表",
    "backend.models.models": "核心运维（账号、资产、告警、批量、审计）",
    "backend.models.bank_platform": "应用治理与研发交付",
    "backend.models.infra_ops": "基础设施与变更控制",
    "backend.release_audit.freeze": "发布冻结窗口",
    "backend.models.release_audit": "发布审核与交付",
    "backend.itsm_hub.models": "ITSM 变更与重大故障",
    "backend.itsm_hub.mvp_models": "ITSM 问题、SLA、知识与改进行动",
    "backend.qa_gate.models": "QA 门禁",
    "backend.models.obs_collab": "可观测性与协同",
    "backend.obs_collab.handover": "值班交接",
    "backend.models.pam": "PAM 临时授权",
    "backend.dr_bcm.models": "DR/BCM",
    "backend.service_portal.models": "服务门户",
    "backend.secrets_center.models": "凭据与证书台账",
}

MODULE_ORDER: tuple[str, ...] = (
    "backend.aam_portal.models",
    "backend.workflow.models",
    "backend.domain_events.models",
    "backend.notification_center.models",
    "backend.master_data.models",
    "backend.models.models",
    "backend.models.bank_platform",
    "backend.models.infra_ops",
    "backend.release_audit.freeze",
    "backend.models.release_audit",
    "backend.itsm_hub.models",
    "backend.itsm_hub.mvp_models",
    "backend.qa_gate.models",
    "backend.models.obs_collab",
    "backend.obs_collab.handover",
    "backend.models.pam",
    "backend.dr_bcm.models",
    "backend.service_portal.models",
    "backend.secrets_center.models",
)

SENSITIVITY_LABELS: dict[str, str] = {
    "L1": "L1 公开",
    "L2": "L2 内部",
    "L3": "L3 敏感",
    "L4": "L4 高敏感",
}

DEFAULT_RETENTION = "未纳入自动保留清理；按业务生命周期保留/人工归档，非自动删除承诺"
AUDIT_CHAIN_RETENTION = "已入哈希链记录不自动删除；到期仅允许带锚点的归档/检查点流程"

# table -> (purpose, retention, sensitivity level). Every metadata table must be present;
# the generator fails closed when a model is added/removed without updating this annotation.
TABLE_META: dict[str, tuple[str, str, str]] = {
    # AAM identity and governance
    "aam_approval_delegations": ("限时审批委托及防循环关系", DEFAULT_RETENTION, "L3"),
    "aam_audit_logs": ("AAM 登录、令牌与身份治理哈希链审计", "未纳入自动清理；建议随合规归档长期保留", "L3"),
    "aam_auth_codes": (
        "一次性 OAuth2/OIDC 授权码、PKCE 挑战与令牌交换状态",
        DEFAULT_RETENTION + "；授权码一次性消费",
        "L4",
    ),
    "aam_dual_control_challenges": ("一次性双人复核挑战与哈希批准令牌", DEFAULT_RETENTION, "L4"),
    "aam_governance_policies": ("AAM 治理与强制策略扩展开关", DEFAULT_RETENTION, "L3"),
    "aam_jml_requests": ("人员入转离申请与生效/撤权状态（无 HR 对接时人工驱动）", DEFAULT_RETENTION, "L3"),
    "aam_mfa_credentials": ("用户 TOTP MFA 凭据与防重放状态", DEFAULT_RETENTION, "L4"),
    "aam_oidc_clients": ("依赖方 OIDC 客户端注册、回调与密钥摘要", DEFAULT_RETENTION, "L4"),
    "aam_password_policy_states": ("口令年龄、强制改密标记与历史哈希", DEFAULT_RETENTION, "L4"),
    "aam_policy_configs": ("全局 MFA 与会话安全策略", DEFAULT_RETENTION, "L3"),
    "aam_rbac_matrix": ("子系统与角色的权限矩阵", DEFAULT_RETENTION, "L3"),
    "aam_recert_campaigns": ("周期性权限复核活动与期限", DEFAULT_RETENTION, "L3"),
    "aam_recert_items": ("权限复核逐条结论与逾期处理", DEFAULT_RETENTION, "L3"),
    "aam_service_accounts": ("机器身份/服务账号、显式 audience、暂存轮换与撤销状态", DEFAULT_RETENTION, "L4"),
    "aam_sessions": ("AAM SSO 活跃/吊销会话及令牌摘要", DEFAULT_RETENTION, "L4"),
    "aam_signing_keys": ("RS256 令牌签发密钥与 JWKS 公钥", DEFAULT_RETENTION + "；密钥按轮换流程处置", "L4"),
    "aam_third_party_access": ("第三方人员访问授权、担保人与合同到期撤权", DEFAULT_RETENTION, "L3"),
    "aam_third_party_orgs": ("第三方组织与合同档案", DEFAULT_RETENTION, "L3"),
    "aam_user_profiles": ("三权角色、组织范围声明绑定", DEFAULT_RETENTION, "L3"),
    # Core operations
    "alert_events": (
        "告警触发、确认、解决事件及通知派发结果",
        "自动：仅 resolved 且 fired_at 早于 OPS_ALERT_RETENTION_DAYS（默认 90；0 禁用）",
        "L2",
    ),
    "alert_rules": ("告警规则、阈值、静默窗口与渠道绑定", DEFAULT_RETENTION, "L2"),
    "alert_notification_outbox": (
        "逐事件、逐渠道的通知投递尝试、退避与成功状态",
        "随 alert_events 级联清理；成功渠道不重复投递",
        "L3",
    ),
    "audit_chain_head": ("业务审计哈希链的单行头指针", AUDIT_CHAIN_RETENTION, "L3"),
    "audit_logs": (
        "统一操作与安全审计日志（带关联 ID 的哈希链）",
        "条件自动：仅删除未入链（entry_hash IS NULL）且早于 OPS_AUDIT_RETENTION_DAYS 的行（默认 180；0 禁用）；"
        "已入链行不自动删除",
        "L3",
    ),
    "batch_job_results": (
        "批量任务逐主机执行结果与输出",
        "随批任务清理：删除 executed_at 早于 OPS_BATCH_RETENTION_DAYS 的结果（默认 90；0 禁用）",
        "L3",
    ),
    "batch_jobs": (
        "批量任务定义、状态、发起人与命令摘要",
        "自动：仅终端状态且 created_at 早于 OPS_BATCH_RETENTION_DAYS 的任务（默认 90；0 禁用）",
        "L3",
    ),
    "metric_snapshots": (
        "服务器资产指标时间序列快照",
        "自动：每资产保留最新 OPS_MAX_METRIC_POINTS 条（默认 300）",
        "L2",
    ),
    "notification_channels": (
        "通知渠道类型、地址配置及加密后的 webhook/SMTP 等密钥",
        DEFAULT_RETENTION + "；停用渠道按业务删除",
        "L4",
    ),
    "ops_seed_lock": ("首次演示种子写入的跨进程并发锁", "单行运行状态；无业务保留价值", "L1"),
    "server_assets": (
        "CMDB 服务器资产、访问凭据密文与已确认 SSH 主机指纹",
        DEFAULT_RETENTION + "；删除资产时由业务清理",
        "L4",
    ),
    "system_logs": ("平台与业务日志汇聚", "自动：全局保留最新 OPS_MAX_LOG_ENTRIES 条（默认 2000）", "L2"),
    "users": ("本地账号、口令哈希、角色与启用状态", DEFAULT_RETENTION, "L4"),
    # Applications and delivery
    "alert_collaborations": ("告警协同单、指挥记录与升级关联", DEFAULT_RETENTION, "L2"),
    "app_announcements": ("应用公告与预计维护时间窗口", DEFAULT_RETENTION, "L2"),
    "app_permissions": ("应用级 RBAC 授权、数据范围与有效期", DEFAULT_RETENTION, "L3"),
    "app_servers": ("应用与 CMDB 服务器资产的多对多环境绑定", DEFAULT_RETENTION, "L2"),
    "app_variables": (
        "应用/环境/节点级变量、版本值与密文值",
        DEFAULT_RETENTION + "；保留版本历史",
        "L4",
    ),
    "applications": ("应用档案、负责人、tier、仓库与环境元数据", DEFAULT_RETENTION, "L2"),
    "collaboration_comments": ("协同单评论与 @ 用户通知", DEFAULT_RETENTION, "L2"),
    "image_promotions": ("dev→preprod→prod 镜像晋级记录与失败摘要", DEFAULT_RETENTION, "L2"),
    "image_records": ("镜像元数据、SHA-256 digest 与源/目标位置", DEFAULT_RETENTION, "L2"),
    "notifications": ("站内通知、接收者与已读状态", DEFAULT_RETENTION, "L2"),
    "paas_integrations": (
        "Gitea/Coolify/Traefik PaaS 集成地址及访问令牌",
        DEFAULT_RETENTION,
        "L4",
    ),
    "permission_requests": ("应用权限申请、审批与生效记录", DEFAULT_RETENTION, "L3"),
    "pipeline_runs": ("可视化流水线运行、审批、报告与状态", DEFAULT_RETENTION, "L3"),
    "pipeline_step_runs": ("流水线步骤执行日志与结构化结果", DEFAULT_RETENTION, "L2"),
    "release_bundles": ("签核后的不可变发布包、手册、校验和及冻结状态", DEFAULT_RETENTION, "L3"),
    "software_downloads": ("软件包下载明细与一次性下载记录", DEFAULT_RETENTION, "L2"),
    "software_packages": (
        "软件/升级包元数据、校验和、存储位置与发布说明",
        DEFAULT_RETENTION + "；二进制文件占用按存储治理",
        "L3",
    ),
    "variable_import_logs": ("Excel 变量导入批次与统计记录", DEFAULT_RETENTION, "L2"),
    "visual_pipelines": ("可视化流水线定义、步骤 JSON 与执行模式", DEFAULT_RETENTION, "L2"),
    "wiki_images": ("Wiki 图片元数据与相对文件路径", DEFAULT_RETENTION, "L2"),
    "wiki_page_versions": ("Wiki 页面不可变历史版本", DEFAULT_RETENTION, "L2"),
    "wiki_pages": ("应用业务 Wiki 页面、目录、权限与内容", DEFAULT_RETENTION, "L2"),
    # Infra and change control
    "change_tickets": (
        "预批准 CR 变更单，可在冻结期或强制 CR 开关下豁免 infra/batch 高影响写操作",
        DEFAULT_RETENTION + "；吊销保留审计轨迹",
        "L2",
    ),
    "change_windows": (
        "基础设施/批量的旧版封网冻结窗口（scope=all|batch|infra）",
        DEFAULT_RETENTION + "；停用保留历史行",
        "L2",
    ),
    "cmdb_dependencies": ("CMDB 有向依赖边与业务影响关系", DEFAULT_RETENTION, "L2"),
    "infra_clusters": ("基础设施集群元数据", DEFAULT_RETENTION, "L2"),
    "infra_dr_drills": ("基础设施灾害演练计划与结果", DEFAULT_RETENTION, "L2"),
    "infra_host_inspections": ("基础设施主机巡检记录", DEFAULT_RETENTION, "L2"),
    "infra_hosts": ("基础设施主机扩展属性、角色、容量与兼容指纹", DEFAULT_RETENTION, "L3"),
    "infra_middleware_params": ("中间件实例参数与登记值", DEFAULT_RETENTION, "L3"),
    "infra_network_policies": ("网络与网关访问策略、TLS 模式", DEFAULT_RETENTION, "L2"),
    # Release freeze and release audit
    "change_freeze_windows": (
        "发布变更封板窗口（application 为空=全局，否则仅指定应用）",
        DEFAULT_RETENTION + "；停用保留历史行",
        "L2",
    ),
    "release_audit_env_assets": (
        "按分类/应用/投产日/键隔离的发布环境变量值",
        DEFAULT_RETENTION + "；保留投产日版本快照",
        "L3",
    ),
    "release_audit_env_history": ("发布环境变量资产变更前/后历史", DEFAULT_RETENTION + "；审计历史", "L3"),
    "release_audit_knowledge": ("发布审核 RAG 规范库与检索条目", DEFAULT_RETENTION, "L2"),
    "release_audit_pipelines": ("发布审核 PaaS 可视化流水线定义", DEFAULT_RETENTION, "L2"),
    "release_audit_runs": ("发布文档审核结论、Diff、Trace 与报告", DEFAULT_RETENTION, "L3"),
    "release_audit_settings": ("发布审核 LLM/集成设置（可能含加密密钥）", DEFAULT_RETENTION, "L4"),
    "release_batch_deployments": ("发布中心批量机部署记录、逐台进度与审批关联", DEFAULT_RETENTION, "L3"),
    "release_deployment_runs": ("标准流水线部署运行、阶段状态与日志", DEFAULT_RETENTION, "L3"),
    "release_production_approvals": ("投产文档审批、审阅人、意见与状态", DEFAULT_RETENTION + "；合规留痕", "L2"),
    "release_standard_pipelines": ("标准模测/生产流水线模板与阶段定义", DEFAULT_RETENTION, "L2"),
    # ITSM
    "itsm_change_approvals": ("变更 CAB 多阶段审批人、角色、决策与意见", DEFAULT_RETENTION + "；审批留痕", "L3"),
    "itsm_change_executions": ("变更在发布/流水线/手工中心的外部执行引用与结果摘要", DEFAULT_RETENTION, "L3"),
    "itsm_change_post_reviews": ("失败/回滚变更复盘结论、事故引用与行动项", DEFAULT_RETENTION, "L3"),
    "itsm_change_requests": (
        "变更单、风险、计划实施窗口、申请人与状态机",
        DEFAULT_RETENTION + "；关闭后作为变更历史留存",
        "L3",
    ),
    "itsm_emergency_exemptions": ("紧急豁免批复、到期状态、审阅人与复盘关联", DEFAULT_RETENTION, "L3"),
    "itsm_inbox_read_receipts": (
        "统一待办的每用户已读回执",
        "自动：删除 read_at 早于 OPS_INBOX_RECEIPT_RETENTION_DAYS 的回执（默认 90；0 禁用）",
        "L2",
    ),
    "itsm_major_incident_reports": ("重大故障报告、时间线、根因与行动项", DEFAULT_RETENTION + "；合规留痕", "L3"),
    # QA
    "qa_quality_waivers": ("质量门禁豁免、审批人与到期信息", DEFAULT_RETENTION, "L3"),
    "qa_test_env_reservations": ("测试环境锁、预约人与租期", DEFAULT_RETENTION, "L2"),
    "qa_test_gate_records": ("QA 质量门禁证据、覆盖率、漏洞与结论", DEFAULT_RETENTION, "L2"),
    "qa_uat_signoffs": ("UAT 签核人、结论、意见与时间", DEFAULT_RETENTION, "L3"),
    # Observability and collaboration
    "obs_alert_escalation_events": ("告警升级事件、通知结果与恢复状态", DEFAULT_RETENTION, "L2"),
    "obs_alert_escalation_policies": ("告警超时升级策略与通知目标", DEFAULT_RETENTION, "L2"),
    "obs_alert_rules": ("观测域告警规则兼容元数据", DEFAULT_RETENTION, "L2"),
    "obs_incident_responders": ("协同事件响应人与职责", DEFAULT_RETENTION, "L2"),
    "obs_incident_timeline": (
        "协同事件时间线及自动/人工记录",
        "自动：全局保留最新 OPS_MAX_LOG_ENTRIES 条（默认 2000）",
        "L2",
    ),
    "obs_incidents": ("运维协同事件、严重级别、状态与负责人", DEFAULT_RETENTION, "L2"),
    "obs_log_entries": ("观测域结构化日志与来源", DEFAULT_RETENTION, "L2"),
    "obs_oncall_shifts": ("值班排班、联系人、经理与时间窗口", DEFAULT_RETENTION, "L2"),
    "obs_routing_rules": ("日志/告警路由与匹配规则", DEFAULT_RETENTION, "L2"),
    "obs_trace_spans": ("链路追踪 span、延迟与父子关系", DEFAULT_RETENTION, "L2"),
    "obs_wiki_docs": ("观测域 Wiki 兼容投影", DEFAULT_RETENTION, "L2"),
    "obs_shift_handovers": ("交接班冻结快照、未决事项与签收", DEFAULT_RETENTION, "L2"),
    "obs_shift_handover_audits": ("交接班追加式哈希链审计", "未纳入自动清理；业务审计留痕", "L3"),
    # PAM
    "pam_privilege_grants": (
        "限时、经审批的 JIT 临时授权，绑定主体/资产/操作",
        "自动：仅 expired/rejected/revoked 且 expires_at 早于 OPS_PAM_GRANT_RETENTION_DAYS"
        "（默认 90；0 禁用）；active/pending 不删",
        "L3",
    ),
    # DR/BCM
    "dr_bcm_drill_executions": ("灾备演练执行、状态机、指标与证据轨迹", DEFAULT_RETENTION, "L3"),
    "dr_bcm_runbooks": ("灾备切换/回切 Runbook 与有序步骤", DEFAULT_RETENTION, "L2"),
    "dr_bcm_targets": ("应用/等级绑定的 RTO/RPO 连续性目标", DEFAULT_RETENTION, "L2"),
    # Service portal
    "portal_maintenance_windows": ("计划维护/停机窗口与渠道公告", DEFAULT_RETENTION, "L2"),
    "portal_service_catalog_requests": ("环境、权限或发布窗口自助申请与审批状态", DEFAULT_RETENTION, "L3"),
    "portal_service_progress_nodes": ("服务申请的有序进度与操作节点", DEFAULT_RETENTION, "L2"),
    "portal_service_request_audits": ("服务申请追加式哈希链审计", "未纳入自动清理；业务审计留痕", "L3"),
    # Secrets ledger
    "secrets_assets": (
        "凭据/证书/密钥元数据台账（到期、状态、指纹与 PEM 公共部分，不含明文材料）",
        DEFAULT_RETENTION + "；凭据治理记录保留到期与验活历史",
        "L3",
    ),
    "secrets_access_events": (
        "凭据台账访问与验活事件摘要（不落明文）",
        DEFAULT_RETENTION + "；建议随凭据治理审计归档",
        "L3",
    ),
    # Stage A shared workflow / domain events / notifications / master data
    "workflow_definitions": ("版本化工作流定义与阶段配置（历史版本只读）", DEFAULT_RETENTION, "L2"),
    "workflow_instances": ("工作流实例、业务引用、当前阶段与最终结果", DEFAULT_RETENTION, "L3"),
    "workflow_instance_stages": ("实例阶段状态、审批模式、截止与升级信息", DEFAULT_RETENTION, "L3"),
    "workflow_decisions": ("逐阶段审批决定、意见、证据摘要与委托来源", DEFAULT_RETENTION, "L3"),
    "workflow_delegations": ("限时工作流审批委托关系", DEFAULT_RETENTION, "L3"),
    "workflow_events": ("工作流状态迁移领域事件留痕", DEFAULT_RETENTION, "L3"),
    "domain_events_outbox": (
        "事务内写入的通用领域事件 outbox、租约、重试与终态",
        "已处理事件保留审计追溯；unknown 与 dead-letter 人工定责后按治理归档，不自动删除",
        "L3",
    ),
    "domain_event_consumer_offsets": ("各消费者单调推进的事件消费游标", DEFAULT_RETENTION, "L2"),
    "domain_event_deliveries": ("消费幂等记录、尝试次数与失败原因", DEFAULT_RETENTION, "L3"),
    "domain_event_dead_letters": ("耗尽重试或副作用不明确的死信及人工处置状态", DEFAULT_RETENTION, "L3"),
    "notification_subscriptions": ("用户事件类型、严重度、渠道订阅与即时或摘要选择", DEFAULT_RETENTION, "L2"),
    "notification_preferences": ("用户时区、免打扰窗口与摘要偏好", DEFAULT_RETENTION, "L2"),
    "notification_oncall_agents": ("限时值班代理与转交关系", DEFAULT_RETENTION, "L2"),
    "notification_deliveries": ("通知中心逐订阅投递任务与状态", DEFAULT_RETENTION, "L3"),
    "notification_delivery_attempts": ("通知渠道投递尝试与失败原因（不含凭据明文）", DEFAULT_RETENTION, "L3"),
    "notification_digests": ("用户摘要窗口、状态与幂等去重键", DEFAULT_RETENTION, "L3"),
    "master_organizations": ("组织主数据稳定 ID、层级与状态", DEFAULT_RETENTION, "L2"),
    "master_vendors": ("供应商主数据稳定 ID、风险级别与状态", DEFAULT_RETENTION, "L2"),
    "master_service_catalog": ("服务目录主数据及组织/供应商 FK 引用", DEFAULT_RETENTION, "L2"),
    # Stage A ITSM MVP
    "itsm_business_calendars": ("SLA 业务日历、时区、营业时段与节假日", DEFAULT_RETENTION, "L2"),
    "itsm_sla_policies": ("SLA 目标、日历引用、暂停条件与升级规则", DEFAULT_RETENTION, "L2"),
    "itsm_sla_trackers": ("问题与改进行动的 SLA 累计、暂停与升级状态", DEFAULT_RETENTION, "L3"),
    "itsm_problems": ("问题记录、根因证据、状态机、重开原因与外部执行引用摘要", DEFAULT_RETENTION, "L3"),
    "itsm_problem_incident_links": ("问题与多事件的稳定 ID 引用和证据摘要", DEFAULT_RETENTION, "L3"),
    "itsm_known_errors": ("已知错误、症状、根因与规避措施及审核状态", DEFAULT_RETENTION, "L3"),
    "itsm_knowledge_articles": ("知识文章、审核、发布、退役状态与工作流实例引用", DEFAULT_RETENTION, "L3"),
    "itsm_improvement_actions": ("来源于复盘、事件、问题或已知错误的改进行动", DEFAULT_RETENTION, "L3"),
}


def _find_lines(rel: str, needle: str) -> list[int]:
    text = (ROOT / rel).read_text(encoding="utf-8")
    found = [index for index, line in enumerate(text.splitlines(), 1) if needle in line]
    if not found:
        raise RuntimeError(f"evidence needle not found in {rel}: {needle!r}")
    return found


def _ref(rel: str, needle: str, occurrence: int = 1) -> str:
    lines = _find_lines(rel, needle)
    if len(lines) < occurrence:
        raise RuntimeError(f"evidence occurrence {occurrence} not found in {rel}: {needle!r}")
    return f"`{rel}:{lines[occurrence - 1]}`"


def _refs(rel: str, needle: str) -> str:
    return "、".join(f"`{rel}:{line}`" for line in _find_lines(rel, needle))


def _load_metadata() -> tuple[dict[str, Any], dict[str, str]]:
    from sqlalchemy.orm import configure_mappers

    for module_name in MODEL_MODULES:
        importlib.import_module(module_name)
    configure_mappers()
    owners = {mapper.local_table.name: mapper.class_.__module__ for mapper in Base.registry.mappers}
    tables = {name: table for name, table in Base.metadata.tables.items()}
    return tables, owners


def _d54_section() -> str:
    migration_freeze = _ref("backend/core/migrations.py", "def _m024_change_freeze_windows")
    migration_control = _ref("backend/core/migrations.py", "def _m026_change_control_tables")
    migration_freeze_registry = _ref("backend/core/migrations.py", '(24, "change_freeze_windows"')
    migration_control_registry = _ref("backend/core/migrations.py", '(26, "change_control_tables"')
    model_release = _ref("backend/release_audit/freeze.py", "class ChangeFreezeWindow(Base):")
    model_control = _ref("backend/models/infra_ops.py", "class ChangeWindow(Base):")
    model_ticket = _ref("backend/models/infra_ops.py", "class ChangeTicket(Base):")
    effective_release = _ref("backend/release_audit/freeze.py", "def find_effective_release_freeze(")
    effective_infra = _ref("backend/release_audit/freeze.py", "def find_effective_infra_freeze(")
    release_gate = _ref("backend/release_audit/freeze.py", "def ensure_release_window_open(")
    release_calls = _refs("backend/release_audit/delivery.py", "ensure_release_window_open(db, app)")
    infra_enforce = _ref("backend/infra_ops/change_control.py", "def enforce_change_control(")
    infra_effective_call = _ref(
        "backend/infra_ops/change_control.py", "active_window = find_effective_infra_freeze("
    )
    infra_list = _ref("backend/infra_ops/change_control.py", "def list_change_windows(")
    infra_create = _ref("backend/infra_ops/change_control.py", "def create_change_window(")
    infra_disable = _ref("backend/infra_ops/change_control.py", "def disable_change_window(")
    infra_serializer = _ref("backend/infra_ops/change_control.py", "def window_to_dict(")
    infra_active_local = _ref("backend/infra_ops/change_control.py", "def find_active_freeze_window(")
    ticket_create = _ref("backend/infra_ops/change_control.py", "def create_change_ticket(")
    ticket_list = _ref("backend/infra_ops/change_control.py", "def list_change_tickets(")
    ticket_revoke = _ref("backend/infra_ops/change_control.py", "def revoke_change_ticket(")
    release_service_list = _ref("backend/release_audit/freeze.py", "def list_freeze_windows(")
    release_create = _ref("backend/release_audit/freeze.py", "def create_freeze_window(")
    release_disable = _ref("backend/release_audit/freeze.py", "def disable_freeze_window(")
    release_active = _ref("backend/release_audit/freeze.py", "def find_active_freeze_window(")
    release_serializer = _ref("backend/release_audit/freeze.py", "def freeze_window_to_dict(")

    release_read_routes = "、".join(
        [
            _ref("backend/api/release_audit.py", "def list_release_freeze_windows("),
            _ref("backend/api/release_audit.py", "def current_release_freeze_window("),
        ]
    )
    release_write_routes = "、".join(
        [
            _ref("backend/api/release_audit.py", "def create_release_freeze_window("),
            _ref("backend/api/release_audit.py", "def disable_release_freeze_window("),
        ]
    )
    infra_window_read_routes = _ref(
        "backend/infra_ops/routes/change_control.py", "def list_change_window_rows("
    )
    infra_window_write_routes = "、".join(
        [
            _ref("backend/infra_ops/routes/change_control.py", "def create_change_window_row("),
            _ref("backend/infra_ops/routes/change_control.py", "def disable_change_window_row("),
        ]
    )
    infra_ticket_read_routes = _ref(
        "backend/infra_ops/routes/change_control.py", "def list_change_ticket_rows("
    )
    infra_ticket_write_routes = "、".join(
        [
            _ref("backend/infra_ops/routes/change_control.py", "def create_change_ticket_row("),
            _ref("backend/infra_ops/routes/change_control.py", "def revoke_change_ticket_row("),
        ]
    )
    infra_callers = "、".join(
        [
            _ref("backend/infra_ops/routes/common.py", "return enforce_change_control("),
            _ref("backend/infra_ops/routes/hosts.py", "_require_change_control("),
            _ref("backend/infra_ops/routes/dr_drills.py", "_require_change_control("),
            _ref("backend/infra_ops/routes/policies.py", "_require_change_control("),
            _ref("backend/infra_ops/routes/middleware_params.py", "_require_change_control("),
            _ref("backend/api/batch.py", "used_ticket = enforce_change_control("),
        ]
    )
    prod_gate_refs = "、".join(
        [
            _ref("backend/services/prod_gate.py", "def _active_release_freeze("),
            _ref("backend/services/prod_gate.py", "def _active_legacy_freeze("),
            _ref("backend/services/prod_gate.py", "release_freeze = _active_release_freeze("),
            _ref("backend/services/prod_gate.py", "legacy_freeze = _active_legacy_freeze("),
        ]
    )
    itsm_refs = "、".join(
        [
            _ref("backend/itsm_hub/routes/common.py", "def _is_frozen("),
            _ref("backend/itsm_hub/routes/changes.py", "if _is_frozen(db, now):"),
            _ref("backend/itsm_hub/routes/change_center.py", "def get_change_calendar("),
            _ref("backend/itsm_hub/routes/change_center.py", "release_query = db.query(ChangeFreezeWindow)"),
            _ref("backend/itsm_hub/routes/change_center.py", "legacy_query = db.query(ChangeWindow)"),
            _ref(
                "backend/itsm_hub/routes/change_center.py",
                '"active_freeze_windows": int(release_active) + int(legacy_active)',
            ),
        ]
    )
    metrics_refs = "、".join(
        [
            _ref("backend/api/metrics.py", "def _compliance_health("),
            _ref("backend/api/metrics.py", "db.query(ChangeFreezeWindow)"),
            _ref("backend/api/metrics.py", "db.query(ChangeWindow)"),
        ]
    )
    test_refs = "、".join(
        [
            _ref(
                "tests/test_freeze_model_consistency.py",
                "def test_active_global_freeze_in_either_table_blocks_both_gates",
            ),
            _ref("tests/test_freeze_model_consistency.py", "def test_half_open_time_boundaries_agree"),
            _ref(
                "tests/test_freeze_model_consistency.py",
                "def test_application_scoped_release_freeze_keeps_release_scope",
            ),
            _ref(
                "tests/test_freeze_model_consistency.py",
                "def test_operation_scoped_infra_freeze_keeps_scope_and_does_not_block_release",
            ),
        ]
    )

    authority_rows = "\n".join(
        [
            (
                "| `change_freeze_windows`（v24） | 发布审核 "
                f"`POST /release-audit/freeze-windows` / `disable`；写服务见 {release_create}、{release_disable} "
                "| 应用定向冻结仍只拦截匹配应用的生产发布；其 `application` 为空的行表示**全局冻结**，"
                "兼容读路径也将其作为 infra/batch 高影响写的冻结源 |"
            ),
            (
                "| `change_windows`（v26） | infra "
                f"`POST /infra/change-windows` / `disable`；写服务见 {infra_create}、{infra_disable} "
                "| `scope=batch/infra` 只拦截对应操作域；`scope=all` 为**全局冻结**，"
                "兼容读路径也将其作为生产发布冻结源 |"
            ),
            (
                "| `change_tickets`（v26） | infra "
                "`POST /infra/change-tickets` / `revoke`；"
                f"写/查/吊销见 {ticket_create}、{ticket_list}、{ticket_revoke} "
                "| 仅作为 infra/batch `enforce_change_control` 的 CR 豁免；"
                "不被 `ensure_release_window_open` 消费，不能解除发布封板，也不是日历权威 |"
            ),
        ]
    )
    audit_rows = "\n".join(
        [
            (
                "| `change_freeze_windows` 服务与 API | "
                f"{release_active}、{release_serializer}、{release_service_list}；"
                f"{release_read_routes}；{release_write_routes} "
                f"| {release_create}、{release_disable}（仅由发布审核 API 调用） |"
            ),
            (
                f"| `change_windows` 服务与 API | {infra_serializer}、{infra_active_local}、{infra_list}；"
                f"{infra_window_read_routes}；{infra_window_write_routes} | "
                f"{infra_create}、{infra_disable}（仅由 infra 变更控制 API 调用） |"
            ),
            (
                f"| `change_windows` 门禁读 | {infra_enforce} → {effective_infra}；"
                f"infra/batch 调用方 {infra_callers} | 无直接业务写入 |"
            ),
            (
                f"| `change_freeze_windows` 发布门禁读 | {release_gate} → {effective_release}；"
                f"生产标准流水线与生产批量部署调用 {release_calls} | 无直接业务写入 |"
            ),
            (
                "| 两表在统一生产硬门禁/ITSM/指标中的读 | "
                f"`prod_gate`：{prod_gate_refs}；ITSM 提交/日历/计数：{itsm_refs}；合规指标：{metrics_refs} "
                "| 这些消费者只读；写点仍只有上述两个领域服务 |"
            ),
            (
                f"| `change_tickets` | {infra_enforce}（有效 CR 查询）、{ticket_list}；"
                f"{infra_ticket_read_routes}；{infra_ticket_write_routes} "
                f"| {ticket_create}、{ticket_revoke}（仅由 infra 变更控制 API 调用） |"
            ),
        ]
    )
    return f"""## 冻结/变更窗口双模型与统一读路径

> 决策日期：2026-12-21。范围仅冻结窗口与 CR 豁免；变更排期不是这两张表。

### 代码事实与结论

1. **两张窗口表都是“冻结/禁发”语义，不是“排期”表。** v24 创建 `change_freeze_windows`（{migration_freeze}；
   登记于 {migration_freeze_registry}），模型为 `ChangeFreezeWindow`（{model_release}），
   只按 `application`（NULL/空=全局）区分发布应用。
   v26 同批创建 `change_windows` 与 `change_tickets`（{migration_control}；登记于 {migration_control_registry}），
   模型分别为 `ChangeWindow`（{model_control}）与 `ChangeTicket`（{model_ticket}）；前者用 `scope=all|batch|infra`，
   后者是预批准 CR 豁免资格，不是排期。实际变更单的计划实施窗口保存在 `itsm_change_requests.planned_start/planned_end`。
2. **历史事实是“两个独立日历”而非清晰分工**：`ensure_release_window_open` 原本只读 v24，
   `enforce_change_control` 原本只读 v26；
   而 `prod_gate`、ITSM 提交、日历与合规指标又同时读取两者，且 end 边界曾分别采用 `< ends_at` 与 `<= ends_at`。
   因此任何单表都不能单独作为全局“当前未冻结”的权威。
3. **稳定决策：保留两表与既有 CRUD，不迁移/不删表；统一有效读模型。** 该决策不修改 ORM 结构或既有迁移，
   以 `backend/release_audit/freeze.py` 中两个统一谓词作为运行时唯一有效判断：
   `find_effective_release_freeze`（{effective_release}）与 `find_effective_infra_freeze`（{effective_infra}）。
   `ensure_release_window_open`（{release_gate}）与 `enforce_change_control`
   （{infra_enforce}，调用 {infra_effective_call}）
   均消费统一结果。**物理归并仍需后续单独迁移**；在完成前不得把任一表的列表/current 接口当作全局闸门状态。

### 权威源与兼容读路径（按作用域）

| 物理来源 | 管理写权威（CRUD/API） | 生效语义与兼容读 |
| --- | --- | --- |
{authority_rows}

**时间口径**：统一为 naive UTC 的半开区间 `[starts_at, ends_at)`。`enabled=true` 且 `starts_at <= now < ends_at`
才生效；`now == ends_at` 已解冻；未启用、未来、已过期窗口均不阻断。
管理序列化器与两个门禁一并按此口径（{infra_serializer}）。

**作用域矩阵（无 CR 豁免时）**：

| 生效行 | `ensure_release_window_open(app=A)` | `ensure_release_window_open(app=B)` | infra 写 | batch 写 |
| --- | --- | --- | --- | --- |
| v24 全局（`application` NULL/空） | 阻断 | 阻断 | 阻断 | 阻断 |
| v24 `application=A` | 阻断 | 放行 | 放行 | 放行 |
| v26 `scope=all` | 阻断 | 阻断 | 阻断 | 阻断 |
| v26 `scope=infra` | 放行 | 放行 | 阻断 | 放行 |
| v26 `scope=batch` | 放行 | 放行 | 放行 | 阻断 |

**CR 例外**：冻结期携带 `change_tickets` 中 `approved`、作用域匹配且处于有效期的 CR，可让 infra/batch
`enforce_change_control` 放行并审计；发布 `ensure_release_window_open` 始终拒绝封板期内生产发布。生产命令/发布硬门禁的
ITSM 紧急变更与 PAM JIT 仍由 `prod_gate` 独立校验，不由 `ChangeTicket` 替代。

### 全部真实读写点审计

| 表/路径 | 读点 | 写点 |
| --- | --- | --- |
{audit_rows}

> `backend/infra_ops/router.py` 与 `backend/itsm_hub/router.py` 中的同名 re-export 仅是兼容门面，不是额外读写路径。
> 迁移中的 `create(checkfirst=True)` 只建表，不写业务行。

### 跨模型回归护栏

`tests/test_freeze_model_consistency.py` 在隔离的临时 SQLite 元数据上实测：任一表放置全局活跃冻结时两门禁都拒绝；
无窗口、禁用、未来、过期以及精确 `ends_at` 边界两门禁都放行；`starts_at` 边界生效；应用/操作域定向冻结不越界；
序列化 `active` 与门禁一致；有效 `ChangeTicket` 仅豁免 infra，不解除发布封板。入口见 {test_refs}。
"""


def render_document() -> str:
    from sqlalchemy.orm import configure_mappers

    tables, owners = _load_metadata()
    configure_mappers()
    missing_meta = sorted(set(tables) - set(TABLE_META))
    stale_meta = sorted(set(TABLE_META) - set(tables))
    if missing_meta or stale_meta:
        raise RuntimeError(
            f"TABLE_META drift: missing annotations={missing_meta}; stale annotations={stale_meta}"
        )
    unknown_modules = sorted({owners[name] for name in tables} - set(MODULE_LABELS))
    if unknown_modules:
        raise RuntimeError(f"MODULE_LABELS missing modules: {unknown_modules}")
    grouped: dict[str, list[str]] = defaultdict(list)
    for name in sorted(tables):
        grouped[owners[name]].append(name)
    module_count = len(grouped)
    column_count = sum(len(table.columns) for table in tables.values())
    lines = [
        "# AETHER-OPS 数据模型与保留策略",
        "",
        "> 版本：3.1.0。本文的**表清单、归属模块与字段名**由 SQLAlchemy `Base.metadata` 自动生成；",
        "> 用途、保留策略与敏感级别由 `backend/scripts/generate_data_model.py` 中的人工注解维护。",
        "",
        "## 生成与校验",
        "",
        "```bash",
        "python -m backend.scripts.generate_data_model          # 重新生成 docs/DATA_MODEL.md",
        "python -m backend.scripts.generate_data_model --check  # 仅校验文档与 metadata/代码证据一致",
        "```",
        "",
        f"当前快照：**{len(tables)} 张表、{column_count} 个字段、{module_count} 个模型模块**。"
        "新增/删除 ORM 表而未同步注解时生成器会报错，不静默漏表。",
        "",
        "## 口径",
        "",
        "- **保留策略**：以当前 `backend/services/retention_service.py` 与 `backend/core/config.py` 的实现为准。"
        "“未纳入自动保留清理”不等于“永不删除”，表示业务删除、归档或合规处置未由该保留器自动执行。",
        "- **时间与删除**：已入业务审计哈希链的记录与 WORM/录像证据目录不进入自动清理；"
        "`OPS_AUDIT_RETENTION_DAYS`、`OPS_INBOX_RECEIPT_RETENTION_DAYS`、"
        "`OPS_PAM_GRANT_RETENTION_DAYS` 的 `0` 表示禁用该日龄策略；"
        "`OPS_MAX_METRIC_POINTS`、`OPS_MAX_LOG_ENTRIES` 按条数保留最新值。",
        "- **敏感级别**：`L1 公开`（运维锁/无业务信息）；`L2 内部`（常规业务与运行元数据）；"
        "`L3 敏感`（审计、变更审批、凭据元数据、日志/报告、部署与变量历史）；"
        "`L4 高敏感`（口令哈希、MFA/私钥/令牌、密文凭据或加密变量值）。所有表默认不对外公开。",
        "- **边界**：这是**表级**数据字典；具体列约束以 SQLAlchemy 模型及迁移为准，完整列名见文末字段索引。",
        "",
        _d54_section(),
        "## 按模块的数据字典",
        "",
    ]
    for module in MODULE_ORDER:
        names = grouped.get(module)
        if not names:
            continue
        lines.extend(
            [
                f"### {MODULE_LABELS[module]}（{len(names)} 张）",
                "",
                f"> 模型模块：`{module}`",
                "",
                "| 表名 | 字段数 | 用途 | 保留策略 | 敏感级别 |",
                "| --- | ---: | --- | --- | --- |",
            ]
        )
        for name in names:
            purpose, retention, level = TABLE_META[name]
            lines.append(
                f"| `{name}` | {len(tables[name].columns)} | {purpose} | {retention} | {SENSITIVITY_LABELS[level]} |"
            )
        lines.append("")
    lines.extend(
        [
            "## 附录：当前 metadata 字段索引",
            "",
            "字段名按 `Base.metadata` 中各表的声明顺序导出，不含类型与约束；类型与默认值以 ORM/迁移为准。",
            "",
        ]
    )
    for module in MODULE_ORDER:
        names = grouped.get(module)
        if not names:
            continue
        lines.extend([f"### {MODULE_LABELS[module]}", ""])
        for name in names:
            columns = ", ".join(f"`{column.name}`" for column in tables[name].columns)
            lines.append(f"- `{name}` ({len(tables[name].columns)})：{columns}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DOC_PATH, help="target Markdown path")
    parser.add_argument("--check", action="store_true", help="fail when the target differs from generated output")
    args = parser.parse_args()
    rendered = render_document()
    target = args.output if args.output.is_absolute() else ROOT / args.output
    if args.check:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current != rendered:
            print(f"[DRIFT] {target} is not in sync with metadata/annotations", file=sys.stderr)
            return 1
        print(f"[OK] {target} matches metadata/annotations")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"[OK] wrote {target} ({len(rendered.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
