"""Shared constants and helper functions for the DR/BCM router."""

from __future__ import annotations

import math
import secrets
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget
from backend.dr_bcm.service import (
    InvalidTransitionError,
    assert_transition,
    can_transition,
    loads_json,
    to_naive_utc,
)
from backend.models.models import User
from backend.services.audit_service import record_audit

MODULE = "DR_BCM"
TIER_ALIASES: dict[str, str] = {
    "A": "A",
    "TIER1": "A",
    "1": "A",
    "B": "B",
    "TIER2": "B",
    "2": "B",
    "C": "C",
    "TIER3": "C",
    "3": "C",
}
RUNBOOK_MODE_ALIASES: dict[str, str] = {
    "switchover": "switchover",
    "failover": "switchover",
    "switch": "switchover",
    "failback": "failback",
    "rollback": "failback",
    "fallback": "failback",
}
EXECUTION_MODE_ALIASES: dict[str, str] = {
    "drill": "drill",
    "test": "drill",
    "switchover": "switchover",
    "failover": "switchover",
    "failback": "failback",
    "rollback": "failback",
}


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(
    db: Session,
    user: User,
    request: Request,
    action: str,
    target: str,
    detail: str,
    *,
    status: str = "success",
) -> None:
    """Append one business audit row inside the caller-owned transaction."""
    record_audit(
        db,
        username=str(user.username),
        module=MODULE,
        action=action,
        target=target,
        detail=detail,
        client_ip=_client_ip(request),
        status=status,
        commit=False,
    )


def _require_text(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{label}不能为空")
    return cleaned


def _normalize_tier(raw: Optional[str], default: str = "B") -> str:
    key = str(raw if raw is not None else default).strip().upper()
    if key not in TIER_ALIASES:
        raise HTTPException(status_code=400, detail="系统等级只能是 A / B / C（核心 / 重要 / 一般）")
    return TIER_ALIASES[key]


def _normalize_runbook_mode(raw: Optional[str]) -> str:
    key = (raw or "switchover").strip().lower()
    if key not in RUNBOOK_MODE_ALIASES:
        raise HTTPException(status_code=400, detail="Runbook 模式只能是 switchover / failback")
    return RUNBOOK_MODE_ALIASES[key]


def _normalize_execution_mode(raw: Optional[str]) -> str:
    key = (raw or "drill").strip().lower()
    if key not in EXECUTION_MODE_ALIASES:
        raise HTTPException(status_code=400, detail="演练模式只能是 drill / switchover / failback")
    return EXECUTION_MODE_ALIASES[key]


def _finite(value: Optional[float], label: str) -> Optional[float]:
    if value is None:
        return None
    if not math.isfinite(value) or value < 0:
        raise HTTPException(status_code=422, detail=f"{label}必须为非负有限数值")
    return float(value)


def _parse_time(raw: Optional[str], label: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        return to_naive_utc(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label} 必须为 ISO-8601 时间") from exc


def _generate_code(db: Session, model: Any, prefix: str, *, date_stamp: bool = False) -> str:
    for _ in range(12):
        suffix = secrets.token_hex(3).upper()
        if date_stamp:
            code = f"{prefix}-{utc_now():%Y%m%d}-{suffix}"
        else:
            code = f"{prefix}-{suffix}"
        if db.query(model).filter(model.code == code).first() is None:
            return code
    raise HTTPException(status_code=500, detail="无法生成唯一编码，请稍后重试")


def _resolve_code(db: Session, model: Any, raw: Optional[str], prefix: str) -> str:
    if raw is None or not raw.strip():
        return _generate_code(db, model, prefix)
    code = raw.strip()
    if db.query(model).filter(model.code == code).first() is not None:
        raise HTTPException(status_code=409, detail=f"编码 {code} 已存在")
    return code


def _get_target_or_404(db: Session, target_id: int) -> DrSystemTarget:
    row = db.get(DrSystemTarget, target_id)
    if row is None:
        raise HTTPException(status_code=404, detail="灾备目标不存在")
    return row


def _get_runbook_or_404(db: Session, runbook_id: int) -> DrRunbook:
    row = db.get(DrRunbook, runbook_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Runbook 预案不存在")
    return row


def _get_execution_or_404(db: Session, execution_id: int) -> DrDrillExecution:
    row = db.get(DrDrillExecution, execution_id)
    if row is None:
        raise HTTPException(status_code=404, detail="演练执行记录不存在")
    return row


def _transition_or_409(row: DrDrillExecution, target: str, label: str) -> None:
    if not can_transition(row.status, target):
        try:
            assert_transition(row.status, target)
        except InvalidTransitionError as exc:
            raise HTTPException(
                status_code=409,
                detail=f"非法状态转换：{label}不允许 {row.status} → {target}",
            ) from exc


def _hook_context(
    row: DrDrillExecution,
    *,
    steps: list[dict[str, Any]],
    manual_confirmed: bool,
    checked_at: str,
) -> dict[str, Any]:
    return {
        "steps": steps,
        "faults": loads_json(row.fault_injections_json, []),
        "actual_rto_seconds": row.actual_rto_seconds,
        "actual_rpo_seconds": row.actual_rpo_seconds,
        "target_rto_seconds": row.target_rto_seconds,
        "target_rpo_seconds": row.target_rpo_seconds,
        "switched_at": row.switched_at,
        "manual_confirmed": manual_confirmed,
        "checked_at": checked_at,
    }
