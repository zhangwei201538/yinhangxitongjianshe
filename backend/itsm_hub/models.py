"""ORM models for bank production change control and P1 incident reporting."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class ChangeRequest(Base):
    __tablename__ = "itsm_change_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    change_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, default="")
    change_type: Mapped[str] = mapped_column(String(24), nullable=False, default="standard", index=True)
    application_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    application: Mapped[Optional[str]] = mapped_column(String(128), default="", index=True)
    system_tier: Mapped[str] = mapped_column(String(8), nullable=False, default="B", index=True)
    impact_scope: Mapped[Optional[str]] = mapped_column(Text, default="")
    rollback_plan: Mapped[Optional[str]] = mapped_column(Text, default="")
    planned_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    planned_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", index=True)
    applicant: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    cab_approvers_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    dual_approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    required_approvals: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    emergency_exemption_no: Mapped[Optional[str]] = mapped_column(String(128), default="")
    emergency_exemption_note: Mapped[Optional[str]] = mapped_column(Text, default="")
    pvt_result: Mapped[Optional[str]] = mapped_column(String(24), default="")
    pvt_summary: Mapped[Optional[str]] = mapped_column(Text, default="")
    pvt_verified_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    pvt_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    approvals: Mapped[list[ChangeApproval]] = relationship(
        "ChangeApproval", back_populates="change", cascade="all, delete-orphan", order_by="ChangeApproval.id"
    )


class ChangeApproval(Base):
    __tablename__ = "itsm_change_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    change_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    approver: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    decision: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, default="")
    approval_token: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    aam_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)

    change: Mapped[list[ChangeRequest]] = relationship("ChangeRequest", back_populates="approvals")


class MajorIncidentReport(Base):
    __tablename__ = "itsm_major_incident_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    incident_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="P1", index=True)
    application: Mapped[Optional[str]] = mapped_column(String(128), default="", index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, default="")
    impact_scope: Mapped[Optional[str]] = mapped_column(Text, default="")
    regulatory_report: Mapped[Optional[str]] = mapped_column(Text, default="")
    root_cause: Mapped[Optional[str]] = mapped_column(Text, default="")
    rca: Mapped[Optional[str]] = mapped_column(Text, default="")
    action_items_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open", index=True)
    detected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    reported_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    closed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class InboxReadReceipt(Base):
    """Persistent per-user read marker for unified actionable-inbox items."""

    __tablename__ = "itsm_inbox_read_receipts"
    __table_args__ = (UniqueConstraint("username", "item_id", name="uq_itsm_inbox_receipt_user_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    item_id: Mapped[str] = mapped_column(String(191), nullable=False, index=True)
    read_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
