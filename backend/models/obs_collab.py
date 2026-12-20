"""Data models for the standalone Observability & Collaboration Center."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class ObsAlertRule(Base):
    __tablename__ = "obs_alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    target: Mapped[Optional[str]] = mapped_column(String(64), default="GLOBAL", index=True)
    metric: Mapped[str] = mapped_column(String(128), nullable=False)
    operator: Mapped[Optional[str]] = mapped_column(String(8), default=">", index=True)  # > >= < <= == !=
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(32), default="")
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=300)
    severity: Mapped[Optional[str]] = mapped_column(String(16), default="P2", index=True)  # P1 / P2 / P3 / P4
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    state: Mapped[Optional[str]] = mapped_column(String(16), default="ok", index=True)  # ok / firing
    channels_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    last_fired_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ObsRoutingRule(Base):
    __tablename__ = "obs_routing_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    match_severity: Mapped[Optional[str]] = mapped_column(String(16), default="")  # empty = any
    match_target: Mapped[Optional[str]] = mapped_column(String(64), default="")
    channels_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    dedup_window_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=300)
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    description: Mapped[Optional[str]] = mapped_column(String(512), default="")
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ObsTraceSpan(Base):
    __tablename__ = "obs_trace_spans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    span_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    parent_span_id: Mapped[Optional[str]] = mapped_column(String(32), default="")
    service: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String(16), default="ok", index=True)  # ok / error
    duration_ms: Mapped[Optional[float]] = mapped_column(Float, default=0)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    attributes_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")


class ObsLogEntry(Base):
    __tablename__ = "obs_log_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ts: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    service: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    level: Mapped[Optional[str]] = mapped_column(String(16), default="INFO", index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), default="", index=True)
    host: Mapped[Optional[str]] = mapped_column(String(96), default="")


class ObsOncallShift(Base):
    __tablename__ = "obs_oncall_shifts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    shift_date: Mapped[str] = mapped_column(String(10), unique=True, nullable=False, index=True)  # YYYY-MM-DD
    day_label: Mapped[Optional[str]] = mapped_column(String(16), default="")
    primary_name: Mapped[str] = mapped_column(String(64), nullable=False)
    secondary_name: Mapped[Optional[str]] = mapped_column(String(64), default="")
    manager_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    phone_masked: Mapped[Optional[str]] = mapped_column(String(32), default="")
    shift_range: Mapped[Optional[str]] = mapped_column(String(64), default="09:00 – 次日 09:00")
    changed: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    change_note: Mapped[Optional[str]] = mapped_column(String(512), default="")
    changed_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ObsIncident(Base):
    __tablename__ = "obs_incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    severity: Mapped[Optional[str]] = mapped_column(String(16), default="P2", index=True)
    status: Mapped[Optional[str]] = mapped_column(
        String(24), default="open", index=True
    )  # open / investigating / resolved
    summary: Mapped[Optional[str]] = mapped_column(Text, default="")
    commander: Mapped[Optional[str]] = mapped_column(String(64), default="")
    owner: Mapped[Optional[str]] = mapped_column(String(64), default="")
    impact_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    systems_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    alert_rule_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("obs_alert_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    promoted_wiki_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("obs_wiki_docs.id", ondelete="SET NULL"), nullable=True, index=True
    )

    timeline: Mapped[list[ObsIncidentTimeline]] = relationship(
        "ObsIncidentTimeline",
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="ObsIncidentTimeline.id",
    )
    responders: Mapped[list[ObsIncidentResponder]] = relationship(
        "ObsIncidentResponder",
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="ObsIncidentResponder.id",
    )


class ObsIncidentTimeline(Base):
    __tablename__ = "obs_incident_timeline"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("obs_incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[Optional[str]] = mapped_column(String(16), default="human")  # system / notify / human / comms
    actor: Mapped[Optional[str]] = mapped_column(String(64), default="")
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    incident: Mapped[list[ObsIncident]] = relationship("ObsIncident", back_populates="timeline")


class ObsIncidentResponder(Base):
    __tablename__ = "obs_incident_responders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("obs_incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[Optional[str]] = mapped_column(String(64), default="处置成员")
    team: Mapped[Optional[str]] = mapped_column(String(64), default="")
    state: Mapped[Optional[str]] = mapped_column(String(16), default="pending")  # pending / acked
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    incident: Mapped[list[ObsIncident]] = relationship("ObsIncident", back_populates="responders")


class ObsWikiDoc(Base):
    __tablename__ = "obs_wiki_docs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[Optional[str]] = mapped_column(
        String(32), default="runbook", index=True
    )  # runbook / postmortem / sop / faq
    tags_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    summary: Mapped[Optional[str]] = mapped_column(String(512), default="")
    content_md: Mapped[Optional[str]] = mapped_column(Text, default="")
    source_incident_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ObsAlertEscalationPolicy(Base):
    __tablename__ = "obs_alert_escalation_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    severity: Mapped[str] = mapped_column(String(24), nullable=False, default="critical", index=True)
    ack_timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    notify_secondary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notify_manager: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    secondary_target: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    manager_target: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ObsAlertEscalationEvent(Base):
    __tablename__ = "obs_alert_escalation_events"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", "policy_id", "stage", name="uq_obs_escalation_notice"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # alert / incident
    source_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    policy_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("obs_alert_escalation_policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String(24), nullable=False)  # secondary / manager
    notified_to: Mapped[str] = mapped_column(String(128), nullable=False)
    channel: Mapped[str] = mapped_column(String(24), nullable=False, default="in_app")
    detail: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
