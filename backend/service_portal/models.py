"""ORM models for the self-service IT operations portal (D-36)."""

from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from backend.core.database import Base
from backend.core.time_utils import utc_now

GENESIS_AUDIT_HASH = "0" * 64


class MaintenanceWindow(Base):
    """Planned maintenance / downtime window with a channel-facing announcement."""

    __tablename__ = "portal_maintenance_windows"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    maintenance_type = Column(String(32), nullable=False, default="planned_downtime", index=True)
    starts_at = Column(DateTime, nullable=False, index=True)
    ends_at = Column(DateTime, nullable=False, index=True)
    # JSON arrays of strings; services are not foreign keys because a window may be announced
    # before an application is registered in CMDB.
    affected_applications_json = Column(Text, nullable=False, default="[]")
    affected_channels_json = Column(Text, nullable=False, default="[]")
    impact_level = Column(String(16), nullable=False, default="medium", index=True)
    announcement = Column(Text, nullable=False, default="")
    # Stored lifecycle: scheduled / cancelled. The API derives scheduled / in_progress /
    # completed from time for scheduled rows without mutating data on a GET.
    status = Column(String(24), nullable=False, default="scheduled", index=True)
    cancelled_at = Column(DateTime, nullable=True)
    cancelled_by = Column(String(64), nullable=False, default="")
    created_by = Column(String(64), nullable=False, default="")
    updated_by = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogRequest(Base):
    """Self-service request for an environment, permission, or release window."""

    __tablename__ = "portal_service_catalog_requests"

    id = Column(Integer, primary_key=True, index=True)
    request_no = Column(String(48), unique=True, nullable=False, index=True)
    request_type = Column(String(24), nullable=False, index=True)  # environment / permission / release_window
    title = Column(String(200), nullable=False)
    reason = Column(Text, nullable=False, default="")
    application_id = Column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    application_code = Column(String(64), nullable=False, default="")
    application_name = Column(String(128), nullable=False, default="")
    environment = Column(String(64), nullable=False, default="")
    permission_name = Column(String(128), nullable=False, default="")
    planned_start = Column(DateTime, nullable=True)
    planned_end = Column(DateTime, nullable=True)
    priority = Column(String(16), nullable=False, default="medium", index=True)
    status = Column(String(24), nullable=False, default="pending", index=True)
    requester_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    requester_username = Column(String(64), nullable=False, default="", index=True)
    requester_role = Column(String(32), nullable=False, default="")
    audit_head_hash = Column(String(64), nullable=False, default=GENESIS_AUDIT_HASH)
    audit_event_count = Column(Integer, nullable=False, default=0)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogProgressNode(Base):
    """Ordered, operator-actionable progress step belonging to a catalog request."""

    __tablename__ = "portal_service_progress_nodes"
    __table_args__ = (
        UniqueConstraint("request_id", "node_key", name="uq_portal_progress_request_key"),
        UniqueConstraint("request_id", "sequence", name="uq_portal_progress_request_seq"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(
        Integer,
        ForeignKey("portal_service_catalog_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_key = Column(String(32), nullable=False)
    sequence = Column(Integer, nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=False, default="")
    status = Column(String(24), nullable=False, default="pending", index=True)
    actor_username = Column(String(64), nullable=False, default="")
    actor_role = Column(String(32), nullable=False, default="")
    comment = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class ServiceCatalogAuditEvent(Base):
    """Per-request append-only audit hash chain entry (in addition to global AuditLog)."""

    __tablename__ = "portal_service_request_audits"
    __table_args__ = (
        UniqueConstraint("request_id", "seq", name="uq_portal_request_audit_seq"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(
        Integer,
        ForeignKey("portal_service_catalog_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq = Column(Integer, nullable=False)
    action = Column(String(48), nullable=False)
    node_id = Column(Integer, nullable=True)
    node_key = Column(String(32), nullable=False, default="")
    actor_username = Column(String(64), nullable=False)
    actor_role = Column(String(32), nullable=False, default="")
    from_status = Column(String(24), nullable=False, default="")
    to_status = Column(String(24), nullable=False, default="")
    detail = Column(Text, nullable=False, default="")
    prev_hash = Column(String(64), nullable=False)
    entry_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
