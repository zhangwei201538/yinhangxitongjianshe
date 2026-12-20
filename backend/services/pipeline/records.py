from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.bank_platform import PipelineRun, PipelineStepRun
from backend.services.audit_service import record_audit
from backend.services.executors import safe_json_loads
from backend.services.pipeline.support import _app_code, notify_users, run_link_path

_safe_json_loads = safe_json_loads


def _stage_step_config_map(stages: List[dict]) -> Dict[tuple[int, int], dict]:
    mapping: Dict[tuple[int, int], dict] = {}
    for s_idx, stage in enumerate(stages):
        for st_idx, step in enumerate(stage.get("steps", [])):
            mapping[(s_idx, st_idx)] = step.get("config") or {}
    return mapping


def load_run_steps(db: Session, run_id: int) -> List[PipelineStepRun]:
    """Steps of a run in execution order."""
    return (
        db.query(PipelineStepRun)
        .filter(PipelineStepRun.run_id == run_id)
        .order_by(PipelineStepRun.stage_index.asc(), PipelineStepRun.step_index.asc(), PipelineStepRun.id.asc())
        .all()
    )


def _append_log(step: PipelineStepRun, line: str) -> None:
    step.logs = (step.logs + "\n" if step.logs else "") + line


def _finish_step(step: PipelineStepRun, step_status: str) -> None:
    step.status = step_status
    step.finished_at = utc_now()


def _fail_step(step: PipelineStepRun, error_line: str) -> None:
    _append_log(step, error_line)
    _finish_step(step, "failed")


def _fail_run(
    db: Session,
    *,
    run: PipelineRun,
    actor_name: str,
    app_id: int,
    step: Optional[PipelineStepRun],
    error_line: str,
) -> None:
    """Persist a failed run together with the step that caused it, and leave an audit trail.

    Everything the earlier steps did is kept: the record must show how far the run got, not just
    that it failed. The run executes in the background, so this audit is the caller-facing trace.
    """
    if step is not None and step.status != "failed":
        _fail_step(step, error_line)
    try:
        db.refresh(run)
    except Exception:  # noqa: BLE001 - the run row may not be persisted yet
        pass
    # A run the user cancelled stays cancelled; the failed step explains how it ended.
    if run.status == "running":
        run.status = "failed"
    run.finished_at = run.finished_at or utc_now()
    if run.status == "failed":
        notify_users(
            db,
            user_ids=[run.submitted_by],
            title=f"发布失败：{_app_code(db, app_id)} {run.version_ref}",
            content=f"流水线运行 #{run.id} 失败：{error_line}",
            link_path=run_link_path(run.id),
        )
    db.commit()
    record_audit(
        db,
        username=actor_name,
        module="PIPELINE",
        action="pipeline_run_failed",
        target=f"app:{app_id}/run:{run.id}",
        detail=f"step={step.step_name if step is not None else '-'}; {error_line}"[:1000],
        status="failed",
        app_id=app_id,
    )
