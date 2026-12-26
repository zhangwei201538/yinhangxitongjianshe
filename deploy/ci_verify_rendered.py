#!/usr/bin/env python3
"""CI-only rendered Compose transport, persistence and Celery execution checks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run(args: list[str], *, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(args, text=True, capture_output=capture, check=False, timeout=180)
    if check and completed.returncode:
        detail = (completed.stderr or completed.stdout or "")[-2000:] if capture else ""
        raise RuntimeError(f"command failed ({completed.returncode}): {' '.join(args[:6])}: {detail}")
    return completed


def compose(args: list[str]) -> list[str]:
    return [
        "docker",
        "compose",
        "--env-file",
        os.environ["AETHER_CI_ENV_FILE"],
        "-f",
        os.environ["AETHER_CI_COMPOSE_FILE"],
        *args,
    ]


def wait_ready(port: int, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/health/ready"
    while time.monotonic() < deadline:
        result = run(["curl", "-fsS", "-m", "3", url], capture=True, check=False)
        if result.returncode == 0 and json.loads(result.stdout).get("status") == "ready":
            return
        time.sleep(2)
    raise RuntimeError(f"readiness timeout: {url}")


def fixture() -> None:
    from backend.core.database import SessionLocal
    from backend.models.bank_platform import Application, PipelineRun, VisualPipeline
    from backend.models.models import BatchJob, User
    from backend.tasks.celery_app import run_batch_job_task, run_pipeline_run_task

    db = SessionLocal()
    try:
        suffix = str(time.time_ns())
        app = Application(code=f"ci-{suffix}", name="CI ephemeral pipeline")
        pipeline = VisualPipeline(application=app, name="CI empty pipeline", stages_json="[]")
        actor = db.query(User).filter(User.username == "admin").one()
        batch = BatchJob(
            name=f"ci-batch-{suffix}",
            command="echo ci",
            target_asset_ids="[999999999]",
            total_targets=1,
            status="pending",
            operator="ci",
        )
        db.add_all([app, pipeline, batch])
        db.commit()
        actor_id = actor.id
        run = PipelineRun(
            pipeline_id=pipeline.id,
            app_id=app.id,
            version_ref="ci-1",
            status="running",
            execution_mode="simulation",
            submitted_by=actor.id,
        )
        db.add(run)
        db.commit()
        batch_id, run_id = batch.id, run.id
    finally:
        db.close()
    batch_task = run_batch_job_task.delay(batch_id)
    pipeline_task = run_pipeline_run_task.delay(run_id, actor_id)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        db = SessionLocal()
        try:
            batch_status = db.query(BatchJob.status).filter(BatchJob.id == batch_id).scalar()
            run_status = db.query(PipelineRun.status).filter(PipelineRun.id == run_id).scalar()
        finally:
            db.close()
        if batch_status == "failed" and run_status == "succeeded":
            payload = {
                "batch": batch_status,
                "pipeline": run_status,
                "tasks": [batch_task.id, pipeline_task.id],
            }
            print(json.dumps(payload))
            return
        if run_status == "failed":
            raise RuntimeError("CI pipeline execution failed")
        time.sleep(1)
    raise RuntimeError(f"Celery fixture timeout: batch={batch_status}, pipeline={run_status}")


def verify_transport() -> None:
    if os.environ.get("AETHER_CI_EPHEMERAL") != "1":
        raise RuntimeError("refusing non-CI execution; set AETHER_CI_EPHEMERAL=1 for the ephemeral job")
    for port in range(8181, 8187):
        wait_ready(port)
    marker = f"ci-{time.time_ns()}"
    files = {
        "/app/data/uploads/ci.txt": "uploads",
        "/app/data/recordings/ssh/ci.txt": "recordings",
        "/app/data/compliance_archives/ci.txt": "archives",
    }
    for path in files:
        run(["docker", "exec", "aether-infra-ops", "sh", "-c", f"printf '%s' '{marker}' > {path}"])
    hashes = {
        path: run(["docker", "exec", "aether-infra-ops", "sha256sum", path], capture=True).stdout.split()[0]
        for path in files
    }
    for path in files:
        other = run(["docker", "exec", "aether-obs-collab", "sha256sum", path], capture=True).stdout.split()[0]
        assert other == hashes[path], f"cross-service hash mismatch: {path}"
        sixth = run(["docker", "exec", "aether-itsm-hub", "sha256sum", path], capture=True).stdout.split()[0]
        assert sixth == hashes[path], f"itsm cross-service hash mismatch: {path}"
    run(compose(["up", "-d", "--force-recreate", "infra-ops", "obs-collab", "itsm-hub"]))
    wait_ready(8184)
    wait_ready(8185)
    wait_ready(8186)
    for path in files:
        recreated = run(["docker", "exec", "aether-infra-ops", "sha256sum", path], capture=True).stdout.split()[0]
        assert recreated == hashes[path], f"recreate hash mismatch: {path}"
    run(
        [
            "docker",
            "exec",
            "aether-dev-release-hub",
            "python",
            "-c",
            "from backend.core.config import settings; "
            "assert settings.USE_CELERY; assert settings.REGISTRY_MODE=='harbor'; "
            "assert settings.DB_POOL_SIZE==3; assert settings.BATCH_MAX_QUEUED_JOBS==7",
        ]
    )
    run(["docker", "exec", "aether-infra-ops", "python", "/app/deploy/ci_verify_rendered.py", "fixture"])
    run(compose(["stop", "celery-worker"]))
    task_id = run(
        [
            "docker",
            "exec",
            "aether-infra-ops",
            "python",
            "-c",
            "from backend.tasks.celery_app import run_batch_job_task; print(run_batch_job_task.delay(-1).id)",
        ],
        capture=True,
    ).stdout.strip()
    run(compose(["restart", "redis"]))
    run(compose(["start", "celery-worker"]))
    check = (
        "from backend.tasks.celery_app import celery_app; "
        "from celery.result import AsyncResult; "
        f"result=AsyncResult('{task_id}', app=celery_app); "
        "assert result.get(timeout=90)['status']=='dispatched'"
    )
    run(["docker", "exec", "aether-infra-ops", "python", "-c", check])
    for dependency, port in (("db", 8182), ("redis", 8184)):
        run(compose(["stop", dependency]))
        failed = run(["curl", "-fsS", "-m", "5", f"http://127.0.0.1:{port}/health/ready"], check=False)
        assert failed.returncode != 0, f"readiness stayed green after {dependency} stop"
        run(compose(["start", dependency]))
        wait_ready(port)
    print(json.dumps({"ready": 6, "shared_volumes": 3, "celery": "batch+pipeline", "redis_recovery": task_id}))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "fixture":
        fixture()
    else:
        verify_transport()
