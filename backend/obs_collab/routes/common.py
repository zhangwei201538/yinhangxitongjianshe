"""Shared constants and helper functions for the observability and collaboration router."""

from __future__ import annotations

import json
import math
from typing import Any, Optional

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from backend.models.models import User
from backend.services.audit_service import record_audit

SEVERITIES = {"P1", "P2", "P3", "P4"}
OPERATORS = {">", ">=", "<", "<=", "==", "!="}
CHANNELS = {"钉钉", "企微", "短信", "邮件", "Webhook"}
LOG_LEVELS = {"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}
INCIDENT_STATUSES = {"open", "investigating", "resolved"}
WIKI_CATEGORIES = {"sop", "runbook", "postmortem", "faq"}
TIMELINE_KINDS = {"system", "notify", "human", "comms"}
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(db: Session, user: User, request: Request, action: str, target: str, detail: str = "") -> None:
    record_audit(
        db,
        username=user.username,
        module="OBSERVABILITY",
        action=action,
        target=target,
        detail=detail,
        client_ip=_client_ip(request),
    )


def _loads(raw: Optional[str], fallback: Any) -> Any:
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(fallback)) else fallback
    except (TypeError, ValueError):
        return fallback


def _normalize_channels(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    for item in values:
        name = (item or "").strip()
        if name not in CHANNELS:
            raise HTTPException(status_code=400, detail=f"不支持的通知渠道: {name}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _check_finite(value: float, label: str) -> float:
    if not math.isfinite(value):
        raise HTTPException(status_code=422, detail=f"{label}必须为有限数值")
    return float(value)
