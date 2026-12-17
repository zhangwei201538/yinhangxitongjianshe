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
    tofu_policy = Column(String(32), default="record")  # record / auto / reject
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
