"""Versioned workflow ORM models (D-88 / v38).

The six tables in this module are the durable coordination state machine.  They
store orchestration metadata only: an approval never executes a release,
production command or other external side effect.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class WorkflowDefinition(Base):
    """One immutable published version of a workflow definition."""

    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("key", "version", name="uq_workflow_definitions_key_version"),
        Index("ix_workflow_definitions_key_status", "key", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class WorkflowInstance(Base):
    """Runtime state for a business object moving through a definition snapshot."""

    __tablename__ = "workflow_instances"
    __table_args__ = (
        UniqueConstraint("instance_no", name="uq_workflow_instances_instance_no"),
        UniqueConstraint("idempotency_key", name="uq_workflow_instances_idempotency_key"),
        Index("ix_workflow_instances_status_outcome", "status", "outcome"),
        Index("ix_workflow_instances_business", "business_type", "business_id"),
        Index("ix_workflow_instances_definition", "definition_key", "definition_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    instance_no: Mapped[str] = mapped_column(String(64), nullable=False)
    definition_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workflow_definitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    definition_key: Mapped[str] = mapped_column(String(128), nullable=False)
    definition_version: Mapped[int] = mapped_column(Integer, nullable=False)
    business_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    business_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running", index=True)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    current_stage: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    context_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class WorkflowInstanceStage(Base):
    """Expanded stage state.  At most one stage is active for a running instance."""

    __tablename__ = "workflow_instance_stages"
    __table_args__ = (
        UniqueConstraint("instance_id", "stage_key", name="uq_workflow_instance_stages_instance_stage"),
        Index("ix_workflow_instance_stages_instance_position", "instance_id", "position"),
        Index("ix_workflow_instance_stages_status_due", "status", "due_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    instance_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=False
    )
    stage_key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    approval_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    required_roles_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    required_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    decided_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    escalated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    escalation_target: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class WorkflowDecision(Base):
    """Append-only reviewer decision; one reviewer may decide a stage once."""

    __tablename__ = "workflow_decisions"
    __table_args__ = (
        UniqueConstraint("stage_id", "reviewer", name="uq_workflow_decisions_stage_reviewer"),
        UniqueConstraint("idempotency_key", name="uq_workflow_decisions_idempotency_key"),
        Index("ix_workflow_decisions_instance_id", "instance_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    instance_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=False
    )
    stage_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workflow_instance_stages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer: Mapped[str] = mapped_column(String(64), nullable=False)
    acted_as: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


class WorkflowDelegation(Base):
    """Time-bounded, workflow-scoped delegation of approval authority."""

    __tablename__ = "workflow_delegations"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="ck_workflow_delegations_time_window"),
        Index("ix_workflow_delegations_delegate_enabled", "delegate", "enabled"),
        Index("ix_workflow_delegations_delegator", "delegator"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    delegator: Mapped[str] = mapped_column(String(64), nullable=False)
    delegate: Mapped[str] = mapped_column(String(64), nullable=False)
    workflow_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class WorkflowEvent(Base):
    """Durable workflow state-transition audit trail, written in the same transaction."""

    __tablename__ = "workflow_events"
    __table_args__ = (
        Index("ix_workflow_events_instance_id", "instance_id", "id"),
        Index("ix_workflow_events_type", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    instance_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=False
    )
    stage_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("workflow_instance_stages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)
