from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from backend.core.crypto import EncryptedText
from backend.core.database import Base
from backend.core.time_utils import utc_now


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, index=True, nullable=False)
    password_hash = Column(String(256), nullable=False)
    full_name = Column(String(128), default="")
    role = Column(String(32), default="viewer")  # admin / operator / viewer
    email = Column(String(128), default="")
    is_active = Column(Boolean, default=True)
    # AAM/OIDC subject. Local accounts keep this NULL; AAM accounts are linked by
    # immutable subject rather than by a mutable username or email claim.
    aam_subject = Column(String(255), unique=True, nullable=True, index=True)
    # Incremented on password reset/change, disable/enable and role change; embedded in JWTs
    # and WS tickets so every previously minted credential is rejected immediately.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=utc_now)
    last_login_at = Column(DateTime, nullable=True)


class ServerAsset(Base):
    __tablename__ = "server_assets"

    id = Column(Integer, primary_key=True, index=True)
    hostname = Column(String(128), unique=True, index=True, nullable=False)
    ip = Column(String(64), index=True, nullable=False)
    port = Column(Integer, default=22)
    ssh_user = Column(String(64), default="root")
    auth_type = Column(String(32), default="simulated")  # local / password / key / simulated
    ssh_password = Column(EncryptedText, default="")
    ssh_key = Column(EncryptedText, default="")
    # SHA256:... fingerprint explicitly confirmed by an admin; empty means connections are refused.
    ssh_host_key_fingerprint = Column(String(128), nullable=False, default="", server_default="")
    # 中性默认值：未填写的硬件信息保持“未知”，由前端显示为 “—”，
    # SSH 采集成功后可自动回填（只回填空值/0，不覆盖人工填写）。
    group_name = Column(String(64), index=True, default="未分组")
    region = Column(String(64), default="")
    os_info = Column(String(128), default="")
    cpu_cores = Column(Integer, default=0)
    memory_gb = Column(Float, default=0.0)
    disk_gb = Column(Float, default=0.0)
    tags = Column(Text, default="[]")  # JSON list
    status = Column(String(32), index=True, default="online")  # online / warning / critical / offline
    cpu_usage = Column(Float, default=0.0)
    mem_usage = Column(Float, default=0.0)
    disk_usage = Column(Float, default=0.0)
    disk_io_mbps = Column(Float, default=0.0)
    net_in_kbps = Column(Float, default=0.0)
    net_out_kbps = Column(Float, default=0.0)
    load_avg = Column(Float, default=0.0)
    services_json = Column(Text, default="{}")  # JSON dict: {"nginx": "up", ...}
    description = Column(Text, default="")
    last_heartbeat = Column(DateTime, default=utc_now)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    asset_id = Column(Integer, ForeignKey("server_assets.id", ondelete="CASCADE"), index=True)
    hostname = Column(String(128), index=True)
    cpu_usage = Column(Float, default=0.0)
    mem_usage = Column(Float, default=0.0)
    disk_usage = Column(Float, default=0.0)
    disk_io_mbps = Column(Float, default=0.0)
    net_in_kbps = Column(Float, default=0.0)
    net_out_kbps = Column(Float, default=0.0)
    load_avg = Column(Float, default=0.0)
    recorded_at = Column(DateTime, default=utc_now, index=True)


class SystemLog(Base):
    __tablename__ = "system_logs"

    id = Column(Integer, primary_key=True, index=True)
    asset_id = Column(Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    hostname = Column(String(128), index=True, default="control-plane-01")
    service = Column(String(64), index=True, default="systemd")
    level = Column(String(16), index=True, default="INFO")  # INFO / WARN / ERROR / CRITICAL
    message = Column(Text, nullable=False)
    source = Column(String(128), default="/var/log/syslog")
    created_at = Column(DateTime, default=utc_now, index=True)


class NotificationChannel(Base):
    __tablename__ = "notification_channels"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), unique=True, nullable=False)
    channel_type = Column(String(32), nullable=False)  # webhook / dingtalk / wecom / email
    config_json = Column(EncryptedText, default="{}")
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), unique=True, nullable=False)
    metric = Column(String(64), nullable=False)  # cpu_usage / mem_usage / disk_usage / load_avg / offline
    operator = Column(String(8), default=">=")
    threshold = Column(Float, default=85.0)
    severity = Column(String(32), default="warning")  # info / warning / critical
    target_group = Column(String(64), default="ALL")
    silence_minutes = Column(Integer, default=0)  # >0 表示静默中
    silenced_until = Column(DateTime, nullable=True)
    denoise_window_seconds = Column(Integer, default=180)
    for_seconds = Column(Integer, default=0)  # 持续满足阈值多少秒后才触发，0 表示立即触发
    notify_on_resolve = Column(Boolean, default=True)  # 条件恢复时是否向绑定渠道发送恢复通知
    enabled = Column(Boolean, default=True)
    channel_ids = Column(Text, default="[]")  # JSON list of NotificationChannel IDs
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class AlertEvent(Base):
    __tablename__ = "alert_events"

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, ForeignKey("alert_rules.id", ondelete="SET NULL"), nullable=True, index=True)
    rule_name = Column(String(128), nullable=False)
    asset_id = Column(Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    hostname = Column(String(128), index=True)
    severity = Column(String(32), index=True, default="warning")
    metric = Column(String(64), default="cpu_usage")
    current_value = Column(Float, default=0.0)
    threshold = Column(Float, default=85.0)
    message = Column(Text, nullable=False)
    status = Column(String(32), index=True, default="firing")  # firing / acknowledged / resolved
    dispatch_status = Column(Text, default="")
    fired_at = Column(DateTime, default=utc_now, index=True)
    acknowledged_by = Column(String(64), nullable=True)
    resolved_at = Column(DateTime, nullable=True)


class BatchJob(Base):
    __tablename__ = "batch_jobs"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    execution_type = Column(String(32), default="command")  # command / script
    command = Column(Text, nullable=False)
    target_asset_ids = Column(Text, default="[]")  # JSON list
    status = Column(
        String(32), index=True, default="pending"
    )  # pending / running / completed / partial_failed / failed
    total_targets = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)
    operator = Column(String(64), default="admin")
    duration_ms = Column(Integer, default=0)
    created_at = Column(DateTime, default=utc_now, index=True)
    finished_at = Column(DateTime, nullable=True)

    results = relationship("BatchJobResult", back_populates="job", cascade="all, delete-orphan")


class BatchJobResult(Base):
    __tablename__ = "batch_job_results"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("batch_jobs.id", ondelete="CASCADE"), index=True)
    asset_id = Column(Integer, ForeignKey("server_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    hostname = Column(String(128))
    ip = Column(String(64))
    status = Column(String(32), default="success")  # success / failed / timeout
    exit_code = Column(Integer, default=0)
    stdout = Column(Text, default="")
    stderr = Column(Text, default="")
    duration_ms = Column(Integer, default=0)
    executed_at = Column(DateTime, default=utc_now)

    job = relationship("BatchJob", back_populates="results")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), index=True, default="system")
    module = Column(String(32), index=True, default="SYSTEM")  # AUTH / CMDB / ALERT / BATCH / SSH / SYSTEM
    action = Column(String(64), index=True, nullable=False)
    target = Column(String(256), default="")
    detail = Column(Text, default="")
    client_ip = Column(String(64), default="127.0.0.1")
    status = Column(String(16), default="success")  # success / failed
    # Request-wide trace key; also appended into the hashed detail via record_audit.
    correlation_id = Column(String(128), nullable=True, index=True)
    prev_hash = Column(String(64), nullable=True)
    entry_hash = Column(String(64), nullable=True)
    # The application an entry concerns, when there is one; lets audit logs be filtered per app.
    app_id = Column(Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, default=utc_now, index=True)


class AuditChainHead(Base):
    """Single-row head pointer for the tamper-evident audit hash chain."""

    __tablename__ = "audit_chain_head"

    id = Column(Integer, primary_key=True)
    last_hash = Column(String(64), nullable=False, default="0" * 64)
    last_id = Column(Integer, nullable=True)


class OpsSeedLock(Base):
    """Single-row cross-process lock serializing first-start demo seeding."""

    __tablename__ = "ops_seed_lock"

    id = Column(Integer, primary_key=True)
    acquired_at = Column(DateTime, nullable=True)
    owner = Column(String(128), nullable=True)
