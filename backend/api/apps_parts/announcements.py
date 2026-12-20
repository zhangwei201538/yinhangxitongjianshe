"""Application announcement endpoints."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.api.permissions import APP_ENVS, assert_app_role, to_naive_utc
from backend.core.database import get_db
from backend.core.pagination import paged_envelope, paginate_query, wants_paging
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import AppAnnouncement
from backend.models.models import User
from backend.services.audit_service import record_audit

from .common import APP_MAINTAIN_ROLES, _client_ip, _get_app_or_404, _serialize_announcement
from .schemas import AnnouncementCreate, AnnouncementUpdate

router = APIRouter()


@router.get("/{app_id}/announcements")
def list_application_announcements(
    app_id: int,
    page: Optional[int] = Query(None, ge=1),
    page_size: Optional[int] = Query(None, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id)
    _get_app_or_404(db, app_id)
    q = (
        db.query(AppAnnouncement)
        .filter(AppAnnouncement.app_id == app_id)
        .order_by(AppAnnouncement.is_pinned.desc(), AppAnnouncement.created_at.desc(), AppAnnouncement.id.desc())
    )
    if wants_paging(page, page_size):
        current_page = page or 1
        size = page_size or 20
        rows, total = paginate_query(q, current_page, size)
        return paged_envelope([_serialize_announcement(item) for item in rows], current_page, size, total)
    rows = q.all()
    return [_serialize_announcement(item) for item in rows]


@router.post("/{app_id}/announcements", status_code=status.HTTP_201_CREATED)
def create_application_announcement(
    app_id: int,
    payload: AnnouncementCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)

    env = (payload.env or "prod").strip().lower()
    if env not in (APP_ENVS | {"all"}):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的环境标识: {payload.env}",
        )
    severity = (payload.severity or "info").strip().lower()
    if severity not in {"info", "warning", "critical"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="severity 仅支持 info / warning / critical",
        )

    item = AppAnnouncement(
        app_id=app_id,
        title=payload.title.strip(),
        content=(payload.content or "").strip(),
        planned_update_time=to_naive_utc(payload.planned_update_time),
        env=env,
        severity=severity,
        is_pinned=bool(payload.is_pinned),
        created_by=current_user.username,
        created_at=utc_now(),
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    client_ip = request.client.host if request.client else "127.0.0.1"
    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="create_announcement",
        target=f"app:{app_obj.code}",
        detail=f"title={item.title}, planned_update_time={utc_iso_z(item.planned_update_time)}",
        client_ip=client_ip,
        app_id=app_obj.id,
    )
    return _serialize_announcement(item)


def _validate_announcement_fields(env: Optional[str], severity: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    env_norm = None
    if env is not None:
        env_norm = env.strip().lower()
        if env_norm not in (APP_ENVS | {"all"}):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"不支持的环境标识: {env}",
            )
    severity_norm = None
    if severity is not None:
        severity_norm = severity.strip().lower()
        if severity_norm not in {"info", "warning", "critical"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="severity 仅支持 info / warning / critical",
            )
    return env_norm, severity_norm


def _load_announcement(db: Session, app_id: int, ann_id: int) -> AppAnnouncement:
    item = (
        db.query(AppAnnouncement)
        .filter(AppAnnouncement.id == ann_id, AppAnnouncement.app_id == app_id)
        .first()
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="公告不存在")
    return item


@router.put("/{app_id}/announcements/{ann_id}")
def update_application_announcement(
    app_id: int,
    ann_id: int,
    payload: AnnouncementUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)
    item = _load_announcement(db, app_id, ann_id)

    env_norm, severity_norm = _validate_announcement_fields(payload.env, payload.severity)
    if payload.title is not None:
        item.title = payload.title.strip()
    if payload.content is not None:
        item.content = payload.content.strip()
    if payload.clear_planned_update_time:
        item.planned_update_time = None
    elif payload.planned_update_time is not None:
        item.planned_update_time = to_naive_utc(payload.planned_update_time)
    if env_norm is not None:
        item.env = env_norm
    if severity_norm is not None:
        item.severity = severity_norm
    if payload.is_pinned is not None:
        item.is_pinned = bool(payload.is_pinned)
    db.commit()
    db.refresh(item)

    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="update_announcement",
        target=f"app:{app_obj.code}/announcement:{item.id}",
        detail=f"title={item.title}, env={item.env}",
        client_ip=_client_ip(request),
        app_id=app_obj.id,
    )
    return _serialize_announcement(item)


@router.delete("/{app_id}/announcements/{ann_id}")
def delete_application_announcement(
    app_id: int,
    ann_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_app_role(db, current_user, app_id, allowed_roles=APP_MAINTAIN_ROLES)
    app_obj = _get_app_or_404(db, app_id)
    item = _load_announcement(db, app_id, ann_id)

    title = item.title
    db.delete(item)
    db.commit()

    record_audit(
        db,
        username=current_user.username,
        module="APP",
        action="delete_announcement",
        target=f"app:{app_obj.code}/announcement:{ann_id}",
        detail=f"title={title}",
        client_ip=_client_ip(request),
        app_id=app_obj.id,
    )
    return {"deleted": True, "id": ann_id}
