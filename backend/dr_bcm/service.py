"""Domain rules and evidence helpers for the Business Continuity & Chaos DR Center.

The functions here are framework-light so they can be reused by the router, tests, and
the WORM compliance bundle exporter (``collect_dr_bcm_compliance``).
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Mapping, Optional

from sqlalchemy import and_, or_
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.dr_bcm.models import DrDrillExecution, DrRunbook, DrSystemTarget

TIERS: tuple[str, ...] = ("A", "B", "C")
TIER_LABELS: dict[str, str] = {"A": "核心", "B": "重要", "C": "一般"}

EXECUTION_STATUSES: tuple[str, ...] = (
    "planned",
    "running",
    "switched",
    "verifying",
    "rolled_back",
    "completed",
    "aborted",
)
TERMINAL_STATUSES: frozenset[str] = frozenset({"rolled_back", "completed", "aborted"})

# planned → running → switched → verifying → rolled_back / completed / aborted
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "planned": frozenset({"running", "aborted"}),
    "running": frozenset({"switched", "aborted"}),
    "switched": frozenset({"verifying", "rolled_back", "aborted"}),
    "verifying": frozenset({"completed", "rolled_back", "aborted"}),
    "rolled_back": frozenset(),
    "completed": frozenset(),
    "aborted": frozenset(),
}

RUNBOOK_MODES: tuple[str, ...] = ("switchover", "failback")
EXECUTION_MODES: tuple[str, ...] = ("drill", "switchover", "failback")

# Canonical automatic-check hooks supported by the offline engine. Unknown hooks are
# reported as ``unconfigured`` — never silently promoted to a passing check.
HOOK_ALIASES: dict[str, str] = {
    "operator_confirm": "operator_confirm",
    "manual_confirm": "operator_confirm",
    "manual": "operator_confirm",
    "all_steps_passed": "all_steps_passed",
    "steps_all_passed": "all_steps_passed",
    "faults_recovered": "faults_recovered",
    "faults_cleared": "faults_recovered",
    "switch_completed": "switch_completed",
    "switch_recorded": "switch_completed",
    "rto_within_target": "rto_within_target",
    "rto_met": "rto_within_target",
    "rpo_within_target": "rpo_within_target",
    "rpo_met": "rpo_within_target",
    "rto_rpo_within_target": "rto_rpo_within_target",
    "metrics_within_target": "rto_rpo_within_target",
    "rto_rpo_met": "rto_rpo_within_target",
    "rto_rpo_recorded": "rto_rpo_within_target",
}
SUPPORTED_AUTO_CHECK_HOOKS: frozenset[str] = frozenset(HOOK_ALIASES.values())


class DrBcmError(Exception):
    """Base domain error for DR/BCM."""


class InvalidTransitionError(DrBcmError):
    """Raised when an execution state machine transition is not allowed."""

    def __init__(self, current: str, target: str):
        self.current = current
        self.target = target
        super().__init__(f"演练状态不可从 {current} 变更为 {target}")


def can_transition(current: str, target: str) -> bool:
    """Return True when ``current -> target`` is an allowed execution transition."""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def assert_transition(current: str, target: str) -> None:
    """Raise :class:`InvalidTransitionError` when the transition is illegal."""
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)


def is_within_target(actual: Optional[float], target: Optional[float]) -> Optional[bool]:
    """Business continuity pass rule: ``actual <= target`` (equality counts as met)."""
    if actual is None or target is None:
        return None
    return bool(actual <= target)


def evaluate_rto_rpo(
    actual_rto_seconds: Optional[float],
    actual_rpo_seconds: Optional[float],
    target_rto_seconds: float,
    target_rpo_seconds: float,
) -> dict[str, Optional[bool]]:
    """Evaluate RTO/RPO attainment; missing measurements stay ``None`` (not met/unknown)."""
    rto_met = is_within_target(actual_rto_seconds, target_rto_seconds)
    rpo_met = is_within_target(actual_rpo_seconds, target_rpo_seconds)
    metrics_met = bool(rto_met is True and rpo_met is True)
    return {
        "rto_met": rto_met,
        "rpo_met": rpo_met,
        "metrics_met": metrics_met,
        "overall_passed": metrics_met,
    }


def _hook_result(
    raw_hook: str, status: str, detail: str, checked_at: str, *, canonical: Optional[str] = None
) -> dict[str, Any]:
    return {
        "hook": raw_hook,
        "canonical_hook": canonical,
        "status": status,
        "passed": status == "passed",
        "detail": detail,
        "checked_at": checked_at,
    }


def normalize_hook(raw_hook: str) -> Optional[str]:
    """Return the canonical hook name or ``None`` when unsupported/empty."""
    key = (raw_hook or "").strip().lower()
    return HOOK_ALIASES.get(key)


def evaluate_hook(hook: str, context: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate one runbook auto-check hook against an execution context.

    Status is one of ``passed`` / ``failed`` / ``deferred`` / ``unconfigured``.
    ``deferred`` is used when a metric/switch dependent check runs too early (for
    example while the drill is still ``running``); the hook is evaluated again in
    the final verification phase.
    """
    raw = (hook or "").strip()
    checked_at = str(context.get("checked_at") or utc_iso_z(utc_now()))
    canonical = normalize_hook(raw)
    if not raw:
        return _hook_result(raw, "unconfigured", "未配置自动检查钩子", checked_at)
    if canonical is None:
        return _hook_result(
            raw, "unconfigured", f"自动检查钩子 {raw} 未接入或不受支持，结果为 unconfigured", checked_at
        )

    if canonical == "operator_confirm":
        if context.get("manual_confirmed"):
            return _hook_result(raw, "passed", "执行人已确认该步骤完成", checked_at, canonical=canonical)
        return _hook_result(raw, "deferred", "等待执行人确认步骤完成", checked_at, canonical=canonical)

    if canonical == "all_steps_passed":
        steps = list(context.get("steps") or [])
        pending = [s for s in steps if s.get("status") != "passed"]
        if not steps:
            return _hook_result(raw, "passed", "无待执行步骤", checked_at, canonical=canonical)
        if pending:
            numbers = ",".join(str(s.get("step_no", "?")) for s in pending)
            return _hook_result(
                raw, "failed", f"仍有未通过步骤: {numbers}", checked_at, canonical=canonical
            )
        return _hook_result(raw, "passed", "全部步骤已通过", checked_at, canonical=canonical)

    if canonical == "faults_recovered":
        faults = list(context.get("faults") or [])
        active = [f for f in faults if f.get("status") != "recovered"]
        if active:
            ids = ",".join(f"#{f.get('id', '?')}" for f in active)
            return _hook_result(
                raw, "failed", f"存在未恢复的故障注入记录: {ids}", checked_at, canonical=canonical
            )
        return _hook_result(
            raw, "passed", "全部故障注入已恢复（或无故障注入）", checked_at, canonical=canonical
        )

    if canonical == "switch_completed":
        if context.get("switched_at"):
            return _hook_result(raw, "passed", "切换已完成并记录 switched_at", checked_at, canonical=canonical)
        return _hook_result(raw, "deferred", "尚未执行切换，将在校验阶段判定", checked_at, canonical=canonical)

    actual_rto = context.get("actual_rto_seconds")
    actual_rpo = context.get("actual_rpo_seconds")
    target_rto = context.get("target_rto_seconds")
    target_rpo = context.get("target_rpo_seconds")

    if canonical == "rto_within_target":
        if actual_rto is None or target_rto is None:
            return _hook_result(
                raw, "deferred", "缺少实际 RTO 测量值，将在校验阶段判定", checked_at, canonical=canonical
            )
        if actual_rto <= target_rto:
            return _hook_result(
                raw, "passed", f"实际 RTO {actual_rto}s <= 目标 {target_rto}s", checked_at, canonical=canonical
            )
        return _hook_result(
            raw, "failed", f"实际 RTO {actual_rto}s > 目标 {target_rto}s", checked_at, canonical=canonical
        )

    if canonical == "rpo_within_target":
        if actual_rpo is None or target_rpo is None:
            return _hook_result(
                raw, "deferred", "缺少实际 RPO 测量值，将在校验阶段判定", checked_at, canonical=canonical
            )
        if actual_rpo <= target_rpo:
            return _hook_result(
                raw, "passed", f"实际 RPO {actual_rpo}s <= 目标 {target_rpo}s", checked_at, canonical=canonical
            )
        return _hook_result(
            raw, "failed", f"实际 RPO {actual_rpo}s > 目标 {target_rpo}s", checked_at, canonical=canonical
        )

    # rto_rpo_within_target
    if actual_rto is None or actual_rpo is None or target_rto is None or target_rpo is None:
        return _hook_result(
            raw, "deferred", "缺少实际 RTO/RPO 测量值，将在校验阶段判定", checked_at, canonical=canonical
        )
    if actual_rto <= target_rto and actual_rpo <= target_rpo:
        return _hook_result(
            raw,
            "passed",
            f"实际 RTO {actual_rto}s <= 目标 {target_rto}s 且实际 RPO {actual_rpo}s <= 目标 {target_rpo}s",
            checked_at,
            canonical=canonical,
        )
    return _hook_result(
        raw,
        "failed",
        f"指标未达标：实际 RTO {actual_rto}s/目标 {target_rto}s，实际 RPO {actual_rpo}s/目标 {target_rpo}s",
        checked_at,
        canonical=canonical,
    )


def initial_step_logs(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the pending per-step execution trail from a runbook snapshot."""
    logs: list[dict[str, Any]] = []
    for index, step in enumerate(steps, start=1):
        logs.append(
            {
                "step_no": index,
                "name": str(step.get("name") or ""),
                "action": str(step.get("action") or ""),
                "executor_role": str(step.get("executor_role") or ""),
                "auto_check_hook": str(step.get("auto_check_hook") or ""),
                "estimated_seconds": step.get("estimated_seconds", 0),
                "status": "pending",
                "executed_by": "",
                "executed_role": "",
                "started_at": None,
                "finished_at": None,
                "duration_seconds": None,
                "note": "",
                "check_result": None,
                "attempts": [],
            }
        )
    return logs


def loads_json(raw: Optional[str], fallback: Any) -> Any:
    """Safely decode a JSON text column; return ``fallback`` on wrong type/corruption."""
    try:
        value = json.loads(raw or "")
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def to_naive_utc(value: datetime | str | None) -> Optional[datetime]:
    """Normalize ISO strings / aware datetimes to naive UTC for DB comparisons."""
    if value is None:
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        value = parsed
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def serialize_target(row: DrSystemTarget) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "application": row.application,
        "application_name": row.application_name or "",
        "system_tier": row.system_tier,
        "system_tier_label": TIER_LABELS.get(row.system_tier, ""),
        "rto_seconds": row.rto_seconds,
        "rpo_seconds": row.rpo_seconds,
        "owner": row.owner or "",
        "primary_datacenter": row.primary_datacenter or "",
        "standby_datacenter": row.standby_datacenter or "",
        "primary_cluster": row.primary_cluster or "",
        "standby_cluster": row.standby_cluster or "",
        "topology": loads_json(row.topology_json, {}),
        "description": row.description or "",
        "last_drill_status": row.last_drill_status,
        "last_drill_passed": row.last_drill_passed,
        "last_drill_at": utc_iso_z(row.last_drill_at),
        "last_drill_id": row.last_drill_id,
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_runbook(row: DrRunbook) -> dict[str, Any]:
    steps = loads_json(row.steps_json, [])
    estimated_total = 0.0
    for step in steps:
        try:
            estimated_total += float(step.get("estimated_seconds") or 0)
        except (TypeError, ValueError):
            continue
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "target_id": row.target_id,
        "mode": row.mode,
        "version": row.version or "",
        "description": row.description or "",
        "steps": steps,
        "step_count": len(steps),
        "estimated_total_seconds": estimated_total,
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def serialize_execution(row: DrDrillExecution) -> dict[str, Any]:
    steps = loads_json(row.step_logs_json, [])
    check_results = loads_json(row.check_results_json, [])
    metrics_met: Optional[bool]
    if row.rto_met is None or row.rpo_met is None:
        metrics_met = None
    else:
        metrics_met = bool(row.rto_met and row.rpo_met)
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name or "",
        "target_id": row.target_id,
        "runbook_id": row.runbook_id,
        "mode": row.mode,
        "status": row.status,
        "is_terminal": row.status in TERMINAL_STATUSES,
        "target_code": row.target_code_snapshot or "",
        "application": row.application_snapshot or "",
        "application_name": row.application_name_snapshot or "",
        "system_tier": row.system_tier_snapshot or "",
        "target_rto_seconds": row.target_rto_seconds,
        "target_rpo_seconds": row.target_rpo_seconds,
        "actual_rto_seconds": row.actual_rto_seconds,
        "actual_rpo_seconds": row.actual_rpo_seconds,
        "rto_met": row.rto_met,
        "rpo_met": row.rpo_met,
        "metrics_met": metrics_met,
        "overall_passed": row.overall_passed,
        "conclusion": row.conclusion or "",
        "conclusion_note": row.conclusion_note or "",
        "archive_summary": row.archive_summary or "",
        "archived": bool(row.archived),
        "archived_at": utc_iso_z(row.archived_at),
        "archived_by": row.archived_by or "",
        "started_by": row.started_by or "",
        "started_at": utc_iso_z(row.started_at),
        "switched_at": utc_iso_z(row.switched_at),
        "verifying_at": utc_iso_z(row.verifying_at),
        "finished_at": utc_iso_z(row.finished_at),
        "runbook_snapshot": loads_json(row.runbook_snapshot_json, {}),
        "steps": steps,
        "step_logs": steps,
        "fault_injections": loads_json(row.fault_injections_json, []),
        "check_results": check_results,
        "latest_verification": check_results[-1] if check_results else None,
        "notes": row.notes or "",
        "created_by": row.created_by or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def build_execution_evidence(row: DrDrillExecution) -> dict[str, Any]:
    """Serializable, self-contained drill evidence record for compliance archives."""
    data = serialize_execution(row)
    data["evidence_type"] = "dr_bcm_drill_execution"
    return data


def refresh_target_last_drill(target: DrSystemTarget, row: DrDrillExecution) -> None:
    """Update the target's 'latest drill attainment' summary from a finished execution."""
    if row.started_at is None or row.finished_at is None or row.id is None:
        return
    if target.last_drill_at is not None and row.finished_at < target.last_drill_at:
        return
    if target.last_drill_at is not None and row.finished_at == target.last_drill_at:
        if target.last_drill_id is not None and row.id < target.last_drill_id:
            return
    if row.status == "completed" and row.overall_passed is True:
        target.last_drill_status = "passed"
        target.last_drill_passed = True
    elif row.status in {"completed", "rolled_back"}:
        target.last_drill_status = "failed"
        target.last_drill_passed = False
    else:
        target.last_drill_status = "aborted"
        target.last_drill_passed = None
    target.last_drill_at = row.finished_at
    target.last_drill_id = row.id
    target.updated_at = row.finished_at


def collect_dr_bcm_compliance(
    db: Session, start: datetime | str, end: datetime | str
) -> list[dict[str, Any]]:
    """Export finalized / archived DR drill evidence in the naive-UTC ``[start, end]`` range.

    An execution is in range when it finished inside the range **or** its conclusion was
    archived inside the range. Only terminal executions (completed / rolled_back /
    aborted) are evidence-bearing; the result is a JSON-serializable list of dicts.
    """
    start_dt = to_naive_utc(start)
    end_dt = to_naive_utc(end)
    if start_dt is None or end_dt is None:
        raise ValueError("start 和 end 必须提供")
    if start_dt > end_dt:
        raise ValueError("start 必须早于或等于 end")
    try:
        rows = (
            db.query(DrDrillExecution)
            .filter(DrDrillExecution.status.in_(tuple(TERMINAL_STATUSES)))
            .filter(
                or_(
                    and_(
                        DrDrillExecution.finished_at.isnot(None),
                        DrDrillExecution.finished_at >= start_dt,
                        DrDrillExecution.finished_at <= end_dt,
                    ),
                    and_(
                        DrDrillExecution.archived_at.isnot(None),
                        DrDrillExecution.archived_at >= start_dt,
                        DrDrillExecution.archived_at <= end_dt,
                    ),
                )
            )
            .order_by(DrDrillExecution.id.asc())
            .all()
        )
    except (OperationalError, ProgrammingError):
        # Older databases that have not yet created the DR/BCM tables simply yield no evidence.
        db.rollback()
        return []
    return [build_execution_evidence(row) for row in rows]
