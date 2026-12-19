"""Data models for the standalone Infrastructure & Operations Center (bank-infra-ops)."""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class InfraCluster(Base):
    __tablename__ = "infra_clusters"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    description = Column(String(255), default="")
    region = Column(String(64), default="张江 / 亦庄")
    created_at = Column(DateTime, default=utc_now, index=True)

    hosts = relationship("InfraHost", back_populates="cluster", cascade="all, delete-orphan")


class InfraHost(Base):
    __tablename__ = "infra_hosts"

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostname = Column(String(128), unique=True, nullable=False, index=True)
    role = Column(String(64), default="应用节点")
    ip = Column(String(64), nullable=False)
    port = Column(Integer, default=22)
    ssh_user = Column(String(64), default="ops")
    conn_timeout = Column(Integer, default=10)
    # First-seen host keys are never auto-trusted. ``auto`` is retired; existing
    # rows are migrated to ``reject`` + ``key_state='pending'`` by migration 25.
    tofu_policy = Column(String(32), default="reject")  # reject / record
    idc = Column(String(64), default="张江")
    env = Column(String(32), default="生产")  # 生产 / 预发 / 灾备
    spec = Column(String(64), default="")
    os_info = Column(String(128), default="")
    key_state = Column(String(32), default="trusted")  # trusted / pending / expired
    fingerprint = Column(String(128), default="")
    latency_ms = Column(Float, nullable=True)
    status = Column(String(32), default="online", index=True)  # online / degraded / offline
    cpu_usage = Column(Float, nullable=True)
    mem_usage = Column(Float, nullable=True)
    disk_usage = Column(Float, nullable=True)
    last_inspected_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    cluster = relationship("InfraCluster", back_populates="hosts")
    inspections = relationship(
        "HostInspection", back_populates="host", cascade="all, delete-orphan"
    )


class HostInspection(Base):
    __tablename__ = "infra_host_inspections"

    id = Column(Integer, primary_key=True, index=True)
    host_id = Column(
        Integer, ForeignKey("infra_hosts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cluster_id = Column(Integer, nullable=False, index=True)
    hostname = Column(String(128), default="")
    status = Column(String(32), default="passed")  # passed / warning / failed
    summary = Column(String(512), default="")
    metrics_json = Column(Text, default="{}")
    issues_json = Column(Text, default="[]")
    inspected_by = Column(String(64), default="system")
    inspected_at = Column(DateTime, default=utc_now, index=True)

    host = relationship("InfraHost", back_populates="inspections")


class DrDrill(Base):
    __tablename__ = "infra_dr_drills"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    cluster_id = Column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = Column(String(160), nullable=False)
    mode = Column(String(32), default="switchover")  # switchover / failback
    status = Column(String(32), default="planned", index=True)  # planned / running / completed / rolled_back / failed
    target_rpo_seconds = Column(Integer, default=0)
    target_rto_seconds = Column(Integer, default=300)
    actual_rpo_seconds = Column(Integer, nullable=True)
    actual_rto_seconds = Column(Integer, nullable=True)
    steps_json = Column(Text, default="[]")
    note = Column(Text, default="")
    started_by = Column(String(64), default="")
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)


class MiddlewareParam(Base):
    __tablename__ = "infra_middleware_params"

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component = Column(String(64), nullable=False, index=True)  # Nginx / Tomcat / Redis / Kafka / DM8 ...
    instance = Column(String(128), default="")
    env = Column(String(32), default="生产", index=True)
    param_key = Column(String(128), nullable=False, index=True)
    param_value = Column(String(512), nullable=False)
    unit = Column(String(32), default="")
    risk_level = Column(String(16), default="medium")  # low / medium / high
    description = Column(String(512), default="")
    updated_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class NetworkPolicy(Base):
    __tablename__ = "infra_network_policies"

    id = Column(Integer, primary_key=True, index=True)
    cluster_id = Column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = Column(String(128), nullable=False)
    kind = Column(String(32), default="network", index=True)  # network / gateway
    source = Column(String(128), default="")
    destination = Column(String(128), default="")
    port = Column(Integer, nullable=True)
    protocol = Column(String(16), default="TCP")
    action = Column(String(16), default="allow")  # allow / deny
    priority = Column(Integer, default=100)
    tls_mode = Column(String(64), default="")  # e.g. 内部 CA · 自动续期
    enabled = Column(Boolean, default=True, index=True)
    description = Column(String(512), default="")
    updated_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)


class ChangeWindow(Base):
    """Change freeze window (封网/冻结窗口) enforced for high-impact operations."""

    __tablename__ = "change_windows"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(160), nullable=False)
    reason = Column(Text, default="")
    scope = Column(String(32), default="all", index=True)  # all / batch / infra
    starts_at = Column(DateTime, nullable=False, index=True)
    ends_at = Column(DateTime, nullable=False, index=True)
    enabled = Column(Boolean, default=True, index=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)


class ChangeTicket(Base):
    """Pre-approved CR change ticket that can exempt an operation from freeze/CR gates."""

    __tablename__ = "change_tickets"

    id = Column(Integer, primary_key=True, index=True)
    ticket_no = Column(String(64), unique=True, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    scope = Column(String(32), default="all", index=True)  # all / batch / infra
    status = Column(String(24), default="approved", index=True)  # approved / revoked / closed
    valid_from = Column(DateTime, nullable=False, index=True)
    valid_until = Column(DateTime, nullable=False, index=True)
    note = Column(String(1000), default="")
    created_by = Column(String(64), default="")
    revoked_by = Column(String(64), default="")
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, index=True)


class CmdbDependency(Base):
    """Directed dependency edge: ``source`` depends on ``target``.

    Upstream impact therefore traverses edges in reverse (target -> callers/consumers).
    """

    __tablename__ = "cmdb_dependencies"

    id = Column(Integer, primary_key=True, index=True)
    source_type = Column(String(24), nullable=False, index=True)  # application / middleware / host / cluster
    source_id = Column(String(160), nullable=False, index=True)
    source_name = Column(String(160), nullable=False, default="")
    target_type = Column(String(24), nullable=False, index=True)
    target_id = Column(String(160), nullable=False, index=True)
    target_name = Column(String(160), nullable=False, default="")
    relation_type = Column(String(32), nullable=False, default="depends_on")
    criticality = Column(String(16), nullable=False, default="medium")
    description = Column(Text, default="")
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=utc_now, index=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
