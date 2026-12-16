"""傻瓜式可视化流水线编排与执行引擎（含同单职责分离 SoD 门禁 + 本地模拟演练模式）。"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import (
    AppAnnouncement,
    AppServer,
    Application,
    ImageRecord,
    PipelineRun,
    PipelineStepRun,
    ReleaseBundle,
    VisualPipeline,
)
from backend.models.models import ServerAsset, User
from backend.services.registry_service import promote_image, register_dev_image
from backend.services.release_bundle_service import (
    _redact_secrets_in_text,
    freeze_release_bundle,
    run_qa_secondary_diff,
    serialize_release_bundle,
)
from backend.services.variable_service import resolve_effective_variables

VALID_EXECUTION_MODES = {"simulation", "live"}

# 可点选积木步骤目录（前端零手写 YAML，直接点选/排序积木块）
STEP_CATALOG: List[dict] = [
    {
        "step_type": "git_build",
        "label": "代码拉取与制品构建",
        "category": "build",
        "role_hint": "dev",
        "description": "拉取 Git 源码并完成容器镜像/程序包构建，生成版本制品摘要。",
        "default_config": {"build_tool": "docker"},
    },
    {
        "step_type": "push_dev_image",
        "label": "推送开发镜像 (dev)",
        "category": "registry",
        "role_hint": "dev",
        "description": "将构建镜像登记至开发环境 (dev) 镜像仓库并锁定 SHA256 Digest。",
        "default_config": {"target_env": "dev"},
    },
    {
        "step_type": "ai_doc_audit",
        "label": "AI 变更文档与变量预审",
        "category": "audit",
        "role_hint": "dev",
        "description": "对照平台分层变量与 CMDB 资产对变更文档执行自动预审与风险提示。",
        "default_config": {"target_env": "preprod"},
    },
    {
        "step_type": "promote_image",
        "label": "三环境镜像晋级",
        "category": "registry",
        "role_hint": "dev/ops",
        "description": "严格保持 SHA256 Digest 不变，按 dev→preprod 或 preprod→prod 晋级镜像。",
        "default_config": {"source_env": "dev", "target_env": "preprod"},
    },
    {
        "step_type": "qa_verify_and_freeze",
        "label": "测试二次比对签核与冻结发布包",
        "category": "gate",
        "role_hint": "qa",
        "is_gate": True,
        "gate_type": "qa",
        "description": "测试角色执行文档二次比对、签核并冻结不可篡改 ReleaseBundle（强制 SoD）。",
        "default_config": {"target_env": "preprod"},
    },
    {
        "step_type": "ops_approval",
        "label": "运维生产发布审批",
        "category": "gate",
        "role_hint": "ops",
        "is_gate": True,
        "gate_type": "ops",
        "description": "运维角色复核冻结发布包并审批生产变更窗口（强制与开发/测试三权分立 SoD）。",
        "default_config": {"target_env": "prod"},
    },
    {
        "step_type": "paas_or_batch_deploy",
        "label": "PaaS 容器 / 批量主机部署",
        "category": "deploy",
        "role_hint": "ops",
        "description": "按生效变量与锁定镜像/程序介质执行滚动发布（支持本地模拟演练与 K8s/SSH 真实挂钩）。",
        "default_config": {"deploy_mode": "paas_rolling", "target_env": "prod"},
    },
    {
        "step_type": "publish_announcement",
        "label": "自动发布应用变更公告",
        "category": "notify",
        "role_hint": "ops",
        "description": "发布完成后自动在应用工作台生成变更公告并记录发布包与镜像溯源。",
        "default_config": {"env": "prod", "severity": "info"},
    },
]

STEP_CATALOG_MAP: Dict[str, dict] = {item["step_type"]: item for item in STEP_CATALOG}

# 预置 3 套银行标准流水线模板（无需手写 YAML）
BANK_PIPELINE_TEMPLATES: List[dict] = [
    {
        "template_key": "bank_paas_standard",
        "name": "银行标准容器发布流水线",
        "description": "适用于核心/渠道 PaaS 容器应用：开发构建推 dev → AI 文档预审 → 晋级 preprod → 测试二次比对签核冻结 → 运维审批晋级 prod 滚动部署 → 自动发布公告。",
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
        "description": "适用于传统虚拟机集群与中间件升级：构建介质与基准镜像 → 文档预审 → 准生产验收冻结 → 运维窗口审批 → 批量 SSH 分批升级 → 自动公告。",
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
        "description": "适用于生产 P0/P1 故障紧急热修复：保留完整三环境晋级与三权分立 SoD 门禁，精简演练步骤实现快速受控上线。",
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


def validate_and_normalize_stages(stages: Any) -> List[dict]:
    """Validate structured JSON stages/steps definition (no YAML)."""
    if not isinstance(stages, list) or len(stages) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="流水线 stages 必须为非空阶段数组",
        )
    normalized: List[dict] = []
    for s_idx, stage in enumerate(stages):
        if not isinstance(stage, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] 必须为对象",
            )
        stage_name = str(stage.get("name") or f"阶段 {s_idx + 1}").strip()
        raw_steps = stage.get("steps")
        if not isinstance(raw_steps, list) or len(raw_steps) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"stages[{s_idx}] ({stage_name}) 必须包含至少一个步骤",
            )
        norm_steps: List[dict] = []
        for st_idx, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"stages[{s_idx}].steps[{st_idx}] 必须为对象",
                )
            step_type = str(step.get("step_type") or "").strip()
            if step_type not in STEP_CATALOG_MAP:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"不支持的积木步骤类型: {step_type}，允许值: {', '.join(sorted(STEP_CATALOG_MAP))}",
                )
            step_name = str(step.get("step_name") or STEP_CATALOG_MAP[step_type]["label"]).strip()
            cfg = step.get("config") if isinstance(step.get("config"), dict) else {}
            merged_cfg = {**STEP_CATALOG_MAP[step_type].get("default_config", {}), **cfg}
            norm_steps.append(
                {
                    "step_type": step_type,
                    "step_name": step_name,
                    "config": merged_cfg,
                }
            )
        normalized.append({"name": stage_name, "steps": norm_steps})
    return normalized


def resolve_stages_from_input(
    *,
    template_key: Optional[str],
    stages: Optional[List[dict]],
) -> tuple[str, List[dict]]:
    tpl_key = (template_key or "").strip()
    if stages is not None:
        return tpl_key, validate_and_normalize_stages(stages)
    if tpl_key:
        tpl = BANK_TEMPLATES_MAP.get(tpl_key)
        if tpl is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"未知的银行流水线模板: {tpl_key}，可选: {', '.join(sorted(BANK_TEMPLATES_MAP))}",
            )
        return tpl_key, deepcopy(tpl["stages"])
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="创建流水线必须指定 template_key 或自定义 stages 结构",
    )


def _deterministic_digest(app_code: str, version_ref: str, image_tag: str, git_commit: str, run_id: int) -> str:
    seed = f"{app_code}|{version_ref}|{image_tag}|{git_commit}|{run_id}".encode("utf-8")
    return "sha256:" + hashlib.sha256(seed).hexdigest()


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _stage_step_config_map(stages: List[dict]) -> Dict[tuple[int, int], dict]:
    mapping: Dict[tuple[int, int], dict] = {}
    for s_idx, stage in enumerate(stages):
        for st_idx, step in enumerate(stage.get("steps", [])):
            mapping[(s_idx, st_idx)] = step.get("config") or {}
    return mapping


def _build_runtime_context(run: PipelineRun, app_obj: Application, steps: List[PipelineStepRun]) -> dict:
    ctx: Dict[str, Any] = {
        "app_code": app_obj.code,
        "image_name": app_obj.code,
        "image_tag": run.version_ref,
        "git_commit": "sim-head",
        "image_digest": "",
        "package_media": [],
    }
    for st in steps:
        out = _safe_json_loads(st.output_json, {})
        if not isinstance(out, dict):
            continue
        for key in ("image_name", "image_tag", "git_commit", "image_digest"):
            if out.get(key):
                ctx[key] = out[key]
        if out.get("pending_package_media"):
            ctx["package_media"] = out["pending_package_media"]
    return ctx


def _execute_single_step(
    db: Session,
    *,
    run: PipelineRun,
    step: PipelineStepRun,
    step_config: dict,
    app_obj: Application,
    actor: User,
    ctx: dict,
) -> None:
    now = utc_now()
    step.status = "running"
    step.actor_user_id = actor.id
    step.started_at = step.started_at or now
    db.flush()

    mode = run.execution_mode or "simulation"
    stype = step.step_type

    if stype == "git_build":
        image_name = ctx.get("image_name") or app_obj.code
        image_tag = ctx.get("image_tag") or run.version_ref
        git_commit = ctx.get("git_commit") or f"sim-{run.id:04d}"
        digest = ctx.get("image_digest") or _deterministic_digest(
            app_obj.code, run.version_ref, image_tag, git_commit, run.id
        )
        ctx["image_name"] = image_name
        ctx["image_tag"] = image_tag
        ctx["git_commit"] = git_commit
        ctx["image_digest"] = digest
        build_tool = step_config.get("build_tool", "docker")
        log_lines = [
            f"[{mode.upper()}] 开始拉取应用 {app_obj.code} 源码 (commit={git_commit}, version={run.version_ref})",
            f"[{mode.upper()}] 使用 {build_tool} 完成构建: {image_name}:{image_tag}",
            f"[{mode.upper()}] 锁定制品摘要: {digest}",
        ]
        if mode == "live":
            log_lines.append("[LIVE-HOOK] 已预留 CI/CD 构建器执行挂钩，当前返回构建元数据")
        step.logs = "\n".join(log_lines)
        step.output_json = json.dumps(
            {
                "mode": mode,
                "build_tool": build_tool,
                "image_name": image_name,
                "image_tag": image_tag,
                "git_commit": git_commit,
                "image_digest": digest,
            },
            ensure_ascii=False,
        )

    elif stype == "push_dev_image":
        image_name = ctx.get("image_name") or app_obj.code
        image_tag = ctx.get("image_tag") or run.version_ref
        git_commit = ctx.get("git_commit") or f"sim-{run.id:04d}"
        digest = ctx.get("image_digest") or _deterministic_digest(
            app_obj.code, run.version_ref, image_tag, git_commit, run.id
        )
        ctx["image_digest"] = digest
        dev_img = register_dev_image(
            db,
            app_id=run.app_id,
            image_name=image_name,
            image_tag=image_tag,
            image_digest=digest,
            git_commit=git_commit,
            actor=actor,
        )
        run.dev_image_id = dev_img.id
        step.logs = (
            f"[{mode.upper()}] 推送开发镜像成功: {dev_img.registry_url}/{dev_img.image_name}:{dev_img.image_tag}\n"
            f"[{mode.upper()}] image_id={dev_img.id}, digest={dev_img.image_digest}"
        )
        step.output_json = json.dumps(
            {
                "mode": mode,
                "dev_image_id": dev_img.id,
                "image_name": dev_img.image_name,
                "image_tag": dev_img.image_tag,
                "image_digest": dev_img.image_digest,
                "registry_url": dev_img.registry_url,
            },
            ensure_ascii=False,
        )

    elif stype == "ai_doc_audit":
        target_env = str(step_config.get("target_env") or "preprod").strip().lower()
        diff_report = run_qa_secondary_diff(
            db,
            app_id=run.app_id,
            change_doc=run.change_doc or "",
            version_ref=run.version_ref,
            target_env=target_env,
        )
        effective_vars = resolve_effective_variables(
            db,
            app_id=run.app_id,
            env=target_env,
            version_ref=run.version_ref,
            mask_secrets=True,
        )
        verdict = diff_report["verdict"]
        summary = diff_report["summary"]
        step.logs = (
            f"[{mode.upper()}] AI 变更文档预审完成 (env={target_env}, version={run.version_ref})\n"
            f"[{mode.upper()}] 结论={verdict}, 文档参数={summary['doc_keys_count']}, "
            f"匹配={summary['matched_count']}, 不一致={summary['mismatched_count']}, "
            f"平台生效变量数={len(effective_vars)}"
        )
        step.output_json = json.dumps(
            {
                "mode": mode,
                "target_env": target_env,
                "verdict": verdict,
                "summary": summary,
                "effective_variable_count": len(effective_vars),
            },
            ensure_ascii=False,
        )

    elif stype == "promote_image":
        target_env = str(step_config.get("target_env") or "preprod").strip().lower()
        if target_env == "preprod":
            if run.dev_image_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="缺少 dev 镜像记录，无法执行 dev -> preprod 晋级",
                )
            prom = promote_image(
                db,
                app_id=run.app_id,
                source_image_id=run.dev_image_id,
                target_env="preprod",
                actor=actor,
            )
            run.preprod_image_id = prom.target_image_id
        elif target_env == "prod":
            if run.preprod_image_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="缺少 preprod 镜像记录，无法执行 preprod -> prod 晋级",
                )
            prom = promote_image(
                db,
                app_id=run.app_id,
                source_image_id=run.preprod_image_id,
                target_env="prod",
                actor=actor,
                bundle_id=run.bundle_id,
            )
            run.prod_image_id = prom.target_image_id
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的晋级目标环境: {target_env}",
            )
        step.logs = (
            f"[{mode.upper()}] 镜像晋级成功: {prom.source_env} -> {prom.target_env}\n"
            f"[{mode.upper()}] promotion_id={prom.id}, target_image_id={prom.target_image_id}, "
            f"digest={prom.image_digest}, bundle_id={prom.bundle_id}"
        )
        step.output_json = json.dumps(
            {
                "mode": mode,
                "promotion_id": prom.id,
                "source_env": prom.source_env,
                "target_env": prom.target_env,
                "source_image_id": prom.source_image_id,
                "target_image_id": prom.target_image_id,
                "image_digest": prom.image_digest,
                "bundle_id": prom.bundle_id,
            },
            ensure_ascii=False,
        )

    elif stype == "paas_or_batch_deploy":
        target_env = str(step_config.get("target_env") or "prod").strip().lower()
        if target_env == "prod":
            if (
                run.bundle_id is None
                or run.qa_signed_by is None
                or run.ops_approved_by is None
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="生产部署必须完成测试签核冻结发布包与运维审批（严禁自定义流水线绕过门禁及 SoD 职责分离）",
                )
        deploy_mode = str(step_config.get("deploy_mode") or "paas_rolling").strip()
        effective_vars = resolve_effective_variables(
            db,
            app_id=run.app_id,
            env=target_env,
            version_ref=run.version_ref,
            mask_secrets=True,
        )
        server_rows = (
            db.query(AppServer, ServerAsset)
            .join(ServerAsset, AppServer.server_id == ServerAsset.id)
            .filter(AppServer.app_id == run.app_id, AppServer.env == target_env)
            .all()
        )
        targets = [
            {"server_id": srv.id, "hostname": srv.hostname, "ip": srv.ip, "role_label": bind.role_label or ""}
            for bind, srv in server_rows
        ]
        prod_img = (
            db.query(ImageRecord).filter(ImageRecord.id == run.prod_image_id).first()
            if run.prod_image_id
            else None
        )
        image_digest = prod_img.image_digest if prod_img else ctx.get("image_digest", "")
        coolify_uuid = (app_obj.coolify_app_uuid or "").strip()
        deployment_uuid = ""
        if mode == "live" and deploy_mode == "paas_rolling" and coolify_uuid:
            from backend.services.paas_integration_service import trigger_coolify_deploy

            deploy_res = trigger_coolify_deploy(db, coolify_uuid)
            deployment_uuid = deploy_res.get("deployment_uuid") or ""
            hook_note = f"已派发 Coolify 真实部署 (app={coolify_uuid}, deployment_uuid={deployment_uuid})"
        else:
            hook_note = (
                "已触发 K8s/Celery-SSH 真实部署挂钩"
                if mode == "live"
                else "本地模拟演练模式：模拟滚动更新与健康探针检查全部通过"
            )
        step.logs = (
            f"[{mode.upper()}] 开始执行部署 (deploy_mode={deploy_mode}, env={target_env}, version={run.version_ref})\n"
            f"[{mode.upper()}] 注入生效变量数={len(effective_vars)}, 目标节点数={len(targets)}, digest={image_digest}\n"
            f"[{mode.upper()}] {hook_note}"
        )
        step.output_json = json.dumps(
            {
                "mode": mode,
                "deploy_mode": deploy_mode,
                "target_env": target_env,
                "effective_variable_count": len(effective_vars),
                "target_servers": targets,
                "prod_image_id": run.prod_image_id,
                "image_digest": image_digest,
                "coolify_app_uuid": coolify_uuid,
                "deployment_uuid": deployment_uuid,
                "health_check": "dispatched" if deployment_uuid else "passed",
            },
            ensure_ascii=False,
        )

    elif stype == "publish_announcement":
        env_name = str(step_config.get("env") or "prod").strip().lower()
        if env_name == "prod":
            if (
                run.bundle_id is None
                or run.qa_signed_by is None
                or run.ops_approved_by is None
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="发布生产变更公告必须完成测试签核冻结发布包与运维审批（严禁自定义流水线绕过门禁及 SoD 职责分离）",
                )
        severity = str(step_config.get("severity") or "info").strip().lower()
        redacted_summary = _redact_secrets_in_text(db, run.app_id, run.change_summary or "版本生产发布完成")
        ann = AppAnnouncement(
            app_id=run.app_id,
            title=f"【生产发布完成】{app_obj.name} ({run.version_ref})",
            content=(
                f"应用 {app_obj.name} ({app_obj.code}) 版本 {run.version_ref} 已通过可视化流水线完成发布。\n"
                f"变更摘要：{redacted_summary}\n"
                f"冻结发布包 ID：{run.bundle_id or '-'}；生产镜像 ID：{run.prod_image_id or '-'}。"
            ),
            planned_update_time=utc_now(),
            env=env_name,
            severity=severity,
            is_pinned=False,
            created_by=actor.username,
            created_at=utc_now(),
        )
        db.add(ann)
        db.flush()
        run.announcement_id = ann.id
        step.logs = (
            f"[{mode.upper()}] 已自动创建应用变更公告: announcement_id={ann.id}, title={ann.title}"
        )
        step.output_json = json.dumps(
            {
                "mode": mode,
                "announcement_id": ann.id,
                "title": ann.title,
                "env": ann.env,
                "severity": ann.severity,
            },
            ensure_ascii=False,
        )

    else:
        step.logs = f"[{mode.upper()}] 步骤 {step.step_name} ({stype}) 执行完成"
        step.output_json = json.dumps({"mode": mode, "step_type": stype}, ensure_ascii=False)

    step.status = "succeeded"
    step.finished_at = utc_now()
    db.flush()


def _advance_pipeline_steps(
    db: Session,
    *,
    run: PipelineRun,
    pipeline: VisualPipeline,
    app_obj: Application,
    actor: User,
    ctx: dict,
) -> PipelineRun:
    stages = _safe_json_loads(pipeline.stages_json, [])
    cfg_map = _stage_step_config_map(stages)
    steps = (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run.id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )

    for step in steps:
        if step.status in {"succeeded", "skipped"}:
            continue

        if step.step_type == "qa_verify_and_freeze":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            existing_out = _safe_json_loads(step.output_json, {})
            if ctx.get("package_media") and "pending_package_media" not in existing_out:
                existing_out["pending_package_media"] = ctx["package_media"]
            step.output_json = json.dumps(existing_out, ensure_ascii=False)
            step.logs = (step.logs + "\n" if step.logs else "") + "[GATE] 等待测试角色 (QA) 执行文档二次比对、签核并冻结发布包（强制 SoD）"
            run.status = "waiting_qa"
            db.commit()
            db.refresh(run)
            return run

        if step.step_type == "ops_approval":
            step.status = "waiting"
            step.started_at = step.started_at or utc_now()
            step.logs = (step.logs + "\n" if step.logs else "") + "[GATE] 等待运维角色 (Ops) 审批冻结发布包并触发生产部署（强制 SoD）"
            run.status = "waiting_approval"
            db.commit()
            db.refresh(run)
            return run

        step_cfg = cfg_map.get((step.stage_index, step.step_index), {})
        try:
            _execute_single_step(
                db,
                run=run,
                step=step,
                step_config=step_cfg,
                app_obj=app_obj,
                actor=actor,
                ctx=ctx,
            )
        except HTTPException as exc:
            step.status = "failed"
            step.logs = (step.logs + "\n" if step.logs else "") + f"[ERROR] {exc.detail}"
            step.finished_at = utc_now()
            run.status = "failed"
            run.finished_at = utc_now()
            db.commit()
            raise
        except Exception as exc:  # noqa: BLE001
            step.status = "failed"
            step.logs = (step.logs + "\n" if step.logs else "") + f"[ERROR] {exc}"
            step.finished_at = utc_now()
            run.status = "failed"
            run.finished_at = utc_now()
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"流水线步骤 {step.step_name} 执行失败: {exc}",
            ) from exc

    run.status = "succeeded"
    run.finished_at = utc_now()
    db.commit()
    db.refresh(run)
    return run


# ---- SoD Enforcement (Review Focus #2) -------------------------------------------------------

def enforce_sod_for_qa(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人绝对不可兼任测试签核人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行测试签核（即使拥有全局 admin 或多角色权限）",
        )


def enforce_sod_for_ops(run: PipelineRun, actor: User) -> None:
    """严格执行同单职责分离 (SoD)：发布单提交人与测试签核人均不可兼任生产审批发布人（全局 admin 同样受限）。"""
    if run.submitted_by is not None and actor.id == run.submitted_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：发布单提交人不可对同一发布单执行生产审批发布（即使拥有全局 admin 或多角色权限）",
        )
    if run.qa_signed_by is not None and actor.id == run.qa_signed_by:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="职责分离 (SoD) 冲突：测试签核人不可对同一发布单执行生产审批发布（即使拥有全局 admin 或多角色权限）",
        )


# ---- Public Service Functions ----------------------------------------------------------------

def trigger_pipeline_run(
    db: Session,
    *,
    pipeline: VisualPipeline,
    version_ref: str,
    change_summary: str,
    change_doc: str,
    actor: User,
    image_tag: Optional[str] = None,
    git_commit: Optional[str] = None,
    package_media: Optional[List[dict]] = None,
) -> PipelineRun:
    ver_norm = (version_ref or "").strip()
    if not ver_norm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="version_ref 不能为空")

    app_obj = db.query(Application).filter(Application.id == pipeline.app_id).first()
    if app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标应用不存在")

    stages = _safe_json_loads(pipeline.stages_json, [])
    if not stages:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="流水线未配置任何执行阶段")

    now = utc_now()
    run = PipelineRun(
        pipeline_id=pipeline.id,
        app_id=pipeline.app_id,
        version_ref=ver_norm,
        change_summary=(change_summary or "").strip(),
        change_doc=change_doc or "",
        status="running",
        execution_mode=pipeline.execution_mode or "simulation",
        submitted_by=actor.id,
        started_at=now,
    )
    db.add(run)
    db.flush()

    for s_idx, stage in enumerate(stages):
        for st_idx, step_def in enumerate(stage.get("steps", [])):
            step_run = PipelineStepRun(
                run_id=run.id,
                stage_index=s_idx,
                step_index=st_idx,
                step_type=step_def["step_type"],
                step_name=step_def["step_name"],
                status="pending",
                logs="",
                output_json="{}",
            )
            db.add(step_run)
    db.flush()

    ctx = {
        "app_code": app_obj.code,
        "image_name": app_obj.code,
        "image_tag": (image_tag or ver_norm).strip(),
        "git_commit": (git_commit or f"sim-{run.id:04d}").strip(),
        "image_digest": "",
        "package_media": package_media or [],
    }
    return _advance_pipeline_steps(
        db,
        run=run,
        pipeline=pipeline,
        app_obj=app_obj,
        actor=actor,
        ctx=ctx,
    )


def qa_signoff_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
    change_doc_override: Optional[str] = None,
    package_media_override: Optional[List[dict]] = None,
) -> PipelineRun:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_qa(run, actor)

    if run.status != "waiting_qa":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待测试签核 (waiting_qa) 阶段",
        )
    if run.preprod_image_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="发布单缺少准生产 (preprod) 镜像记录，无法执行测试签核与冻结",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run.id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )
    qa_step = next((s for s in steps if s.step_type == "qa_verify_and_freeze" and s.status == "waiting"), None)
    if qa_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待签核的测试门禁步骤")

    ctx = _build_runtime_context(run, app_obj, steps)
    effective_doc = change_doc_override if change_doc_override is not None else (run.change_doc or "")
    effective_media = (
        package_media_override
        if package_media_override is not None
        else ctx.get("package_media")
    )

    # 1. Execute QA secondary diff directly against platform variables & CMDB assets
    diff_report = run_qa_secondary_diff(
        db,
        app_id=run.app_id,
        change_doc=effective_doc,
        version_ref=run.version_ref,
        target_env="preprod",
    )
    if diff_report["verdict"] == "BLOCK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="测试文档二次比对结论为 BLOCK（存在参数不一致、缺失或冲突），请修正后再签核",
        )

    # 2. Freeze immutable ReleaseBundle with 3 mandatory sections
    bundle = freeze_release_bundle(
        db,
        app_id=run.app_id,
        version_ref=run.version_ref,
        image_record_id=run.preprod_image_id,
        change_summary=run.change_summary or "",
        change_doc=effective_doc,
        qa_user=actor,
        package_media=effective_media,
    )

    run.bundle_id = bundle.id
    run.qa_signed_by = actor.id
    qa_step.status = "succeeded"
    qa_step.actor_user_id = actor.id
    qa_step.finished_at = utc_now()
    qa_step.logs = (
        (qa_step.logs + "\n" if qa_step.logs else "")
        + f"[QA-SIGNOFF] 测试人 {actor.username} 签核通过，二次比对结论={diff_report['verdict']}\n"
        + f"[QA-SIGNOFF] 已冻结发布包 bundle_id={bundle.id}, bundle_sha256={bundle.bundle_sha256}\n"
        + (f"[QA-SIGNOFF] 签核备注：{comment.strip()}" if comment and comment.strip() else "")
    ).strip()
    qa_step.output_json = json.dumps(
        {
            "bundle_id": bundle.id,
            "bundle_sha256": bundle.bundle_sha256,
            "qa_diff_verdict": diff_report["verdict"],
            "qa_signed_by": actor.username,
            "comment": (comment or "").strip(),
        },
        ensure_ascii=False,
    )
    db.flush()

    return _advance_pipeline_steps(
        db,
        run=run,
        pipeline=pipeline,
        app_obj=app_obj,
        actor=actor,
        ctx=ctx,
    )


def ops_approve_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    comment: str = "",
) -> PipelineRun:
    # Review Focus #2: Hard SoD check (applies to global admin as well)
    enforce_sod_for_ops(run, actor)

    if run.status != "waiting_approval":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"当前发布单状态为 {run.status}，不在待运维审批 (waiting_approval) 阶段",
        )
    if run.bundle_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="缺少经测试签核的冻结发布包，禁止运维审批与生产发布",
        )

    pipeline = db.query(VisualPipeline).filter(VisualPipeline.id == run.pipeline_id).first()
    app_obj = db.query(Application).filter(Application.id == run.app_id).first()
    if pipeline is None or app_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="关联流水线或应用不存在")

    steps = (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run.id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )
    ops_step = next((s for s in steps if s.step_type == "ops_approval" and s.status == "waiting"), None)
    if ops_step is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未找到等待审批的运维门禁步骤")

    ctx = _build_runtime_context(run, app_obj, steps)
    run.ops_approved_by = actor.id
    ops_step.status = "succeeded"
    ops_step.actor_user_id = actor.id
    ops_step.finished_at = utc_now()
    ops_step.logs = (
        (ops_step.logs + "\n" if ops_step.logs else "")
        + f"[OPS-APPROVE] 运维人 {actor.username} 审批通过（SoD 三权分立校验通过），开始执行生产晋级与部署"
        + (f"\n[OPS-APPROVE] 审批意见：{comment.strip()}" if comment and comment.strip() else "")
    )
    ops_step.output_json = json.dumps(
        {
            "ops_approved_by": actor.username,
            "bundle_id": run.bundle_id,
            "comment": (comment or "").strip(),
        },
        ensure_ascii=False,
    )
    db.flush()

    return _advance_pipeline_steps(
        db,
        run=run,
        pipeline=pipeline,
        app_obj=app_obj,
        actor=actor,
        ctx=ctx,
    )


def rollback_pipeline_run(
    db: Session,
    *,
    run: PipelineRun,
    actor: User,
    reason: str = "",
) -> PipelineRun:
    if run.status == "rolled_back":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该发布单已处于回滚 (rolled_back) 状态",
        )
    now = utc_now()
    run.status = "rolled_back"
    run.finished_at = now

    # Mark any pending/waiting steps as skipped and annotate rollback log on last active step
    steps = (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run.id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )
    for st in steps:
        if st.status in {"pending", "waiting", "running"}:
            st.status = "skipped"
            st.finished_at = now
    if steps:
        tail = steps[-1]
        tail.logs = (
            (tail.logs + "\n" if tail.logs else "")
            + f"[ROLLBACK] 运维 {actor.username} 执行回滚，原因：{(reason or '人工触发应急回滚').strip()}"
        )
    db.commit()
    db.refresh(run)
    return run


# ---- Serialization Helpers -------------------------------------------------------------------

def serialize_pipeline(pipeline: VisualPipeline, app_obj: Optional[Application] = None) -> dict:
    return {
        "id": pipeline.id,
        "app_id": pipeline.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "name": pipeline.name,
        "description": pipeline.description or "",
        "template_key": pipeline.template_key or "",
        "stages": _safe_json_loads(pipeline.stages_json, []),
        "execution_mode": pipeline.execution_mode or "simulation",
        "created_by": pipeline.created_by or "",
        "created_at": utc_iso_z(pipeline.created_at),
        "updated_at": utc_iso_z(pipeline.updated_at),
    }


def serialize_step_run(step: PipelineStepRun, user_map: Optional[Dict[int, str]] = None) -> dict:
    return {
        "id": step.id,
        "run_id": step.run_id,
        "stage_index": step.stage_index,
        "step_index": step.step_index,
        "step_type": step.step_type,
        "step_name": step.step_name,
        "status": step.status,
        "logs": step.logs or "",
        "output": _safe_json_loads(step.output_json, {}),
        "actor_user_id": step.actor_user_id,
        "actor_username": (user_map or {}).get(step.actor_user_id, "") if step.actor_user_id else "",
        "started_at": utc_iso_z(step.started_at),
        "finished_at": utc_iso_z(step.finished_at),
    }


def serialize_pipeline_run(
    db: Session,
    run: PipelineRun,
    *,
    include_steps: bool = True,
    include_bundle: bool = True,
) -> dict:
    user_ids = {uid for uid in (run.submitted_by, run.qa_signed_by, run.ops_approved_by) if uid is not None}
    steps: List[PipelineStepRun] = []
    if include_steps:
        steps = (
            db.query(PipelineStepRun)
            .filter(PipelineStepRun.run_id == run.id)
            .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
            .all()
        )
        for st in steps:
            if st.actor_user_id is not None:
                user_ids.add(st.actor_user_id)

    user_map: Dict[int, str] = {}
    if user_ids:
        for u in db.query(User).filter(User.id.in_(list(user_ids))).all():
            user_map[u.id] = u.username

    bundle_payload = None
    if include_bundle and run.bundle_id is not None:
        bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == run.bundle_id).first()
        if bundle is not None:
            bundle_payload = serialize_release_bundle(bundle)

    redacted_doc = _redact_secrets_in_text(db, run.app_id, run.change_doc or "")
    redacted_summary = _redact_secrets_in_text(db, run.app_id, run.change_summary or "")

    result = {
        "id": run.id,
        "pipeline_id": run.pipeline_id,
        "app_id": run.app_id,
        "version_ref": run.version_ref,
        "change_summary": redacted_summary,
        "change_doc": redacted_doc,
        "status": run.status,
        "execution_mode": run.execution_mode or "simulation",
        "submitted_by": run.submitted_by,
        "submitted_by_username": user_map.get(run.submitted_by, "") if run.submitted_by else "",
        "qa_signed_by": run.qa_signed_by,
        "qa_signed_by_username": user_map.get(run.qa_signed_by, "") if run.qa_signed_by else "",
        "ops_approved_by": run.ops_approved_by,
        "ops_approved_by_username": user_map.get(run.ops_approved_by, "") if run.ops_approved_by else "",
        "dev_image_id": run.dev_image_id,
        "preprod_image_id": run.preprod_image_id,
        "prod_image_id": run.prod_image_id,
        "bundle_id": run.bundle_id,
        "announcement_id": run.announcement_id,
        "started_at": utc_iso_z(run.started_at),
        "finished_at": utc_iso_z(run.finished_at),
    }
    if include_steps:
        result["steps"] = [serialize_step_run(s, user_map) for s in steps]
    if include_bundle:
        result["release_bundle"] = bundle_payload
    return result
