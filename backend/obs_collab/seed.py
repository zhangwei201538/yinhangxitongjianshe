"""演示数据：仅在显式开启 OPS_SEED_DEMO 或调用 seed_obs_demo 时写入。"""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.obs_collab import (
    ObsAlertRule,
    ObsIncident,
    ObsIncidentResponder,
    ObsIncidentTimeline,
    ObsLogEntry,
    ObsOncallShift,
    ObsRoutingRule,
    ObsTraceSpan,
    ObsWikiDoc,
)

WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

DEMO_RULES = [
    (
        "R-CBS-P99",
        "核心账务 P99 延迟",
        "CBS",
        "http_request_duration_seconds_p99",
        ">",
        300,
        "ms",
        300,
        "P1",
        True,
        "firing",
        ["钉钉", "企微"],
    ),
    (
        "R-PCC-ERR",
        "支付清算错误率",
        "PCC",
        "http_requests_error_ratio",
        ">",
        0.5,
        "%",
        180,
        "P1",
        True,
        "firing",
        ["钉钉", "短信"],
    ),
    (
        "R-RISK-DEC",
        "风控决策耗时",
        "RISK",
        "risk_decision_seconds_p95",
        ">",
        800,
        "ms",
        300,
        "P2",
        True,
        "ok",
        ["企微"],
    ),
    (
        "R-DW-DISK",
        "数据仓库磁盘水位",
        "DW",
        "node_filesystem_used_percent",
        ">",
        80,
        "%",
        600,
        "P2",
        True,
        "firing",
        ["企微"],
    ),
    (
        "R-MQ-LAG",
        "消息队列积压",
        "MQ",
        "kafka_consumergroup_lag",
        ">",
        100000,
        "条",
        120,
        "P1",
        True,
        "ok",
        ["钉钉", "企微"],
    ),
    ("R-MB-5XX", "手机银行 5xx 比例", "MB", "http_requests_5xx_ratio", ">", 1, "%", 180, "P1", True, "ok", ["钉钉"]),
    ("R-CBS-GC", "JVM Full GC 频次", "CBS", "jvm_full_gc_count_5m", ">", 10, "次", 300, "P2", True, "ok", ["企微"]),
    (
        "R-PCC-RECON",
        "对账文件落盘延迟",
        "PCC",
        "reconciliation_file_delay_seconds",
        ">",
        3600,
        "秒",
        900,
        "P3",
        False,
        "ok",
        ["企微"],
    ),
]

DEMO_ROUTING = [
    (
        "P1 核心告警即时路由",
        "P1",
        "",
        ["钉钉", "企微"],
        120,
        True,
        "P1 事件立即推送核心告警群与运维应急群，2 分钟内相同指纹去重",
    ),
    ("支付清算短信升级", "P1", "PCC", ["钉钉", "短信"], 300, True, "支付清算平台 P1 告警同步短信通知值班手机"),
    ("P2/P3 工作时段聚合", "P2", "", ["企微"], 600, True, "P2 告警推送企业微信群，10 分钟内相同目标聚合"),
]

DEMO_LOGS = [
    (
        "core-ledger",
        "ERROR",
        "TransactionTimeout: 转账交易 5s 超时 trace_id=tr-cbs-001 app=CBS",
        "tr-cbs-001",
        "cbs-app-01",
    ),
    (
        "core-ledger",
        "WARN",
        "HikariPool-1 - Connection is not available, request timed out after 3000ms",
        "tr-cbs-001",
        "cbs-app-01",
    ),
    (
        "core-ledger",
        "INFO",
        "Rollback connection pool maxActive from 80 to 50, waiting for P99 recovery",
        "tr-cbs-001",
        "cbs-app-02",
    ),
    ("core-ledger", "INFO", "Core settlement batch completed: rows=1284412 elapsed=4.2s", "", "cbs-app-01"),
    (
        "pay-gateway",
        "ERROR",
        "Upstream risk decision timeout after 800ms, channel=UNIONPAY",
        "tr-pcc-002",
        "pcc-gateway-01",
    ),
    (
        "pay-gateway",
        "WARN",
        "Circuit breaker half-open for risk-engine, probing 5 requests",
        "tr-pcc-002",
        "pcc-gateway-01",
    ),
    ("pay-gateway", "INFO", "Payment channel health check passed: 6/6 channels", "", "pcc-gateway-02"),
    ("risk-engine", "WARN", "Rule model v5.2.0 latency p95=812ms, above SLO 800ms", "tr-pcc-002", "risk-engine-01"),
    ("data-warehouse", "WARN", "Filesystem /data usage reached 81.3%, free=1.2TiB", "tr-dw-003", "dw-etl-01"),
    (
        "data-warehouse",
        "INFO",
        "Historical partition cleanup job queued for maintenance window",
        "tr-dw-003",
        "dw-etl-01",
    ),
    ("mobile-bank", "INFO", "Login traffic spike handled: qps=5210 p99=188ms", "", "mb-bff-01"),
    ("message-broker", "INFO", "Consumer group cbs-tx lag=0, partitions=24", "", "mq-broker-01"),
]

DEMO_TRACES = {
    "tr-cbs-001": [
        ("span-1", "", "mobile-bank", "POST /api/v1/transfer", "error", 612, 0, {"http.status_code": 504}),
        ("span-2", "span-1", "core-ledger", "ledger.transfer", "error", 590, 12, {"db.rows": 0}),
        ("span-3", "span-2", "core-ledger", "SELECT accounts FOR UPDATE", "error", 520, 40, {"pool": "HikariPool-1"}),
        ("span-4", "span-2", "message-broker", "publish accounting.event", "ok", 18, 520, {}),
    ],
    "tr-pcc-002": [
        ("span-11", "", "pay-gateway", "POST /payments/authorize", "error", 905, 0, {"channel": "UNIONPAY"}),
        ("span-12", "span-11", "risk-engine", "risk.decide", "error", 812, 20, {"model": "v5.2.0"}),
        ("span-13", "span-11", "core-ledger", "ledger.reserve", "ok", 42, 840, {}),
    ],
    "tr-dw-003": [
        ("span-21", "", "data-warehouse", "etl.partition_cleanup", "ok", 1240, 0, {"partition": "2026-11"}),
        ("span-22", "span-21", "data-warehouse", "dfs.scan", "ok", 940, 30, {"files": 18240}),
    ],
}

DEMO_WIKI = [
    {
        "title": "核心账务系统应急手册（SOP）",
        "category": "sop",
        "tags": ["CBS", "P1", "交易超时"],
        "summary": "覆盖交易超时、错误率升高、P99 延迟突增与连接池耗尽四类高频场景的处置路径。",
        "content_md": "# 核心账务系统应急手册\n\n## 快速判断\n- 查看 cbs_tx_success_rate 是否低于 99.9%，确认影响面是单交易码还是全链路。\n- 对比 P99 与错误率曲线：延迟先行上升多为下游依赖或连接池争用。\n- 核对最近 2 小时变更单，优先怀疑同窗口内的参数与配置调整。\n\n## 处置步骤\n1. 在应急协同中认领事件，指定处置指挥，10 分钟内完成首次进展同步。\n2. 若为连接池耗尽，先采集 maxActive 与慢 SQL 数据，禁止直接二次扩容。\n3. 确认变更关联后执行回滚，回滚后观察 P99 与错误率至少 15 分钟。\n4. 影响客户交易时，按分级要求通报业务与客服条线。",  # noqa: E501
        "created_by": "admin",
    },
    {
        "title": "支付清算降级与熔断预案",
        "category": "runbook",
        "tags": ["PCC", "降级", "熔断"],
        "summary": "清算链路超时与下游不可用时的分级降级策略、熔断阈值与恢复顺序。",
        "content_md": "# 支付清算降级与熔断预案\n\n## 分级策略\n- L1：下游超时率 > 1%，开启本地结果缓存，缩短读超时到 800ms。\n- L2：下游超时率 > 5% 持续 3 分钟，熔断非关键查询，仅保留清算入账。\n- L3：清算前置整体不可用，切换备集群并登记人工补录队列。\n\n## 执行要点\n- 降级开关由处置指挥统一操作，值班不得并发修改。\n- 每次降级记录批次号，恢复后执行差异比对并生成损益清单。",  # noqa: E501
        "created_by": "admin",
    },
]


def seed_obs_demo(db: Session) -> None:
    """幂等写入可观测性与协同演示数据。"""
    now = utc_now()
    rule_by_code: dict[str, ObsAlertRule] = {}
    for idx, (
        code,
        name,
        target,
        metric,
        op,
        threshold,
        unit,
        duration,
        severity,
        enabled,
        state,
        channels,
    ) in enumerate(DEMO_RULES):
        row = db.query(ObsAlertRule).filter(ObsAlertRule.code == code).first()
        if row is None:
            row = ObsAlertRule(
                code=code,
                name=name,
                target=target,
                metric=metric,
                operator=op,
                threshold=threshold,
                unit=unit,
                duration_seconds=duration,
                severity=severity,
                enabled=enabled,
                state=state,
                channels_json=json.dumps(channels, ensure_ascii=False),
                last_fired_at=now - timedelta(minutes=idx * 11 + 4)
                if state == "firing"
                else now - timedelta(days=2, minutes=idx * 17),
                created_by="admin",
                created_at=now - timedelta(days=30 - idx),
            )
            db.add(row)
            db.flush()
        rule_by_code[code] = row

    for idx, (name, sev, target, channels, dedup, enabled, desc) in enumerate(DEMO_ROUTING):
        exists = db.query(ObsRoutingRule).filter(ObsRoutingRule.name == name).first()
        if exists is None:
            db.add(
                ObsRoutingRule(
                    name=name,
                    match_severity=sev,
                    match_target=target,
                    channels_json=json.dumps(channels, ensure_ascii=False),
                    dedup_window_seconds=dedup,
                    enabled=enabled,
                    description=desc,
                    updated_by="admin",
                    created_at=now - timedelta(days=12 - idx),
                )
            )

    if db.query(ObsLogEntry).count() == 0:
        for idx, (service, level, message, trace_id, host) in enumerate(DEMO_LOGS):
            db.add(
                ObsLogEntry(
                    ts=now - timedelta(minutes=idx * 3 + 1),
                    service=service,
                    level=level,
                    message=message,
                    trace_id=trace_id,
                    host=host,
                )
            )

    if db.query(ObsTraceSpan).count() == 0:
        for trace_id, spans in DEMO_TRACES.items():
            base = now - timedelta(minutes=6 + len(spans))
            for span_id, parent, service, operation, status, duration_ms, offset_ms, attrs in spans:
                db.add(
                    ObsTraceSpan(
                        trace_id=trace_id,
                        span_id=span_id,
                        parent_span_id=parent,
                        service=service,
                        operation=operation,
                        status=status,
                        duration_ms=duration_ms,
                        started_at=base + timedelta(milliseconds=offset_ms),
                        attributes_json=json.dumps(attrs, ensure_ascii=False),
                    )
                )

    if db.query(ObsOncallShift).count() == 0:
        today = now.date()
        monday = today - timedelta(days=today.weekday())
        roster = [
            ("郑凯", "许宁", "138****2210"),
            ("孙颖", "何川", "139****6612"),
            ("王砚", "吴迪", "137****4098"),
            ("周珂", "林默", "136****7731"),
            ("陈亦然", "赵敏", "135****9022"),
            ("李维", "郑凯", "133****1187"),
            ("吴迪", "孙颖", "132****5540"),
        ]
        for offset, (primary, secondary, phone) in enumerate(roster):
            day = monday + timedelta(days=offset)
            db.add(
                ObsOncallShift(
                    shift_date=day.isoformat(),
                    day_label=WEEKDAY_LABELS[offset],
                    primary_name=primary,
                    secondary_name=secondary,
                    phone_masked=phone,
                    shift_range="09:00 – 次日 09:00",
                    changed=False,
                )
            )

    wiki_by_title: dict[str, ObsWikiDoc] = {}
    for idx, item in enumerate(DEMO_WIKI):
        row = db.query(ObsWikiDoc).filter(ObsWikiDoc.title == item["title"]).first()
        if row is None:
            row = ObsWikiDoc(
                title=item["title"],
                category=item["category"],
                tags_json=json.dumps(item["tags"], ensure_ascii=False),
                summary=item["summary"],
                content_md=item["content_md"],
                created_by=item["created_by"],
                created_at=now - timedelta(days=20 - idx * 5),
                updated_at=now - timedelta(days=10 - idx * 2),
            )
            db.add(row)
            db.flush()
        wiki_by_title[item["title"]] = row

    if db.query(ObsIncident).filter(ObsIncident.code == "INC-DEMO-014").first() is None:
        inc = ObsIncident(
            code="INC-DEMO-014",
            title="核心账务系统交易 P99 延迟突增",
            severity="P1",
            status="investigating",
            summary="核心账务转账链路 P99 由 180ms 升至 520ms，交易超时率峰值 0.8%。已定位为连接池参数变更，回滚后当前处于 15 分钟观察窗口。",  # noqa: E501
            commander="王砚",
            owner="周珂",
            impact_json=json.dumps(["手机银行转账", "柜面开户", "支付清算对账"], ensure_ascii=False),
            systems_json=json.dumps(["CBS", "PCC", "MB"], ensure_ascii=False),
            alert_rule_id=rule_by_code["R-CBS-P99"].id,
            created_by="admin",
            created_at=now - timedelta(minutes=52),
            updated_at=now - timedelta(minutes=8),
        )
        db.add(inc)
        db.flush()
        timeline = [
            ("system", "Prometheus", "规则「核心账务 P99 延迟」触发：P99 = 520ms，持续 5 分钟", 52),
            ("notify", "通知网关", "向钉钉「核心告警群」「值班响应群」推送 P1 告警，已加签送达 6 人", 51),
            ("human", "王砚", "认领事件并担任处置指挥，拉起义警电话会议", 49),
            ("human", "陈亦然", "关联变更单 CHG-20418：CBS 连接池 maxActive 由 50 调整为 80", 46),
            ("comms", "王砚", "@周珂 协助确认支付清算侧超时是否同源", 42),
            ("human", "周珂", "回滚连接池配置，观察 P99 与错误率", 31),
            ("system", "Prometheus", "P99 回落至 246ms，告警转入观察窗口", 22),
        ]
        for kind, actor, text, mins_ago in timeline:
            db.add(
                ObsIncidentTimeline(
                    incident_id=inc.id,
                    kind=kind,
                    actor=actor,
                    text=text,
                    created_at=now - timedelta(minutes=mins_ago),
                )
            )
        responders = [
            ("王砚", "处置指挥", "SRE", "acked", 49),
            ("周珂", "支付清算", "支付研发组", "acked", 48),
            ("陈亦然", "数据库", "数据库组", "acked", 47),
            ("李维", "核心账务", "核心研发一组", "pending", None),
            ("赵敏", "网络", "网络组", "pending", None),
        ]
        for name, role, team, state, acked_mins in responders:
            db.add(
                ObsIncidentResponder(
                    incident_id=inc.id,
                    name=name,
                    role=role,
                    team=team,
                    state=state,
                    acked_at=now - timedelta(minutes=acked_mins) if acked_mins is not None else None,
                )
            )
    db.commit()
