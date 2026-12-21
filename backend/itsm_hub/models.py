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
    # legacy = submit expands cab_approvers into single-level rows; staged = explicit stages.
    approval_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="legacy", server_default="legacy"
    )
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
    __table_args__ = (
        UniqueConstraint(
            "change_id", "stage", "approver", name="uq_itsm_change_approvals_change_stage_reviewer"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    change_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    approver: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Legacy CAB rows are stage "<level>" and require admin; staged rows start with an empty
    # approver until the role-qualified reviewer claims the stage atomically.
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="1", server_default="1")
    required_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="admin", server_default="admin"
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, default="")
    approval_token: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    aam_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)

    # D-46 model gate convention: relationship annotations are list-shaped Mapped[...]
    # strings even for this many-to-one back-reference; changing it breaks the snapshot.
    change: Mapped[list[ChangeRequest]] = relationship("ChangeRequest", back_populates="approvals")


class ChangeExecution(Base):
    """External execution reference; keeps only a digest and summary, not run logs."""

    __tablename__ = "itsm_change_executions"
    __table_args__ = (
        UniqueConstraint(
            "change_id", "center", "external_run_ref", name="uq_itsm_change_exec_center_ref"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    change_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    executor: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    center: Mapped[str] = mapped_column(String(16), nullable=False)
    external_run_ref: Mapped[str] = mapped_column(String(256), nullable=False)
    result: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    evidence_digest: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class ChangePostReview(Base):
    """Post-implementation review, mandatory for failed, rolled-back and exempted changes."""

    __tablename__ = "itsm_change_post_reviews"
    __table_args__ = (UniqueConstraint("change_id", name="uq_itsm_change_post_reviews_change"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    change_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    incident_ref: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    lesson: Mapped[str] = mapped_column(Text, nullable=False, default="")
    action_items_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    reviewed_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class EmergencyExemption(Base):
    """Time-bounded break-glass exemption linked to one emergency change and a post-review."""

    __tablename__ = "itsm_emergency_exemptions"
    __table_args__ = (
        UniqueConstraint("exemption_no", name="uq_itsm_emergency_exemptions_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    exemption_no: Mapped[str] = mapped_column(String(48), nullable=False, unique=True, index=True)
    ticket_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itsm_change_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    reviewer: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    post_review_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("itsm_change_post_reviews.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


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
