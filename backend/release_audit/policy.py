"""结构化发布红线校验。

这些规则对应知识库中的红线 01-06。RAG 负责检索规范与生成引用，
本模块负责给出可测试、不可被模型降级的确定性结论。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any


def _kv(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in raw.split(","):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        if key:
            result[key] = value.strip()
    return result


def _to_seconds(raw: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)\s*(ms|s|m)?", raw.strip(), re.IGNORECASE)
    if not match:
        return None
    number = float(match.group(1))
    unit = (match.group(2) or "s").lower()
    if unit == "ms":
        return number / 1000.0
    if unit == "m":
        return number * 60.0
    return number


def _to_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    match = re.search(r"-?\d+", raw)
    return int(match.group(0)) if match else None


def _to_float(raw: Any) -> float | None:
    if raw is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(raw))
    return float(match.group(0)) if match else None


def previous_value_from_git_diff(git_diff: str, key: str) -> str | None:
    """从统一 Diff 中提取某个配置键被删除的旧值；仅作为历史表缺失时的补充证据。"""
    previous: str | None = None
    for line in git_diff.splitlines():
        if line.startswith("---") or not line.startswith("-"):
            continue
        match = re.match(r"^-\s*([A-Za-z0-9_./:-]+)\s*:\s*(.+?)\s*$", line)
        if match and match.group(1) == key:
            previous = match.group(2)
    return previous


def evaluate_policies(
    *,
    service_name: str,
    actual_assets: list[dict[str, Any]],
    doc_params: dict[str, str],
    history_lookup: Callable[[str, str, str], dict[str, Any] | None],
    baseline_lookup: Callable[[str, str, str], dict[str, Any] | None] | None = None,
    git_diff: str = "",
    today: date | None = None,
) -> list[dict[str, Any]]:
    """返回策略发现项，字段结构与 Diff 条目兼容，便于统一存储与展示。"""
    findings: list[dict[str, Any]] = []
    by_category: dict[str, list[dict[str, Any]]] = {}
    for asset in actual_assets:
        by_category.setdefault(asset["category"], []).append(asset)
    today = today or datetime.now().date()

    def add(
        *,
        category: str,
        key: str,
        doc_value: str | None,
        env_value: str | None,
        severity: str,
        redline: str,
        note: str,
    ) -> None:
        findings.append(
            {
                "category": category,
                "key": key,
                "doc_value": doc_value if doc_value is not None else "（文档未填写）",
                "env_value": env_value if env_value is not None else "（测试环境缺失）",
                "status": "POLICY_VIOLATION",
                "risk_level": severity,
                "note": f"命中【{redline}】{note}",
            }
        )

    # 红线-01：日志级别
    log_records: list[tuple[str, str, str | None, str | None]] = []
    for asset in actual_assets:
        if asset["item_key"] == "log.level":
            log_records.append(
                (
                    asset["category"],
                    asset["item_key"],
                    doc_params.get("log.level"),
                    asset["item_value"],
                )
            )
    if "log.level" in doc_params and not any(a["item_key"] == "log.level" for a in actual_assets):
        log_records.append(("cmc_etcd", "log.level", doc_params["log.level"], None))
    for category, key, doc_value, env_value in log_records:
        values = [v for v in (doc_value, env_value) if v is not None]
        if any(v.strip().upper() == "DEBUG" for v in values):
            add(
                category=category,
                key=key,
                doc_value=doc_value,
                env_value=env_value,
                severity="HIGH",
                redline="红线-01",
                note="核心交易服务 log.level 严禁为 DEBUG，必须调整为 INFO 或 WARN。",
            )

    # 红线-02：连接池变更超过 2 倍
    pool_assets = [
        a
        for a in actual_assets
        if a["item_key"] == "db.pool.max_connections" and a["category"] == "cmc_etcd"
    ]
    for asset in pool_assets:
        env_value = asset["item_value"]
        current = _to_float(env_value)
        if current is None:
            continue
        history = (baseline_lookup or history_lookup)(
            asset["category"], service_name, asset["item_key"]
        )
        baseline_raw = None
        if history and history.get("old_item_value") is not None:
            baseline_raw = history["old_item_value"]
        elif git_diff:
            baseline_raw = previous_value_from_git_diff(git_diff, asset["item_key"])
        baseline = _to_float(baseline_raw)
        if baseline is not None and baseline > 0 and current > 2 * baseline:
            add(
                category=asset["category"],
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=env_value,
                severity="HIGH",
                redline="红线-02",
                note=(
                    f"连接池由 {baseline_raw} 调整为 {env_value}，超过 2 倍；"
                    "必须同步评估数据库最大连接数上限并附压测结论。"
                ),
            )

    # 红线-03：Kafka 副本数与分区数
    for asset in by_category.get("kafka", []):
        values = _kv(asset["item_value"])
        replication = _to_int(values.get("replication"))
        if replication is not None and replication < 2:
            add(
                category="kafka",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="HIGH",
                redline="红线-03",
                note="Kafka Topic 副本数不得小于 2。",
            )
        partitions = _to_int(values.get("partitions"))
        history = history_lookup("kafka", service_name, asset["item_key"])
        previous_partitions = None
        if history and history.get("old_item_value") is not None:
            previous_partitions = _to_int(_kv(history["old_item_value"]).get("partitions"))
        if partitions is not None and previous_partitions is not None and partitions < previous_partitions:
            add(
                category="kafka",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="HIGH",
                redline="红线-03",
                note=f"Kafka Topic 分区数只能增加不能减少（{previous_partitions} -> {partitions}）。",
            )

    # 红线-04：负载均衡与域名
    lb_vips: set[str] = set()
    for asset in by_category.get("f5", []):
        raw = asset["item_value"]
        interval_match = re.search(r"interval\s*=\s*([^,\s]+)", raw, re.IGNORECASE)
        interval = _to_seconds(interval_match.group(1)) if interval_match else None
        if interval is None:
            add(
                category="f5",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="MEDIUM",
                redline="红线-04",
                note="F5 Pool 未提供健康检查间隔（interval），无法核验；请补充配置。",
            )
        elif interval < 3:
            add(
                category="f5",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="HIGH",
                redline="红线-04",
                note=f"F5 健康检查间隔为 {interval:g} 秒，不得小于 3 秒。",
            )
        members_match = re.search(r"members\s*=\s*(.+?)(?:,\s*(?:interval|vip)\s*=|$)", raw, re.IGNORECASE)
        if members_match:
            member_states = re.findall(r"\(([^()]*)\)", members_match.group(1))
            if not member_states:
                add(
                    category="f5",
                    key=asset["item_key"],
                    doc_value=doc_params.get(asset["item_key"]),
                    env_value=raw,
                    severity="MEDIUM",
                    redline="红线-04",
                    note="F5 后端成员未标注健康状态，无法确认全部 UP。",
                )
            else:
                bad = [s for s in member_states if s.strip().upper() != "UP"]
                if bad:
                    add(
                        category="f5",
                        key=asset["item_key"],
                        doc_value=doc_params.get(asset["item_key"]),
                        env_value=raw,
                        severity="HIGH",
                        redline="红线-04",
                        note=f"F5 存在非 UP 后端节点: {', '.join(bad)}。",
                    )
        else:
            add(
                category="f5",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="MEDIUM",
                redline="红线-04",
                note="F5 Pool 未提供后端成员列表，无法确认全部 UP。",
            )
        vip_match = re.search(r"vip\s*=\s*([^,\s]+)", raw, re.IGNORECASE)
        if vip_match:
            lb_vips.add(vip_match.group(1).rsplit(":", 1)[0])

    for asset in by_category.get("slb", []):
        raw = asset["item_value"]
        interval_match = re.search(r"interval\s*=\s*([^,\s]+)", raw, re.IGNORECASE)
        interval = _to_seconds(interval_match.group(1)) if interval_match else None
        if interval is not None and interval < 3:
            add(
                category="slb",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="HIGH",
                redline="红线-04",
                note=f"SLB 健康检查间隔为 {interval:g} 秒，不得小于 3 秒。",
            )
        backends_match = re.search(r"backends\s*=\s*(\d+)\s*/\s*(\d+)", raw, re.IGNORECASE)
        if backends_match:
            up, total = int(backends_match.group(1)), int(backends_match.group(2))
            if total == 0 or up != total:
                add(
                    category="slb",
                    key=asset["item_key"],
                    doc_value=doc_params.get(asset["item_key"]),
                    env_value=raw,
                    severity="HIGH",
                    redline="红线-04",
                    note=f"SLB 后端节点未全部 UP（{up}/{total}）。",
                )
        else:
            add(
                category="slb",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="MEDIUM",
                redline="红线-04",
                note="SLB 未提供后端健康状态，无法确认全部 UP。",
            )
        vip_match = re.search(r"vip\s*=\s*([^,\s]+)", raw, re.IGNORECASE)
        if vip_match:
            lb_vips.add(vip_match.group(1).rsplit(":", 1)[0])

    for asset in by_category.get("domain", []):
        raw = asset["item_value"]
        record_match = re.search(r"\bA\s*->\s*([0-9a-fA-F:.]+)", raw)
        if record_match:
            target_ip = record_match.group(1).strip(".,;")
            if lb_vips:
                if target_ip not in lb_vips:
                    add(
                        category="domain",
                        key=asset["item_key"],
                        doc_value=doc_params.get(asset["item_key"]),
                        env_value=raw,
                        severity="HIGH",
                        redline="红线-04",
                        note=f"域名 A 记录指向 {target_ip}，与当前服务 F5/SLB VIP 不一致。",
                    )
            else:
                add(
                    category="domain",
                    key=asset["item_key"],
                    doc_value=doc_params.get(asset["item_key"]),
                    env_value=raw,
                    severity="MEDIUM",
                    redline="红线-04",
                    note="未找到同服务的 F5/SLB VIP，无法核验域名 A 记录指向。",
                )
        else:
            add(
                category="domain",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="MEDIUM",
                redline="红线-04",
                note="域名资产未提供可解析的 A 记录，无法核验。",
            )
        cert_match = re.search(r"cert_expire\s*=\s*(\d{4}-\d{2}-\d{2})", raw)
        if cert_match:
            try:
                expire = datetime.strptime(cert_match.group(1), "%Y-%m-%d").date()
            except ValueError:
                expire = None
            if expire is None:
                add(
                    category="domain",
                    key=asset["item_key"],
                    doc_value=doc_params.get(asset["item_key"]),
                    env_value=raw,
                    severity="MEDIUM",
                    redline="红线-04",
                    note="域名证书过期日期格式无法解析。",
                )
            elif expire < today:
                add(
                    category="domain",
                    key=asset["item_key"],
                    doc_value=doc_params.get(asset["item_key"]),
                    env_value=raw,
                    severity="HIGH",
                    redline="红线-04",
                    note=f"域名 TLS 证书已于 {expire.isoformat()} 过期。",
                )
        else:
            add(
                category="domain",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=raw,
                severity="MEDIUM",
                redline="红线-04",
                note="域名资产未提供证书过期时间，无法核验证书有效性。",
            )

    # 红线-05：NOS/NAS 安全
    for asset in by_category.get("nos", []):
        values = _kv(asset["item_value"])
        acl = values.get("acl")
        if acl is None:
            add(
                category="nos",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="MEDIUM",
                redline="红线-05",
                note="NOS Bucket 未显式配置 acl，必须明确设置为 private。",
            )
        elif "public" in acl.lower():
            add(
                category="nos",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="HIGH",
                redline="红线-05",
                note="NOS Bucket ACL 禁止 public-read/public-write，必须为 private。",
            )
    for asset in by_category.get("nas", []):
        raw_lower = asset["item_value"].lower()
        if re.search(r"no_root_squash|root_squash\s*=\s*(?:off|0|no)|anonuid\s*=\s*0|anongid\s*=\s*0", raw_lower):
            add(
                category="nas",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="HIGH",
                redline="红线-05",
                note="NAS 挂载禁止关闭 root_squash、使用匿名 root 或禁用权限收敛。",
            )

    # 红线-06：Zookeeper 节点数
    for asset in by_category.get("zk", []):
        if not asset["item_key"].rstrip("/").endswith("nodes"):
            continue
        nodes = [n for n in re.split(r"[,;\s]+", asset["item_value"].strip()) if n]
        if len(nodes) < 2:
            add(
                category="zk",
                key=asset["item_key"],
                doc_value=doc_params.get(asset["item_key"]),
                env_value=asset["item_value"],
                severity="HIGH",
                redline="红线-06",
                note=f"Zookeeper 注册节点数为 {len(nodes)}，必须不少于 2 个。",
            )

    # 资产自身状态也是审核证据
    for asset in actual_assets:
        status = asset.get("status", "healthy")
        if status == "healthy":
            continue
        severity = "HIGH" if status == "down" else "MEDIUM"
        add(
            category=asset["category"],
            key=asset["item_key"],
            doc_value=doc_params.get(asset["item_key"]),
            env_value=asset["item_value"],
            severity=severity,
            redline="资产状态",
            note=f"测试环境资产状态为 {status}，需恢复正常后再发布。",
        )

    return findings
