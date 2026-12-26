"""Strict workflow request/response DTOs.

Request models forbid unknown fields and reject implicit primitive coercions.
Response models are explicit allow-lists so ORM internals and unexpected
columns can never leak through the API.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal, Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    StrictStr,
    field_serializer,
    field_validator,
    model_validator,
)

from backend.core.time_utils import utc_iso_z

WORKFLOW_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"
STAGE_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"
BUSINESS_TYPE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"
ALLOWED_STAGE_ROLES = frozenset({"operator", "admin", "sys_admin"})

JsonObject = dict[str, JsonValue]


class WorkflowStageSpec(BaseModel):
    """Versioned stage template stored inside ``workflow_definitions.stages_json``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    stage_key: StrictStr = Field(
        ..., min_length=1, max_length=64, pattern=STAGE_KEY_PATTERN,
        validation_alias=AliasChoices("stage_key", "key"),
    )
    name: StrictStr = Field(..., min_length=1, max_length=200)
    approval_mode: Literal["all", "any"] = "all"
    required_roles: list[StrictStr] = Field(default_factory=list, max_length=20)
    required_count: Optional[StrictInt] = Field(default=None, ge=1, le=100)
    due_minutes: Optional[StrictInt] = Field(
        default=None, ge=1, le=525600,
        validation_alias=AliasChoices("due_minutes", "timeout_minutes"),
    )
    escalation_target: Optional[StrictStr] = Field(default=None, min_length=1, max_length=128)

    @field_validator("required_roles")
    @classmethod
    def _normalize_roles(cls, value: list[str]) -> list[str]:
        roles: list[str] = []
        for raw in value:
            role = raw.strip().lower()
            if role not in ALLOWED_STAGE_ROLES:
                raise ValueError(f"unsupported required role: {role}")
            if role not in roles:
                roles.append(role)
        return roles

    @model_validator(mode="after")
    def _normalize_counts(self) -> WorkflowStageSpec:
        if self.approval_mode == "any":
            # Any-mode completes on the first valid approval regardless of any
            # submitted count; storing 1 keeps persisted state unambiguous.
            self.required_count = 1
        elif self.required_count is None:
            self.required_count = 1
        return self


class WorkflowDefinitionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    key: StrictStr = Field(..., min_length=1, max_length=128, pattern=WORKFLOW_KEY_PATTERN)
    version: StrictInt = Field(..., ge=1, le=1_000_000)
    name: StrictStr = Field(..., min_length=1, max_length=200)
    description: StrictStr = Field("", max_length=4000)
    stages: list[WorkflowStageSpec] = Field(..., min_length=1, max_length=50)

    @field_validator("stages")
    @classmethod
    def _unique_stage_keys(cls, value: list[WorkflowStageSpec]) -> list[WorkflowStageSpec]:
        keys = [stage.stage_key for stage in value]
        if len(keys) != len(set(keys)):
            raise ValueError("stage_key must be unique within a workflow definition")
        return value


class WorkflowInstanceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    definition_key: StrictStr = Field(
        ..., min_length=1, max_length=128, pattern=WORKFLOW_KEY_PATTERN,
        validation_alias=AliasChoices("definition_key", "workflow_key"),
    )
    business_type: StrictStr = Field(..., min_length=1, max_length=64, pattern=BUSINESS_TYPE_PATTERN)
    business_id: StrictStr | StrictInt
    title: StrictStr = Field("", max_length=240)
    context: JsonObject = Field(default_factory=dict)
    idempotency_key: Optional[StrictStr] = Field(default=None, min_length=1, max_length=160)

    @field_validator("business_id")
    @classmethod
    def _business_id_bounds(cls, value: str | int) -> str | int:
        if isinstance(value, int):
            if value < 1:
                raise ValueError("business_id must be positive")
            return value
        normalized = value.strip()
        if not normalized or len(normalized) > 128:
            raise ValueError("business_id must contain 1..128 characters")
        return normalized


class WorkflowDecisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["approve", "reject"]
    comment: StrictStr = Field("", max_length=2000)
    evidence: JsonObject = Field(default_factory=dict)


class _DelegationFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    delegator: Optional[StrictStr] = Field(default=None, min_length=1, max_length=64)
    delegate: StrictStr = Field(..., min_length=1, max_length=64)
    starts_at: datetime
    ends_at: datetime
    enabled: StrictBool = True
    reason: StrictStr = Field("", max_length=2000)

    @model_validator(mode="after")
    def _window(self) -> Any:
        if self.starts_at.tzinfo is not None:
            self.starts_at = self.starts_at.astimezone(UTC).replace(tzinfo=None)
        if self.ends_at.tzinfo is not None:
            self.ends_at = self.ends_at.astimezone(UTC).replace(tzinfo=None)
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be later than starts_at")
        return self


class WorkflowDelegationCreate(_DelegationFields):
    workflow_key: Optional[StrictStr] = Field(
        default=None, min_length=1, max_length=128, pattern=WORKFLOW_KEY_PATTERN
    )


class WorkflowInstanceDelegationCreate(_DelegationFields):
    """Delegation initiated from an instance; scope is fixed to its definition key."""


class WorkflowResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    @field_serializer("*", when_used="json", check_fields=False)
    def _serialize_datetime(self, value: Any) -> Any:
        if isinstance(value, datetime):
            return utc_iso_z(value.replace(tzinfo=None))
        return value


class WorkflowDefinitionOut(WorkflowResponse):
    id: int
    key: str
    version: int
    name: str
    description: str
    stages: list[WorkflowStageSpec]
    status: Literal["active", "retired"]
    created_by: str
    created_at: datetime


class WorkflowDefinitionItemOut(WorkflowResponse):
    item: WorkflowDefinitionOut


class WorkflowDefinitionListOut(WorkflowResponse):
    items: list[WorkflowDefinitionOut]
    total: int


class WorkflowStageOut(WorkflowResponse):
    id: int
    instance_id: int
    stage_key: str
    name: str
    position: int
    approval_mode: Literal["all", "any"]
    required_roles: list[str]
    status: Literal["pending", "active", "approved", "rejected", "skipped", "timed_out"]
    required_count: int
    decided_count: int
    due_at: Optional[datetime]
    escalated_at: Optional[datetime]
    escalation_target: Optional[str]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class WorkflowDecisionOut(WorkflowResponse):
    id: int
    instance_id: int
    stage_id: int
    reviewer: str
    acted_as: Optional[str]
    decision: Literal["approve", "reject"]
    comment: str
    evidence: JsonObject
    correlation_id: str
    created_at: datetime


class WorkflowEventOut(WorkflowResponse):
    id: int
    instance_id: int
    stage_id: Optional[int]
    event_type: str
    payload: JsonObject
    correlation_id: str
    created_at: datetime


class WorkflowInstanceSummaryOut(WorkflowResponse):
    id: int
    instance_no: str
    definition_id: int
    definition_key: str
    definition_version: int
    business_type: str
    business_id: str
    title: str
    status: Literal["running", "approved", "rejected", "timed_out", "cancelled"]
    outcome: Literal["pending", "approved", "rejected", "unknown"]
    current_stage: Optional[str]
    context: JsonObject
    correlation_id: str
    idempotency_key: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]


class WorkflowInstanceOut(WorkflowInstanceSummaryOut):
    stages: list[WorkflowStageOut]
    decisions: list[WorkflowDecisionOut]
    events: list[WorkflowEventOut]


class WorkflowInstanceItemOut(WorkflowResponse):
    item: WorkflowInstanceOut


class WorkflowInstanceListOut(WorkflowResponse):
    items: list[WorkflowInstanceSummaryOut]
    total: int


class WorkflowDecisionResultOut(WorkflowResponse):
    item: WorkflowDecisionOut
    instance: WorkflowInstanceOut


class WorkflowDelegationOut(WorkflowResponse):
    id: int
    delegator: str
    delegate: str
    workflow_key: Optional[str]
    starts_at: datetime
    ends_at: datetime
    enabled: bool
    active: bool
    reason: str
    created_by: str
    created_at: datetime
    updated_at: datetime


class WorkflowDelegationItemOut(WorkflowResponse):
    item: WorkflowDelegationOut


class WorkflowDelegationListOut(WorkflowResponse):
    items: list[WorkflowDelegationOut]
    total: int


def load_json_object(raw: str) -> JsonObject:
    """Decode persisted JSON, rejecting non-object/corrupt values fail-closed."""
    value = json.loads(raw or "{}")
    if not isinstance(value, dict):
        raise ValueError("persisted workflow JSON must be an object")
    return value


def load_json_list(raw: str) -> list[Any]:
    value = json.loads(raw or "[]")
    if not isinstance(value, list):
        raise ValueError("persisted workflow JSON must be a list")
    return value


def definition_out(row: Any) -> WorkflowDefinitionOut:
    return WorkflowDefinitionOut(
        id=row.id,
        key=row.key,
        version=row.version,
        name=row.name,
        description=row.description,
        stages=[WorkflowStageSpec.model_validate(item) for item in load_json_list(row.stages_json)],
        status=row.status,
        created_by=row.created_by,
        created_at=row.created_at,
    )


def stage_out(row: Any) -> WorkflowStageOut:
    return WorkflowStageOut(
        id=row.id,
        instance_id=row.instance_id,
        stage_key=row.stage_key,
        name=row.name,
        position=row.position,
        approval_mode=row.approval_mode,
        required_roles=list(load_json_list(row.required_roles_json)),
        status=row.status,
        required_count=row.required_count,
        decided_count=row.decided_count,
        due_at=row.due_at,
        escalated_at=row.escalated_at,
        escalation_target=row.escalation_target,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def decision_out(row: Any) -> WorkflowDecisionOut:
    return WorkflowDecisionOut(
        id=row.id,
        instance_id=row.instance_id,
        stage_id=row.stage_id,
        reviewer=row.reviewer,
        acted_as=row.acted_as,
        decision=row.decision,
        comment=row.comment,
        evidence=load_json_object(row.evidence_json),
        correlation_id=row.correlation_id,
        created_at=row.created_at,
    )


def event_out(row: Any) -> WorkflowEventOut:
    return WorkflowEventOut(
        id=row.id,
        instance_id=row.instance_id,
        stage_id=row.stage_id,
        event_type=row.event_type,
        payload=load_json_object(row.payload_json),
        correlation_id=row.correlation_id,
        created_at=row.created_at,
    )


def instance_summary_out(row: Any) -> WorkflowInstanceSummaryOut:
    return WorkflowInstanceSummaryOut(
        id=row.id,
        instance_no=row.instance_no,
        definition_id=row.definition_id,
        definition_key=row.definition_key,
        definition_version=row.definition_version,
        business_type=row.business_type,
        business_id=str(row.business_id),
        title=row.title,
        status=row.status,
        outcome=row.outcome,
        current_stage=row.current_stage,
        context=load_json_object(row.context_json),
        correlation_id=row.correlation_id,
        idempotency_key=row.idempotency_key,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
        completed_at=row.completed_at,
    )


def instance_out(
    row: Any,
    stages: list[Any],
    decisions: list[Any],
    events: list[Any],
) -> WorkflowInstanceOut:
    summary = instance_summary_out(row)
    return WorkflowInstanceOut(
        **summary.model_dump(),
        stages=[stage_out(item) for item in stages],
        decisions=[decision_out(item) for item in decisions],
        events=[event_out(item) for item in events],
    )


def delegation_out(row: Any, *, now: datetime) -> WorkflowDelegationOut:
    active = bool(row.enabled) and row.starts_at <= now < row.ends_at
    return WorkflowDelegationOut(
        id=row.id,
        delegator=row.delegator,
        delegate=row.delegate,
        workflow_key=row.workflow_key,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        enabled=bool(row.enabled),
        active=active,
        reason=row.reason,
        created_by=row.created_by,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
