"""ORM models for the self-service IT operations portal (D-36)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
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

GENESIS_AUDIT_HASH = "0" * 64


class MaintenanceWindow(Base):
    """Planned maintenance / downtime window with a channel-facing announcement."""

    __tablename__ = "portal_maintenance_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    maintenance_type: Mapped[str] = mapped_column(String(32), nullable=False, default="planned_downtime", index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    # JSON arrays of strings; services are not foreign keys because a window may be announced
    # before an application is registered in CMDB.
    affected_applications_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    affected_channels_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    impact_level: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", index=True)
    announcement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Stored lifecycle: scheduled / cancelled. The API derives scheduled / in_progress /
    # completed from time for scheduled rows without mutating data on a GET.
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="scheduled", index=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    cancelled_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    updated_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogRequest(Base):
    """Self-service request for an environment, permission, or release window."""

    __tablename__ = "portal_service_catalog_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    request_no: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    request_type: Mapped[str] = mapped_column(
        String(24), nullable=False, index=True
    )  # environment / permission / release_window
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    application_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    application_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    application_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    environment: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    permission_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    planned_start: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    planned_end: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending", index=True)
    requester_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requester_username: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    requester_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    audit_head_hash: Mapped[str] = mapped_column(String(64), nullable=False, default=GENESIS_AUDIT_HASH)
    audit_event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogProgressNode(Base):
    """Ordered, operator-actionable progress step belonging to a catalog request."""

    __tablename__ = "portal_service_progress_nodes"
    __table_args__ = (
        UniqueConstraint("request_id", "node_key", name="uq_portal_progress_request_key"),
        UniqueConstraint("request_id", "sequence", name="uq_portal_progress_request_seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("portal_service_catalog_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_key: Mapped[str] = mapped_column(String(32), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending", index=True)
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogAuditEvent(Base):
    """Per-request append-only audit hash chain entry (in addition to global AuditLog)."""

    __tablename__ = "portal_service_request_audits"
    __table_args__ = (UniqueConstraint("request_id", "seq", name="uq_portal_request_audit_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    request_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("portal_service_catalog_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    node_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    node_key: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    from_status: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    to_status: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False, index=True)
