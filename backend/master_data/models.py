"""D-88 master-data registry ORM models (v38).

The registry owns only these three additive tables. Existing application, user and
asset tables stay authoritative for their domains. Service-catalog rows reference the
registry by stable integer foreign keys; referenced organizations and vendors use
``ON DELETE RESTRICT`` and are retired through ``status=inactive`` rather than deleted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class MasterOrganization(Base):
    """Organization master record with an optional self-referential parent."""

    __tablename__ = "master_organizations"
    __table_args__ = (
        UniqueConstraint("code", name="uq_master_organizations_code"),
        Index("ix_master_organizations_parent_id", "parent_id"),
        Index("ix_master_organizations_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey(
            "master_organizations.id",
            ondelete="RESTRICT",
            name="fk_master_organizations_parent",
        ),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    owner: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class MasterVendor(Base):
    """Vendor master record; ``contact_ref`` is a reference, not embedded contact data."""

    __tablename__ = "master_vendors"
    __table_args__ = (
        UniqueConstraint("code", name="uq_master_vendors_code"),
        Index("ix_master_vendors_status", "status"),
        Index("ix_master_vendors_risk_level", "risk_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", server_default="medium")
    contact_ref: Mapped[str] = mapped_column(String(256), nullable=False, default="", server_default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class MasterServiceCatalog(Base):
    """Service-catalog entry anchored to one organization and one vendor by stable ID."""

    __tablename__ = "master_service_catalog"
    __table_args__ = (
        UniqueConstraint("code", name="uq_master_service_catalog_code"),
        Index("ix_master_service_catalog_status", "status"),
        Index("ix_master_service_catalog_criticality", "criticality"),
        Index("ix_master_service_catalog_owning_org_id", "owning_org_id"),
        Index("ix_master_service_catalog_vendor_id", "vendor_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    criticality: Mapped[str] = mapped_column(String(16), nullable=False, default="medium", server_default="medium")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", server_default="active")
    owning_org_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "master_organizations.id",
            ondelete="RESTRICT",
            name="fk_master_service_catalog_owning_org",
        ),
        nullable=False,
    )
    vendor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey(
            "master_vendors.id",
            ondelete="RESTRICT",
            name="fk_master_service_catalog_vendor",
        ),
        nullable=False,
    )
    owner_username: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


__all__ = ["MasterOrganization", "MasterServiceCatalog", "MasterVendor"]
