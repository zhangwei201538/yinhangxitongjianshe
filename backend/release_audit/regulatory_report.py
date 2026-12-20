"""Pure generators for banking 30-minute major-incident flash reports and MLPS evidence lists.

The generator never invents incident facts, submission receipts, corrective actions
or audit conclusions.  Missing inputs are emitted with status ``pending`` and
display text ``未提供`` until the caller supplies them in ``evidence`` or updates
the MajorIncidentReport ledger row.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from backend.core.time_utils import utc_iso_z, utc_now

TIMELINESS_LIMIT_MINUTES = 30
PENDING = "pending"
PROVIDED = "provided"
PENDING_DISPLAY = "未提供（pending）"
PROVIDED_DISPLAY = "已提供（待复核）"
MLPS_STANDARD = (
    "GB/T 22239-2019《信息安全技术 网络安全等级保护基本要求》等保2.0（三级建议）主题映射"
)


def _naive_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _get_field(report: Any, name: str, default: Any = None) -> Any:
    if isinstance(report, Mapping):
        return report.get(name, default)
    return getattr(report, name, default)


def _parse_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return _naive_utc(value)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            return _naive_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, datetime):
        stamp = _naive_utc(value)
        return utc_iso_z(stamp)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return str(value)


def _clean_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    safe = _json_safe(value)
    if isinstance(safe, (list, dict)) and not safe:
        return None
    return safe


def _evidence_lookup(evidence: Any, keys: Sequence[str]) -> tuple[Any, Optional[str]]:
    """Look up first non-empty evidence key, allowing ``{"value": ..., "source": ...}``."""
    if not isinstance(evidence, Mapping):
        return None, None
    for key in keys:
        if key not in evidence:
            continue
        raw = evidence[key]
        source_override: Optional[str] = None
        if isinstance(raw, Mapping) and "value" in raw:
            raw_value = raw.get("value")
            override = raw.get("source") or raw.get("note")
            if override is not None and str(override).strip():
                source_override = str(override).strip()
            raw = raw_value
        cleaned = _clean_value(raw)
        if cleaned is None:
            continue
        return cleaned, source_override or f"evidence.{key}"
    return None, None


def _field(
    key: str,
    label: str,
    value: Any,
    source: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    cleaned = _clean_value(value)
    if cleaned is None:
        return {
            "key": key,
            "label": label,
            "value": None,
            "status": PENDING,
            "display": "未提供",
            "source": source,
            "note": note,
        }
    return {
        "key": key,
        "label": label,
        "value": cleaned,
        "status": PROVIDED,
        "display": "已提供（待复核）",
        "source": source,
        "note": note,
    }


def _load_action_items(report: Any) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    raw = _get_field(report, "action_items_json", None)
    if raw is None:
        raw = _get_field(report, "action_items", [])
    if isinstance(raw, str):
        if not raw.strip():
            return [], warnings
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return [], ["整改行动项 JSON 解析失败，按未提供处理"]
    else:
        parsed = raw
    if not isinstance(parsed, list):
        return [], ["整改行动项不是列表，按未提供处理"]
    items: list[dict[str, Any]] = []
    for raw_item in parsed:
        if not isinstance(raw_item, Mapping):
            warnings.append("存在非对象整改行动项，已忽略，不影响其余已提供项")
            continue
        cleaned = _json_safe(dict(raw_item))
        if isinstance(cleaned, dict):
            items.append(cleaned)
    return items, warnings


def _timeliness(report: Any) -> dict[str, Any]:
    detected = _parse_datetime(_get_field(report, "detected_at", None))
    reported = _parse_datetime(_get_field(report, "reported_at", None))
    deadline = detected + timedelta(minutes=TIMELINESS_LIMIT_MINUTES) if detected is not None else None
    elapsed: Optional[float] = None
    within: Optional[bool] = None
    note = ""
    if detected is None or reported is None:
        status = PENDING
        label = "pending（发现或实际报送时间未提供完整）"
        missing_parts = [
            name for name, value in (("detected_at", detected), ("reported_at", reported)) if value is None
        ]
        note = f"缺少 {', '.join(missing_parts)}，不计算是否满足30分钟时效"
    elif reported < detected:
        status = "invalid"
        label = "时间顺序异常（reported_at 早于 detected_at，待人工复核）"
        note = "实际报送时间早于发现时间，无法判定时效"
    else:
        assert deadline is not None
        elapsed = round((reported - detected).total_seconds() / 60.0, 1)
        within = reported <= deadline
        status = "on_time" if within else "overdue"
        label = (
            "按时（≤30分钟，待人工复核）"
            if within
            else "超过30分钟（待人工复核）"
        )
    return {
        "policy": "重大突发事件应在发现后30分钟内完成首次快报报告",
        "policy_minutes": TIMELINESS_LIMIT_MINUTES,
        "detected_at": utc_iso_z(detected),
        "reporting_deadline": utc_iso_z(deadline),
        "reported_at": utc_iso_z(reported),
        "elapsed_minutes": elapsed,
        "within_30_minutes": within,
        "status": status,
        "status_label": label,
        "note": note,
    }


def _check_item(
    item_id: str,
    domain: str,
    objective: str,
    required_evidence: str,
    value: Any,
    source: str,
    pending_gap: str,
) -> dict[str, Any]:
    cleaned = _clean_value(value)
    if cleaned is None:
        return {
            "id": item_id,
            "domain": domain,
            "control_objective": objective,
            "evidence_required": required_evidence,
            "status": PENDING,
            "display_status": PENDING_DISPLAY,
            "value": None,
            "evidence_source": "未提供",
            "gap": pending_gap,
        }
    return {
        "id": item_id,
        "domain": domain,
        "control_objective": objective,
        "evidence_required": required_evidence,
        "status": PROVIDED,
        "display_status": PROVIDED_DISPLAY,
        "value": cleaned,
        "evidence_source": source,
        "gap": "",
    }


def _action_closure_evidence(items: list[dict[str, Any]]) -> tuple[Any, str]:
    if not items:
        return None, "未提供整改行动项及闭环证据"
    open_titles: list[str] = []
    missing_proof: list[str] = []
    for item in items:
        title = str(item.get("title") or f"行动项#{item.get('id', '')}").strip()
        if str(item.get("status") or "open").lower() != "closed":
            open_titles.append(title)
            continue
        evidence = str(item.get("evidence") or "").strip()
        completion_note = str(item.get("completion_note") or "").strip()
        if not evidence and not completion_note:
            missing_proof.append(title)
    if open_titles:
        return None, f"以下整改行动项未闭环：{', '.join(open_titles[:5])}"
    if missing_proof:
        return None, f"以下已关闭整改行动项缺少闭环证据或完成说明：{', '.join(missing_proof[:5])}"
    return (
        {
            "total": len(items),
            "closed": len(items),
            "action_items": items,
        },
        "",
    )


def build_regulatory_report(
    report: Any,
    evidence: Optional[Mapping[str, Any]] = None,
    *,
    generated_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build the JSON flash-report structure from a MajorIncidentReport row or mapping."""
    reference = _naive_utc(generated_at) or utc_now()
    action_items, warnings = _load_action_items(report)
    incident_no = _clean_value(_get_field(report, "incident_no", ""))
    title = _clean_value(_get_field(report, "title", ""))
    severity = _clean_value(_get_field(report, "severity", ""))
    application = _clean_value(_get_field(report, "application", ""))
    status = _clean_value(_get_field(report, "status", ""))
    summary = _clean_value(_get_field(report, "summary", ""))
    impact_scope = _clean_value(_get_field(report, "impact_scope", ""))
    regulatory_text = _clean_value(_get_field(report, "regulatory_report", ""))
    root_cause = _clean_value(_get_field(report, "root_cause", ""))
    rca = _clean_value(_get_field(report, "rca", ""))
    created_by = _clean_value(_get_field(report, "created_by", ""))
    closed_by = _clean_value(_get_field(report, "closed_by", None))
    created_at = _parse_datetime(_get_field(report, "created_at", None))
    updated_at = _parse_datetime(_get_field(report, "updated_at", None))
    resolved_at = _parse_datetime(_get_field(report, "resolved_at", None))
    closed_at = _parse_datetime(_get_field(report, "closed_at", None))
    detected = _parse_datetime(_get_field(report, "detected_at", None))
    reported = _parse_datetime(_get_field(report, "reported_at", None))
    timeliness = _timeliness(report)
    deadline = _parse_datetime(timeliness["reporting_deadline"])

    occurred_at, occurred_source = _evidence_lookup(evidence, ["occurred_at", "event_started_at"])
    customer_impact, customer_source = _evidence_lookup(
        evidence, ["customer_impact", "affected_customers", "customer_impact_scope"]
    )
    channels, channels_source = _evidence_lookup(evidence, ["affected_channels"])
    response_actions, response_source = _evidence_lookup(
        evidence, ["response_actions", "actions_taken", "emergency_actions"]
    )
    recovery_verification, recovery_source = _evidence_lookup(
        evidence, ["recovery_verification", "recovery_status_evidence"]
    )
    next_steps, next_source = _evidence_lookup(evidence, ["next_steps", "recovery_plan"])
    commander, commander_source = _evidence_lookup(evidence, ["commander", "incident_commander"])
    contact_name, contact_name_source = _evidence_lookup(evidence, ["contact_name", "spokesperson"])
    contact_phone, contact_phone_source = _evidence_lookup(evidence, ["contact_phone"])
    submission_target, target_source = _evidence_lookup(
        evidence, ["submission_target", "regulator_name"]
    )
    submission_channel, channel_source = _evidence_lookup(evidence, ["submission_channel"])
    receipt_no, receipt_source = _evidence_lookup(evidence, ["receipt_no", "submission_receipt"])

    occurred_value = _clean_value(occurred_at)
    parsed_occurred = _parse_datetime(occurred_at)
    if parsed_occurred is not None:
        occurred_value = utc_iso_z(parsed_occurred)

    deadline_value = utc_iso_z(deadline) if deadline is not None else None
    reported_value = utc_iso_z(reported) if reported is not None else None
    sections: list[dict[str, Any]] = [
        {
            "id": "basic_information",
            "title": "一、事件基本情况",
            "fields": [
                _field("incident_no", "事件编号", incident_no, "MajorIncidentReport.incident_no"),
                _field("title", "事件标题", title, "MajorIncidentReport.title"),
                _field("severity", "事件级别", severity, "MajorIncidentReport.severity"),
                _field("application", "涉及系统/应用", application, "MajorIncidentReport.application"),
                _field("status", "事件状态", status, "MajorIncidentReport.status"),
                _field("record_creator", "记录创建人", created_by, "MajorIncidentReport.created_by"),
                _field(
                    "record_created_at",
                    "事件登记时间",
                    utc_iso_z(created_at),
                    "MajorIncidentReport.created_at",
                ),
                _field(
                    "record_updated_at",
                    "台账最后更新时间",
                    utc_iso_z(updated_at),
                    "MajorIncidentReport.updated_at",
                ),
                _field("closed_by", "报告关闭人", closed_by, "MajorIncidentReport.closed_by"),
            ],
        },
        {
            "id": "discovery_and_timeliness",
            "title": "二、事件发生、发现与报告时效",
            "fields": [
                _field(
                    "occurred_at",
                    "事件发生时间（证据补充）",
                    occurred_value,
                    occurred_source or "evidence.occurred_at（未提供）",
                ),
                _field(
                    "detected_at",
                    "发现时间",
                    utc_iso_z(detected),
                    "MajorIncidentReport.detected_at",
                ),
                _field(
                    "reporting_deadline",
                    "30分钟报告截止时间",
                    deadline_value,
                    "derived: detected_at + 30分钟",
                    note="由 detected_at 推算；detected_at 缺失时一并标记 pending" if deadline_value is None else "",
                ),
                _field("reported_at", "实际报送时间", reported_value, "MajorIncidentReport.reported_at"),
                _field(
                    "elapsed_minutes",
                    "发现至实际报送耗时（分钟）",
                    timeliness["elapsed_minutes"],
                    "derived: reported_at - detected_at",
                ),
                _field(
                    "within_30_minutes",
                    "是否在30分钟内报送",
                    timeliness["within_30_minutes"],
                    "derived: reported_at <= detected_at + 30分钟",
                ),
            ],
        },
        {
            "id": "overview_and_impact",
            "title": "三、事件概况与影响范围",
            "fields": [
                _field("summary", "事件概况", summary, "MajorIncidentReport.summary"),
                _field("impact_scope", "影响范围", impact_scope, "MajorIncidentReport.impact_scope"),
                _field(
                    "customer_impact",
                    "客户/业务影响说明",
                    customer_impact,
                    customer_source or "evidence.customer_impact（未提供）",
                ),
                _field(
                    "affected_channels",
                    "受影响渠道/服务",
                    channels,
                    channels_source or "evidence.affected_channels（未提供）",
                ),
            ],
        },
        {
            "id": "cause_analysis",
            "title": "四、事件原因分析",
            "fields": [
                _field("root_cause", "初步根因/直接原因", root_cause, "MajorIncidentReport.root_cause"),
                _field("rca", "根因分析（RCA）", rca, "MajorIncidentReport.rca"),
            ],
        },
        {
            "id": "response_and_recovery",
            "title": "五、应急处置与恢复进展",
            "fields": [
                _field(
                    "response_actions",
                    "已采取的应急处置措施",
                    response_actions,
                    response_source or "evidence.response_actions（未提供）",
                ),
                _field(
                    "recovery_verification",
                    "恢复验证情况",
                    recovery_verification,
                    recovery_source or "evidence.recovery_verification（未提供）",
                ),
                _field(
                    "resolved_at",
                    "事件恢复时间",
                    utc_iso_z(resolved_at),
                    "MajorIncidentReport.resolved_at",
                ),
                _field(
                    "closed_at",
                    "事件关闭时间",
                    utc_iso_z(closed_at),
                    "MajorIncidentReport.closed_at",
                ),
            ],
        },
        {
            "id": "next_steps_and_remediation",
            "title": "六、后续处置与整改计划",
            "fields": [
                _field(
                    "next_steps",
                    "后续处置/恢复计划",
                    next_steps,
                    next_source or "evidence.next_steps（未提供）",
                ),
                _field(
                    "action_items",
                    "整改行动项",
                    action_items if action_items else None,
                    "MajorIncidentReport.action_items_json",
                ),
            ],
        },
        {
            "id": "responsibility_and_contacts",
            "title": "七、责任人与联系方式",
            "fields": [
                _field(
                    "commander",
                    "应急处置指挥",
                    commander,
                    commander_source or "evidence.commander（未提供）",
                ),
                _field(
                    "contact_name",
                    "对外报告联系人",
                    contact_name,
                    contact_name_source or "evidence.contact_name（未提供）",
                ),
                _field(
                    "contact_phone",
                    "联系人电话",
                    contact_phone,
                    contact_phone_source or "evidence.contact_phone（未提供）",
                ),
            ],
        },
        {
            "id": "regulatory_submission",
            "title": "八、监管报送信息",
            "fields": [
                _field(
                    "regulatory_report",
                    "已填报的监管快报内容",
                    regulatory_text,
                    "MajorIncidentReport.regulatory_report",
                ),
                _field(
                    "submission_target",
                    "报送对象/监管机构",
                    submission_target,
                    target_source or "evidence.submission_target（未提供）",
                ),
                _field(
                    "submission_channel",
                    "报送渠道",
                    submission_channel,
                    channel_source or "evidence.submission_channel（未提供）",
                ),
                _field(
                    "receipt_no",
                    "报送回执编号",
                    receipt_no,
                    receipt_source or "evidence.receipt_no（未提供）",
                ),
            ],
        },
    ]

    all_fields = [field for section in sections for field in section["fields"]]
    missing_fields = [field["key"] for field in all_fields if field["status"] == PENDING]
    provided_fields = [field["key"] for field in all_fields if field["status"] == PROVIDED]
    field_status = {
        field["key"]: {
            "label": field["label"],
            "status": field["status"],
            "display": field["display"],
            "source": field["source"],
        }
        for field in all_fields
    }

    # MLPS 2.0 self-assessment evidence checklist. Status only reflects whether an
    # artifact was supplied, never asserts authenticity or compliance pass.
    monitor_record, monitor_source = _evidence_lookup(
        evidence, ["monitoring_alert_record", "alert_record", "alert_log"]
    )
    timeline_record, timeline_source = _evidence_lookup(
        evidence, ["response_timeline", "incident_timeline", "handling_log"]
    )
    emergency_plan, plan_source = _evidence_lookup(
        evidence, ["emergency_plan", "contingency_plan"]
    )
    drill_record, drill_source = _evidence_lookup(
        evidence, ["drill_record", "emergency_drill_record"]
    )
    command_record, command_source = _evidence_lookup(
        evidence, ["command_record", "response_approval"]
    )
    extra_rca, extra_rca_source = _evidence_lookup(evidence, ["rca_report", "root_cause_report"])
    rca_evidence = rca if rca is not None else extra_rca
    rca_source = "MajorIncidentReport.rca" if rca is not None else (extra_rca_source or "evidence.rca_report")
    extra_closure, extra_closure_source = _evidence_lookup(
        evidence, ["remediation_evidence", "remediation_closure_evidence"]
    )
    if extra_closure is not None:
        closure_evidence: Any = extra_closure
        closure_source = extra_closure_source or "evidence.remediation_evidence"
        closure_gap = ""
    else:
        closure_evidence, closure_gap = _action_closure_evidence(action_items)
        closure_source = "MajorIncidentReport.action_items_json"
    recovery_record, recovery_record_source = _evidence_lookup(
        evidence, ["recovery_verification", "recovery_verification_record"]
    )
    notice_record, notice_source = _evidence_lookup(
        evidence, ["customer_notice", "customer_impact_notice", "external_notice"]
    )
    log_record, log_source = _evidence_lookup(
        evidence, ["log_retention_record", "audit_log_export", "log_audit_record"]
    )
    backup_record, backup_source = _evidence_lookup(
        evidence, ["backup_recovery_record", "backup_restore_record"]
    )
    postmortem_record, postmortem_source = _evidence_lookup(
        evidence, ["postmortem_report", "incident_postmortem"]
    )
    revision_record, revision_source = _evidence_lookup(
        evidence, ["plan_revision_record", "emergency_plan_revision"]
    )
    evidence_flash, evidence_flash_source = _evidence_lookup(
        evidence, ["flash_report", "regulatory_report", "regulatory_flash_report"]
    )
    flash_value = regulatory_text if regulatory_text is not None else evidence_flash
    flash_source = (
        "MajorIncidentReport.regulatory_report" if regulatory_text is not None else evidence_flash_source or ""
    )
    business_impact_value = impact_scope if impact_scope is not None else _evidence_lookup(
        evidence, ["business_impact", "business_impact_assessment"]
    )[0]
    business_impact_source = (
        "MajorIncidentReport.impact_scope"
        if impact_scope is not None
        else (_evidence_lookup(evidence, ["business_impact", "business_impact_assessment"])[1] or "")
    )

    checklist: list[dict[str, Any]] = [
        _check_item(
            "MLPS-01",
            "安全运维管理",
            "建立重大突发事件报告机制，能够在规定时限内形成并报送事件快报",
            "重大突发事件快报正文（regulatory_report 或 evidence.flash_report）",
            flash_value,
            flash_source,
            "未提供快报正文",
        ),
        _check_item(
            "MLPS-02",
            "安全运维管理",
            "保留事件报告提交与监管接收凭证，形成可核验的报送闭环",
            "监管报送回执（evidence.receipt_no / submission_receipt）",
            receipt_no,
            receipt_source or "evidence.receipt_no",
            "未提供报送回执编号或提交凭证",
        ),
        _check_item(
            "MLPS-03",
            "安全运维管理",
            "对安全事件进行监测告警并留存监测记录",
            "监测告警记录（evidence.monitoring_alert_record）",
            monitor_record,
            monitor_source or "evidence.monitoring_alert_record",
            "未提供监测告警记录",
        ),
        _check_item(
            "MLPS-04",
            "安全运维管理",
            "及时记录事件处置过程，形成完整时间线与处置日志",
            "事件时间线与处置记录（evidence.response_timeline）",
            timeline_record,
            timeline_source or "evidence.response_timeline",
            "未提供事件时间线或处置日志",
        ),
        _check_item(
            "MLPS-05",
            "安全运维管理",
            "制定网络安全事件应急预案并明确处置流程",
            "现行应急预案（evidence.emergency_plan）",
            emergency_plan,
            plan_source or "evidence.emergency_plan",
            "未提供现行应急预案",
        ),
        _check_item(
            "MLPS-06",
            "安全运维管理",
            "定期开展应急预案演练并保留演练记录",
            "应急演练记录（evidence.drill_record）",
            drill_record,
            drill_source or "evidence.drill_record",
            "未提供应急演练记录",
        ),
        _check_item(
            "MLPS-07",
            "安全管理机构",
            "明确应急指挥、审批与岗位职责，保留指挥审批留痕",
            "应急指挥/审批记录（evidence.command_record）",
            command_record,
            command_source or "evidence.command_record",
            "未提供应急指挥或审批记录",
        ),
        _check_item(
            "MLPS-08",
            "安全运维管理",
            "对重大事件开展根因分析，形成正式 RCA 报告",
            "根因分析报告（MajorIncidentReport.rca 或 evidence.rca_report）",
            rca_evidence,
            rca_source,
            "未提供根因分析（RCA）报告",
        ),
        _check_item(
            "MLPS-09",
            "安全运维管理",
            "对事件暴露的问题制定整改措施并保留闭环证据",
            "整改行动项清单及闭环证据（MajorIncidentReport.action_items_json 或 evidence.remediation_evidence）",
            closure_evidence,
            closure_source,
            closure_gap or "未提供整改闭环证据",
        ),
        _check_item(
            "MLPS-10",
            "安全运维管理",
            "评估事件对业务连续性和服务范围的影响",
            "业务影响范围评估（MajorIncidentReport.impact_scope 或 evidence.business_impact）",
            business_impact_value,
            business_impact_source,
            "未提供业务影响范围评估",
        ),
        _check_item(
            "MLPS-11",
            "安全运维管理",
            "验证事件处置后的业务恢复情况并保留验证记录",
            "恢复验证记录（evidence.recovery_verification）",
            recovery_record,
            recovery_record_source or "evidence.recovery_verification",
            "未提供恢复验证记录",
        ),
        _check_item(
            "MLPS-12",
            "安全运维管理",
            "按需告知受影响客户或发布事件说明，保留告知记录",
            "客户告知/对外说明记录（evidence.customer_notice）",
            notice_record,
            notice_source or "evidence.customer_notice",
            "未提供客户告知或对外说明记录",
        ),
        _check_item(
            "MLPS-13",
            "安全计算环境",
            "留存相关安全审计与日志记录，支持事件追溯",
            "日志留存与审计记录（evidence.log_retention_record / audit_log_export）",
            log_record,
            log_source or "evidence.log_retention_record",
            "未提供日志留存或审计导出记录",
        ),
        _check_item(
            "MLPS-14",
            "安全运维管理",
            "提供数据备份与恢复能力证据，支撑突发事件恢复",
            "备份恢复记录（evidence.backup_recovery_record）",
            backup_record,
            backup_source or "evidence.backup_recovery_record",
            "未提供备份或恢复记录",
        ),
        _check_item(
            "MLPS-15",
            "安全运维管理",
            "事件结束后开展复盘，沉淀改进要求",
            "事件复盘报告（evidence.postmortem_report）",
            postmortem_record,
            postmortem_source or "evidence.postmortem_report",
            "未提供事件复盘报告",
        ),
        _check_item(
            "MLPS-16",
            "安全运维管理",
            "根据事件与演练结果修订完善应急预案",
            "应急预案修订记录（evidence.plan_revision_record）",
            revision_record,
            revision_source or "evidence.plan_revision_record",
            "未提供应急预案修订记录",
        ),
    ]
    pending_ids = [item["id"] for item in checklist if item["status"] == PENDING]
    provided_count = len(checklist) - len(pending_ids)
    timeliness_missing: list[str] = []
    if detected is None:
        timeliness_missing.append("detected_at")
    if reported is None:
        timeliness_missing.append("reported_at")
    timeliness["missing_fields"] = timeliness_missing

    report_data: dict[str, Any] = {
        "schema": "bank-major-incident-flash-report/v1",
        "schema_version": "1.0",
        "generated_at": utc_iso_z(reference),
        "report_type": "银行业重大突发事件快报（30分钟）",
        "title": f"重大突发事件快报 - {incident_no}" if incident_no else "重大突发事件快报",
        "incident": {
            "id": _json_safe(_get_field(report, "id", None)),
            "incident_no": incident_no,
            "title": title,
            "severity": severity,
            "application": application,
            "status": status,
            "created_by": created_by,
            "closed_by": closed_by,
            "created_at": utc_iso_z(created_at),
            "updated_at": utc_iso_z(updated_at),
            "detected_at": utc_iso_z(detected),
            "reported_at": utc_iso_z(reported),
            "resolved_at": utc_iso_z(resolved_at),
            "closed_at": utc_iso_z(closed_at),
        },
        "timeliness": timeliness,
        "sections": sections,
        "field_status": field_status,
        "missing_fields": missing_fields,
        "provided_fields": provided_fields,
        "action_items": action_items,
        "mlps_evidence_checklist": checklist,
        "pending_evidence_ids": pending_ids,
        "self_assessment": {
            "standard": MLPS_STANDARD,
            "scope_note": "仅按等保2.0主题组织自评证据清单，不替代有资质测评机构的正式测评与符合性结论。",
            "status": PENDING,
            "status_label": "待人工复核，不自动出具符合性结论",
            "conclusion": PENDING,
            "evidence_summary": {
                "total": len(checklist),
                "provided": provided_count,
                "pending": len(pending_ids),
            },
        },
        "evidence_completeness": "incomplete" if pending_ids else "complete",
        "warnings": warnings,
        "notes": [
            "本快报仅汇总 MajorIncidentReport 台账字段及调用方提供的 evidence；"
            "没有来源的事项统一标记为 pending / 未提供。",
            "30分钟时效仅在 detected_at 与 reported_at 均存在且顺序合法时计算，结果仍需人工复核。",
            "整改行动项只有在全部 closed 且每项具备 evidence 或 completion_note 时才视为已提供闭环证据。",
        ],
    }
    return report_data


def _markdown_value(value: Any) -> str:
    if value is None:
        return "未提供（pending）"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, list):
        return "；".join(_markdown_value(item) for item in value)
    if isinstance(value, Mapping):
        return json.dumps(_json_safe(value), ensure_ascii=False, sort_keys=True)
    return str(value)


def _markdown_cell(value: Any) -> str:
    text = _markdown_value(value).replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\r\n", "<br>").replace("\n", "<br>")


def render_regulatory_report_markdown(data: Mapping[str, Any]) -> str:
    """Render a previously built report dict as Markdown without inventing fields."""
    timeliness = data.get("timeliness") or {}
    incident = data.get("incident") or {}
    lines: list[str] = [
        "# 银行业重大突发事件快报（30分钟）",
        "",
        f"- 生成时间：{data.get('generated_at') or '未提供'}",
        f"- 事件编号：{incident.get('incident_no') or '未提供'}",
        f"- 事件标题：{incident.get('title') or '未提供'}",
        f"- 事件级别：{incident.get('severity') or '未提供'}",
        f"- 涉及系统/应用：{incident.get('application') or '未提供'}",
        "",
        "> 说明：以下内容仅来自重大故障台账与调用方提供的证据；"
        "缺失项以 pending / 未提供 标注，不构成监管报送回执或等保符合性结论。",
        "",
        "## 一、30分钟报送时效",
        "",
        "| 检查项 | 内容 |",
        "| --- | --- |",
        f"| 报送要求 | {_markdown_cell(timeliness.get('policy') or '发现后30分钟内完成首次快报')} |",
        f"| 发现时间 | {_markdown_cell(timeliness.get('detected_at'))} |",
        f"| 报告截止时间 | {_markdown_cell(timeliness.get('reporting_deadline'))} |",
        f"| 实际报送时间 | {_markdown_cell(timeliness.get('reported_at'))} |",
        f"| 发现至报送耗时 | {_markdown_cell(timeliness.get('elapsed_minutes'))} 分钟 |",
        f"| 是否在30分钟内 | {_markdown_cell(timeliness.get('within_30_minutes'))} |",
        f"| 时效判定 | {_markdown_cell(timeliness.get('status_label') or timeliness.get('status') or PENDING)} |",
    ]
    if timeliness.get("note"):
        lines.extend(["", f"时效说明：{timeliness['note']}"])
    lines.extend(["", "## 二、快报正文", ""])
    for section in data.get("sections") or []:
        lines.extend(
            [
                f"### {section.get('title') or section.get('id') or '未命名章节'}",
                "",
                "| 项目 | 内容 | 来源 | 状态 |",
                "| --- | --- | --- | --- |",
            ]
        )
        for field in section.get("fields") or []:
            status_label = field.get("display") or (
                "已提供（待复核）" if field.get("status") == PROVIDED else "未提供"
            )
            lines.append(
                "| "
                + _markdown_cell(field.get("label") or field.get("key"))
                + " | "
                + _markdown_cell(field.get("value"))
                + " | "
                + _markdown_cell(field.get("source"))
                + " | "
                + _markdown_cell(status_label)
                + " |"
            )
        lines.append("")

    action_items = data.get("action_items") or []
    lines.extend(["## 三、整改行动项", ""])
    if action_items:
        lines.extend(
            [
                "| 序号 | 整改事项 | 责任人 | 期限 | 状态 | 闭环证据/说明 |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in action_items:
            proof = item.get("evidence") or item.get("completion_note") or "未提供"
            lines.append(
                "| "
                + _markdown_cell(item.get("id"))
                + " | "
                + _markdown_cell(item.get("title"))
                + " | "
                + _markdown_cell(item.get("owner"))
                + " | "
                + _markdown_cell(item.get("due_date"))
                + " | "
                + _markdown_cell(item.get("status"))
                + " | "
                + _markdown_cell(proof)
                + " |"
            )
    else:
        lines.append("未提供整改行动项（pending）。")

    checklist = data.get("mlps_evidence_checklist") or []
    lines.extend(
        [
            "",
            "## 四、等保2.0自评证据清单",
            "",
            f"参考框架：{data.get('self_assessment', {}).get('standard') or MLPS_STANDARD}",
            "",
            "| 编号 | 测评领域 | 控制目标 | 应提供证据 | 当前状态 | 证据来源/缺口 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in checklist:
        detail = item.get("evidence_source") if item.get("status") == PROVIDED else item.get("gap")
        lines.append(
            "| "
            + _markdown_cell(item.get("id"))
            + " | "
            + _markdown_cell(item.get("domain"))
            + " | "
            + _markdown_cell(item.get("control_objective"))
            + " | "
            + _markdown_cell(item.get("evidence_required"))
            + " | "
            + _markdown_cell(item.get("display_status"))
            + " | "
            + _markdown_cell(detail or "未提供")
            + " |"
        )
    lines.extend(["", "### 证据已提供项详情", ""])
    provided_details = [
        (item.get("id"), item.get("evidence_required"), item.get("value"))
        for item in checklist
        if item.get("status") == PROVIDED
    ]
    if provided_details:
        for item_id, required, value in provided_details:
            lines.append(f"- **{item_id} {required}**：{_markdown_value(value)}")
    else:
        lines.append("- 暂无已提供证据，全部为 pending / 未提供。")

    self_assessment = data.get("self_assessment") or {}
    summary = self_assessment.get("evidence_summary") or {}
    lines.extend(
        [
            "",
            "## 五、自评结论与待补项",
            "",
            "- 证据完整度：已提供 "
            f"{summary.get('provided', 0)} 项 / 共 {summary.get('total', len(checklist))} 项；"
            f"pending {summary.get('pending', 0)} 项。",
            f"- 自评状态：{self_assessment.get('status_label') or '待人工复核'}。",
            f"- 结论：{self_assessment.get('conclusion') or PENDING}（不自动出具符合性结论）。",
        ]
    )
    missing_fields = data.get("missing_fields") or []
    lines.extend(["", "### 快报缺失字段（pending / 未提供）", ""])
    if missing_fields:
        field_status = data.get("field_status") or {}
        for key in missing_fields:
            meta = field_status.get(key) or {}
            label = meta.get("label") or key
            lines.append(f"- {label}（`{key}`）：pending / 未提供")
    else:
        lines.append("- 台账与证据字段均已提供，仍需人工复核真实性、完整性与报送口径。")
    pending_ids = data.get("pending_evidence_ids") or []
    lines.extend(["", "### 等保自评 pending 证据", ""])
    if pending_ids:
        label_by_id = {item.get("id"): item.get("evidence_required") for item in checklist}
        for item_id in pending_ids:
            lines.append(f"- {item_id} {label_by_id.get(item_id) or ''}：pending / 未提供")
    else:
        lines.append("- 证据清单项均已提供，待人工复核真实性、授权与有效性。")
    lines.extend(
        [
            "",
            "## 六、复核说明",
            "",
            "- 本报告由本地规则生成，不伪造事件事实、报送回执、整改闭环或等保测评结论。",
            "- 标注“已提供”仅代表字段/证据存在，需监管、合规、安全与事件责任人人工复核。",
        ]
    )
    for note in data.get("notes") or []:
        lines.append(f"- {note}")
    for warning in data.get("warnings") or []:
        lines.append(f"- 数据提示：{warning}")
    lines.append("")
    return "\n".join(lines)


def generate_regulatory_report(
    report: Any,
    evidence: Optional[Mapping[str, Any]] = None,
    *,
    generated_at: Optional[datetime] = None,
) -> tuple[dict[str, Any], str]:
    """Convenience function returning ``(report_dict, markdown_text)`` for API wiring."""
    data = build_regulatory_report(report, evidence, generated_at=generated_at)
    return data, render_regulatory_report_markdown(data)
