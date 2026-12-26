"""真实的批量部署：分批在目标主机上执行部署命令，接现有批量引擎，结果如实回报。

只有同时满足以下条件才会真的在主机上执行；任何一条不满足都拒绝并说明原因，且不会先执行一部分：
- 运行处于真实执行模式，且基于已冻结的发布包（镜像来自真实镜像库，不是演练库）；
- 目标主机已接入真实 SSH（或在允许且由全局管理员审批时，管控节点本机）；
- 部署命令由全局管理员配置，且不属于需要人工二次确认或被拦截的命令。

批次之间做真实的健康探测：没有配置探测端口就如实写"未探测"，不会写"通过"。
"""
from __future__ import annotations

import json
import math
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.models.bank_platform import AppServer, ImageRecord, PipelineRun, ReleaseBundle
from backend.models.models import BatchJob, ServerAsset, User
from backend.services import batch_service
from backend.services.command_guard import assess_command
from backend.services.executors.base import (
    EXECUTOR_LIVE,
    EXECUTOR_NOT_CONFIGURED,
    StepOutcome,
    blocked_output,
    live_output,
)
from backend.services.executors.common import assert_prod_gate
from backend.services.pipeline.support import assert_live_lease

REAL_SSH_AUTH_TYPES = ("password", "key")

# Placeholders filled with artifact identifiers. Anything else in braces is a mistake that must
# not reach a shell unnoticed.
PLACEHOLDERS = ("version", "image", "digest")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
# Substituted values may only contain these characters, so they cannot break out of the argument
# they are placed in.
_SAFE_VALUE_RE = re.compile(r"^[A-Za-z0-9._:/@-]{1,512}$")
_HEALTH_PROBE_TIMEOUT_SECONDS = 3.0


def _save_progress(db, ctx: dict, output: dict) -> None:
    step = ctx.get("_pipeline_step")
    if step is not None:
        step.output_json = json.dumps(output, ensure_ascii=False)
        db.commit()


def _previous_output(ctx: dict) -> dict:
    step = ctx.get("_pipeline_step")
    if step is None:
        return {}
    try:
        value = json.loads(step.output_json or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def tcp_probe(ip: str, port: int, timeout: float = _HEALTH_PROBE_TIMEOUT_SECONDS) -> Tuple[bool, str]:
    """Open a TCP connection to ip:port. Says only whether the port answered, nothing more."""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True, "端口可连接"
    except OSError as exc:
        return False, f"{type(exc).__name__}: {exc}"


def resolve_command(template: str, *, version_ref: str, image: ImageRecord) -> str:
    """Fill the artifact placeholders of a deploy command.

    Raises ValueError for an unknown placeholder or a value that is not a plain identifier: the
    command may only be changed by these known values.
    """
    values = {
        "version": version_ref,
        "image": f"{image.image_name}:{image.image_tag}",
        "digest": image.image_digest,
    }
    for name in _PLACEHOLDER_RE.findall(template):
        if name not in PLACEHOLDERS:
            raise ValueError(
                f"部署命令含不支持的占位符 {{{name}}}；可用: " + ", ".join(f"{{{name}}}" for name in PLACEHOLDERS)
            )
        if not _SAFE_VALUE_RE.match(values[name]):
            raise ValueError(f"占位符 {{{name}}} 的取值含不允许的字符，拒绝拼接命令")
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)


def live_targets(db, app_id: int, target_env: str) -> List[dict]:
    """Hosts bound to the application in the environment, with how they can be reached."""
    rows = (
        db.query(AppServer, ServerAsset)
        .join(ServerAsset, AppServer.server_id == ServerAsset.id)
        .filter(AppServer.app_id == app_id, AppServer.env == target_env)
        .order_by(ServerAsset.hostname.asc())
        .all()
    )
    return [
        {"id": srv.id, "hostname": srv.hostname, "ip": srv.ip, "auth_type": srv.auth_type or "simulated"}
        for _bind, srv in rows
    ]


def unreachable_targets(targets: List[dict], actor: User) -> List[Tuple[str, str]]:
    """(hostname, why) for every target that cannot be used for a real deployment."""
    refused: List[Tuple[str, str]] = []
    for target in targets:
        auth_type = target["auth_type"]
        if auth_type in REAL_SSH_AUTH_TYPES:
            continue
        if auth_type == "local":
            if not settings.ALLOW_LOCAL_EXEC:
                refused.append((target["hostname"], "管控节点本机执行已被全局禁用 (OPS_ALLOW_LOCAL_EXEC=false)"))
            elif actor.role != "admin":
                refused.append((target["hostname"], "在管控节点本机执行需要全局管理员审批"))
            continue
        refused.append((target["hostname"], f"未接入真实 SSH (auth_type={auth_type})"))
    return refused


def live_batch_deploy(db, *, run: PipelineRun, step_config: dict, app_obj, actor: User, ctx: dict) -> StepOutcome:
    target_env = str(step_config.get("target_env") or "prod").strip().lower()
    if target_env == "prod":
        assert_prod_gate(run, "生产部署")

    deploy_mode = str(step_config.get("deploy_mode") or "paas_rolling").strip()
    coolify_uuid = (app_obj.coolify_app_uuid or "").strip()
    if deploy_mode == "paas_rolling" and coolify_uuid:
        # PaaS 滚动发布：应用绑定了 Coolify 时走真实派发（与主干 PaaS/GitOps 集成一致）；
        # 未绑定时继续落到下面的“未配置部署命令”，不编造成功。
        from backend.services.paas_integration_service import get_coolify_deployment, trigger_coolify_deploy

        previous = _previous_output(ctx)
        deployment_uuid = str(previous.get("deployment_uuid") or "")
        assert_live_lease(run, ctx.get("_lease_guard"))
        if not deployment_uuid:
            deploy_res = trigger_coolify_deploy(db, coolify_uuid)
            deployment_uuid = str(deploy_res.get("deployment_uuid") or "")
        log_lines: List[str] = [
            f"[LIVE] 派发 Coolify 真实部署 (app={coolify_uuid}, env={target_env}, version={run.version_ref})",
            f"[LIVE] Coolify deployment_uuid={deployment_uuid or '—'}",
        ]
        output = {
            "deploy_mode": "paas_rolling",
            "target_env": target_env,
            "coolify_app_uuid": coolify_uuid,
            "deployment_uuid": deployment_uuid,
            "health_check": "dispatched",
            "status": "queued",
        }
        _save_progress(db, ctx, output)
        if not deployment_uuid:
            return blocked_output(
                log_lines + ["[ERROR] Coolify 未返回 deployment_uuid，无法核验部署终态"],
                {**output, "health_check": "dispatch_failed"},
                detail="Coolify 派发缺少 deployment_uuid",
                status=502,
            )
        deadline = time.monotonic() + int(settings.COOLIFY_DEPLOY_TIMEOUT_SECONDS)
        terminal = ""
        while time.monotonic() < deadline:
            assert_live_lease(run, ctx.get("_lease_guard"))
            current = get_coolify_deployment(db, coolify_uuid, deployment_uuid)
            terminal = str(current.get("status") or "unknown").lower()
            log_lines.append(f"[LIVE] Coolify deployment={deployment_uuid} status={terminal}")
            if terminal in {"succeeded", "success", "finished", "completed"}:
                output.update({"health_check": "succeeded", "status": terminal})
                _save_progress(db, ctx, output)
                assert_live_lease(run, ctx.get("_lease_guard"))
                return live_output(log_lines, output)
            if terminal in {"failed", "failure", "error", "cancelled", "canceled", "not_found", "unknown"}:
                output.update({"health_check": "failed", "status": terminal})
                _save_progress(db, ctx, output)
                return blocked_output(
                    log_lines,
                    output,
                    detail=f"Coolify 部署终态失败: {terminal}",
                    status=502,
                )
            if terminal not in {"queued", "pending", "running", "in_progress", "deploying"}:
                output.update({"health_check": "unknown", "status": terminal})
                _save_progress(db, ctx, output)
                return blocked_output(log_lines, output, detail=f"Coolify 返回未知状态: {terminal}", status=502)
            time.sleep(max(1, int(settings.COOLIFY_DEPLOY_POLL_SECONDS)))
        output.update({"health_check": "timeout", "status": terminal or "queued"})
        _save_progress(db, ctx, output)
        return blocked_output(
            log_lines,
            output,
            detail=f"Coolify 部署等待终态超时（最后状态={terminal or 'queued'}）",
            status=504,
        )

    template = str(step_config.get("deploy_command") or "").strip()
    if not template:
        return StepOutcome(
            "failed",
            "\n".join(
                [
                    "[NOT-CONFIGURED] 批量部署在真实执行模式下未配置部署命令，未执行任何操作。",
                    "[NOT-CONFIGURED] 部署命令只能由全局管理员在流水线的部署步骤里配置。",
                ]
            ),
            {
                "executor": EXECUTOR_NOT_CONFIGURED,
                "executor_status": EXECUTOR_NOT_CONFIGURED,
                "simulated": False,
            },
            failure_status=501,
            failure_detail="批量部署未配置部署命令，未执行任何操作",
        )

    log_lines: List[str] = [f"[DEPLOY] 真实批量部署 (env={target_env}, version={run.version_ref})"]
    targets = live_targets(db, run.app_id, target_env)

    def refused(detail: str) -> StepOutcome:
        """Nothing runs; every target is reported as not run."""
        log_lines.append(f"[DEPLOY] 已拒绝，未在任何主机上执行：{detail}")
        return blocked_output(
            log_lines,
            {
                "executor": EXECUTOR_LIVE,
                "simulated": False,
                "deploy_mode": "batch_ssh",
                "target_env": target_env,
                "refused": detail,
                "summary": {"targets": len(targets), "deployed": 0, "failed": 0, "not_run": len(targets)},
            },
            detail=f"批量部署未执行：{detail}",
        )

    # 1. A real deployment only ever puts a frozen, genuinely registered artifact on hosts.
    if run.bundle_id is None:
        return refused("真实部署必须基于测试签核冻结的发布包")
    bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == run.bundle_id).first()
    image = (
        db.query(ImageRecord).filter(ImageRecord.id == bundle.image_record_id).first()
        if bundle is not None
        else None
    )
    if image is None:
        return refused("冻结发布包引用的镜像记录不存在")
    if not (image.registry_url or "").startswith(("http://", "https://")):
        return refused(f"冻结发布包引用的镜像来自演练镜像库 ({image.registry_url})，不能部署到真实主机")
    log_lines.append(
        f"[DEPLOY] 制品: {image.image_name}:{image.image_tag} "
        f"({image.image_digest})，镜像库 {image.registry_url}"
    )

    # 2. The command: only the known placeholders are filled, and it must not be one that the
    #    batch engine would hold back for an interactive confirmation.
    try:
        command = resolve_command(template, version_ref=run.version_ref, image=image)
    except ValueError as exc:
        return refused(str(exc))
    level, reasons = assess_command(command)
    if level != "ok":
        return refused("部署命令被安全策略拦截：" + "；".join(reasons))
    log_lines.append(f"[DEPLOY] 命令: {command}")

    # 3. Every target must be reachable for real, or nothing is deployed at all.
    if not targets:
        return refused(f"应用在 {target_env} 环境没有绑定主机")
    unreachable = unreachable_targets(targets, actor)
    if unreachable:
        for hostname, why in unreachable:
            log_lines.append(f"[DEPLOY]   {hostname}: {why}")
        return refused("目标主机未接入真实执行：" + "、".join(hostname for hostname, _why in unreachable))

    ratio = int(step_config.get("batch_ratio") or 100)
    health_port = int(step_config["health_check_port"]) if step_config.get("health_check_port") else 0
    batch_size = max(1, math.ceil(len(targets) * ratio / 100))
    batches = [targets[start : start + batch_size] for start in range(0, len(targets), batch_size)]
    log_lines.append(
        f"[DEPLOY] 目标 {len(targets)} 台，每批 {batch_size} 台，共 {len(batches)} 批；执行人 {actor.username}"
    )

    # 4. Run batch by batch through the batch engine; stop at the first batch that is not clean.
    previous = _previous_output(ctx)
    previous_batches = {
        int(item["index"]): item
        for item in previous.get("batches", [])
        if isinstance(item, dict) and str(item.get("index") or "").isdigit()
    }
    summaries: List[dict] = []
    deployed = 0
    failed = 0
    stop_reason: Optional[str] = None
    for index, batch in enumerate(batches, start=1):
        if index in previous_batches:
            summary = previous_batches[index]
            summaries.append(summary)
            success = int(summary.get("success") or 0)
            batch_failed = int(summary.get("failed") or 0)
            deployed += success
            failed += batch_failed
            log_lines.append(f"[DEPLOY] 复用已提交第 {index} 批结果 (batch_job_id={summary.get('batch_job_id')})")
            stop_reason = str(previous.get("stop_reason") or "") or None
            if stop_reason:
                break
            continue

        assert_live_lease(run, ctx.get("_lease_guard"))
        job_name = f"流水线运行#{run.id}|{run.version_ref}|第 {index}/{len(batches)} 批"
        job = db.query(BatchJob).filter(BatchJob.name == job_name).first()
        if job is None:
            job = BatchJob(
                name=job_name,
                execution_type="command",
                command=command,
                target_asset_ids=json.dumps([target["id"] for target in batch]),
                status="pending",
                total_targets=len(batch),
                operator=actor.username,
                created_at=utc_now(),
            )
            db.add(job)
            db.commit()
        job_id = job.id
        log_lines.append(f"[DEPLOY] 第 {index}/{len(batches)} 批：{len(batch)} 台开始执行 (batch_job_id={job_id})")

        batch_service.execute_batch_job_sync(job_id, resume=True, claim_stale_seconds=0)
        assert_live_lease(run, ctx.get("_lease_guard"))
        db.expire_all()  # the engine wrote results through its own sessions
        job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
        results = sorted(job.results, key=lambda item: (item.hostname or "", item.id))
        hosts = [
            {
                "hostname": item.hostname,
                "ip": item.ip,
                "status": item.status,
                "exit_code": item.exit_code,
                "error": (item.stderr or "").strip()[:200],
            }
            for item in results
        ]
        success = sum(1 for host in hosts if host["status"] == "success")
        # A host without a result did not succeed either.
        batch_failed = len(batch) - success
        deployed += success
        failed += batch_failed
        for host in hosts:
            line = f"[DEPLOY]   {host['hostname']}: {host['status']} (exit_code={host['exit_code']})"
            if host["error"] and host["status"] != "success":
                line += f" {host['error']}"
            log_lines.append(line)

        health: Dict[str, Any] = {"performed": False, "reason": "未配置 health_check_port"}
        if batch_failed:
            health = {"performed": False, "reason": "本批有主机执行失败"}
            stop_reason = f"第 {index} 批有 {batch_failed} 台主机执行失败"
        elif health_port:
            probes = [(target["ip"], *tcp_probe(target["ip"], health_port)) for target in batch]
            failed_hosts = [ip for ip, ok, _detail in probes if not ok]
            health = {"performed": True, "passed": not failed_hosts, "port": health_port, "failed_hosts": failed_hosts}
            if failed_hosts:
                stop_reason = f"第 {index} 批部署后健康探测未通过（{len(failed_hosts)} 台未响应端口 {health_port}）"
        else:
            log_lines.append("[DEPLOY]   未执行健康探测：未配置 health_check_port")
        summaries.append(
            {
                "index": index,
                "batch_job_id": job_id,
                "targets": len(batch),
                "success": success,
                "failed": batch_failed,
                "hosts": hosts,
                "health_check": health,
            }
        )
        output = {
            "deploy_mode": "batch_ssh",
            "target_env": target_env,
            "command": command,
            "batch_ratio": ratio,
            "health_check_port": health_port or None,
            "batches": summaries,
            "summary": {"targets": len(targets), "deployed": deployed, "failed": failed},
            "stop_reason": stop_reason,
        }
        _save_progress(db, ctx, output)
        if stop_reason:
            break
        # A cancel is honoured between batches: the next one is not started.
        db.refresh(run)
        if run.status != "running":
            stop_reason = "运行已被取消"
            break

    not_run = len(targets) - deployed - failed
    output = {
        "deploy_mode": "batch_ssh",
        "target_env": target_env,
        "command": command,
        "batch_ratio": ratio,
        "health_check_port": health_port or None,
        "batches": summaries,
        "summary": {"targets": len(targets), "deployed": deployed, "failed": failed, "not_run": not_run},
    }
    if stop_reason:
        log_lines.append(f"[DEPLOY] 停止：{stop_reason}；其后 {not_run} 台未执行")
        return blocked_output(log_lines, output, detail=f"批量部署未全部完成：{stop_reason}")
    log_lines.append(f"[DEPLOY] 完成：{deployed} 台部署成功")
    return live_output(log_lines, output)
