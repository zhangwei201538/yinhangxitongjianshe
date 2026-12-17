"""真实执行器：演练与真实执行两种模式下都会执行，并产生真实结果。

这里的"真实"指平台确实完成了这件事：写入了记录、完成了比对、调用了镜像库适配器。
不连接任何外部系统的演练逻辑在 ``simulation.py``，不要混在一起。
"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import HTTPException, status

from backend.core.time_utils import utc_now
from backend.models.bank_platform import AppAnnouncement, AppServer, ImageRecord
from backend.models.models import ServerAsset
from backend.release_audit.auditor import ReleaseAuditAgent
from backend.release_audit.db import ReleaseAuditDatabase
from backend.release_audit.llm_client import LLMClientError
from backend.release_audit.rag import HybridRAGEngine
from backend.services.executors.base import StepOutcome, blocked_output, live_output, simulation_output
from backend.services.executors.redline import max_verdict, run_redline_policies
from backend.services.registry_service import promote_image
from backend.services.release_bundle_service import (
    _redact_secrets_in_text,
    redact_change_doc,
    run_qa_secondary_diff,
)
from backend.services.variable_service import resolve_effective_variables

# 人工门禁：由测试 / 运维角色操作，不由执行器执行。
GATE_STEP_TYPES = {"qa_verify_and_freeze", "ops_approval"}


def assert_prod_gate(run, action: str) -> None:
    """生产目标必须已冻结发布包并完成测试签核与运维审批（自定义流水线同样不得绕过）。"""
    if run.bundle_id is None or run.qa_signed_by is None or run.ops_approved_by is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action}必须完成测试签核冻结发布包与运维审批（严禁自定义流水线绕过门禁及 SoD 职责分离）",
        )


def deploy_targets(db, app_id: int, target_env: str) -> List[dict]:
    """Servers bound to the application in the target environment, with their asset details."""
    rows = (
        db.query(AppServer, ServerAsset)
        .join(ServerAsset, AppServer.server_id == ServerAsset.id)
        .filter(AppServer.app_id == app_id, AppServer.env == target_env)
        .all()
    )
    return [
        {"server_id": srv.id, "hostname": srv.hostname, "ip": srv.ip, "role_label": bind.role_label or ""}
        for bind, srv in rows
    ]


def current_image_digest(db, run, ctx: dict) -> str:
    prod_img = db.query(ImageRecord).filter(ImageRecord.id == run.prod_image_id).first() if run.prod_image_id else None
    return prod_img.image_digest if prod_img else ctx.get("image_digest", "")


def ai_doc_audit(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    """Pre-audit the change document before anything is promoted.

    Three real checks, and the verdict only ever goes up:
    1. variables in the document against the platform's effective variables for the target env;
    2. red lines 01-06 against the service's registered assets and the document itself;
    3. when the platform enabled it, a constrained LLM review that may raise the verdict.
    BLOCK fails the step; red lines are not optional.
    """
    target_env = str(step_config.get("target_env") or "preprod").strip().lower()
    change_doc = run.change_doc or ""
    diff_report = run_qa_secondary_diff(
        db,
        app_id=run.app_id,
        change_doc=change_doc,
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
    redlines = run_redline_policies(service_name=app_obj.code, change_doc=change_doc)
    audit: Dict[str, Any] = {
        "verdict": max_verdict(diff_report["verdict"], redlines["verdict"]),
        "variable_diff": {
            "verdict": diff_report["verdict"],
            "summary": diff_report["summary"],
            "mismatched": diff_report["diffs"]["mismatched"],
            "missing_in_platform": diff_report["diffs"]["missing_in_platform"],
            "unverifiable": diff_report["diffs"]["unverifiable"],
        },
        # Which red lines were really checked is part of the result, not a footnote.
        "redlines": {
            "verdict": redlines["verdict"],
            "evaluated": redlines["evaluated"],
            "not_evaluated": redlines["not_evaluated"],
            "findings": redlines["findings"],
        },
        "evidence": redlines["evidence"],
    }

    summary = diff_report["summary"]
    log_lines = [
        f"[AUDIT] 变更文档变量比对完成 (env={target_env}, version={run.version_ref})",
        f"[AUDIT] 结论={diff_report['verdict']}, 文档参数={summary['doc_keys_count']}, "
        f"匹配={summary['matched_count']}, 不一致={summary['mismatched_count']}, "
        f"平台缺失={summary['missing_in_platform_count']}, 无法核对={summary['unverifiable_count']}, "
        f"平台生效变量数={len(effective_vars)}",
        (
            f"[AUDIT] 红线策略复核：命中 {len(redlines['findings'])} 项，"
            f"已核验 {len(redlines['evaluated'])} 项，未核验 {len(redlines['not_evaluated'])} 项"
        ),
    ]
    for finding in redlines["findings"]:
        log_lines.append(
            f"[AUDIT]   命中 {finding['redline']} ({finding['severity']}) "
            f"{finding['category']}/{finding['key']}: {finding['note']}"
        )
    for item in redlines["not_evaluated"]:
        log_lines.append(f"[AUDIT]   未核验 {item['redline']}（{item['title']}）: {item['reason']}")

    reasons = _block_reasons(audit)
    if reasons:
        audit["llm"] = {"mode": "skipped", "verdict": None, "note": "确定性结论已为 BLOCK，未调用大模型"}
    else:
        # The model is shown the redacted document only: it never sees a secret value.
        audit["llm"] = llm_assist(
            service_name=app_obj.code,
            redacted_doc=redact_change_doc(db, run.app_id, change_doc),
            diffs=redlines["findings"],
        )
        if audit["llm"]["verdict"]:
            audit["verdict"] = max_verdict(audit["verdict"], audit["llm"]["verdict"])
            reasons = _block_reasons(audit)
    log_lines.append(f"[AUDIT] 大模型补充研判: {audit['llm']['note']}")

    output = {
        "target_env": target_env,
        "verdict": audit["verdict"],
        "summary": summary,
        "audit": audit,
    }
    log_lines.append(f"[AUDIT] 综合结论={audit['verdict']}")
    if audit["verdict"] == "BLOCK":
        return blocked_output(log_lines, output, detail="AI 变更文档预审结论为 BLOCK：" + "；".join(reasons))
    return live_output(log_lines, output)


def _block_reasons(audit: Dict[str, Any]) -> List[str]:
    """Why the audit is blocked, in the caller's terms (empty when it is not)."""
    reasons: List[str] = []
    if audit["variable_diff"]["verdict"] == "BLOCK":
        reasons.append("变更文档与平台生效变量不一致、缺失或自相矛盾")
    hits = [f"{item['redline']}（{item['key']}）" for item in audit["redlines"]["findings"] if item["severity"] == "HIGH"]
    if hits:
        reasons.append("命中红线 " + "、".join(hits))
    if audit.get("llm", {}).get("verdict") == "BLOCK":
        reasons.append("大模型补充研判提升为 BLOCK")
    return reasons


def llm_assist(*, service_name: str, redacted_doc: str, diffs: List[dict]) -> Dict[str, Any]:
    """Run the constrained LLM review when the release-audit module has it enabled.

    ``verdict`` is None when the model's conclusion was not accepted; ``mode`` says whether the
    model was disabled, answered, or failed (in which case the deterministic verdict stands).
    """
    store = ReleaseAuditDatabase(actor="pipeline-audit")
    settings = store.get_settings()
    if settings.get("llm_mode") != "openai_compatible" or not settings.get("llm_api_key"):
        return {
            "mode": "disabled",
            "verdict": None,
            "note": "未启用（结论完全由变量比对与红线策略生成）",
        }
    traces: List[dict] = []
    try:
        verdict, content = ReleaseAuditAgent(store, HybridRAGEngine(store)).assess_with_llm(
            service_name=service_name,
            deploy_doc="",
            param_doc=redacted_doc,
            diffs=diffs,
            traces=traces,
        )
    except LLMClientError as exc:
        return {
            "mode": "fallback",
            "verdict": None,
            "note": f"调用失败，已按本地确定性结论处理（{exc}）",
        }
    note = (content or "").strip()[:1500]
    if verdict is None:
        note = "模型结论未被采纳（未完成环境核对或未按规范给出结论）" + (f"；模型输出：{note}" if note else "")
    return {
        "mode": "remote",
        "verdict": verdict,
        "model": settings.get("llm_model", ""),
        "tool_calls": sum(1 for trace in traces if trace.get("type") == "tool_call"),
        "note": note,
    }


def promote_image_step(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    """Promote an existing image record to the next environment, keeping its digest."""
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

    payload = {
        "promotion_id": prom.id,
        "source_env": prom.source_env,
        "target_env": prom.target_env,
        "source_image_id": prom.source_image_id,
        "target_image_id": prom.target_image_id,
        "image_digest": prom.image_digest,
        "bundle_id": prom.bundle_id,
        "registry_mode": prom.mode or "simulation",
    }
    log_lines = [
        f"[PROMOTE] 镜像晋级完成: {prom.source_env} -> {prom.target_env}",
        f"[PROMOTE] promotion_id={prom.id}, target_image_id={prom.target_image_id}, "
        f"digest={prom.image_digest}, bundle_id={prom.bundle_id}",
    ]
    if (prom.mode or "") == "harbor":
        return live_output(log_lines, payload)
    return simulation_output(
        log_lines + ["[SIMULATION] 演练镜像库：未连接真实 Harbor，仅在平台登记晋级记录"],
        payload,
    )


def publish_announcement(db, *, run, step_config, app_obj, actor, ctx) -> StepOutcome:
    """Write the application's change announcement.

    A drill must not tell the workspace that a production release happened: its announcement is a
    real record, but titled and worded as a drill.
    """
    env_name = str(step_config.get("env") or "prod").strip().lower()
    if env_name == "prod":
        assert_prod_gate(run, "发布生产变更公告")
    severity = str(step_config.get("severity") or "info").strip().lower()
    simulated = (run.execution_mode or "simulation") == "simulation"
    redacted_summary = _redact_secrets_in_text(db, run.app_id, run.change_summary or "版本生产发布完成")
    if simulated:
        title = f"【演练】{app_obj.name} ({run.version_ref}) 流水线演练完成（未实际部署）"
        lead = (
            f"应用 {app_obj.name} ({app_obj.code}) 版本 {run.version_ref} 的可视化流水线演练已完成。\n"
            "本公告由演练流水线生成：未发生真实部署，不代表生产变更。"
        )
    else:
        title = f"【生产发布完成】{app_obj.name} ({run.version_ref})"
        lead = f"应用 {app_obj.name} ({app_obj.code}) 版本 {run.version_ref} 已通过可视化流水线完成发布。"
    ann = AppAnnouncement(
        app_id=run.app_id,
        title=title,
        content=(
            f"{lead}\n"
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
    payload = {
        "announcement_id": ann.id,
        "title": ann.title,
        "env": ann.env,
        "severity": ann.severity,
    }
    log_lines = [f"[ANNOUNCE] 已创建应用变更公告: announcement_id={ann.id}, title={ann.title}"]
    if simulated:
        return simulation_output(
            log_lines + ["[SIMULATION] 演练运行：公告标题与正文均标明未实际部署"],
            payload,
        )
    return live_output(log_lines, payload)
