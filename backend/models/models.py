from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.crypto import EncryptedText
from backend.core.database import Base
from backend.core.time_utils import utc_now


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(128), default="")
    role: Mapped[Optional[str]] = mapped_column(String(32), default="viewer")  # admin / operator / viewer
    email: Mapped[Optional[str]] = mapped_column(String(128), default="")
    is_active: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    # AAM/OIDC subject. Local accounts keep this NULL; AAM accounts are linked by
    # immutable subject rather than by a mutable username or email claim.
    aam_subject: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True, index=True)
    # Incremented on password reset/change, disable/enable and role change; embedded in JWTs
    # and WS tickets so every previously minted credential is rejected immediately.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ServerAsset(Base):
    __tablename__ = "server_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hostname: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    port: Mapped[Optional[int]] = mapped_column(Integer, default=22)
    ssh_user: Mapped[Optional[str]] = mapped_column(String(64), default="root")
    auth_type: Mapped[Optional[str]] = mapped_column(
        String(32), default="simulated"
    )  # local / password / key / simulated
    ssh_password: Mapped[Optional[str]] = mapped_column(EncryptedText, default="")
    ssh_key: Mapped[Optional[str]] = mapped_column(EncryptedText, default="")
    # SHA256:... fingerprint explicitly confirmed by an admin; empty means connections are refused.
    ssh_host_key_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    # 中性默认值：未填写的硬件信息保持“未知”，由前端显示为 “—”，
    # SSH 采集成功后可自动回填（只回填空值/0，不覆盖人工填写）。
    group_name: Mapped[Optional[str]] = mapped_column(String(64), index=True, default="未分组")
    region: Mapped[Optional[str]] = mapped_column(String(64), default="")
    os_info: Mapped[Optional[str]] = mapped_column(String(128), default="")
    cpu_cores: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    memory_gb: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    disk_gb: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    tags: Mapped[Optional[str]] = mapped_column(Text, default="[]")  # JSON list
    status: Mapped[Optional[str]] = mapped_column(
        String(32), index=True, default="online"
    )  # online / warning / critical / offline
    cpu_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    mem_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    disk_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    disk_io_mbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    net_in_kbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    net_out_kbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    load_avg: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    services_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")  # JSON dict: {"nginx": "up", ...}
    description: Mapped[Optional[str]] = mapped_column(Text, default="")
    last_heartbeat: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="CASCADE"), index=True
    )
    hostname: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    cpu_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    mem_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    disk_usage: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    disk_io_mbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    net_in_kbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    net_out_kbps: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    load_avg: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class SystemLog(Base):
    __tablename__ = "system_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    hostname: Mapped[Optional[str]] = mapped_column(String(128), index=True, default="control-plane-01")
    service: Mapped[Optional[str]] = mapped_column(String(64), index=True, default="systemd")
    level: Mapped[Optional[str]] = mapped_column(
        String(16), index=True, default="INFO"
    )  # INFO / WARN / ERROR / CRITICAL
    message: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[Optional[str]] = mapped_column(String(128), default="/var/log/syslog")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class NotificationChannel(Base):
    __tablename__ = "notification_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    channel_type: Mapped[str] = mapped_column(String(32), nullable=False)  # webhook / dingtalk / wecom / email
    config_json: Mapped[Optional[str]] = mapped_column(EncryptedText, default="{}")
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    metric: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # cpu_usage / mem_usage / disk_usage / load_avg / offline
    operator: Mapped[Optional[str]] = mapped_column(String(8), default=">=")
    threshold: Mapped[Optional[float]] = mapped_column(Float, default=85.0)
    severity: Mapped[Optional[str]] = mapped_column(String(32), default="warning")  # info / warning / critical
    target_group: Mapped[Optional[str]] = mapped_column(String(64), default="ALL")
    silence_minutes: Mapped[Optional[int]] = mapped_column(Integer, default=0)  # >0 表示静默中
    silenced_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    denoise_window_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=180)
    for_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=0)  # 持续满足阈值多少秒后才触发，0 表示立即触发
    notify_on_resolve: Mapped[Optional[bool]] = mapped_column(
        Boolean, default=True
    )  # 条件恢复时是否向绑定渠道发送恢复通知
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True)
    channel_ids: Mapped[Optional[str]] = mapped_column(Text, default="[]")  # JSON list of NotificationChannel IDs
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class AlertEvent(Base):
    __tablename__ = "alert_events"
    __table_args__ = (
        Index(
            "uq_alert_active_rule_asset",
            "rule_id",
            "asset_id",
            unique=True,
            sqlite_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NOT NULL AND asset_id IS NOT NULL"
            ),
            postgresql_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NOT NULL AND asset_id IS NOT NULL"
            ),
        ),
        Index(
            "uq_alert_active_manual_rule_host",
            "rule_id",
            "hostname",
            unique=True,
            sqlite_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NOT NULL AND asset_id IS NULL"
            ),
            postgresql_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NOT NULL AND asset_id IS NULL"
            ),
        ),
        Index(
            "uq_alert_active_secret_expiry",
            "rule_name",
            unique=True,
            sqlite_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NULL "
                "AND metric = 'secret_expiry_days'"
            ),
            postgresql_where=text(
                "status IN ('firing', 'acknowledged') AND rule_id IS NULL "
                "AND metric = 'secret_expiry_days'"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    rule_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("alert_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rule_name: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    hostname: Mapped[Optional[str]] = mapped_column(String(128), index=True)
    severity: Mapped[Optional[str]] = mapped_column(String(32), index=True, default="warning")
    metric: Mapped[Optional[str]] = mapped_column(String(64), default="cpu_usage")
    current_value: Mapped[Optional[float]] = mapped_column(Float, default=0.0)
    threshold: Mapped[Optional[float]] = mapped_column(Float, default=85.0)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[Optional[str]] = mapped_column(
        String(32), index=True, default="firing"
    )  # firing / acknowledged / resolved
    dispatch_status: Mapped[Optional[str]] = mapped_column(Text, default="")
    fired_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class NotificationOutbox(Base):
    """Durable per-event/channel delivery state with bounded, deferred retries."""

    __tablename__ = "alert_notification_outbox"
    __table_args__ = (
        UniqueConstraint("event_id", "channel_id", "kind", name="uq_alert_outbox_event_channel_kind"),
        Index("ix_alert_outbox_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("alert_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("notification_channels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="trigger")
    channel_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(2000), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, index=True)
    last_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class BatchJob(Base):
    __tablename__ = "batch_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    execution_type: Mapped[Optional[str]] = mapped_column(String(32), default="command")  # command / script
    command: Mapped[str] = mapped_column(Text, nullable=False)
    target_asset_ids: Mapped[Optional[str]] = mapped_column(Text, default="[]")  # JSON list
    status: Mapped[Optional[str]] = mapped_column(
        String(32), index=True, default="pending"
    )  # pending / running / completed / partial_failed / failed
    total_targets: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    success_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    failed_count: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    operator: Mapped[Optional[str]] = mapped_column(String(64), default="admin")
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    results: Mapped[list[BatchJobResult]] = relationship(
        "BatchJobResult", back_populates="job", cascade="all, delete-orphan"
    )


class BatchJobResult(Base):
    __tablename__ = "batch_job_results"
    __table_args__ = (UniqueConstraint("job_id", "hostname", name="uq_batch_result_job_hostname"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    job_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("batch_jobs.id", ondelete="CASCADE"), index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    hostname: Mapped[Optional[str]] = mapped_column(String(128))
    ip: Mapped[Optional[str]] = mapped_column(String(64))
    status: Mapped[Optional[str]] = mapped_column(String(32), default="success")  # success / failed / timeout
    exit_code: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    stdout: Mapped[Optional[str]] = mapped_column(Text, default="")
    stderr: Mapped[Optional[str]] = mapped_column(Text, default="")
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    executed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now)

    job: Mapped[list[BatchJob]] = relationship("BatchJob", back_populates="results")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), index=True, default="system")
    module: Mapped[Optional[str]] = mapped_column(
        String(32), index=True, default="SYSTEM"
    )  # AUTH / CMDB / ALERT / BATCH / SSH / SYSTEM
    action: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    target: Mapped[Optional[str]] = mapped_column(String(256), default="")
    detail: Mapped[Optional[str]] = mapped_column(Text, default="")
    client_ip: Mapped[Optional[str]] = mapped_column(String(64), default="127.0.0.1")
    status: Mapped[Optional[str]] = mapped_column(String(16), default="success")  # success / failed
    # Request-wide trace key; also appended into the hashed detail via record_audit.
    correlation_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    prev_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # The application an entry concerns, when there is one; lets audit logs be filtered per app.
    app_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class AuditChainHead(Base):
    """Single-row head pointer for the tamper-evident audit hash chain."""

    __tablename__ = "audit_chain_head"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="0" * 64)
    last_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class OpsSeedLock(Base):
    """Single-row cross-process lock serializing first-start demo seeding."""

    __tablename__ = "ops_seed_lock"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    acquired_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    owner: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
