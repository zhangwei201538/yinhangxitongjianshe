"""Persistent models for bank governance controls.

These tables hold control evidence and workflow state. They do not store customer
transaction balances or execute payment instructions.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class BankDataAsset(Base):
    __tablename__ = "bank_data_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    owner_unit: Mapped[str] = mapped_column(String(160), nullable=False)
    classification: Mapped[str] = mapped_column(String(24), nullable=False, default="internal")
    pii_category: Mapped[str] = mapped_column(String(64), nullable=False, default="none")
    residency: Mapped[str] = mapped_column(String(32), nullable=False, default="domestic")
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active", index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    access_requests: Mapped[list[BankDataAccessRequest]] = relationship(back_populates="asset")


class BankDataAccessRequest(Base):
    __tablename__ = "bank_data_access_requests"
    __table_args__ = (Index("ix_bank_data_access_requests_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    request_no: Mapped[str] = mapped_column(String(48), unique=True, index=True, nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("bank_data_assets.id", ondelete="RESTRICT"), nullable=False)
    requester: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    access_level: Mapped[str] = mapped_column(String(24), nullable=False, default="read")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending", index=True)
    reviewer: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    review_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    asset: Mapped[BankDataAsset] = relationship(back_populates="access_requests")


class BankSecurityIncident(Base):
    __tablename__ = "bank_security_incidents"
    __table_args__ = (Index("ix_bank_security_incidents_status_severity", "status", "severity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    incident_no: Mapped[str] = mapped_column(String(48), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False, default="P2", index=True)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="detected", index=True)
    owner: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    contained_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    root_cause: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    regulator_reportable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    report_ref: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class BankVendorRisk(Base):
    __tablename__ = "bank_vendor_risks"
    __table_args__ = (UniqueConstraint("vendor_code", name="uq_bank_vendor_risks_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    vendor_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    service: Mapped[str] = mapped_column(String(200), nullable=False)
    criticality: Mapped[str] = mapped_column(String(24), nullable=False, default="medium")
    data_access: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    owner: Mapped[str] = mapped_column(String(64), nullable=False)
    inherent_score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    residual_score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    findings: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    next_review_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_assessed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)


class BankRegulatoryReport(Base):
    __tablename__ = "bank_regulatory_reports"
    __table_args__ = (
        UniqueConstraint("report_type", "period_start", "period_end", name="uq_bank_regulatory_report_period"),
        Index("ix_bank_regulatory_reports_status_period", "status", "period_end"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    report_code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    report_type: Mapped[str] = mapped_column(String(64), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft", index=True)
    owner: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    attestation_digest: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    attestation_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
