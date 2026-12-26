"""Readiness report assembly and JSON/Markdown rendering."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from backend.scripts.prod_readiness_common import (
    DEMO_CHECK_ID,
    DEMO_UNRESOLVED_STATUSES,
    SCHEMA_VERSION,
    STATUS_KEYS,
    UNRESOLVED_STATUSES,
    _utc_iso,
)


def _assemble_report(
    checks: Sequence[dict[str, Any]],
    demo: Mapping[str, Any],
    *,
    environment: str,
    strict: bool,
    now: datetime | None,
    scope: str,
    compose_file: str | None = None,
) -> dict[str, Any]:
    counts = {key: 0 for key in STATUS_KEYS}
    for check in checks:
        counts[check["status"]] = counts.get(check["status"], 0) + 1
    unresolved = [check["id"] for check in checks if check["status"] in UNRESOLVED_STATUSES]
    if demo.get("status") in DEMO_UNRESOLVED_STATUSES:
        unresolved.append(str(demo.get("id") or DEMO_CHECK_ID))
    ready = not unresolved
    overall = "pass" if ready else ("fail" if counts["fail"] or demo.get("status") == "fail" else "warn")
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": "prod_readiness_check",
        "generated_at": _utc_iso(now or datetime.now(UTC)),
        "environment": environment,
        "scope": scope,
        "strict": bool(strict),
        "ready": ready,
        "overall_status": overall,
        "summary": {"total": len(checks), **counts},
        "unresolved": unresolved,
        "checks": checks,
        "demo_residue": dict(demo),
    }
    if compose_file is not None:
        report["compose_file"] = compose_file
    return report


def render_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_markdown(report: Mapping[str, Any]) -> str:
    summary = report.get("summary", {})
    checks = report.get("checks", [])
    overall_labels = {"pass": "通过", "warn": "存在未就绪项", "fail": "存在阻断项"}
    overall = str(report.get("overall_status", "warn"))
    scope_note = (
        "本报告仅对渲染 compose 做离线静态验收；未显式连接数据库时演示残留如实标记为 unconfigured。"
        if report.get("scope") == "rendered-compose"
        else "外部基础设施仅核验配置/插件契约状态，不联网探活，也不把未接入项计为通过。"
    )
    lines = [
        "# 银行业投产前安全与合规就绪报告",
        "",
        f"- 生成时间（UTC）：{report.get('generated_at', '')}",
        f"- 环境：{report.get('environment', '')}",
        f"- 验收范围：{report.get('scope', 'production')}",
        f"- 总体状态：**{overall}（{overall_labels.get(overall, overall)}）**",
        f"- 达到投产就绪：**{'true' if report.get('ready') else 'false'}**",
        f"- 严格模式：{'true' if report.get('strict') else 'false'}",
        f"- 说明：{scope_note}",
        "",
        "## 汇总",
        "",
        "| 状态 | 数量 |",
        "|---|---:|",
        f"| pass | {summary.get('pass', 0)} |",
        f"| configured | {summary.get('configured', 0)} |",
        f"| warn | {summary.get('warn', 0)} |",
        f"| fail | {summary.get('fail', 0)} |",
        f"| unconfigured | {summary.get('unconfigured', 0)} |",
        f"| 合计 | {summary.get('total', len(checks))} |",
        "",
        "## 检查明细",
        "",
        "| 分组 | 检查项 | 状态 | 结论 |",
        "|---|---|---|---|",
    ]
    group_labels = {
        "secrets": "生产密钥",
        "gates": "合规门禁",
        "external": "外部基建",
        "database": "数据库",
        "audit": "审计链",
        "worm": "WORM 归档",
        "compose": "渲染编排",
    }
    for check in checks:
        lines.append(
            "| {group} | {title} | {status} | {message} |".format(
                group=_md_cell(group_labels.get(check.get("group"), check.get("group", ""))),
                title=_md_cell(check.get("title", "")),
                status=_md_cell(check.get("status", "")),
                message=_md_cell(check.get("message", "")),
            )
        )
    demo = report.get("demo_residue")
    if isinstance(demo, Mapping):
        demo_details = demo.get("details")
        details_map = demo_details if isinstance(demo_details, Mapping) else {}
        lines.extend(
            [
                "",
                "## 演示数据残留",
                "",
                f"- 状态：**{_md_cell(demo.get('status', ''))}**",
                f"- 说明：{_md_cell(demo.get('message', ''))}",
            ]
        )
        if demo.get("status") in {"pass", "warn"}:
            lines.append(f"- 识别总数：{_md_cell(details_map.get('total', 0))}")
        nonzero = details_map.get("nonzero_counts")
        if isinstance(nonzero, Mapping) and nonzero:
            lines.extend(["", "| 识别集 | 残留条数 |", "|---|---:|"])
            for key, value in nonzero.items():
                lines.append(f"| {_md_cell(key)} | {_md_cell(value)} |")
    unresolved = report.get("unresolved", [])
    lines.extend(["", "## 未就绪项", ""])
    if unresolved:
        lines.extend(f"- `{item}`" for item in unresolved)
    else:
        lines.append("- 无")
    return "\n".join(lines) + "\n"


def render_report(report: Mapping[str, Any], output_format: str) -> str:
    if output_format == "json":
        return render_json(report)
    if output_format == "markdown":
        return render_markdown(report)
    raise ValueError(f"unsupported output format: {output_format}")
