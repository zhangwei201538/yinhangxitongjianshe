"""ORM models for quality admission evidence and SIT/UAT/preprod environment locks."""

from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text

from backend.core.database import Base
from backend.core.time_utils import utc_now


class TestGateRecord(Base):
    __tablename__ = "qa_test_gate_records"

    id = Column(Integer, primary_key=True, index=True)
    application = Column(String(128), nullable=False, index=True)
    version = Column(String(128), nullable=False, index=True)
    image_digest = Column(String(160), nullable=False, default="")
    test_plan = Column(Text, default="")
    automation_pass_rate = Column(Float, nullable=False, default=0.0)
    coverage = Column(Float, nullable=False, default=0.0)
    sast_status = Column(String(24), nullable=False, default="unconfigured")
    sast_summary_json = Column(Text, default="{}")
    sca_status = Column(String(24), nullable=False, default="unconfigured")
    sca_summary_json = Column(Text, default="{}")
    image_scan_status = Column(String(24), nullable=False, default="unconfigured")
    image_scan_summary_json = Column(Text, default="{}")
    sbom_attachment = Column(String(512), default="")
    sbom_digest = Column(String(160), default="")
    signature_status = Column(String(24), nullable=False, default="unconfigured")
    created_by = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class QualityWaiver(Base):
    __tablename__ = "qa_quality_waivers"

    id = Column(Integer, primary_key=True, index=True)
    gate_id = Column(Integer, ForeignKey("qa_test_gate_records.id", ondelete="CASCADE"), nullable=False, index=True)
    vulnerability_id = Column(String(160), nullable=False, default="")
    reason = Column(Text, nullable=False)
    approved_by = Column(String(64), nullable=False)
    expires_at = Column(DateTime, nullable=True, index=True)
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)


class UatSignoff(Base):
    __tablename__ = "qa_uat_signoffs"

    id = Column(Integer, primary_key=True, index=True)
    test_gate_id = Column(
        Integer, ForeignKey("qa_test_gate_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    application = Column(String(128), nullable=False, index=True)
    version = Column(String(128), nullable=False, index=True)
    image_digest = Column(String(160), default="")
    business_owner = Column(String(128), nullable=False)
    qa_owner = Column(String(128), nullable=False)
    conclusion = Column(String(24), nullable=False)
    opinion = Column(Text, default="")
    signed_at = Column(DateTime, nullable=False, index=True)
    created_by = Column(String(64), nullable=False, default="")
    signature_hash = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=utc_now)


class TestEnvReservation(Base):
    __tablename__ = "qa_test_env_reservations"

    id = Column(Integer, primary_key=True, index=True)
    environment = Column(String(64), nullable=False, index=True)
    application = Column(String(128), nullable=False, default="", index=True)
    baseline_version = Column(String(128), nullable=False)
    image_digest = Column(String(160), default="")
    purpose = Column(String(512), default="")
    owner = Column(String(64), nullable=False, index=True)
    lock_token = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="active", index=True)
    acquired_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    released_at = Column(DateTime, nullable=True)
    force_released = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utc_now)
