from __future__ import annotations

from copy import deepcopy
from typing import Dict, List

# 步骤配置白名单：只收录引擎真正读取的键。尚未生效的配置项不入表——不提供"看着可配、实际无效"的开关。
# 接入新的执行器时在这里登记它读取的键，校验、默认值与前端目录都由这一处生成。
STEP_CONFIG_SCHEMAS: Dict[str, Dict[str, dict]] = {
    "git_build": {
        "build_tool": {"type": "enum", "values": ["docker", "tarball"], "default": "docker"},
        "hotfix": {"type": "bool", "default": False},
    },
    "push_dev_image": {
        "target_env": {"type": "enum", "values": ["dev"], "default": "dev"},
    },
    "ai_doc_audit": {
        "target_env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "preprod"},
    },
    "promote_image": {
        "source_env": {"type": "enum", "values": ["dev", "preprod"], "default": "dev"},
        "target_env": {"type": "enum", "values": ["preprod", "prod"], "default": "preprod"},
    },
    "qa_verify_and_freeze": {
        "target_env": {"type": "enum", "values": ["preprod"], "default": "preprod"},
    },
    "ops_approval": {
        "target_env": {"type": "enum", "values": ["prod"], "default": "prod"},
    },
    "paas_or_batch_deploy": {
        "deploy_mode": {"type": "enum", "values": ["paas_rolling", "batch_ssh"], "default": "paas_rolling"},
        "target_env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "prod"},
        "hotfix": {"type": "bool", "default": False},
        # Only a global admin may set or change a deploy command: it runs on real hosts.
        "deploy_command": {"type": "text", "max_length": 2000, "default": ""},
        "batch_ratio": {"type": "int", "min_value": 1, "max_value": 100, "default": 100},
        "health_check_port": {"type": "int", "min_value": 1, "max_value": 65535, "default": None},
    },
    "publish_announcement": {
        "env": {"type": "enum", "values": ["dev", "preprod", "prod"], "default": "prod"},
        "severity": {"type": "enum", "values": ["info", "warning", "critical"], "default": "info"},
    },
}

# 晋级只能逐级进行：目标环境决定唯一合法的来源环境。
PROMOTION_SOURCE_ENVS = {"preprod": "dev", "prod": "preprod"}

# 可点选积木步骤目录（前端零手写 YAML，直接点选/排序积木块）
STEP_CATALOG: List[dict] = [
    {
        "step_type": "git_build",
        "label": "代码拉取与制品构建",
        "category": "build",
        "role_hint": "dev",
        "description": "拉取 Git 源码并完成容器镜像/程序包构建，生成版本制品摘要。",
    },
    {
        "step_type": "push_dev_image",
        "label": "推送开发镜像 (dev)",
        "category": "registry",
        "role_hint": "dev",
        "description": "将构建镜像登记至开发环境 (dev) 镜像仓库并锁定 SHA256 Digest。",
    },
    {
        "step_type": "ai_doc_audit",
        "label": "AI 变更文档与变量预审",
        "category": "audit",
        "role_hint": "dev",
        "description": "对照平台分层变量与 CMDB 资产对变更文档执行自动预审与风险提示。",
    },
    {
        "step_type": "promote_image",
        "label": "三环境镜像晋级",
        "category": "registry",
        "role_hint": "dev/ops",
        "description": "严格保持 SHA256 Digest 不变，按 dev→preprod 或 preprod→prod 晋级镜像。",
    },
    {
        "step_type": "qa_verify_and_freeze",
        "label": "测试二次比对签核与冻结发布包",
        "category": "gate",
        "role_hint": "qa",
        "is_gate": True,
        "gate_type": "qa",
        "description": "测试角色执行文档二次比对、签核并冻结不可篡改 ReleaseBundle（强制 SoD）。",
    },
    {
        "step_type": "ops_approval",
        "label": "运维生产发布审批",
        "category": "gate",
        "role_hint": "ops",
        "is_gate": True,
        "gate_type": "ops",
        "description": "运维角色复核冻结发布包并审批生产变更窗口（强制与开发/测试三权分立 SoD）。",
    },
    {
        "step_type": "paas_or_batch_deploy",
        "label": "PaaS 容器 / 批量主机部署",
        "category": "deploy",
        "role_hint": "ops",
        "description": (
            "按生效变量与锁定镜像/程序介质执行部署；演练模式只演示流程，"
            "真实部署取决于平台是否已接入对应执行器。"
        ),
    },
    {
        "step_type": "publish_announcement",
        "label": "自动发布应用变更公告",
        "category": "notify",
        "role_hint": "ops",
        "description": (
            "发布完成后自动在应用工作台生成变更公告并记录发布包与镜像溯源；"
            "演练运行生成的公告会标明未实际部署。"
        ),
    },
]

for _item in STEP_CATALOG:
    _schema = STEP_CONFIG_SCHEMAS[_item["step_type"]]
    _item["default_config"] = {k: r["default"] for k, r in _schema.items() if r["default"] not in (False, None, "")}
    _item["config_schema"] = _schema

STEP_CATALOG_MAP: Dict[str, dict] = {item["step_type"]: item for item in STEP_CATALOG}

# 预置 3 套银行标准流水线模板（无需手写 YAML）
BANK_PIPELINE_TEMPLATES: List[dict] = [
    {
        "template_key": "bank_paas_standard",
        "name": "银行标准容器发布流水线",
        "description": (
            "适用于核心/渠道 PaaS 容器应用：开发构建推 dev → AI 文档预审 → 晋级 preprod → "
            "测试二次比对签核冻结 → 运维审批晋级 prod 滚动部署 → 自动发布公告。"
        ),
        "recommended_tier": "tier1",
        "stages": [
            {
                "name": "阶段 1：开发构建与推库",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "拉取代码并构建镜像",
                        "config": {"build_tool": "docker"},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "推送开发镜像仓库 (dev)",
                        "config": {"target_env": "dev"},
                    },
                ],
            },
            {
                "name": "阶段 2：AI 预审与准生产晋级",
                "steps": [
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "AI 变更文档参数预审",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：测试签核与冻结发布包",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试二次比对签核与冻结",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 4：运维审批与生产发布",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维生产发布审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "PaaS 生产滚动部署",
                        "config": {"deploy_mode": "paas_rolling", "target_env": "prod"},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "自动发布应用变更公告",
                        "config": {"env": "prod", "severity": "info"},
                    },
                ],
            },
        ],
    },
    {
        "template_key": "bank_vm_middleware_upgrade",
        "name": "传统虚机/中间件升级流水线",
        "description": (
            "适用于传统虚拟机集群与中间件升级：构建介质与基准镜像 → 文档预审 → "
            "准生产验收冻结 → 运维窗口审批 → 批量 SSH 分批升级 → 自动公告。"
        ),
        "recommended_tier": "tier2",
        "stages": [
            {
                "name": "阶段 1：介质构建与基线入库",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "打包升级程序介质",
                        "config": {"build_tool": "tarball"},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "登记开发基线制品 (dev)",
                        "config": {"target_env": "dev"},
                    },
                ],
            },
            {
                "name": "阶段 2：配置核验与预发演练",
                "steps": [
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "非 PaaS 节点变量预审",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "制品晋级至准生产 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：测试验收签核",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试二次比对与介质冻结",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 4：运维窗口审批与批量升级",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维变更窗口审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "制品晋级至生产 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "批量 SSH 虚机分批升级",
                        "config": {"deploy_mode": "batch_ssh", "target_env": "prod"},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "发布中间件升级完成公告",
                        "config": {"env": "prod", "severity": "warning"},
                    },
                ],
            },
        ],
    },
    {
        "template_key": "bank_hotfix_fasttrack",
        "name": "紧急热修复流水线",
        "description": (
            "适用于生产 P0/P1 故障紧急热修复：保留完整三环境晋级与三权分立 SoD 门禁，"
            "精简演练步骤实现快速受控上线。"
        ),
        "recommended_tier": "tier1",
        "stages": [
            {
                "name": "阶段 1：热修复快速构建",
                "steps": [
                    {
                        "step_type": "git_build",
                        "step_name": "热修复分支快速构建",
                        "config": {"build_tool": "docker", "hotfix": True},
                    },
                    {
                        "step_type": "push_dev_image",
                        "step_name": "推送热修复镜像 (dev)",
                        "config": {"target_env": "dev"},
                    },
                    {
                        "step_type": "ai_doc_audit",
                        "step_name": "热修复参数快速校验",
                        "config": {"target_env": "preprod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "快速晋级准生产 (dev → preprod)",
                        "config": {"source_env": "dev", "target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 2：测试紧急签核与冻结",
                "steps": [
                    {
                        "step_type": "qa_verify_and_freeze",
                        "step_name": "测试紧急验证与冻结包签核",
                        "config": {"target_env": "preprod"},
                    },
                ],
            },
            {
                "name": "阶段 3：运维应急审批与发布",
                "steps": [
                    {
                        "step_type": "ops_approval",
                        "step_name": "运维应急审批",
                        "config": {"target_env": "prod"},
                    },
                    {
                        "step_type": "promote_image",
                        "step_name": "镜像晋级生产 (preprod → prod)",
                        "config": {"source_env": "preprod", "target_env": "prod"},
                    },
                    {
                        "step_type": "paas_or_batch_deploy",
                        "step_name": "热修复生产快速部署",
                        "config": {"deploy_mode": "paas_rolling", "target_env": "prod", "hotfix": True},
                    },
                    {
                        "step_type": "publish_announcement",
                        "step_name": "发布热修复上线通告",
                        "config": {"env": "prod", "severity": "critical"},
                    },
                ],
            },
        ],
    },
]

BANK_TEMPLATES_MAP: Dict[str, dict] = {t["template_key"]: t for t in BANK_PIPELINE_TEMPLATES}


def list_pipeline_templates() -> dict:
    return {
        "templates": deepcopy(BANK_PIPELINE_TEMPLATES),
        "step_catalog": deepcopy(STEP_CATALOG),
    }
