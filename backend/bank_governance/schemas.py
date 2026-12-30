"""Strict request and response contracts for bank governance APIs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("expires_at", "period_start", "period_end", "next_review_at", check_fields=False)
    @classmethod
    def normalize_time(cls, value):
        if value is not None and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value


class DataAssetCreate(StrictModel):
    asset_code: str = Field(..., min_length=3, max_length=64, pattern=r"^[A-Z0-9][A-Z0-9._-]+$")
    name: str = Field(..., min_length=2, max_length=160)
    owner_unit: str = Field(..., min_length=2, max_length=160)
    classification: Literal["public", "internal", "confidential", "restricted"] = "internal"
    pii_category: str = Field("none", min_length=2, max_length=64)
    residency: Literal["domestic", "approved_cross_border", "restricted"] = "domestic"
    retention_days: int = Field(365, ge=1, le=36500)


class DataAccessCreate(StrictModel):
    asset_id: int = Field(..., gt=0)
    purpose: str = Field(..., min_length=10, max_length=4000)
    access_level: Literal["read", "masked_read", "write"] = "read"
    expires_at: Optional[datetime] = None


class AccessDecision(StrictModel):
    comment: str = Field(..., min_length=3, max_length=2000)
    expires_at: Optional[datetime] = None


class IncidentCreate(StrictModel):
    title: str = Field(..., min_length=3, max_length=200)
    severity: Literal["P1", "P2", "P3", "P4"] = "P2"
    category: Literal["cyber", "fraud_signal", "availability", "data_loss", "third_party", "other"]
    description: str = Field(..., min_length=10, max_length=10000)
    owner: Optional[str] = Field(None, max_length=64)
    regulator_reportable: bool = False


class IncidentTransition(StrictModel):
    status: Literal["triaged", "contained", "resolved", "reopened", "closed"]
    note: str = Field(..., min_length=3, max_length=4000)
    root_cause: Optional[str] = Field(None, max_length=8000)
    report_ref: Optional[str] = Field(None, max_length=128)


class VendorCreate(StrictModel):
    vendor_code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Z0-9][A-Z0-9._-]+$")
    name: str = Field(..., min_length=2, max_length=160)
    service: str = Field(..., min_length=3, max_length=200)
    criticality: Literal["low", "medium", "high", "critical"] = "medium"
    data_access: Literal["none", "metadata", "confidential", "restricted"] = "none"
    owner: str = Field(..., min_length=2, max_length=64)


class VendorAssessment(StrictModel):
    inherent_score: float = Field(..., ge=0, le=100)
    control_effectiveness: float = Field(..., ge=0, le=100)
    findings: str = Field("", max_length=8000)
    next_review_at: Optional[datetime] = None


class RegulatoryReportCreate(StrictModel):
    report_code: str = Field(..., min_length=3, max_length=64, pattern=r"^[A-Z0-9][A-Z0-9._-]+$")
    report_type: str = Field(..., min_length=3, max_length=64)
    period_start: datetime
    period_end: datetime
    owner: str = Field(..., min_length=2, max_length=64)

    @field_validator("period_end")
    @classmethod
    def period_must_be_ordered(cls, value: datetime, info):
        start = info.data.get("period_start")
        if start is not None and value < start:
            raise ValueError("period_end 必须不早于 period_start")
        return value


class RegulatorySubmit(StrictModel):
    evidence_hash: str = Field(..., min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    note: str = Field(..., min_length=3, max_length=4000)
