from celery import Celery

from backend.core.config import settings

# Worker processes decrypt stored SSH credentials, so the same non-demo default
# key check that guards the API/scheduler must abort worker startup as well.
_fatal_security_error = settings.fatal_security_error()
if _fatal_security_error:
    raise RuntimeError(_fatal_security_error)

celery_app = Celery(
    "aether_ops",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
)


@celery_app.task(name="aether_ops.run_batch_job")
def run_batch_job_task(job_id: int):
    from backend.services.batch_service import execute_batch_job_sync

    execute_batch_job_sync(job_id)
    return {"job_id": job_id, "status": "dispatched"}


@celery_app.task(name="aether_ops.cluster_health_patrol")
def cluster_health_patrol_task():
    from backend.core.database import SessionLocal
    from backend.services.monitor_service import collect_cluster_metrics_once

    db = SessionLocal()
    try:
        collect_cluster_metrics_once(db)
        return {"status": "ok"}
    finally:
        db.close()


@celery_app.task(name="aether_ops.run_pipeline_run")
def run_pipeline_run_task(run_id: int, actor_id: int, ctx=None, lease_payload=None):
    """Execute (or resume) one pipeline run in a Celery worker.

    The service module is imported lazily so importing this app registers every task without
    pulling in ORM models/services (no circular import at worker startup). The run row and each
    step are already durable in the database; the Redis lease (fresh, or inherited from the
    recovering scheduler) makes duplicate deliveries harmless.
    """
    from backend.services.visual_pipeline_service import _run_in_background

    _run_in_background(
        run_id,
        actor_id,
        ctx,
        slot_reserved=False,
        lease_guard=None,
        lease_payload=lease_payload,
    )
    return {"run_id": run_id, "status": "dispatched"}
