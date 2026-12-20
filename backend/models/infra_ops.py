"""Data models for the standalone Infrastructure & Operations Center (bank-infra-ops)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.database import Base
from backend.core.time_utils import utc_now


class InfraCluster(Base):
    __tablename__ = "infra_clusters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(255), default="")
    region: Mapped[Optional[str]] = mapped_column(String(64), default="张江 / 亦庄")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    hosts: Mapped[list[InfraHost]] = relationship("InfraHost", back_populates="cluster", cascade="all, delete-orphan")


class InfraHost(Base):
    __tablename__ = "infra_hosts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    cluster_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostname: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    role: Mapped[Optional[str]] = mapped_column(String(64), default="应用节点")
    ip: Mapped[str] = mapped_column(String(64), nullable=False)
    port: Mapped[Optional[int]] = mapped_column(Integer, default=22)
    ssh_user: Mapped[Optional[str]] = mapped_column(String(64), default="ops")
    conn_timeout: Mapped[Optional[int]] = mapped_column(Integer, default=10)
    # First-seen host keys are never auto-trusted. ``auto`` is retired; existing
    # rows are migrated to ``reject`` + ``key_state='pending'`` by migration 25.
    tofu_policy: Mapped[Optional[str]] = mapped_column(String(32), default="reject")  # reject / record
    idc: Mapped[Optional[str]] = mapped_column(String(64), default="张江")
    env: Mapped[Optional[str]] = mapped_column(String(32), default="生产")  # 生产 / 预发 / 灾备
    spec: Mapped[Optional[str]] = mapped_column(String(64), default="")
    os_info: Mapped[Optional[str]] = mapped_column(String(128), default="")
    key_state: Mapped[Optional[str]] = mapped_column(String(32), default="trusted")  # trusted / pending / expired
    fingerprint: Mapped[Optional[str]] = mapped_column(String(128), default="")
    latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[Optional[str]] = mapped_column(
        String(32), default="online", index=True
    )  # online / degraded / offline
    cpu_usage: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    mem_usage: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    disk_usage: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    last_inspected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)

    cluster: Mapped[list[InfraCluster]] = relationship("InfraCluster", back_populates="hosts")
    inspections: Mapped[list[HostInspection]] = relationship(
        "HostInspection", back_populates="host", cascade="all, delete-orphan"
    )


class HostInspection(Base):
    __tablename__ = "infra_host_inspections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    host_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("infra_hosts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cluster_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    hostname: Mapped[Optional[str]] = mapped_column(String(128), default="")
    status: Mapped[Optional[str]] = mapped_column(String(32), default="passed")  # passed / warning / failed
    summary: Mapped[Optional[str]] = mapped_column(String(512), default="")
    metrics_json: Mapped[Optional[str]] = mapped_column(Text, default="{}")
    issues_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    inspected_by: Mapped[Optional[str]] = mapped_column(String(64), default="system")
    inspected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)

    host: Mapped[list[InfraHost]] = relationship("InfraHost", back_populates="inspections")


class DrDrill(Base):
    __tablename__ = "infra_dr_drills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    cluster_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    mode: Mapped[Optional[str]] = mapped_column(String(32), default="switchover")  # switchover / failback
    status: Mapped[Optional[str]] = mapped_column(
        String(32), default="planned", index=True
    )  # planned / running / completed / rolled_back / failed
    target_rpo_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=0)
    target_rto_seconds: Mapped[Optional[int]] = mapped_column(Integer, default=300)
    actual_rpo_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actual_rto_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    steps_json: Mapped[Optional[str]] = mapped_column(Text, default="[]")
    note: Mapped[Optional[str]] = mapped_column(Text, default="")
    started_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class MiddlewareParam(Base):
    __tablename__ = "infra_middleware_params"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    cluster_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    component: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )  # Nginx / Tomcat / Redis / Kafka / DM8 ...
    instance: Mapped[Optional[str]] = mapped_column(String(128), default="")
    env: Mapped[Optional[str]] = mapped_column(String(32), default="生产", index=True)
    param_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    param_value: Mapped[str] = mapped_column(String(512), nullable=False)
    unit: Mapped[Optional[str]] = mapped_column(String(32), default="")
    risk_level: Mapped[Optional[str]] = mapped_column(String(16), default="medium")  # low / medium / high
    description: Mapped[Optional[str]] = mapped_column(String(512), default="")
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class NetworkPolicy(Base):
    __tablename__ = "infra_network_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    cluster_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("infra_clusters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[Optional[str]] = mapped_column(String(32), default="network", index=True)  # network / gateway
    source: Mapped[Optional[str]] = mapped_column(String(128), default="")
    destination: Mapped[Optional[str]] = mapped_column(String(128), default="")
    port: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    protocol: Mapped[Optional[str]] = mapped_column(String(16), default="TCP")
    action: Mapped[Optional[str]] = mapped_column(String(16), default="allow")  # allow / deny
    priority: Mapped[Optional[int]] = mapped_column(Integer, default=100)
    tls_mode: Mapped[Optional[str]] = mapped_column(String(64), default="")  # e.g. 内部 CA · 自动续期
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    description: Mapped[Optional[str]] = mapped_column(String(512), default="")
    updated_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class ChangeWindow(Base):
    """Change freeze window (封网/冻结窗口) enforced for high-impact operations."""

    __tablename__ = "change_windows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, default="")
    scope: Mapped[Optional[str]] = mapped_column(String(32), default="all", index=True)  # all / batch / infra
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    enabled: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class ChangeTicket(Base):
    """Pre-approved CR change ticket that can exempt an operation from freeze/CR gates."""

    __tablename__ = "change_tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    scope: Mapped[Optional[str]] = mapped_column(String(32), default="all", index=True)  # all / batch / infra
    status: Mapped[Optional[str]] = mapped_column(
        String(24), default="approved", index=True
    )  # approved / revoked / closed
    valid_from: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    valid_until: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    note: Mapped[Optional[str]] = mapped_column(String(1000), default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    revoked_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)


class CmdbDependency(Base):
    """Directed dependency edge: ``source`` depends on ``target``.

    Upstream impact therefore traverses edges in reverse (target -> callers/consumers).
    """

    __tablename__ = "cmdb_dependencies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_type: Mapped[str] = mapped_column(
        String(24), nullable=False, index=True
    )  # application / middleware / host / cluster
    source_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    target_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    target_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    target_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False, default="depends_on")
    criticality: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    description: Mapped[Optional[str]] = mapped_column(Text, default="")
    created_by: Mapped[Optional[str]] = mapped_column(String(64), default="")
    created_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
