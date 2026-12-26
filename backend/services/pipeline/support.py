from __future__ import annotations

import logging
from typing import List

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application, AppPermission, Notification, PipelineRun

logger = logging.getLogger("uvicorn.error")

VALID_EXECUTION_MODES = {"simulation", "live"}

# 回滚只对已结束的发布单开放：进行中的发布应先取消，等待门禁的发布应由门禁方处理。
ROLLBACKABLE_RUN_STATUSES = {"succeeded", "failed"}

# 步骤尚未结束时可能处于的状态；取消或中断时这些步骤会被标记为 skipped。
UNFINISHED_STEP_STATUSES = {"pending", "waiting", "running"}

# These steps produce the image records a run is built on; without them a run needs an existing one.
IMAGE_PRODUCING_STEP_TYPES = {"push_dev_image", "promote_image"}


class PipelineLeaseUnavailable(RuntimeError):
    """Shared execution ownership was lost; keep the run recoverable."""


def memory_lease_allowed() -> bool:
    return bool(
        settings.ALLOW_MEMORY_LEASE
        and settings.ENVIRONMENT in {"development", "test"}
        and not settings.USE_CELERY
        and not settings.REDIS_URL
    )


def assert_live_lease(run: PipelineRun, guard: object | None) -> None:
    if run.execution_mode != "live":
        return
    lease = getattr(guard, "lease", None)
    if (
        guard is None
        or not getattr(guard, "is_valid", False)
        or lease is None
        or getattr(lease, "backend", "memory") != "redis"
    ):
        raise PipelineLeaseUnavailable(f"run {run.id} requires a valid Redis execution lease")


def pipeline_live_enabled() -> bool:
    """Platform switch for real execution. Off by default: a pipeline can only run as a drill."""
    return bool(getattr(settings, "PIPELINE_LIVE_ENABLED", False))


def run_link_path(run_id: int) -> str:
    return f"/dev-release?tab=pipeline&run={run_id}"


def notify_users(
    db: Session, *, user_ids, title: str, content: str = "", link_path: str, category: str = "pipeline"
) -> None:
    """Queue in-app notifications; they are persisted by the caller's next commit."""
    now = utc_now()
    for user_id in sorted({uid for uid in user_ids if uid}):
        db.add(
            Notification(
                user_id=user_id,
                category=category,
                title=title[:200],
                content=(content or "")[:1000],
                link_path=link_path,
                is_read=False,
                created_at=now,
            )
        )


def app_role_member_ids(db: Session, app_id: int, role: str, *, exclude=()) -> List[int]:
    """Active holders of a role on the application, minus the users in ``exclude``."""
    now = utc_now()
    excluded = set(exclude)
    rows = (
        db.query(AppPermission.user_id)
        .filter(
            AppPermission.app_id == app_id,
            AppPermission.role == role,
            AppPermission.is_active == True,  # noqa: E712
            or_(AppPermission.expires_at.is_(None), AppPermission.expires_at > now),
        )
        .distinct()
        .all()
    )
    return [row[0] for row in rows if row[0] is not None and row[0] not in excluded]


def _app_code(db: Session, app_id: int) -> str:
    app_obj = db.query(Application).filter(Application.id == app_id).first()
    return app_obj.code if app_obj else str(app_id)
