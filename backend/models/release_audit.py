"""Release audit, standardized delivery and approval domain models."""
from sqlalchemy import (
    Boolean,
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


class ReleaseAuditAsset(Base):
    """Scoped release environment variable: category + application + release_date + key."""

    __tablename__ = "release_audit_env_assets"
    __table_args__ = (
        UniqueConstraint(
            "category", "service_name", "release_date", "item_key",
            name="uq_release_env_asset_identity",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(32), nullable=False, index=True)
    service_name = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    item_key = Column(String(256), nullable=False)
    item_value = Column(Text, nullable=False)
    status = Column(String(32), nullable=False, default="healthy")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ReleaseAuditAssetHistory(Base):
    __tablename__ = "release_audit_env_history"

    id = Column(Integer, primary_key=True, index=True)
    asset_id = Column(Integer, ForeignKey("release_audit_env_assets.id", ondelete="SET NULL"), nullable=True)
    old_category = Column(String(32), nullable=True)
    old_service_name = Column(String(128), nullable=True)
    old_release_date = Column(String(10), nullable=True)
    old_item_key = Column(String(256), nullable=True)
    old_item_value = Column(Text, nullable=True)
    old_status = Column(String(32), nullable=True)
    new_category = Column(String(32), nullable=False, index=True)
    new_service_name = Column(String(128), nullable=False, index=True)
    new_release_date = Column(String(10), nullable=False, default="", index=True)
    new_item_key = Column(String(256), nullable=False)
    new_item_value = Column(Text, nullable=False)
    new_status = Column(String(32), nullable=False)
    changed_at = Column(DateTime, nullable=False, default=utc_now)


class ReleaseAuditPipeline(Base):
    __tablename__ = "release_audit_pipelines"

    id = Column(Integer, primary_key=True, index=True)
    commit_id = Column(String(64), nullable=False)
    branch = Column(String(128), nullable=False)
    author = Column(String(128), nullable=False)
    service_name = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    commit_msg = Column(String(500), nullable=False)
    git_diff = Column(Text, nullable=False, default="")
    paas_status = Column(String(64), nullable=False, default="DEPLOYED_TEST_SUCCESS")
    deploy_env = Column(String(32), nullable=False, default="test")
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditKnowledge(Base):
    __tablename__ = "release_audit_knowledge"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    category = Column(String(64), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditRun(Base):
    __tablename__ = "release_audit_runs"

    id = Column(Integer, primary_key=True, index=True)
    service_name = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    pipeline_id = Column(Integer, nullable=True, index=True)
    verdict = Column(String(16), nullable=False, index=True)
    summary = Column(Text, nullable=False)
    diff_json = Column(Text, nullable=False)
    trace_json = Column(Text, nullable=False)
    report_md = Column(Text, nullable=False)
    created_by = Column(String(64), nullable=False, default="system")
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseAuditSetting(Base):
    __tablename__ = "release_audit_settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=False)


class ReleaseStandardPipeline(Base):
    """Reusable delivery pipeline template. mock_test and production are separate types."""

    __tablename__ = "release_standard_pipelines"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(160), nullable=False, unique=True)
    pipeline_type = Column(String(24), nullable=False, index=True)  # mock_test / production
    description = Column(Text, nullable=False, default="")
    stages_json = Column(Text, nullable=False, default="[]")
    requires_approval = Column(Boolean, nullable=False, default=False)
    enabled = Column(Boolean, nullable=False, default=True)
    created_by = Column(String(64), nullable=False, default="system")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ReleaseDeploymentRun(Base):
    __tablename__ = "release_deployment_runs"

    id = Column(Integer, primary_key=True, index=True)
    pipeline_id = Column(Integer, ForeignKey("release_standard_pipelines.id", ondelete="SET NULL"), nullable=True, index=True)
    pipeline_name = Column(String(160), nullable=False)
    pipeline_type = Column(String(24), nullable=False, index=True)
    application = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    status = Column(String(24), nullable=False, default="running", index=True)
    stages_json = Column(Text, nullable=False, default="[]")
    logs_json = Column(Text, nullable=False, default="[]")
    requested_by = Column(String(64), nullable=False, default="system")
    approval_id = Column(Integer, nullable=True)
    note = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, nullable=False, default=utc_now)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)


class ReleaseProductionApproval(Base):
    __tablename__ = "release_production_approvals"

    id = Column(Integer, primary_key=True, index=True)
    application = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    title = Column(String(200), nullable=False)
    document_content = Column(Text, nullable=False)
    status = Column(String(24), nullable=False, default="pending", index=True)  # pending / approved / rejected
    submitted_by = Column(String(64), nullable=False, default="system")
    reviewed_by = Column(String(64), nullable=True)
    review_comment = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    reviewed_at = Column(DateTime, nullable=True)


class ReleaseBatchDeployment(Base):
    __tablename__ = "release_batch_deployments"

    id = Column(Integer, primary_key=True, index=True)
    application = Column(String(128), nullable=False, index=True)
    release_date = Column(String(10), nullable=False, default="", index=True)
    environment = Column(String(24), nullable=False, index=True)  # mock_test / production
    hosts_json = Column(Text, nullable=False, default="[]")
    results_json = Column(Text, nullable=False, default="[]")
    status = Column(String(24), nullable=False, default="running", index=True)
    total_hosts = Column(Integer, nullable=False, default=0)
    success_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    requested_by = Column(String(64), nullable=False, default="system")
    approval_id = Column(Integer, nullable=True)
    note = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, nullable=False, default=utc_now)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
