"""Data models for the standalone Observability & Collaboration Center."""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class ObsAlertRule(Base):
    __tablename__ = "obs_alert_rules"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    target = Column(String(64), default="GLOBAL", index=True)
    metric = Column(String(128), nullable=False)
    operator = Column(String(8), default=">", index=True)  # > >= < <= == !=
    threshold = Column(Float, nullable=False)
    unit = Column(String(32), default="")
    duration_seconds = Column(Integer, default=300)
    severity = Column(String(16), default="P2", index=True)  # P1 / P2 / P3 / P4
    enabled = Column(Boolean, default=True, index=True)
    state = Column(String(16), default="ok", index=True)  # ok / firing
    channels_json = Column(Text, default="[]")
    last_fired_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ObsRoutingRule(Base):
    __tablename__ = "obs_routing_rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(160), nullable=False)
    match_severity = Column(String(16), default="")  # empty = any
    match_target = Column(String(64), default="")
    channels_json = Column(Text, default="[]")
    dedup_window_seconds = Column(Integer, default=300)
    enabled = Column(Boolean, default=True, index=True)
    description = Column(String(512), default="")
    updated_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ObsTraceSpan(Base):
    __tablename__ = "obs_trace_spans"

    id = Column(Integer, primary_key=True, index=True)
    trace_id = Column(String(64), nullable=False, index=True)
    span_id = Column(String(32), nullable=False, index=True)
    parent_span_id = Column(String(32), default="")
    service = Column(String(96), nullable=False, index=True)
    operation = Column(String(160), nullable=False)
    status = Column(String(16), default="ok", index=True)  # ok / error
    duration_ms = Column(Float, default=0)
    started_at = Column(DateTime, default=utc_now, index=True)
    attributes_json = Column(Text, default="{}")


class ObsLogEntry(Base):
    __tablename__ = "obs_log_entries"

    id = Column(Integer, primary_key=True, index=True)
    ts = Column(DateTime, default=utc_now, index=True)
    service = Column(String(96), nullable=False, index=True)
    level = Column(String(16), default="INFO", index=True)
    message = Column(Text, nullable=False)
    trace_id = Column(String(64), default="", index=True)
    host = Column(String(96), default="")


class ObsOncallShift(Base):
    __tablename__ = "obs_oncall_shifts"

    id = Column(Integer, primary_key=True, index=True)
    shift_date = Column(String(10), unique=True, nullable=False, index=True)  # YYYY-MM-DD
    day_label = Column(String(16), default="")
    primary_name = Column(String(64), nullable=False)
    secondary_name = Column(String(64), default="")
    manager_name = Column(String(64), nullable=False, default="", server_default="")
    phone_masked = Column(String(32), default="")
    shift_range = Column(String(64), default="09:00 – 次日 09:00")
    changed = Column(Boolean, default=False)
    change_note = Column(String(512), default="")
    changed_by = Column(String(64), default="")
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ObsIncident(Base):
    __tablename__ = "obs_incidents"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    severity = Column(String(16), default="P2", index=True)
    status = Column(String(24), default="open", index=True)  # open / investigating / resolved
    summary = Column(Text, default="")
    commander = Column(String(64), default="")
    owner = Column(String(64), default="")
    impact_json = Column(Text, default="[]")
    systems_json = Column(Text, default="[]")
    alert_rule_id = Column(
        Integer, ForeignKey("obs_alert_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at = Column(DateTime, nullable=True)
    promoted_wiki_id = Column(
        Integer, ForeignKey("obs_wiki_docs.id", ondelete="SET NULL"), nullable=True, index=True
    )

    timeline = relationship(
        "ObsIncidentTimeline",
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="ObsIncidentTimeline.id",
    )
    responders = relationship(
        "ObsIncidentResponder",
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="ObsIncidentResponder.id",
    )


class ObsIncidentTimeline(Base):
    __tablename__ = "obs_incident_timeline"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(
        Integer, ForeignKey("obs_incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind = Column(String(16), default="human")  # system / notify / human / comms
    actor = Column(String(64), default="")
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utc_now, index=True)

    incident = relationship("ObsIncident", back_populates="timeline")


class ObsIncidentResponder(Base):
    __tablename__ = "obs_incident_responders"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(
        Integer, ForeignKey("obs_incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = Column(String(64), nullable=False)
    role = Column(String(64), default="处置成员")
    team = Column(String(64), default="")
    state = Column(String(16), default="pending")  # pending / acked
    acked_at = Column(DateTime, nullable=True)

    incident = relationship("ObsIncident", back_populates="responders")


class ObsWikiDoc(Base):
    __tablename__ = "obs_wiki_docs"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    category = Column(String(32), default="runbook", index=True)  # runbook / postmortem / sop / faq
    tags_json = Column(Text, default="[]")
    summary = Column(String(512), default="")
    content_md = Column(Text, default="")
    source_incident_id = Column(Integer, nullable=True, index=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ObsAlertEscalationPolicy(Base):
    __tablename__ = "obs_alert_escalation_policies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(160), unique=True, nullable=False)
    severity = Column(String(24), nullable=False, default="critical", index=True)
    ack_timeout_seconds = Column(Integer, nullable=False, default=300)
    notify_secondary = Column(Boolean, nullable=False, default=True)
    notify_manager = Column(Boolean, nullable=False, default=True)
    secondary_target = Column(String(64), nullable=False, default="")
    manager_target = Column(String(64), nullable=False, default="")
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    created_by = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ObsAlertEscalationEvent(Base):
    __tablename__ = "obs_alert_escalation_events"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", "policy_id", "stage", name="uq_obs_escalation_notice"),
    )

    id = Column(Integer, primary_key=True, index=True)
    source_type = Column(String(24), nullable=False, index=True)  # alert / incident
    source_id = Column(Integer, nullable=False, index=True)
    policy_id = Column(
        Integer, ForeignKey("obs_alert_escalation_policies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage = Column(String(24), nullable=False)  # secondary / manager
    notified_to = Column(String(128), nullable=False)
    channel = Column(String(24), nullable=False, default="in_app")
    detail = Column(String(1000), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, index=True)
