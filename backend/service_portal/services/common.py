"""Shared constants and small helpers for the service portal domain."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from backend.core.redaction import redact_sensitive_text

TIER_ORDER = {"A": 3, "B": 2, "C": 1}
TIER_LABELS = {
    "A": "核心系统（A 类）",
    "B": "重要系统（B 类）",
    "C": "一般系统（C 类）",
}
TIER_SLA_TARGETS = {"A": 99.99, "B": 99.9, "C": 99.5}
HEALTH_LABELS = {
    "green": "绿色（运行正常）",
    "yellow": "黄色（需要关注）",
    "red": "红色（重大影响）",
    "unknown": "未知（暂无观测对象）",
}
SLA_WINDOW_DAYS = 30
SLA_UNCONFIGURED_REASON = "当前仅接入 CMDB、事件与告警数据，未采集可用率时序，SLA 实际值与达标率保持 null。"


# Change requests that are still in flight after CAB approval. Approved-but-not-started
# and pending_cab requests are not "in progress" yet.
IN_PROGRESS_CHANGE_STATUSES = ("executing", "pvt_pending")
OPEN_ALERT_STATUSES = ("firing", "acknowledged")
OPEN_INCIDENT_STATUSES = ("open", "investigating")


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        from datetime import UTC

        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _loads_json(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _clean_text(value: Optional[str], limit: int = 2000) -> str:
    return redact_sensitive_text(str(value or "")).strip()[:limit]


def _client_ip(request: Any) -> str:
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "127.0.0.1")


def _health_label(health: str) -> str:
    return HEALTH_LABELS.get(health, HEALTH_LABELS["unknown"])
