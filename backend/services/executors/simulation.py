"""演练执行器：不连接任何外部系统，只演示流程与数据形态。

演练步骤的输出都带 ``executor="simulation"``、``simulated=True``，日志逐条说明哪些事情没有做。
演练得到的摘要、登记与"部署"都不是真实结果。
"""
from __future__ import annotations

import hashlib

from backend.services.executors.base import StepOutcome, simulation_output
from backend.services.executors.common import assert_prod_gate, current_image_digest, deploy_targets
from backend.services.registry_service import register_dev_image
from backend.services.variable_service import resolve_effective_variables


def deterministic_digest(app_code: str, version_ref: str, image_tag: str, git_commit: str, run_id: int) -> str:
    """演练摘要：由应用、版本与运行编号推导，只用于串联演练流程，不是任何真实镜像的 Digest。"""
    seed = f"{app_code}|{version_ref}|{image_tag}|{git_commit}|{run_id}".encode("utf-8")
    return "sha256:" + hashlib.sha256(seed).hexdigest()


def git_build(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    image_name = ctx.get("image_name") or app_obj.code
    image_tag = ctx.get("image_tag") or run.version_ref
    git_commit = ctx.get("git_commit") or f"sim-{run.id:04d}"
    digest = ctx.get("image_digest") or deterministic_digest(
        app_obj.code, run.version_ref, image_tag, git_commit, run.id
    )
    ctx.update({"image_name": image_name, "image_tag": image_tag, "git_commit": git_commit, "image_digest": digest})
    build_tool = step_config.get("build_tool", "docker")
    return simulation_output(
        [
            f"[SIMULATION] 未拉取源码，也未执行构建：仅生成演练制品元数据 (tool={build_tool}, version={run.version_ref})",
            f"[SIMULATION] 演练镜像: {image_name}:{image_tag} (commit={git_commit})",
            f"[SIMULATION] 演练摘要（由应用、版本与运行编号推导，不是真实镜像 Digest）: {digest}",
        ],
        {
            "build_tool": build_tool,
            "image_name": image_name,
            "image_tag": image_tag,
            "git_commit": git_commit,
            "image_digest": digest,
        },
    )


def push_dev_image(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    image_name = ctx.get("image_name") or app_obj.code
    image_tag = ctx.get("image_tag") or run.version_ref
    git_commit = ctx.get("git_commit") or f"sim-{run.id:04d}"
    digest = ctx.get("image_digest") or deterministic_digest(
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
    return simulation_output(
        [
            "[SIMULATION] 未向任何镜像库推送：仅在平台登记开发镜像记录",
            f"[SIMULATION] 登记记录: {dev_img.registry_url}/{dev_img.image_name}:{dev_img.image_tag} (image_id={dev_img.id})",
            f"[SIMULATION] 演练摘要: {dev_img.image_digest}（非真实 Digest）",
        ],
        {
            "dev_image_id": dev_img.id,
            "image_name": dev_img.image_name,
            "image_tag": dev_img.image_tag,
            "image_digest": dev_img.image_digest,
            "registry_url": dev_img.registry_url,
        },
    )


def paas_or_batch_deploy(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    target_env = str(step_config.get("target_env") or "prod").strip().lower()
    if target_env == "prod":
        assert_prod_gate(run, "生产部署")
    deploy_mode = str(step_config.get("deploy_mode") or "paas_rolling").strip()
    effective_vars = resolve_effective_variables(
        db,
        app_id=run.app_id,
        env=target_env,
        version_ref=run.version_ref,
        mask_secrets=True,
    )
    targets = deploy_targets(db, run.app_id, target_env)
    image_digest = current_image_digest(db, run, ctx)
    return simulation_output(
        [
            f"[SIMULATION] 本地演练：未连接任何集群或主机，未执行任何变更 (deploy_mode={deploy_mode}, env={target_env})",
            f"[SIMULATION] 生效变量数={len(effective_vars)}, 目标节点数={len(targets)}, digest={image_digest}",
            "[SIMULATION] 未执行健康探针检查；演练结果不代表真实部署结论",
        ],
        {
            "deploy_mode": deploy_mode,
            "target_env": target_env,
            "effective_variable_count": len(effective_vars),
            "target_servers": targets,
            "prod_image_id": run.prod_image_id,
            "image_digest": image_digest,
        },
    )
