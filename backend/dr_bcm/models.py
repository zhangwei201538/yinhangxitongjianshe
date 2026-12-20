"""SQLAlchemy models for the Business Continuity & Chaos DR Center (DR/BCM)."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.database import Base
from backend.core.time_utils import utc_now


class DrSystemTarget(Base):
    """Business continuity objective bound to one application / tier."""

    __tablename__ = "dr_bcm_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    application: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    application_name: Mapped[str] = mapped_column(String(160), default="")
    system_tier: Mapped[str] = mapped_column(String(8), nullable=False, default="B", index=True)  # A / B / C
    rto_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    rpo_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    owner: Mapped[str] = mapped_column(String(128), default="")
    primary_datacenter: Mapped[str] = mapped_column(String(128), default="")
    standby_datacenter: Mapped[str] = mapped_column(String(128), default="")
    primary_cluster: Mapped[str] = mapped_column(String(128), default="")
    standby_cluster: Mapped[str] = mapped_column(String(128), default="")
    topology_json: Mapped[str] = mapped_column(Text, default="{}")
    description: Mapped[str] = mapped_column(Text, default="")
    # untested / passed / failed / aborted — reflects the most recent finished drill.
    last_drill_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="untested", index=True, server_default="untested"
    )
    last_drill_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    last_drill_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_drill_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class DrRunbook(Base):
    """Ordered switchover / failback orchestration plan."""

    __tablename__ = "dr_bcm_runbooks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    target_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("dr_bcm_targets.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="switchover", index=True)
    version: Mapped[str] = mapped_column(String(32), default="1.0")
    description: Mapped[str] = mapped_column(Text, default="")
    steps_json: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class DrDrillExecution(Base):
    """One DR drill execution instance with state machine, metrics and evidence trail."""

    __tablename__ = "dr_bcm_drill_executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    target_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("dr_bcm_targets.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    runbook_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("dr_bcm_runbooks.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="drill", index=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="planned", index=True, server_default="planned"
    )
    # Snapshots keep historic evidence stable even if the target/runbook is edited later.
    target_code_snapshot: Mapped[str] = mapped_column(String(64), default="")
    application_snapshot: Mapped[str] = mapped_column(String(128), default="")
    application_name_snapshot: Mapped[str] = mapped_column(String(160), default="")
    system_tier_snapshot: Mapped[str] = mapped_column(String(8), default="")
    target_rto_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    target_rpo_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    actual_rto_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    actual_rpo_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    rto_met: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    rpo_met: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    overall_passed: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    runbook_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    step_logs_json: Mapped[str] = mapped_column(Text, default="[]")
    fault_injections_json: Mapped[str] = mapped_column(Text, default="[]")
    check_results_json: Mapped[str] = mapped_column(Text, default="[]")
    conclusion: Mapped[str] = mapped_column(String(24), default="")  # passed / failed / rolled_back / aborted
    conclusion_note: Mapped[str] = mapped_column(Text, default="")
    archive_summary: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    archived_by: Mapped[str] = mapped_column(String(64), default="")
    started_by: Mapped[str] = mapped_column(String(64), default="")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    switched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verifying_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
