"""Strict allow-listed request DTOs for the D-89 ITSM MVP.

Unknown fields are rejected.  In particular there is no generic status-patch DTO:
Problem transitions, workflow-gated publication/retirement and SLA escalation all
have dedicated commands handled by the domain/service layer.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from backend.itsm_hub import sla as sla_core

_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"
_REF_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$"
_EXEC_REF_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$"
_LONG_REF_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,190}$"
_DIGEST_PATTERN = r"^(?:sha256:)?[0-9a-fA-F]{64}$"
_EVIDENCE_SECRET_KEY_PARTS = (
    "password", "passwd", "secret", "token", "private_key", "privatekey",
    "api_key", "apikey", "authorization", "credential", "cookie",
    "command", "cmdline", "shell", "script",
)
_EVIDENCE_SECRET_VALUE_RE = re.compile(
    r"(?i)(?:password|passwd|secret|token|authorization)\s*[:=]|BEGIN [A-Z ]*PRIVATE KEY"
)


class StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)


def _validate_evidence(value: Optional[list[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
    if value is None:
        return None
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("evidence 必须是可序列化的 JSON 摘要") from exc
    if len(encoded.encode("utf-8")) > 8192:
        raise ValueError("evidence 摘要总长度不得超过 8192 字节")

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                lowered = str(key).lower()
                if any(part in lowered for part in _EVIDENCE_SECRET_KEY_PARTS):
                    raise ValueError(f"evidence 不允许包含命令或秘密字段: {key}")
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)
        elif isinstance(node, str) and _EVIDENCE_SECRET_VALUE_RE.search(node):
            raise ValueError("evidence 不允许包含明文秘密")

    _walk(value)
    return value


class ProblemCreate(StrictPayload):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field("", max_length=16000)
    severity: str = Field("P3", min_length=1, max_length=24)
    application_id: Optional[StrictInt] = Field(None, ge=1)
    service_id: Optional[StrictInt] = Field(None, ge=1)
    owner: str = Field("", max_length=64)
    assigned_to: str = Field("", max_length=64)
    root_cause: str = Field("", max_length=16000)
    workaround: str = Field("", max_length=16000)
    evidence: list[dict[str, Any]] = Field(
        default_factory=list,
        max_length=50,
        validation_alias=AliasChoices("evidence", "evidence_json"),
    )

    @field_validator("evidence")
    @classmethod
    def _evidence_allowlist(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        checked = _validate_evidence(value)
        return checked if checked is not None else []


class ProblemTransitionIn(StrictPayload):
    status: str = Field(
        ...,
        min_length=1,
        max_length=32,
        validation_alias=AliasChoices("status", "target_status", "to_status"),
    )
    root_cause: Optional[str] = Field(None, max_length=16000)
    workaround: Optional[str] = Field(None, max_length=16000)
    evidence: Optional[list[dict[str, Any]]] = Field(
        None,
        max_length=50,
        validation_alias=AliasChoices("evidence", "evidence_json"),
    )
    resolution_summary: Optional[str] = Field(None, max_length=16000)

    @field_validator("evidence")
    @classmethod
    def _evidence_allowlist(cls, value: Optional[list[dict[str, Any]]]) -> Optional[list[dict[str, Any]]]:
        return _validate_evidence(value)


class ProblemReopenIn(StrictPayload):
    reason: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        validation_alias=AliasChoices("reason", "reopen_reason"),
    )


class ProblemIncidentLinkIn(StrictPayload):
    incident_source: Literal["major_incident_report", "obs_incident", "external"]
    incident_id: Optional[StrictInt] = Field(None, ge=1)
    incident_ref: str = Field(..., min_length=1, max_length=191, pattern=_LONG_REF_PATTERN)
    evidence_digest: str = Field(..., pattern=_DIGEST_PATTERN)


class ChangeReferenceIn(StrictPayload):
    change_ref: Optional[str] = Field(None, pattern=_REF_PATTERN)
    execution_ref: Optional[str] = Field(None, pattern=_EXEC_REF_PATTERN)
    evidence_digest: Optional[str] = Field(None, pattern=_DIGEST_PATTERN)

    @model_validator(mode="after")
    def _validate_reference_bundle(self) -> ChangeReferenceIn:
        provided = self.model_fields_set
        if not provided:
            raise ValueError("至少提供 change_ref、execution_ref、evidence_digest 中一项")
        for name in provided:
            if getattr(self, name) is None:
                raise ValueError(f"{name} 不能显式设为 null")
        if "execution_ref" in provided and not self.evidence_digest:
            raise ValueError("提供 execution_ref 时必须同时提供 evidence_digest")
        return self


class KnownErrorCreate(StrictPayload):
    title: str = Field(..., min_length=1, max_length=240)
    symptom: str = Field("", max_length=16000)
    root_cause: str = Field("", max_length=16000)
    workaround: str = Field("", max_length=16000)
    problem_id: Optional[StrictInt] = Field(None, ge=1)


class KnowledgeCreate(StrictPayload):
    title: str = Field(..., min_length=1, max_length=240)
    summary: str = Field("", max_length=8000)
    content: str = Field(..., min_length=1, max_length=200000)
    category: str = Field("general", max_length=64)
    author: str = Field("", max_length=64)


class WorkflowSubmitIn(StrictPayload):
    now: Optional[datetime] = None


class RetireIn(StrictPayload):
    reason: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        validation_alias=AliasChoices("reason", "retire_reason"),
    )
    now: Optional[datetime] = None


class SlaCalendarCreate(StrictPayload):
    code: str = Field(..., min_length=1, max_length=64, pattern=_CODE_PATTERN)
    name: str = Field(..., min_length=1, max_length=160)
    timezone: str = Field(..., min_length=1, max_length=64)
    weekly_schedule: dict[str, list[list[str]]] = Field(
        ...,
        validation_alias=AliasChoices("weekly_schedule", "weekly_schedule_json"),
    )
    holidays: list[date] = Field(
        default_factory=list,
        max_length=500,
        validation_alias=AliasChoices("holidays", "holidays_json"),
    )
    enabled: StrictBool = True

    @model_validator(mode="after")
    def _validate_calendar(self) -> SlaCalendarCreate:
        try:
            sla_core.make_calendar_spec(self.timezone, self.weekly_schedule, self.holidays)
        except sla_core.SlaValidationError as exc:
            raise ValueError(str(exc)) from exc
        return self


class EscalationRuleIn(StrictPayload):
    at_percent: float = Field(..., gt=0, le=100)
    level: StrictInt = Field(..., ge=1, le=1000)
    notify_roles: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("notify_roles", mode="before")
    @classmethod
    def _roles_list(cls, value: Any) -> Any:
        if not isinstance(value, list):
            raise ValueError("notify_roles 必须是字符串数组")
        return value


class SlaPolicyCreate(StrictPayload):
    code: str = Field(..., min_length=1, max_length=64, pattern=_CODE_PATTERN)
    name: str = Field(..., min_length=1, max_length=160)
    description: str = Field("", max_length=4000)
    service_id: Optional[StrictInt] = Field(None, ge=1)
    severity: str = Field("P2", min_length=1, max_length=16)
    response_minutes: StrictInt = Field(..., ge=1, le=5_256_000)
    resolution_minutes: StrictInt = Field(..., ge=1, le=5_256_000)
    calendar_id: StrictInt = Field(..., ge=1)
    pause_statuses: list[str] = Field(
        default_factory=list,
        max_length=50,
        validation_alias=AliasChoices("pause_statuses", "pause_statuses_json"),
    )
    escalation_rules: list[EscalationRuleIn] = Field(
        default_factory=list,
        max_length=50,
        validation_alias=AliasChoices("escalation_rules", "escalation_rules_json"),
    )
    enabled: StrictBool = True

    @model_validator(mode="after")
    def _validate_policy(self) -> SlaPolicyCreate:
        if self.resolution_minutes < self.response_minutes:
            raise ValueError("resolution_minutes 不能小于 response_minutes")
        try:
            sla_core.parse_pause_statuses(self.pause_statuses)
            sla_core.parse_escalation_rules([rule.model_dump() for rule in self.escalation_rules])
        except sla_core.SlaValidationError as exc:
            raise ValueError(str(exc)) from exc
        return self


class SlaTrackerStartIn(StrictPayload):
    policy_id: StrictInt = Field(..., ge=1)
    subject_type: Literal["problem", "improvement", "knowledge"]
    subject_id: StrictInt = Field(..., ge=1)
    started_at: Optional[datetime] = None
    now: Optional[datetime] = None


class SlaPauseIn(StrictPayload):
    reason: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        validation_alias=AliasChoices("reason", "pause_reason"),
    )
    status: str = Field("paused", min_length=1, max_length=32)
    now: Optional[datetime] = None


class SlaResumeIn(StrictPayload):
    now: Optional[datetime] = None


class SlaEvaluateIn(StrictPayload):
    now: Optional[datetime] = None


class ImprovementActionCreate(StrictPayload):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field("", max_length=16000)
    source_type: Literal["post_review", "incident", "problem", "known_error"]
    source_ref: str = Field(..., min_length=1, max_length=191, pattern=_LONG_REF_PATTERN)
    problem_id: Optional[StrictInt] = Field(None, ge=1)
    owner: str = Field("", max_length=64)
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    status: Literal["open", "in_progress", "completed", "cancelled"] = "open"
    due_at: Optional[datetime] = None


class ImprovementActionPatch(StrictPayload):
    title: Optional[str] = Field(None, min_length=1, max_length=240)
    description: Optional[str] = Field(None, max_length=16000)
    owner: Optional[str] = Field(None, max_length=64)
    priority: Optional[Literal["low", "medium", "high", "critical"]] = None
    status: Optional[Literal["open", "in_progress", "completed", "cancelled"]] = None
    due_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _validate_patch(self) -> ImprovementActionPatch:
        provided = self.model_fields_set
        if not provided:
            raise ValueError("至少提供一个可修改字段")
        for name in ("title", "description", "owner", "priority", "status"):
            if name in provided and getattr(self, name) is None:
                raise ValueError(f"{name} 不能设为 null")
        return self


class ImprovementActionFromEvent(StrictPayload):
    source_type: Literal["post_review", "incident"]
    source_ref: str = Field(..., min_length=1, max_length=191, pattern=_LONG_REF_PATTERN)
    title: Optional[str] = Field(None, min_length=1, max_length=240)
    description: Optional[str] = Field(None, max_length=16000)
    owner: str = Field("", max_length=64)
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    due_at: Optional[datetime] = None


__all__ = [
    "ChangeReferenceIn",
    "EscalationRuleIn",
    "ImprovementActionCreate",
    "ImprovementActionFromEvent",
    "ImprovementActionPatch",
    "KnowledgeCreate",
    "KnownErrorCreate",
    "ProblemCreate",
    "ProblemIncidentLinkIn",
    "ProblemReopenIn",
    "ProblemTransitionIn",
    "RetireIn",
    "SlaCalendarCreate",
    "SlaEvaluateIn",
    "SlaPauseIn",
    "SlaPolicyCreate",
    "SlaResumeIn",
    "SlaTrackerStartIn",
    "WorkflowSubmitIn",
]
