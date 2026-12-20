"""ORM models for bank production change control and P1 incident reporting."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class ChangeRequest(Base):
    __tablename__ = "itsm_change_requests"

    id = Column(Integer, primary_key=True, index=True)
    change_no = Column(String(40), unique=True, nullable=False, index=True)
    title = Column(String(240), nullable=False)
    description = Column(Text, default="")
    change_type = Column(String(24), nullable=False, default="standard", index=True)
    application_id = Column(Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True)
    application = Column(String(128), default="", index=True)
    system_tier = Column(String(8), nullable=False, default="B", index=True)
    impact_scope = Column(Text, default="")
    rollback_plan = Column(Text, default="")
    planned_start = Column(DateTime, nullable=True)
    planned_end = Column(DateTime, nullable=True)
    status = Column(String(24), nullable=False, default="draft", index=True)
    applicant = Column(String(64), nullable=False, default="", index=True)
    cab_approvers_json = Column(Text, default="[]")
    dual_approval_required = Column(Boolean, nullable=False, default=False)
    required_approvals = Column(Integer, nullable=False, default=1)
    emergency_exemption_no = Column(String(128), default="")
    emergency_exemption_note = Column(Text, default="")
    pvt_result = Column(String(24), default="")
    pvt_summary = Column(Text, default="")
    pvt_verified_by = Column(String(64), nullable=True)
    pvt_verified_at = Column(DateTime, nullable=True)
    submitted_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    approvals = relationship(
        "ChangeApproval", back_populates="change", cascade="all, delete-orphan", order_by="ChangeApproval.id"
    )


class ChangeApproval(Base):
    __tablename__ = "itsm_change_approvals"

    id = Column(Integer, primary_key=True, index=True)
    change_id = Column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    approver = Column(String(64), nullable=False, index=True)
    level = Column(Integer, nullable=False, default=1)
    decision = Column(String(16), nullable=False, default="pending", index=True)
    comment = Column(Text, default="")
    approval_token = Column(String(256), nullable=True)
    aam_verified = Column(Boolean, nullable=False, default=False)
    decided_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    change = relationship("ChangeRequest", back_populates="approvals")


class MajorIncidentReport(Base):
    __tablename__ = "itsm_major_incident_reports"

    id = Column(Integer, primary_key=True, index=True)
    incident_no = Column(String(40), unique=True, nullable=False, index=True)
    title = Column(String(240), nullable=False)
    severity = Column(String(16), nullable=False, default="P1", index=True)
    application = Column(String(128), default="", index=True)
    summary = Column(Text, default="")
    impact_scope = Column(Text, default="")
    regulatory_report = Column(Text, default="")
    root_cause = Column(Text, default="")
    rca = Column(Text, default="")
    action_items_json = Column(Text, default="[]")
    status = Column(String(24), nullable=False, default="open", index=True)
    detected_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    reported_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), nullable=False, default="")
    closed_by = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class InboxReadReceipt(Base):
    """Persistent per-user read marker for unified actionable-inbox items."""

    __tablename__ = "itsm_inbox_read_receipts"
    __table_args__ = (UniqueConstraint("username", "item_id", name="uq_itsm_inbox_receipt_user_item"),)

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), nullable=False, index=True)
    item_id = Column(String(191), nullable=False, index=True)
    read_at = Column(DateTime, nullable=False, default=utc_now)
