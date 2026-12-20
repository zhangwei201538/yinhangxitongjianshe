from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.crypto import EncryptedText
from backend.core.database import Base
from backend.core.time_utils import utc_now


class Application(Base):
    """CMDB 纳管的应用档案，作为银行统一运维平台的核心隔离边界。"""

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    department: Mapped[Optional[str]] = mapped_column(String(128), default="")
    # A/B/C = 核心/重要/一般；tier1/tier2/tier3 为向后兼容别名（映射 A/B/C）。
    tier: Mapped[Optional[str]] = mapped_column(String(32), default="tier2")
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    owner_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    # 三角色负责人（规范 §7.1）：开发 / 测试 / 运维负责人均可审批本应用的权限申请
    dev_owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    dev_owner_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    qa_owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    qa_owner_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    ops_owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ops_owner_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    description: Mapped[Optional[str]] = mapped_column(Text, default="")

    # 三环境容器镜像库地址
    dev_registry: Mapped[Optional[str]] = mapped_column(String(256), default="")
    preprod_registry: Mapped[Optional[str]] = mapped_column(String(256), default="")
    prod_registry: Mapped[Optional[str]] = mapped_column(String(256), default="")

    # PaaS / GitOps 外部联动绑定（Gitea / Coolify / Traefik）
    gitea_repo: Mapped[Optional[str]] = mapped_column(String(256), default="")
    coolify_app_uuid: Mapped[Optional[str]] = mapped_column(String(128), default="", index=True)
    traefik_domain: Mapped[Optional[str]] = mapped_column(String(256), default="")

    # 系统架构图（支持 Mermaid 文本或上传图片）
    architecture_type: Mapped[Optional[str]] = mapped_column(String(32), default="mermaid")  # mermaid / image
    architecture_mermaid: Mapped[Optional[str]] = mapped_column(Text, default="")
    architecture_image_path: Mapped[Optional[str]] = mapped_column(String(512), default="")
    architecture_image_url: Mapped[Optional[str]] = mapped_column(String(512), default="")

    status: Mapped[Optional[str]] = mapped_column(String(32), index=True, default="active")  # active / archived
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    server_bindings: Mapped[list[AppServer]] = relationship(
        "AppServer", back_populates="application", cascade="all, delete-orphan"
    )
    permissions: Mapped[list[AppPermission]] = relationship(
        "AppPermission", back_populates="application", cascade="all, delete-orphan"
    )
    permission_requests: Mapped[list[PermissionRequest]] = relationship(
        "PermissionRequest", back_populates="application", cascade="all, delete-orphan"
    )
    announcements: Mapped[list[AppAnnouncement]] = relationship(
        "AppAnnouncement", back_populates="application", cascade="all, delete-orphan"
    )
    variables: Mapped[list[AppVariable]] = relationship(
        "AppVariable", back_populates="application", cascade="all, delete-orphan"
    )
    variable_import_logs: Mapped[list[VariableImportLog]] = relationship(
        "VariableImportLog", back_populates="application", cascade="all, delete-orphan"
    )
    image_records: Mapped[list[ImageRecord]] = relationship(
        "ImageRecord", back_populates="application", cascade="all, delete-orphan"
    )
    image_promotions: Mapped[list[ImagePromotion]] = relationship(
        "ImagePromotion", back_populates="application", cascade="all, delete-orphan"
    )
    release_bundles: Mapped[list[ReleaseBundle]] = relationship(
        "ReleaseBundle", back_populates="application", cascade="all, delete-orphan"
    )
    visual_pipelines: Mapped[list[VisualPipeline]] = relationship(
        "VisualPipeline", back_populates="application", cascade="all, delete-orphan"
    )
    pipeline_runs: Mapped[list[PipelineRun]] = relationship(
        "PipelineRun", back_populates="application", cascade="all, delete-orphan"
    )
    collaborations: Mapped[list[AlertCollaboration]] = relationship(
        "AlertCollaboration", back_populates="application", cascade="all, delete-orphan"
    )
    wiki_pages: Mapped[list[WikiPage]] = relationship(
        "WikiPage", back_populates="application", cascade="all, delete-orphan"
    )


class AppServer(Base):
    """应用与 CMDB 服务器资产的多对多环境绑定关系。"""

    __tablename__ = "app_servers"
    __table_args__ = (UniqueConstraint("app_id", "server_id", "env", name="uq_app_servers_app_server_env"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    server_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    env: Mapped[Optional[str]] = mapped_column(String(32), default="prod", index=True)  # dev / preprod / prod
    role_label: Mapped[Optional[str]] = mapped_column(String(64), default="")  # app / db / cache / gateway
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="server_bindings")


class AppPermission(Base):
    """应用级 RBAC 授权表：四角色 dev / qa / ops / viewer + 环境范围 + 有效期。"""

    __tablename__ = "app_permissions"
    __table_args__ = (UniqueConstraint("app_id", "user_id", "role", name="uq_app_permissions_app_user_role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # dev / qa / ops / viewer
    envs: Mapped[Optional[str]] = mapped_column(String(128), default="dev,preprod,prod")  # comma-separated env list
    granted_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True, index=True
    )  # naive UTC; None = no expiry
    is_active: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="permissions")


class PermissionRequest(Base):
    """右上角用户入口提交的应用权限申请单与审批流记录。"""

    __tablename__ = "permission_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    applicant_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    applicant_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    role: Mapped[str] = mapped_column(String(32), nullable=False)  # dev / qa / ops / viewer
    envs: Mapped[Optional[str]] = mapped_column(String(128), default="dev")
    duration_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    requested_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, default="")
    status: Mapped[Optional[str]] = mapped_column(
        String(32), default="pending", index=True
    )  # pending / approved / rejected
    reviewer_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewer_username: Mapped[Optional[str]] = mapped_column(String(64), default="")
    review_comment: Mapped[Optional[str]] = mapped_column(Text, default="")
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="permission_requests")


class AppAnnouncement(Base):
    """应用级公告与系统预计更新时间窗口。"""

    __tablename__ = "app_announcements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[Optional[str]] = mapped_column(Text, default="")
    planned_update_time: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    env: Mapped[Optional[str]] = mapped_column(String(32), default="prod")  # dev / preprod / prod / all
    severity: Mapped[Optional[str]] = mapped_column(String(32), default="info")  # info / warning / critical
    is_pinned: Mapped[Optional[bool]] = mapped_column(Boolean, default=False)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="announcements")


class AppVariable(Base):
    """分层分级变量表：支持 dynamic/paas/non_paas、公共级/节点级、环境级/版本级继承覆盖。"""

    __tablename__ = "app_variables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    var_type: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True, default="paas"
    )  # dynamic / paas / non_paas
    level: Mapped[str] = mapped_column(String(32), nullable=False, index=True, default="common")  # common / node
    target_node_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    paas_group: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default="")
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True, default="env")  # env / version
    scope_ref: Mapped[str] = mapped_column(String(128), nullable=False, index=True)  # dev/preprod/prod or version ref
    key: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    value_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")  # Fernet-encrypted via backend.core.crypto
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[Optional[str]] = mapped_column(Text, default="")
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="variables")


class VariableImportLog(Base):
    """变量 Excel 批量导入审计与统计记录。"""

    __tablename__ = "variable_import_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, default="env")
    scope_ref: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    filename: Mapped[Optional[str]] = mapped_column(String(256), default="")
    operator: Mapped[Optional[str]] = mapped_column(String(64), default="")
    added_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    updated_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    skipped_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    error_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    change_reason: Mapped[Optional[str]] = mapped_column(Text, default="")
    summary_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="variable_import_logs")


class ImageRecord(Base):
    """三环境容器镜像记录表：dev / preprod / prod，锁定 SHA256 Digest 与溯源链路。"""

    __tablename__ = "image_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    env: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # dev / preprod / prod
    registry_url: Mapped[Optional[str]] = mapped_column(String(256), default="")
    image_name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    image_tag: Mapped[str] = mapped_column(String(128), nullable=False)
    image_digest: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    git_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default="")
    source_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    pushed_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="image_records")


class ReleaseBundle(Base):
    """测试签核后的不可篡改冻结发布包，包含变量修改手册、改造内容、程序版本包介质三大件。"""

    __tablename__ = "release_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_ref: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    image_record_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    image_digest: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    change_content_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    variable_manual_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    artifact_media_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    qa_diff_report_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    qa_signed_by: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    qa_signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    bundle_sha256: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    is_frozen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="release_bundles")


class ImagePromotion(Base):
    """三环境镜像晋级流水记录（dev -> preprod -> prod），支持 simulation 与 harbor 模式。"""

    __tablename__ = "image_promotions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    target_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_env: Mapped[str] = mapped_column(String(32), nullable=False)
    target_env: Mapped[str] = mapped_column(String(32), nullable=False)
    image_digest: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    bundle_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("release_bundles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="simulation")  # simulation / harbor
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")  # success / failed / rejected
    promoted_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    application: Mapped[list[Application]] = relationship("Application", back_populates="image_promotions")


class VisualPipeline(Base):
    """傻瓜式可视化流水线定义：纯结构化积木阶段/步骤 JSON，无需手写 YAML。"""

    __tablename__ = "visual_pipelines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, default="")
    template_key: Mapped[Optional[str]] = mapped_column(String(64), default="", index=True)
    stages_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="simulation")  # simulation / live
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="visual_pipelines")
    runs: Mapped[list[PipelineRun]] = relationship(
        "PipelineRun", back_populates="pipeline", cascade="all, delete-orphan"
    )


class PipelineRun(Base):
    """可视化流水线运行实例：记录三角色 SoD 操作人、三环境镜像、冻结包与发布公告。"""

    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    pipeline_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("visual_pipelines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_ref: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    change_summary: Mapped[Optional[str]] = mapped_column(Text, default="")
    change_doc: Mapped[Optional[str]] = mapped_column(Text, default="")
    # running | waiting_qa | waiting_approval | succeeded | failed | rolled_back
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running", index=True)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="simulation")
    submitted_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    qa_signed_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ops_approved_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    dev_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    preprod_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    prod_image_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("image_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    bundle_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("release_bundles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    announcement_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("app_announcements.id", ondelete="SET NULL"), nullable=True, index=True
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    pipeline: Mapped[list[VisualPipeline]] = relationship("VisualPipeline", back_populates="runs")
    application: Mapped[list[Application]] = relationship("Application", back_populates="pipeline_runs")
    step_runs: Mapped[list[PipelineStepRun]] = relationship(
        "PipelineStepRun",
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="(PipelineStepRun.stage_index, PipelineStepRun.step_index, PipelineStepRun.id)",
    )


class PipelineStepRun(Base):
    """可视化流水线单步执行日志与结构化输出。"""

    __tablename__ = "pipeline_step_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    run_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    step_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # pending | running | waiting | succeeded | failed | skipped
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    logs: Mapped[Optional[str]] = mapped_column(Text, default="")
    output_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    actor_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    run: Mapped[list[PipelineRun]] = relationship("PipelineRun", back_populates="step_runs")


class AlertCollaboration(Base):
    """监控告警协同单：支持从告警一键发起、@人协作排障与结案沉淀为 Wiki 故障复盘。"""

    __tablename__ = "alert_collaborations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alert_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("alert_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="warning", index=True)
    # open | investigating | resolved
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open", index=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, default="")
    assignee_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    promoted_wiki_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("wiki_pages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="collaborations")
    comments: Mapped[list[CollaborationComment]] = relationship(
        "CollaborationComment",
        back_populates="collaboration",
        cascade="all, delete-orphan",
        order_by="(CollaborationComment.created_at, CollaborationComment.id)",
    )


class CollaborationComment(Base):
    """告警协同评论记录，自动解析 @username 并触发站内消息提醒。"""

    __tablename__ = "collaboration_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    collaboration_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("alert_collaborations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    mentions_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    collaboration: Mapped[list[AlertCollaboration]] = relationship("AlertCollaboration", back_populates="comments")


class Notification(Base):
    """站内消息通知中心：支持 mention / permission / pipeline / alert 分类。"""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # mention | permission | pipeline | alert
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="mention", index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[Optional[str]] = mapped_column(Text, default="")
    link_path: Mapped[Optional[str]] = mapped_column(String(256), default="")
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class WikiPage(Base):
    """独立业务应用 Wiki 页面：按应用权限隔离，支持目录树与故障复盘沉淀。"""

    __tablename__ = "wiki_pages"
    __table_args__ = (UniqueConstraint("app_id", "slug", name="uq_wiki_pages_app_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("wiki_pages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    # overview | api | deploy | runbook | postmortem
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="overview", index=True)
    content_md: Mapped[Optional[str]] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    application: Mapped[list[Application]] = relationship("Application", back_populates="wiki_pages")


class WikiPageVersion(Base):
    """每次内容变更留下的不可变快照：支持查看历史与按版本恢复。"""

    __tablename__ = "wiki_page_versions"
    __table_args__ = (UniqueConstraint("page_id", "version", name="uq_wiki_page_versions_page_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    page_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("wiki_pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    content_md: Mapped[Optional[str]] = mapped_column(Text, default="")
    content_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class WikiImage(Base):
    """Wiki 页面内上传的图片元数据；文件本身存放在 UPLOAD_DIR/wiki/<app_id>/<page_id>/ 下。"""

    __tablename__ = "wiki_images"
    __table_args__ = (UniqueConstraint("page_id", "name", name="uq_wiki_images_page_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    app_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("wiki_pages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    original_name: Mapped[Optional[str]] = mapped_column(String(255), default="")
    content_type: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploaded_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class SoftwarePackage(Base):
    """行内软件与升级包制品库：支持 ≤500MB 流式上传与多 GB NAS/内网 URL 登记双模式。"""

    __tablename__ = "software_packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    # runtime | dev_tool | database | middleware_patch | os_patch
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="runtime", index=True)
    version: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    os_arch: Mapped[Optional[str]] = mapped_column(String(64), default="linux-x86_64")
    # upload | external_url
    storage_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="upload", index=True)
    file_path: Mapped[Optional[str]] = mapped_column(String(512), default="")
    external_url: Mapped[Optional[str]] = mapped_column(String(1024), default="")
    file_size: Mapped[Optional[int]] = mapped_column(BigInteger, default=0)
    sha256: Mapped[Optional[str]] = mapped_column(String(128), default="", index=True)
    is_baseline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    # active | archived
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active", index=True)
    release_notes: Mapped[Optional[str]] = mapped_column(Text, default="")
    uploaded_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    downloads: Mapped[list[SoftwareDownload]] = relationship(
        "SoftwareDownload",
        back_populates="package",
        cascade="all, delete-orphan",
    )


class SoftwareDownload(Base):
    """软件与升级包下载审计明细表（覆盖直传下载与外链登记两种模式）。"""

    __tablename__ = "software_downloads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("software_packages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_ip: Mapped[Optional[str]] = mapped_column(String(64), default="")
    downloaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    package: Mapped[list[SoftwarePackage]] = relationship("SoftwarePackage", back_populates="downloads")


class PaasIntegration(Base):
    """PaaS / GitOps 平台级集成配置（Gitea、Coolify、Traefik 代理）。"""

    __tablename__ = "paas_integrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    gitea_url: Mapped[Optional[str]] = mapped_column(String(512), default="")
    gitea_token: Mapped[Optional[str]] = mapped_column(EncryptedText, default="")
    coolify_url: Mapped[Optional[str]] = mapped_column(String(512), default="")
    coolify_token: Mapped[Optional[str]] = mapped_column(EncryptedText, default="")
    traefik_api_url: Mapped[Optional[str]] = mapped_column(String(512), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_check_status: Mapped[Optional[str]] = mapped_column(String(64), default="")
    last_check_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
