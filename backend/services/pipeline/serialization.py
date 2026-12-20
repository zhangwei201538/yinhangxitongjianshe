from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z
from backend.models.bank_platform import (
    Application,
    PipelineRun,
    PipelineStepRun,
    ReleaseBundle,
    VisualPipeline,
)
from backend.models.models import User
from backend.services.executors import EXECUTOR_SIMULATION
from backend.services.pipeline.records import _safe_json_loads, load_run_steps
from backend.services.release_bundle_service import (
    _redact_secrets_in_text,
    redact_change_doc,
    serialize_release_bundle,
)

# ---- Serialization Helpers -------------------------------------------------------------------

def serialize_pipeline(pipeline: VisualPipeline, app_obj: Optional[Application] = None) -> dict:
    return {
        "id": pipeline.id,
        "app_id": pipeline.app_id,
        "app_code": app_obj.code if app_obj else "",
        "app_name": app_obj.name if app_obj else "",
        "name": pipeline.name,
        "description": pipeline.description or "",
        "template_key": pipeline.template_key or "",
        "stages": _safe_json_loads(pipeline.stages_json, []),
        "execution_mode": pipeline.execution_mode or "simulation",
        "created_by": pipeline.created_by or "",
        "created_at": utc_iso_z(pipeline.created_at),
        "updated_at": utc_iso_z(pipeline.updated_at),
    }


def mask_prod_targets(output: dict) -> dict:
    """Hide which production hosts a deployment step touched; needs prod access to see them."""
    masked = dict(output)
    if "target_servers" in masked:
        masked["target_servers"] = []
        masked["target_servers_restricted"] = True
    if isinstance(masked.get("batches"), list):
        batches = []
        for batch in masked["batches"]:
            if not isinstance(batch, dict) or "hosts" not in batch:
                batches.append(batch)
                continue
            item = dict(batch)
            item["hosts"] = []
            item["hosts_restricted"] = True
            health = item.get("health_check")
            if isinstance(health, dict) and health.get("failed_hosts"):
                health = dict(health)
                health["failed_hosts"] = []
                item["health_check"] = health
            batches.append(item)
        masked["batches"] = batches
    return masked


def serialize_step_run(
    step: PipelineStepRun, user_map: Optional[Dict[int, str]] = None, *, mask_targets: bool = False
) -> dict:
    output = _safe_json_loads(step.output_json, {})
    if not isinstance(output, dict):
        output = {}
    if mask_targets:
        output = mask_prod_targets(output)
    executor = str(output.get("executor") or "")
    return {
        "id": step.id,
        "run_id": step.run_id,
        "stage_index": step.stage_index,
        "step_index": step.step_index,
        "step_type": step.step_type,
        "step_name": step.step_name,
        "status": step.status,
        "logs": step.logs or "",
        "output": output,
        # How the step was carried out: simulation | live | manual | not_configured ("" = never ran).
        "simulated": bool(output.get("simulated")) or executor == EXECUTOR_SIMULATION,
        "executor": executor,
        "actor_user_id": step.actor_user_id,
        "actor_username": (user_map or {}).get(step.actor_user_id, "") if step.actor_user_id else "",
        "started_at": utc_iso_z(step.started_at),
        "finished_at": utc_iso_z(step.finished_at),
    }


def _was_interrupted(steps: List[PipelineStepRun]) -> bool:
    """A run stopped by a process restart; the flag sits on the step that was executing."""
    for st in steps:
        out = _safe_json_loads(st.output_json, {})
        if isinstance(out, dict) and out.get("interrupted"):
            return True
    return False


def serialize_pipeline_run(
    db: Session,
    run: PipelineRun,
    *,
    include_steps: bool = True,
    include_bundle: bool = True,
    allowed_actions: Optional[List[str]] = None,
    bundle_visible: bool = True,
    prod_targets_visible: bool = True,
) -> dict:
    """Serialize a run.

    ``allowed_actions`` and the two visibility flags are decided by the API layer, which knows the
    caller: without preprod access the frozen bundle is withheld (``bundle_restricted``), without
    prod access the production hosts of a deployment step are withheld.
    """
    user_ids = {uid for uid in (run.submitted_by, run.qa_signed_by, run.ops_approved_by) if uid is not None}
    steps: List[PipelineStepRun] = []
    if include_steps:
        steps = load_run_steps(db, run.id)
        for st in steps:
            if st.actor_user_id is not None:
                user_ids.add(st.actor_user_id)
    interrupted = (
        _was_interrupted(steps or load_run_steps(db, run.id))
        if (include_steps or run.status == "failed")
        else False
    )

    user_map: Dict[int, str] = {}
    if user_ids:
        for u in db.query(User).filter(User.id.in_(list(user_ids))).all():
            user_map[u.id] = u.username

    bundle_payload = None
    if include_bundle and run.bundle_id is not None and bundle_visible:
        bundle = db.query(ReleaseBundle).filter(ReleaseBundle.id == run.bundle_id).first()
        if bundle is not None:
            bundle_payload = serialize_release_bundle(bundle)
    bundle_restricted = run.bundle_id is not None and not bundle_visible

    redacted_doc = redact_change_doc(db, run.app_id, run.change_doc or "")
    redacted_summary = _redact_secrets_in_text(db, run.app_id, run.change_summary or "")

    result = {
        "id": run.id,
        "pipeline_id": run.pipeline_id,
        "app_id": run.app_id,
        "version_ref": run.version_ref,
        "change_summary": redacted_summary,
        "change_doc": redacted_doc,
        "status": run.status,
        "execution_mode": run.execution_mode or "simulation",
        "interrupted": interrupted,
        "allowed_actions": list(allowed_actions or []),
        "submitted_by": run.submitted_by,
        "submitted_by_username": user_map.get(run.submitted_by, "") if run.submitted_by else "",
        "qa_signed_by": run.qa_signed_by,
        "qa_signed_by_username": user_map.get(run.qa_signed_by, "") if run.qa_signed_by else "",
        "ops_approved_by": run.ops_approved_by,
        "ops_approved_by_username": user_map.get(run.ops_approved_by, "") if run.ops_approved_by else "",
        "dev_image_id": run.dev_image_id,
        "preprod_image_id": run.preprod_image_id,
        "prod_image_id": run.prod_image_id,
        "bundle_id": run.bundle_id,
        "bundle_restricted": bundle_restricted,
        "announcement_id": run.announcement_id,
        "started_at": utc_iso_z(run.started_at),
        "finished_at": utc_iso_z(run.finished_at),
    }
    if include_steps:
        result["steps"] = [
            serialize_step_run(s, user_map, mask_targets=not prod_targets_visible) for s in steps
        ]
    if include_bundle:
        result["release_bundle"] = bundle_payload
    return result
