"""流水线预审使用的红线策略复核。

规则本身在 ``backend.release_audit.policy``（红线 01-06，确定性、可测试）。这里负责把流水线
应用的变更文档与发布审核模块里登记的资产喂给规则，并如实报告哪些红线核验过、哪些没有
足够证据无法核验——"没有登记资产"不等于"红线通过"。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from backend.release_audit.auditor import parse_kv_from_doc
from backend.release_audit.db import ReleaseAuditDatabase
from backend.release_audit.policy import evaluate_policies
from backend.services.release_bundle_service import MASKED_SECRET, is_secret_like_key

VERDICT_RANK = {"PASS": 0, "WARN": 1, "BLOCK": 2}

POOL_KEY = "db.pool.max_connections"

REDLINES: Dict[str, str] = {
    "红线-01": "日志级别不得为 DEBUG",
    "红线-02": "连接池调整不得超过 2 倍",
    "红线-03": "Kafka 副本数与分区数",
    "红线-04": "负载均衡与域名",
    "红线-05": "NOS/NAS 安全",
    "红线-06": "Zookeeper 节点数",
}

_REDLINE_IN_NOTE_RE = re.compile(r"【(红线-\d\d)】")


def max_verdict(*verdicts: str) -> str:
    """Highest of several verdicts; a supplemental review can raise a result, never lower it."""
    return max(verdicts, key=lambda verdict: VERDICT_RANK.get(verdict, VERDICT_RANK["BLOCK"]))


def findings_verdict(findings: List[dict]) -> str:
    """Verdict from findings that carry red-line violations (severity HIGH blocks, MEDIUM warns)."""
    severities = {item["severity"] for item in findings}
    if "HIGH" in severities:
        return "BLOCK"
    if "MEDIUM" in severities:
        return "WARN"
    return "PASS"


def run_redline_policies(*, service_name: str, change_doc: str) -> Dict[str, Any]:
    """Evaluate red lines 01-06 for one service against its registered assets and the change document.

    The service name is the application code: a team registers its assets in the release-audit
    module under that name. Assets can carry several release dates; every record is considered,
    because a release is checked against the environment as it is now.
    """
    store = ReleaseAuditDatabase(actor="pipeline-audit")
    assets = store.list_assets(service_name=service_name)
    doc_params = parse_kv_from_doc(change_doc or "")
    raw_findings = evaluate_policies(
        service_name=service_name,
        actual_assets=assets,
        doc_params=doc_params,
        history_lookup=lambda category, svc, key: store.latest_asset_history(category, svc, key, None),
        baseline_lookup=lambda category, svc, key: store.baseline_asset_history(category, svc, key, None),
        git_diff="",
    )

    findings: List[dict] = []
    for item in raw_findings:
        noted = _REDLINE_IN_NOTE_RE.search(item["note"])
        hide = is_secret_like_key(item["key"])
        findings.append(
            {
                "redline": noted.group(1) if noted else "资产状态",
                "title": REDLINES.get(noted.group(1), "资产状态") if noted else "资产状态",
                "severity": item["risk_level"],
                "category": item["category"],
                "key": item["key"],
                "doc_value": MASKED_SECRET if hide else item["doc_value"],
                "env_value": MASKED_SECRET if hide else item["env_value"],
                "note": item["note"],
            }
        )

    categories = sorted({asset["category"] for asset in assets})
    keys = {asset["item_key"] for asset in assets}
    has_pool_asset = POOL_KEY in keys
    pool_baseline = (
        store.baseline_asset_history("cmc_etcd", service_name, POOL_KEY, None) if has_pool_asset else None
    )
    zk_node_assets = [a for a in assets if a["category"] == "zk" and a["item_key"].rstrip("/").endswith("nodes")]

    coverage = [
        (
            "红线-01",
            "log.level" in doc_params or "log.level" in keys,
            "变更文档未声明 log.level，也未登记 log.level 资产",
        ),
        (
            "红线-02",
            bool(pool_baseline and pool_baseline.get("old_item_value") is not None),
            "已登记连接池资产，但没有变更前基线，无法判断是否超过 2 倍"
            if has_pool_asset
            else "未登记 cmc_etcd 连接池资产",
        ),
        ("红线-03", "kafka" in categories, "未登记 Kafka Topic 资产"),
        ("红线-04", bool({"f5", "slb", "domain"} & set(categories)), "未登记 F5/SLB/域名资产"),
        ("红线-05", bool({"nos", "nas"} & set(categories)), "未登记 NOS/NAS 资产"),
        ("红线-06", bool(zk_node_assets), "未登记 Zookeeper 节点资产"),
    ]
    evaluated = [redline for redline, checked, _reason in coverage if checked]
    not_evaluated = [
        {"redline": redline, "title": REDLINES[redline], "reason": reason}
        for redline, checked, reason in coverage
        if not checked
    ]

    return {
        "verdict": max_verdict(findings_verdict(findings), "WARN" if not_evaluated else "PASS"),
        "evaluated": evaluated,
        "not_evaluated": not_evaluated,
        "findings": findings,
        "evidence": {"asset_count": len(assets), "categories": categories},
    }
