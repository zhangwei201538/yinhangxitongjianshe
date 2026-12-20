"""Strict request schemas and payload normalization helpers for the DR/BCM router."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from backend.dr_bcm.routes.common import _require_text

# ---------------------------------------------------------------------------
# Request schemas (strict: unknown fields are rejected)
# ---------------------------------------------------------------------------


class _StrictRequest(BaseModel):
    __module__ = "backend.dr_bcm.router"
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class TargetCreate(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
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
    __module__ = "backend.dr_bcm.router"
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
    __module__ = "backend.dr_bcm.router"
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
    __module__ = "backend.dr_bcm.router"
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=160)
    target_id: Optional[int] = Field(None, ge=1)
    mode: str = Field("switchover", max_length=24)
    version: str = Field("1.0", max_length=32)
    description: str = Field("", max_length=4000)
    steps: list[RunbookStepIn] = Field(default_factory=list, max_length=100)


class RunbookUpdate(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    target_id: Optional[int] = Field(None, ge=1)
    mode: Optional[str] = Field(None, max_length=24)
    version: Optional[str] = Field(None, max_length=32)
    description: Optional[str] = Field(None, max_length=4000)
    steps: Optional[list[RunbookStepIn]] = Field(None, max_length=100)


class FaultInjectionIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    fault_type: str = Field(
        ..., min_length=1, max_length=64, validation_alias=AliasChoices("fault_type", "kind", "type")
    )
    component: str = Field(
        "", max_length=128, validation_alias=AliasChoices("component", "target", "target_component")
    )
    description: str = Field("", max_length=1000, validation_alias=AliasChoices("description", "note"))


class ExecutionCreate(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    code: Optional[str] = Field(None, min_length=1, max_length=64)
    name: str = Field("", max_length=200)
    target_id: int = Field(..., ge=1)
    runbook_id: int = Field(..., ge=1)
    mode: str = Field("drill", max_length=24)
    notes: str = Field("", max_length=8000)
    fault_injections: list[FaultInjectionIn] = Field(default_factory=list, max_length=100)


class ActionNote(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    note: str = Field("", max_length=4000)


class StepAdvanceIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    passed: bool = True
    note: str = Field("", max_length=2000)
    actual_seconds: Optional[float] = Field(
        None,
        ge=0,
        le=31536000,
        validation_alias=AliasChoices("actual_seconds", "duration_seconds"),
    )


class FaultRecoverIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    note: str = Field("", max_length=2000, validation_alias=AliasChoices("note", "recovery_note"))


class SwitchIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    actual_rto_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    actual_rpo_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    note: str = Field("", max_length=4000)


class VerifyIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    actual_rto_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    actual_rpo_seconds: Optional[float] = Field(None, ge=0, le=31536000)
    note: str = Field("", max_length=4000)


class RollbackIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    reason: str = Field("", max_length=4000, validation_alias=AliasChoices("reason", "note"))


class AbortIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
    reason: str = Field("", max_length=4000, validation_alias=AliasChoices("reason", "note"))


class ArchiveIn(_StrictRequest):
    __module__ = "backend.dr_bcm.router"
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
