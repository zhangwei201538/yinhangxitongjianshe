"""Release audit, standardized delivery and approval domain models."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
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


class ReleaseAuditAsset(Base):
    """Scoped release environment variable: category + application + release_date + key."""

    __tablename__ = "release_audit_env_assets"
    __table_args__ = (
        UniqueConstraint(
            "category",
            "service_name",
            "release_date",
            "item_key",
            name="uq_release_env_asset_identity",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    image_digest: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    item_key: Mapped[str] = mapped_column(String(256), nullable=False)
    item_value: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="healthy")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ReleaseAuditAssetHistory(Base):
    __tablename__ = "release_audit_env_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("release_audit_env_assets.id", ondelete="SET NULL"), nullable=True
    )
    old_category: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    old_service_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    old_release_date: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    old_item_key: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    old_item_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    old_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    new_service_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    new_release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    new_item_key: Mapped[str] = mapped_column(String(256), nullable=False)
    new_item_value: Mapped[str] = mapped_column(Text, nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class ReleaseAuditPipeline(Base):
    __tablename__ = "release_audit_pipelines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    commit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    branch: Mapped[str] = mapped_column(String(128), nullable=False)
    author: Mapped[str] = mapped_column(String(128), nullable=False)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    commit_msg: Mapped[str] = mapped_column(String(500), nullable=False)
    git_diff: Mapped[str] = mapped_column(Text, nullable=False, default="")
    paas_status: Mapped[str] = mapped_column(String(64), nullable=False, default="DEPLOYED_TEST_SUCCESS")
    deploy_env: Mapped[str] = mapped_column(String(32), nullable=False, default="test")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditKnowledge(Base):
    __tablename__ = "release_audit_knowledge"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditRun(Base):
    __tablename__ = "release_audit_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    service_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    pipeline_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    diff_json: Mapped[str] = mapped_column(Text, nullable=False)
    trace_json: Mapped[str] = mapped_column(Text, nullable=False)
    report_md: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditSetting(Base):
    __tablename__ = "release_audit_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class ReleaseStandardPipeline(Base):
    """Reusable delivery pipeline template. mock_test and production are separate types."""

    __tablename__ = "release_standard_pipelines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    pipeline_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # mock_test / production
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    stages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ReleaseDeploymentRun(Base):
    __tablename__ = "release_deployment_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pipeline_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("release_standard_pipelines.id", ondelete="SET NULL"), nullable=True, index=True
    )
    pipeline_name: Mapped[str] = mapped_column(String(160), nullable=False)
    pipeline_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    image_digest: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running", index=True)
    stages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    logs_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    approval_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseProductionApproval(Base):
    __tablename__ = "release_production_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    document_content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", index=True
    )  # pending / approved / rejected
    submitted_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    review_comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ReleaseBatchDeployment(Base):
    __tablename__ = "release_batch_deployments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    release_date: Mapped[str] = mapped_column(String(10), nullable=False, default="", index=True)
    version: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    image_digest: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    environment: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # mock_test / production
    hosts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running", index=True)
    total_hosts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    approval_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)
