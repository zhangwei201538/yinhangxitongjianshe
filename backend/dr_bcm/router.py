"""REST API for 业务连续性与混沌灾备中心 (DR/BCM, D-35).

Mounted by the lead at ``settings.API_PREFIX`` so paths resolve to ``/api/v1/dr-bcm/...``.
"""
from __future__ import annotations

import json
import math
import secrets
from datetime import datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import VALID_ROLES, get_current_user, require_admin, require_operator, resolve_download_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget
from backend.dr_bcm.service import (
    EXECUTION_STATUSES,
    TERMINAL_STATUSES,
    InvalidTransitionError,
    assert_transition,
    build_execution_evidence,
    can_transition,
    collect_dr_bcm_compliance,
    evaluate_hook,
    evaluate_rto_rpo,
    initial_step_logs,
    loads_json,
    refresh_target_last_drill,
    serialize_execution,
    serialize_runbook,
    serialize_target,
    to_naive_utc,
)
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/dr-bcm", tags=["业务连续性与混沌灾备中心 (DR/BCM)"])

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


# ---------------------------------------------------------------------------
# Request schemas (strict: unknown fields are rejected)
# ---------------------------------------------------------------------------


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class TargetCreate(_StrictRequest):
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    application: str = Field(..., min_length=1, max_length=128)
    application_name: str = Field("", max_length=160)
    system_tier: str = Field("B", max_length=8, validation_alias=AliasChoices("system_tier", "tier"))
    rto_seconds: float = Field(..., ge=0, le=31536000)
    rpo_seconds: float = Field(..., ge=0, le=31536000)
    owner: str = Field("", max_length=128)
    primary_datacenter: str = Field(
        "", max_length=128, validation_alias=AliasChoices("primary_datacenter", "primary_idc", "primary_site")
    )
    standby_datacenter: str = Field(
        "", max_length=128, validation_alias=AliasChoices("standby_datacenter", "standby_idc", "standby_site")
    )
    primary_cluster: str = Field("", max_length=128)
    standby_cluster: str = Field("", max_length=128)
    topology: dict[str, Any] = Field(default_factory=dict)
    description: str = Field("", max_length=4000)


class TargetUpdate(_StrictRequest):
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    application: Optional[str] = Field(None, min_length=1, max_length=128)
    application_name: Optional[str] = Field(None, max_length=160)
    system_tier: Optional[str] = Field(
        None, max_length=8, validation_alias=AliasChoices("system_tier", "tier")
    )
    rto_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    rpo_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    owner: Optional[str] = Field(None, max_length=128)
    primary_datacenter: Optional[str] = Field(
        None, max_length=128, validation_alias=AliasChoices("primary_datacenter", "primary_idc", "primary_site")
    )
    standby_datacenter: Optional[str] = Field(
        None, max_length=128, validation_alias=AliasChoices("standby_datacenter", "standby_idc", "standby_site")
    )
    primary_cluster: Optional[str] = Field(None, max_length=128)
    standby_cluster: Optional[str] = Field(None, max_length=128)
    topology: Optional[dict[str, Any]] = None
    description: Optional[str] = Field(None, max_length=4000)


class RunbookStepIn(_StrictRequest):
    name: str = Field(
        ..., min_length=1, max_length=160, validation_alias=AliasChoices("name", "title", "step_name")
    )
    action: str = Field(
        "", max_length=4000, validation_alias=AliasChoices("action", "instruction", "description")
    )
    executor_role: str = Field(
        "operator", max_length=64, validation_alias=AliasChoices("executor_role", "role")
    )
    auto_check_hook: str = Field(
        "", max_length=128, validation_alias=AliasChoices("auto_check_hook", "check_hook", "auto_check")
    )
    estimated_seconds: float = Field(
        0,
        ge=0,
        le=604800,
        validation_alias=AliasChoices("estimated_seconds", "estimated_duration_seconds", "duration_seconds"),
    )


class RunbookCreate(_StrictRequest):
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    target_id: Optional[int] = Field(None, ge=1)
    mode: str = Field("switchover", max_length=24)
    version: str = Field("1.0", max_length=32)
    description: str = Field("", max_length=4000)
    steps: list[RunbookStepIn] = Field(default_factory=list, max_length=100)


class RunbookUpdate(_StrictRequest):
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    target_id: Optional[int] = Field(None, ge=1)
    mode: Optional[str] = Field(None, max_length=24)
    version: Optional[str] = Field(None, max_length=32)
    description: Optional[str] = Field(None, max_length=4000)
    steps: Optional[list[RunbookStepIn]] = Field(None, max_length=100)


class FaultInjectionIn(_StrictRequest):
    fault_type: str = Field(
        ..., min_length=1, max_length=64, validation_alias=AliasChoices("fault_type", "kind", "type")
    )
    component: str = Field(
        "", max_length=128, validation_alias=AliasChoices("component", "target", "target_component")
    )
    description: str = Field("", max_length=1000, validation_alias=AliasChoices("description", "note"))


class ExecutionCreate(_StrictRequest):
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: str = Field("", max_length=200)
    target_id: int = Field(..., ge=1)
    runbook_id: int = Field(..., ge=1)
    mode: str = Field("drill", max_length=24)
    notes: str = Field("", max_length=8000)
    fault_injections: list[FaultInjectionIn] = Field(default_factory=list, max_length=100)


class ActionNote(_StrictRequest):
    note: str = Field("", max_length=4000)


class StepAdvanceIn(_StrictRequest):
    passed: bool = True
    note: str = Field("", max_length=2000)
    actual_seconds: Optional[float] = Field(
        None,
        ge=0,
        le=31536000,
        validation_alias=AliasChoices("actual_seconds", "duration_seconds"),
    )


class FaultRecoverIn(_StrictRequest):
    note: str = Field("", max_length=2000, validation_alias=AliasChoices("note", "recovery_note"))


class SwitchIn(_StrictRequest):
    actual_rto_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    actual_rpo_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    note: str = Field("", max_length=4000)


class VerifyIn(_StrictRequest):
    actual_rto_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    actual_rpo_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    note: str = Field("", max_length=4000)


class RollbackIn(_StrictRequest):
    reason: str = Field("", max_length=4000, validation_alias=AliasChoices("reason", "note"))


class AbortIn(_StrictRequest):
    reason: str = Field("", max_length=4000, validation_alias=AliasChoices("reason", "note"))


class ArchiveIn(_StrictRequest):
    summary: str = Field("", max_length=8000, validation_alias=AliasChoices("summary", "note"))


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _normalize_steps(steps: list[RunbookStepIn]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        name = _require_text(step.name, f"第 {index} 步名称")
        executor_role = (step.executor_role or "").strip() or "operator"
        normalized.append(
            {
                "step_no": index,
                "name": name,
                "action": (step.action or "").strip(),
                "executor_role": executor_role[:64],
                "auto_check_hook": (step.auto_check_hook or "").strip().lower()[:128],
                "estimated_seconds": float(step.estimated_seconds),
            }
        )
    return normalized


def _build_fault(
    fault_id: int,
    payload: FaultInjectionIn,
    *,
    username: str,
    now_iso: str,
) -> dict[str, Any]:
    return {
        "id": fault_id,
        "fault_type": _require_text(payload.fault_type, "故障类型")[:64],
        "component": (payload.component or "").strip()[:128],
        "description": (payload.description or "").strip()[:1000],
        "status": "active",
        "injected_at": now_iso,
        "injected_by": username,
        "recovered_at": None,
        "recovered_by": "",
        "recovery_note": "",
    }


# ---------------------------------------------------------------------------
# DR targets CRUD
# ---------------------------------------------------------------------------


@router.get("/targets")
def list_targets(
    tier: Optional[str] = Query(None, max_length=8),
    application: Optional[str] = Query(None, max_length=128),
    last_drill_status: Optional[str] = Query(None, max_length=24),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrSystemTarget)
    if tier:
        query = query.filter(DrSystemTarget.system_tier == _normalize_tier(tier))
    if application and application.strip():
        query = query.filter(DrSystemTarget.application == application.strip())
    if last_drill_status:
        query = query.filter(DrSystemTarget.last_drill_status == last_drill_status.strip().lower())
    rows = query.order_by(DrSystemTarget.id.asc()).all()
    return {"items": [serialize_target(r) for r in rows], "total": len(rows)}


@router.post("/targets", status_code=status.HTTP_201_CREATED)
def create_target(
    payload: TargetCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    code = _resolve_code(db, DrSystemTarget, payload.code, "DRT")
    application = _require_text(payload.application, "应用标识")
    tier = _normalize_tier(payload.system_tier)
    rto = _finite(payload.rto_seconds, "RTO")
    rpo = _finite(payload.rpo_seconds, "RPO")
    assert rto is not None and rpo is not None
    now = utc_now()
    row = DrSystemTarget(
        code=code,
        application=application[:128],
        application_name=(payload.application_name or "").strip()[:160],
        system_tier=tier,
        rto_seconds=rto,
        rpo_seconds=rpo,
        owner=(payload.owner or "").strip()[:128],
        primary_datacenter=(payload.primary_datacenter or "").strip()[:128],
        standby_datacenter=(payload.standby_datacenter or "").strip()[:128],
        primary_cluster=(payload.primary_cluster or "").strip()[:128],
        standby_cluster=(payload.standby_cluster or "").strip()[:128],
        topology_json=json.dumps(payload.topology, ensure_ascii=False, default=str)[:16000],
        description=(payload.description or "").strip(),
        last_drill_status="untested",
        last_drill_passed=None,
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_TARGET_CREATED",
        row.code,
        f"新建灾备目标 {row.application}（等级 {row.system_tier}），RTO<={row.rto_seconds}s，RPO<={row.rpo_seconds}s",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_target(row)}


@router.get("/targets/{target_id}")
def get_target(
    target_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_target(_get_target_or_404(db, target_id))}


@router.put("/targets/{target_id}")
def update_target(
    target_id: int,
    payload: TargetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_target_or_404(db, target_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        new_code = data.pop("code").strip()
        conflict = (
            db.query(DrSystemTarget)
            .filter(DrSystemTarget.code == new_code, DrSystemTarget.id != row.id)
            .first()
        )
        if conflict is not None:
            raise HTTPException(status_code=409, detail=f"编码 {new_code} 已存在")
        row.code = new_code
    if "application" in data and data["application"] is not None:
        row.application = _require_text(str(data.pop("application")), "应用标识")[:128]
    else:
        data.pop("application", None)
    if "system_tier" in data and data["system_tier"] is not None:
        row.system_tier = _normalize_tier(str(data.pop("system_tier")))
    else:
        data.pop("system_tier", None)
    for metric_key in ("rto_seconds", "rpo_seconds"):
        if metric_key in data and data[metric_key] is not None:
            value = _finite(float(data.pop(metric_key)), metric_key.upper())
            assert value is not None
            setattr(row, metric_key, value)
        else:
            data.pop(metric_key, None)
    if "topology" in data and data["topology"] is not None:
        row.topology_json = json.dumps(data.pop("topology"), ensure_ascii=False, default=str)[:16000]
    else:
        data.pop("topology", None)
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    now = utc_now()
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_TARGET_UPDATED",
        row.code,
        f"更新灾备目标 {row.application}：等级={row.system_tier}，RTO<={row.rto_seconds}s，RPO<={row.rpo_seconds}s",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_target(row)}


@router.delete("/targets/{target_id}")
def delete_target(
    target_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_target_or_404(db, target_id)
    if db.query(DrRunbook).filter(DrRunbook.target_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该灾备目标存在关联 Runbook，禁止删除")
    if db.query(DrDrillExecution).filter(DrDrillExecution.target_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该灾备目标存在关联演练记录，禁止删除")
    code = row.code
    application = row.application
    db.delete(row)
    db.flush()
    _audit(db, user, request, "DR_TARGET_DELETED", code, f"删除灾备目标 {application}")
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Runbooks CRUD
# ---------------------------------------------------------------------------


@router.get("/runbooks")
def list_runbooks(
    target_id: Optional[int] = Query(None, ge=1),
    mode: Optional[str] = Query(None, max_length=24),
    keyword: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrRunbook)
    if target_id is not None:
        query = query.filter(DrRunbook.target_id == target_id)
    if mode:
        query = query.filter(DrRunbook.mode == _normalize_runbook_mode(mode))
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        query = query.filter(DrRunbook.name.ilike(like) | DrRunbook.code.ilike(like))
    rows = query.order_by(DrRunbook.id.asc()).all()
    return {"items": [serialize_runbook(r) for r in rows], "total": len(rows)}


@router.post("/runbooks", status_code=status.HTTP_201_CREATED)
def create_runbook(
    payload: RunbookCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    code = _resolve_code(db, DrRunbook, payload.code, "DRB")
    name = _require_text(payload.name, "Runbook 名称")
    if payload.target_id is not None:
        _get_target_or_404(db, payload.target_id)
    mode = _normalize_runbook_mode(payload.mode)
    steps = _normalize_steps(payload.steps)
    now = utc_now()
    row = DrRunbook(
        code=code,
        name=name[:160],
        target_id=payload.target_id,
        mode=mode,
        version=(payload.version or "").strip()[:32] or "1.0",
        description=(payload.description or "").strip(),
        steps_json=json.dumps(steps, ensure_ascii=False),
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_RUNBOOK_CREATED",
        row.code,
        f"新建 Runbook《{row.name}》模式={row.mode}，共 {len(steps)} 个有序步骤",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_runbook(row)}


@router.get("/runbooks/{runbook_id}")
def get_runbook(
    runbook_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_runbook(_get_runbook_or_404(db, runbook_id))}


@router.put("/runbooks/{runbook_id}")
def update_runbook(
    runbook_id: int,
    payload: RunbookUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_runbook_or_404(db, runbook_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        new_code = data.pop("code").strip()
        conflict = (
            db.query(DrRunbook).filter(DrRunbook.code == new_code, DrRunbook.id != row.id).first()
        )
        if conflict is not None:
            raise HTTPException(status_code=409, detail=f"编码 {new_code} 已存在")
        row.code = new_code
    if "name" in data and data["name"] is not None:
        row.name = _require_text(str(data.pop("name")), "Runbook 名称")[:160]
    else:
        data.pop("name", None)
    if "target_id" in data:
        target_id = data.pop("target_id")
        if target_id is not None:
            _get_target_or_404(db, int(target_id))
        row.target_id = target_id
    if "mode" in data and data["mode"] is not None:
        row.mode = _normalize_runbook_mode(str(data.pop("mode")))
    else:
        data.pop("mode", None)
    if "steps" in data and data["steps"] is not None:
        raw_steps = payload.steps or []
        row.steps_json = json.dumps(_normalize_steps(raw_steps), ensure_ascii=False)
    data.pop("steps", None)
    if "version" in data and data["version"] is not None:
        row.version = str(data.pop("version")).strip()[:32] or "1.0"
    for key, value in data.items():
        if value is None:
            continue
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    now = utc_now()
    row.updated_at = now
    db.flush()
    steps_count = len(loads_json(row.steps_json, []))
    _audit(
        db,
        user,
        request,
        "DR_RUNBOOK_UPDATED",
        row.code,
        f"更新 Runbook《{row.name}》模式={row.mode}，共 {steps_count} 个步骤",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_runbook(row)}


@router.delete("/runbooks/{runbook_id}")
def delete_runbook(
    runbook_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_runbook_or_404(db, runbook_id)
    if db.query(DrDrillExecution).filter(DrDrillExecution.runbook_id == row.id).first() is not None:
        raise HTTPException(status_code=409, detail="该 Runbook 已被演练执行引用，禁止删除")
    code = row.code
    name = row.name
    db.delete(row)
    db.flush()
    _audit(db, user, request, "DR_RUNBOOK_DELETED", code, f"删除 Runbook《{name}》")
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Drill executions: create / read
# ---------------------------------------------------------------------------


@router.get("/executions")
@router.get("/drills", include_in_schema=False)
def list_executions(
    status_filter: Optional[str] = Query(None, alias="status", max_length=24),
    target_id: Optional[int] = Query(None, ge=1),
    runbook_id: Optional[int] = Query(None, ge=1),
    archived: Optional[bool] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = db.query(DrDrillExecution)
    if status_filter:
        key = status_filter.strip().lower()
        if key not in EXECUTION_STATUSES:
            raise HTTPException(status_code=400, detail="演练状态过滤值非法")
        query = query.filter(DrDrillExecution.status == key)
    if target_id is not None:
        query = query.filter(DrDrillExecution.target_id == target_id)
    if runbook_id is not None:
        query = query.filter(DrDrillExecution.runbook_id == runbook_id)
    if archived is not None:
        query = query.filter(DrDrillExecution.archived == archived)
    rows = query.order_by(DrDrillExecution.id.desc()).limit(limit).all()
    return {"items": [serialize_execution(r) for r in rows], "total": len(rows)}


@router.post("/executions", status_code=status.HTTP_201_CREATED)
@router.post("/drills", status_code=status.HTTP_201_CREATED, include_in_schema=False)
def create_execution(
    payload: ExecutionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    target = _get_target_or_404(db, payload.target_id)
    runbook = _get_runbook_or_404(db, payload.runbook_id)
    if runbook.target_id is not None and runbook.target_id != target.id:
        raise HTTPException(status_code=409, detail="所选 Runbook 未绑定该灾备目标")
    if payload.code is None or not payload.code.strip():
        code = _generate_code(db, DrDrillExecution, "DRE", date_stamp=True)
    else:
        code = _resolve_code(db, DrDrillExecution, payload.code, "DRE")
    mode = _normalize_execution_mode(payload.mode)
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    snapshot_steps: list[dict[str, Any]] = loads_json(runbook.steps_json, [])
    runbook_snapshot = {
        "id": runbook.id,
        "code": runbook.code,
        "name": runbook.name,
        "version": runbook.version or "",
        "mode": runbook.mode,
        "steps": snapshot_steps,
    }
    faults = [
        _build_fault(index, fault, username=str(user.username), now_iso=now_iso)
        for index, fault in enumerate(payload.fault_injections, start=1)
    ]
    name = payload.name.strip()[:200] or f"{target.application} 灾备演练 {now:%Y-%m-%d}"
    row = DrDrillExecution(
        code=code,
        name=name,
        target_id=target.id,
        runbook_id=runbook.id,
        mode=mode,
        status="planned",
        target_code_snapshot=target.code,
        application_snapshot=target.application,
        application_name_snapshot=target.application_name or "",
        system_tier_snapshot=target.system_tier,
        target_rto_seconds=float(target.rto_seconds),
        target_rpo_seconds=float(target.rpo_seconds),
        runbook_snapshot_json=json.dumps(runbook_snapshot, ensure_ascii=False),
        step_logs_json=json.dumps(initial_step_logs(snapshot_steps), ensure_ascii=False),
        fault_injections_json=json.dumps(faults, ensure_ascii=False),
        check_results_json="[]",
        notes=(payload.notes or "").strip(),
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_CREATED",
        row.code,
        (
            f"发起灾备演练计划：目标={target.application}（等级 {target.system_tier}），"
            f"Runbook={runbook.code}/{runbook.version}，模式={mode}，"
            f"RTO目标={row.target_rto_seconds}s，RPO目标={row.target_rpo_seconds}s"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.get("/executions/{execution_id}")
@router.get("/drills/{execution_id}", include_in_schema=False)
def get_execution(
    execution_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return {"item": serialize_execution(_get_execution_or_404(db, execution_id))}


@router.get("/executions/{execution_id}/report")
@router.get("/drills/{execution_id}/report", include_in_schema=False)
def get_execution_report(
    execution_id: int,
    request: Request,
    ticket: Optional[str] = Query(None, max_length=512),
    db: Session = Depends(get_db),
):
    resolve_download_user(request, ticket, db, allowed_roles=VALID_ROLES)
    row = _get_execution_or_404(db, execution_id)
    return {"item": build_execution_evidence(row)}


# ---------------------------------------------------------------------------
# Drill workflow: start / steps / faults / switch / verify / rollback / abort
# ---------------------------------------------------------------------------


@router.post("/executions/{execution_id}/start")
@router.post("/drills/{execution_id}/start", include_in_schema=False)
def start_execution(
    execution_id: int,
    request: Request,
    payload: Optional[ActionNote] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    _transition_or_409(row, "running", "开始演练")
    now = utc_now()
    row.status = "running"
    row.started_by = user.username
    row.started_at = now
    row.updated_at = now
    if payload is not None and payload.note.strip():
        row.notes = (row.notes + "\n" + payload.note.strip()).strip()[-8000:]
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STARTED",
        row.code,
        f"演练开始：{row.application_snapshot}（等级 {row.system_tier_snapshot}），planned → running",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/steps/{step_index}/advance")
@router.post("/drills/{execution_id}/steps/{step_index}/advance", include_in_schema=False)
def advance_step(
    execution_id: int,
    request: Request,
    step_index: int = Path(..., ge=1),
    payload: Optional[StepAdvanceIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status != "running":
        raise HTTPException(
            status_code=409, detail=f"当前状态 {row.status} 不可推进步骤（仅 running 可推进）"
        )
    body = payload or StepAdvanceIn.model_construct()
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    if step_index < 1 or step_index > len(steps):
        raise HTTPException(status_code=404, detail=f"演练步骤 {step_index} 不存在")
    step = steps[step_index - 1]
    if step.get("status") == "passed":
        raise HTTPException(status_code=409, detail=f"步骤 {step_index} 已通过，不可重复执行")
    next_unfinished = next(
        (idx for idx, item in enumerate(steps, start=1) if item.get("status") != "passed"), None
    )
    if next_unfinished != step_index:
        raise HTTPException(
            status_code=409, detail=f"须按顺序推进步骤，请先执行步骤 {next_unfinished}"
        )
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    note = body.note.strip()[:2000]
    actual_seconds = _finite(body.actual_seconds, "步骤实际耗时")
    hook = str(step.get("auto_check_hook") or "")
    tentative_status = "passed" if body.passed else "failed"
    trial_step = {**step, "status": tentative_status}
    trial_steps = list(steps)
    trial_steps[step_index - 1] = trial_step
    check_result: Optional[dict[str, Any]] = None
    if hook:
        check_result = evaluate_hook(
            hook,
            _hook_context(row, steps=trial_steps, manual_confirmed=body.passed, checked_at=now_iso),
        )
        check_result["checked_by"] = user.username
        check_result["step_no"] = step_index
        if body.passed and check_result["status"] == "failed":
            tentative_status = "failed"
    attempts: list[dict[str, Any]] = list(step.get("attempts") or [])
    attempt = {
        "attempt": len(attempts) + 1,
        "executed_by": user.username,
        "executed_role": user.role,
        "passed": tentative_status == "passed",
        "note": note,
        "actual_seconds": actual_seconds,
        "recorded_at": now_iso,
        "check_result": check_result,
    }
    updated = {
        **step,
        "status": tentative_status,
        "executed_by": user.username,
        "executed_role": user.role,
        "started_at": step.get("started_at") or now_iso,
        "finished_at": now_iso,
        "duration_seconds": actual_seconds,
        "note": note,
        "check_result": check_result if check_result is not None else step.get("check_result"),
        "attempts": [*attempts, attempt],
    }
    steps[step_index - 1] = updated
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    hook_detail = f"，自动检查={check_result['status']}" if check_result is not None else ""
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STEP_ADVANCED",
        row.code,
        (
            f"步骤 {step_index}《{updated['name']}》推进结果={tentative_status}，"
            f"执行人={user.username}（角色 {user.role}，要求 {updated.get('executor_role') or '-'}）"
            f"{hook_detail}，实际耗时={actual_seconds}s，备注={note}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "step": updated, "check": check_result}


@router.post("/executions/{execution_id}/steps/{step_index}/check")
@router.post("/drills/{execution_id}/steps/{step_index}/check", include_in_schema=False)
def check_step(
    execution_id: int,
    request: Request,
    step_index: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可执行步骤自动校验（需 running / switched / verifying）",
        )
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    if step_index < 1 or step_index > len(steps):
        raise HTTPException(status_code=404, detail=f"演练步骤 {step_index} 不存在")
    step = steps[step_index - 1]
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    hook = str(step.get("auto_check_hook") or "")
    result = evaluate_hook(
        hook,
        _hook_context(
            row,
            steps=steps,
            manual_confirmed=(step.get("status") == "passed"),
            checked_at=now_iso,
        ),
    )
    result["checked_by"] = user.username
    result["step_no"] = step_index
    updated = {**step, "check_result": result}
    steps[step_index - 1] = updated
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_STEP_CHECKED",
        row.code,
        f"步骤 {step_index} 自动校验 hook={hook or '-'}，结果={result['status']}：{result['detail']}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "step": updated, "check": result}


@router.post("/executions/{execution_id}/faults", status_code=status.HTTP_201_CREATED)
@router.post("/drills/{execution_id}/faults", status_code=status.HTTP_201_CREATED, include_in_schema=False)
def inject_fault(
    execution_id: int,
    payload: FaultInjectionIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可注入故障（需 running / switched / verifying）",
        )
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    next_id = max([int(item.get("id") or 0) for item in faults] + [0]) + 1
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    record = _build_fault(next_id, payload, username=str(user.username), now_iso=now_iso)
    faults.append(record)
    row.fault_injections_json = json.dumps(faults, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_FAULT_INJECTED",
        row.code,
        (
            f"注入故障 #{next_id}：type={record['fault_type']}，component={record['component'] or '-'}，"
            f"description={record['description']}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "fault": record}


@router.post("/executions/{execution_id}/faults/{fault_id}/recover")
@router.post("/drills/{execution_id}/faults/{fault_id}/recover", include_in_schema=False)
def recover_fault(
    execution_id: int,
    request: Request,
    fault_id: int = Path(..., ge=1),
    payload: Optional[FaultRecoverIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"running", "switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可恢复故障（需 running / switched / verifying）",
        )
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    target_index = next(
        (idx for idx, item in enumerate(faults) if int(item.get("id") or 0) == fault_id), None
    )
    if target_index is None:
        raise HTTPException(status_code=404, detail="故障注入记录不存在")
    fault = faults[target_index]
    if fault.get("status") == "recovered":
        raise HTTPException(status_code=409, detail="该故障注入记录已恢复")
    now = utc_now()
    fault = {
        **fault,
        "status": "recovered",
        "recovered_at": utc_iso_z(now),
        "recovered_by": user.username,
        "recovery_note": (payload.note.strip() if payload is not None else "")[:2000],
    }
    faults[target_index] = fault
    row.fault_injections_json = json.dumps(faults, ensure_ascii=False)
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_FAULT_RECOVERED",
        row.code,
        f"恢复故障 #{fault_id}：type={fault['fault_type']}，note={fault['recovery_note']}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "fault": fault}


@router.post("/executions/{execution_id}/switch")
@router.post("/drills/{execution_id}/switch", include_in_schema=False)
def switch_execution(
    execution_id: int,
    request: Request,
    payload: Optional[SwitchIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    _transition_or_409(row, "switched", "执行切换")
    body = payload or SwitchIn.model_construct()
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    unfinished = [item for item in steps if item.get("status") != "passed"]
    if unfinished:
        first = unfinished[0]
        raise HTTPException(
            status_code=409,
            detail=(
                f"仍有 {len(unfinished)} 个 Runbook 步骤未通过（首个：步骤 {first.get('step_no', '?')} "
                f"《{first.get('name', '')}》状态 {first.get('status', 'pending')}），无法切换"
            ),
        )
    now = utc_now()
    if body.actual_rto_seconds is not None:
        actual_rto = _finite(body.actual_rto_seconds, "实际 RTO")
    else:
        started = row.started_at or row.created_at or now
        actual_rto = round(max(0.0, (now - started).total_seconds()), 3)
    assert actual_rto is not None
    actual_rpo = (
        _finite(body.actual_rpo_seconds, "实际 RPO")
        if body.actual_rpo_seconds is not None
        else row.actual_rpo_seconds
    )
    evaluation = evaluate_rto_rpo(
        actual_rto, actual_rpo, row.target_rto_seconds, row.target_rpo_seconds
    )
    row.actual_rto_seconds = actual_rto
    row.actual_rpo_seconds = actual_rpo
    row.rto_met = evaluation["rto_met"]
    row.rpo_met = evaluation["rpo_met"]
    row.overall_passed = None
    row.switched_at = now
    row.status = "switched"
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_SWITCHED",
        row.code,
        (
            f"演练切流完成 running → switched：actual_rto={actual_rto}s/target={row.target_rto_seconds}s，"
            f"actual_rpo={actual_rpo}s/target={row.target_rpo_seconds}s，备注={body.note.strip()}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/verify")
@router.post("/drills/{execution_id}/verify", include_in_schema=False)
def verify_execution(
    execution_id: int,
    request: Request,
    payload: Optional[VerifyIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"switched", "verifying"}:
        raise HTTPException(
            status_code=409, detail=f"当前状态 {row.status} 不可执行校验（需 switched 或 verifying）"
        )
    body = payload or VerifyIn.model_construct()
    now = utc_now()
    now_iso = utc_iso_z(now)
    assert now_iso is not None
    if body.actual_rto_seconds is not None:
        row.actual_rto_seconds = _finite(body.actual_rto_seconds, "实际 RTO")
    if body.actual_rpo_seconds is not None:
        row.actual_rpo_seconds = _finite(body.actual_rpo_seconds, "实际 RPO")
    if row.status == "switched":
        _transition_or_409(row, "verifying", "进入校验")
        row.status = "verifying"
        row.verifying_at = now
    steps: list[dict[str, Any]] = loads_json(row.step_logs_json, [])
    faults: list[dict[str, Any]] = loads_json(row.fault_injections_json, [])
    evaluation = evaluate_rto_rpo(
        row.actual_rto_seconds, row.actual_rpo_seconds, row.target_rto_seconds, row.target_rpo_seconds
    )
    row.rto_met = evaluation["rto_met"]
    row.rpo_met = evaluation["rpo_met"]
    blockers: list[str] = []
    for item in steps:
        if item.get("status") != "passed":
            blockers.append(f"步骤 {item.get('step_no', '?')} 未通过（当前 {item.get('status', 'pending')}）")
    for fault in faults:
        if fault.get("status") != "recovered":
            blockers.append(f"故障注入 #{fault.get('id', '?')}（{fault.get('fault_type', '')}）尚未恢复")
    if row.actual_rto_seconds is None:
        blockers.append("缺少实际 RTO 测量值 actual_rto_seconds")
    if row.actual_rpo_seconds is None:
        blockers.append("缺少实际 RPO 测量值 actual_rpo_seconds")
    checks: list[dict[str, Any]] = []
    for index, item in enumerate(steps):
        hook = str(item.get("auto_check_hook") or "")
        if not hook:
            continue
        result = evaluate_hook(
            hook,
            _hook_context(
                row,
                steps=steps,
                manual_confirmed=(item.get("status") == "passed"),
                checked_at=now_iso,
            ),
        )
        result["checked_by"] = user.username
        result["step_no"] = item.get("step_no", index + 1)
        checks.append(result)
        steps[index] = {**item, "check_result": result}
    checks_passed = all(check.get("status") == "passed" for check in checks) if checks else True
    hard_gates_passed = not blockers
    overall: Optional[bool] = None
    if hard_gates_passed:
        overall = bool(evaluation["metrics_met"] and checks_passed)
    run_record = {
        "checked_at": now_iso,
        "checked_by": user.username,
        "hard_gates_passed": hard_gates_passed,
        "blockers": blockers,
        "checks": checks,
        "checks_passed": checks_passed,
        "rto_met": evaluation["rto_met"],
        "rpo_met": evaluation["rpo_met"],
        "metrics_met": evaluation["metrics_met"],
        "overall_passed": overall,
        "note": body.note.strip(),
    }
    history: list[dict[str, Any]] = loads_json(row.check_results_json, [])
    history.append(run_record)
    row.check_results_json = json.dumps(history, ensure_ascii=False)
    row.step_logs_json = json.dumps(steps, ensure_ascii=False)
    row.updated_at = now

    if not hard_gates_passed:
        row.status = "verifying"
        row.overall_passed = None
        if row.verifying_at is None:
            row.verifying_at = now
        db.flush()
        _audit(
            db,
            user,
            request,
            "DR_DRILL_VERIFY_BLOCKED",
            row.code,
            f"演练校验未完成（保持 verifying）：{'；'.join(blockers)}",
            status="failed",
        )
        db.commit()
        db.refresh(row)
        return {
            "item": serialize_execution(row),
            "verification": run_record,
            "completed": False,
        }

    _transition_or_409(row, "completed", "完成校验")
    row.status = "completed"
    row.overall_passed = overall
    row.finished_at = now
    row.conclusion = "passed" if overall else "failed"
    row.conclusion_note = body.note.strip() or (
        f"RTO 实测 {row.actual_rto_seconds}s / 目标 {row.target_rto_seconds}s；"
        f"RPO 实测 {row.actual_rpo_seconds}s / 目标 {row.target_rpo_seconds}s；"
        f"自动检查{'全部通过' if checks_passed else '存在未通过或未配置项'}"
    )[:4000]
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_COMPLETED",
        row.code,
        (
            f"演练校验完成 verifying → completed：overall_passed={overall}，conclusion={row.conclusion}，"
            f"actual_rto={row.actual_rto_seconds}s/target={row.target_rto_seconds}s（met={row.rto_met}），"
            f"actual_rpo={row.actual_rpo_seconds}s/target={row.target_rpo_seconds}s（met={row.rpo_met}），"
            f"checks_passed={checks_passed}，备注={body.note.strip()}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "verification": run_record, "completed": True}


@router.post("/executions/{execution_id}/rollback")
@router.post("/drills/{execution_id}/rollback", include_in_schema=False)
def rollback_execution(
    execution_id: int,
    request: Request,
    payload: Optional[RollbackIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in {"switched", "verifying"}:
        raise HTTPException(
            status_code=409,
            detail=f"当前状态 {row.status} 不可一键回切（仅 switched / verifying 可回切）",
        )
    _transition_or_409(row, "rolled_back", "一键回切")
    body = payload or RollbackIn.model_construct()
    reason = body.reason.strip()
    now = utc_now()
    row.status = "rolled_back"
    row.overall_passed = False
    row.conclusion = "rolled_back"
    row.conclusion_note = reason[:4000] or "已执行一键回切"
    row.finished_at = now
    row.updated_at = now
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ROLLBACK",
        row.code,
        f"一键回切完成 → rolled_back：{row.application_snapshot}，原因={reason}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/abort")
@router.post("/drills/{execution_id}/abort", include_in_schema=False)
def abort_execution(
    execution_id: int,
    request: Request,
    payload: Optional[AbortIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if not can_transition(row.status, "aborted"):
        raise HTTPException(
            status_code=409, detail=f"非法状态转换：中止演练不允许 {row.status} → aborted"
        )
    body = payload or AbortIn.model_construct()
    reason = body.reason.strip()
    now = utc_now()
    row.status = "aborted"
    row.overall_passed = None
    row.conclusion = "aborted"
    row.conclusion_note = reason[:4000] or "演练已中止"
    row.finished_at = now
    row.updated_at = now
    target = db.get(DrSystemTarget, row.target_id)
    if target is not None:
        refresh_target_last_drill(target, row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ABORTED",
        row.code,
        f"演练中止 → aborted：{row.application_snapshot}，原因={reason}",
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row)}


@router.post("/executions/{execution_id}/archive")
@router.post("/drills/{execution_id}/archive", include_in_schema=False)
def archive_execution(
    execution_id: int,
    request: Request,
    payload: Optional[ArchiveIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_execution_or_404(db, execution_id)
    if row.status not in TERMINAL_STATUSES:
        raise HTTPException(
            status_code=409, detail=f"演练尚未结束（当前 {row.status}），无法归档结论"
        )
    if row.archived:
        return {"item": serialize_execution(row), "archived": True, "already_archived": True}
    body = payload or ArchiveIn.model_construct()
    summary = body.summary.strip()[:8000]
    now = utc_now()
    row.archived = True
    row.archived_at = now
    row.archived_by = user.username
    if summary:
        row.archive_summary = summary
    elif not row.archive_summary:
        row.archive_summary = (row.conclusion_note or row.conclusion or row.status)[:8000]
    row.updated_at = now
    db.flush()
    _audit(
        db,
        user,
        request,
        "DR_DRILL_ARCHIVED",
        row.code,
        (
            f"归档演练结论：{row.code} status={row.status}，conclusion={row.conclusion}，"
            f"overall_passed={row.overall_passed}，"
            f"RTO={row.actual_rto_seconds}/{row.target_rto_seconds}s，"
            f"RPO={row.actual_rpo_seconds}/{row.target_rpo_seconds}s，摘要={summary}"
        ),
    )
    db.commit()
    db.refresh(row)
    return {"item": serialize_execution(row), "archived": True, "already_archived": False}


# ---------------------------------------------------------------------------
# Compliance evidence view (read-only projection of the pure collector)
# ---------------------------------------------------------------------------


@router.get("/compliance")
def compliance_evidence(
    start: Optional[str] = Query(None, max_length=64),
    end: Optional[str] = Query(None, max_length=64),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    end_dt = _parse_time(end, "end") or utc_now()
    start_dt = _parse_time(start, "start") or (end_dt - timedelta(days=30))
    if start_dt > end_dt:
        raise HTTPException(status_code=400, detail="start 必须早于或等于 end")
    items = collect_dr_bcm_compliance(db, start_dt, end_dt)
    return {
        "items": items,
        "total": len(items),
        "range": {"start": utc_iso_z(start_dt), "end": utc_iso_z(end_dt)},
    }
