"""ORM models for quality admission evidence and SIT/UAT/preprod environment locks."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class TestGateRecord(Base):
    __tablename__ = "qa_test_gate_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    image_digest: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    test_plan: Mapped[Optional[str]] = mapped_column(Text, default="")
    automation_pass_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    coverage: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sast_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unconfigured")
    sast_summary_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    sca_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unconfigured")
    sca_summary_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    image_scan_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unconfigured")
    image_scan_summary_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    sbom_attachment: Mapped[Optional[str]] = mapped_column(String(512), default="")
    sbom_digest: Mapped[Optional[str]] = mapped_column(String(160), default="")
    signature_status: Mapped[str] = mapped_column(String(24), nullable=False, default="unconfigured")
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class QualityWaiver(Base):
    __tablename__ = "qa_quality_waivers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    gate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("qa_test_gate_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vulnerability_id: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)


class UatSignoff(Base):
    __tablename__ = "qa_uat_signoffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    test_gate_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("qa_test_gate_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    image_digest: Mapped[Optional[str]] = mapped_column(String(160), default="")
    business_owner: Mapped[str] = mapped_column(String(128), nullable=False)
    qa_owner: Mapped[str] = mapped_column(String(128), nullable=False)
    conclusion: Mapped[str] = mapped_column(String(24), nullable=False)
    opinion: Mapped[Optional[str]] = mapped_column(Text, default="")
    signed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    signature_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)


class TestEnvReservation(Base):
    __tablename__ = "qa_test_env_reservations"
    __table_args__ = (
        Index(
            "uq_qa_active_environment",
            "environment",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    environment: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, default="", index=True)
    baseline_version: Mapped[str] = mapped_column(String(128), nullable=False)
    image_digest: Mapped[Optional[str]] = mapped_column(String(160), default="")
    purpose: Mapped[Optional[str]] = mapped_column(String(512), default="")
    owner: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    lock_token: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active", index=True)
    acquired_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    force_released: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
