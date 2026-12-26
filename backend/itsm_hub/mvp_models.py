"""ORM models for the D-89 ITSM MVP (migration v39).

These models are additive.  Existing incident and change-request tables remain the
authoritative owners of their domains; the tables below only keep stable references
and evidence digests for work owned by the ITSM hub.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class ItsmBusinessCalendar(Base):
    """Weekly business-hour calendar bound to an IANA timezone."""

    __tablename__ = "itsm_business_calendars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    weekly_schedule_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    holidays_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ItsmSlaPolicy(Base):
    """Response/resolution targets, pause statuses and escalation thresholds."""

    __tablename__ = "itsm_sla_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    service_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("master_service_catalog.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="P2", index=True)
    response_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    calendar_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("itsm_business_calendars.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    pause_statuses_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    escalation_rules_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ItsmSlaTracker(Base):
    """One mutable SLA clock for a policy/subject pair.

    ``paused_seconds_total`` stores paused *business* seconds (the same unit as the
    clock), not wall-clock seconds, so non-business time in a pause is never removed
    twice.  Escalation advances only through an explicit evaluate/pause/resume call.
    """

    __tablename__ = "itsm_sla_trackers"
    __table_args__ = (
        UniqueConstraint(
            "policy_id",
            "subject_type",
            "subject_id",
            name="uq_itsm_sla_trackers_policy_subject",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    policy_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("itsm_sla_policies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    subject_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    pause_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    paused_seconds_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_state: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    escalation_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_evaluated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ItsmProblem(Base):
    """Problem record with a fixed adjacent-only lifecycle in the service layer."""

    __tablename__ = "itsm_problems"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    problem_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    severity: Mapped[str] = mapped_column(String(24), nullable=False, default="P3", index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="new", index=True)
    application_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("applications.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    service_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("master_service_catalog.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    assigned_to: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    root_cause: Mapped[str] = mapped_column(Text, nullable=False, default="")
    workaround: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    change_ref: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    execution_ref: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    execution_evidence_digest: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    resolution_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reopen_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    workflow_instance_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ItsmProblemIncidentLink(Base):
    """Immutable cross-domain incident reference plus an evidence digest."""

    __tablename__ = "itsm_problem_incident_links"
    __table_args__ = (
        UniqueConstraint(
            "problem_id",
            "incident_source",
            "incident_ref",
            name="uq_itsm_problem_incident_links_source_ref",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    problem_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("itsm_problems.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    incident_source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    incident_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    incident_ref: Mapped[str] = mapped_column(String(191), nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(128), nullable=False)
    linked_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class ItsmKnownError(Base):
    """Known-error article published/retired only by the workflow adapter."""

    __tablename__ = "itsm_known_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    known_error_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    problem_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("itsm_problems.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    symptom: Mapped[str] = mapped_column(Text, nullable=False, default="")
    root_cause: Mapped[str] = mapped_column(Text, nullable=False, default="")
    workaround: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", index=True)
    workflow_instance_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    retired_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    retire_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ItsmKnowledgeArticle(Base):
    """Knowledge-base article with workflow-gated review, publication and retirement."""

    __tablename__ = "itsm_knowledge_articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    article_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general", index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", index=True)
    workflow_instance_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    author: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    reviewer: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    retired_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    retire_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ItsmImprovementAction(Base):
    """Improvement item derived from a local post-review/report/problem/known error."""

    __tablename__ = "itsm_improvement_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    action_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    source_ref: Mapped[str] = mapped_column(String(191), nullable=False, index=True)
    problem_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("itsm_problems.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open", index=True)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


__all__ = [
    "ItsmBusinessCalendar",
    "ItsmSlaPolicy",
    "ItsmSlaTracker",
    "ItsmProblem",
    "ItsmProblemIncidentLink",
    "ItsmKnownError",
    "ItsmKnowledgeArticle",
    "ItsmImprovementAction",
]
