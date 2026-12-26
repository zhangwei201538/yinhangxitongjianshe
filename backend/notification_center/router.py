"""Notification-center REST API. Mounted by the ITSM host under ``/notifications``."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id, normalize_correlation_id
from backend.core.database import get_db
from backend.core.security import get_current_user, require_role
from backend.models.models import User
from backend.notification_center import service
from backend.notification_center.runtime import run_notification_cycle
from backend.notification_center.schemas import (
    DigestRunRequest,
    OncallCreate,
    OncallUpdate,
    PreferenceUpdate,
    SubscriptionCreate,
    SubscriptionUpdate,
)
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/notifications", tags=["通知中心 (Notification Center)"])

require_notification_admin = require_role("admin")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _correlation(request: Request) -> str:
    raw = getattr(request.state, "correlation_id", None) or get_correlation_id()
    if not raw:
        raw = request.headers.get("X-Correlation-ID")
    return normalize_correlation_id(raw)


def _to_http(exc: service.NotificationError) -> HTTPException:
    if isinstance(exc, service.NotificationNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, service.NotificationForbiddenError):
        code = status.HTTP_403_FORBIDDEN
    elif isinstance(exc, service.NotificationConflictError):
        code = status.HTTP_409_CONFLICT
    elif isinstance(exc, service.NotificationValidationError):
        code = 422
    else:
        code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail=str(exc))


def _envelope(
    cid: str, *, items: Optional[list[dict[str, Any]]] = None, total: Optional[int] = None, **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {"schema_version": service.DTO_SCHEMA_VERSION, "correlation_id": cid}
    if items is not None:
        payload["items"] = items
        payload["total"] = int(total or 0)
    payload.update(extra)
    return payload


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


@router.get("/subscriptions")
def list_subscriptions(
    request: Request,
    username: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        rows = service.list_subscriptions(db, actor=current_user, username=username)
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(
        cid,
        items=[service.serialize_subscription(row, cid) for row in rows],
        total=len(rows),
    )


@router.post("/subscriptions", status_code=status.HTTP_201_CREATED)
def create_subscription(
    payload: SubscriptionCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        row = service.create_subscription(
            db,
            actor=current_user,
            username=payload.username,
            event_type=payload.event_type,
            min_severity=payload.min_severity,
            channels=payload.channels,
            delivery_mode=payload.delivery_mode,
            enabled=payload.enabled,
            correlation_id=cid,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return service.serialize_subscription(row, cid)


@router.put("/subscriptions/{subscription_id}")
def update_subscription(
    subscription_id: int,
    payload: SubscriptionUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        row = service.update_subscription(
            db,
            actor=current_user,
            subscription_id=subscription_id,
            changes=payload.model_dump(exclude_unset=True),
            correlation_id=cid,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return service.serialize_subscription(row, cid)


@router.delete("/subscriptions/{subscription_id}")
def delete_subscription(
    subscription_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        service.delete_subscription(
            db, actor=current_user, subscription_id=subscription_id, correlation_id=cid
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(cid, deleted=True, id=subscription_id)


# ---------------------------------------------------------------------------
# Preferences (always the current user)
# ---------------------------------------------------------------------------


@router.get("/preferences")
def get_preferences(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    return service.serialize_preference(service.get_preference(db, current_user.username), cid)


@router.put("/preferences")
def update_preferences(
    payload: PreferenceUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        row = service.update_preferences(
            db,
            actor=current_user,
            changes=payload.model_dump(exclude_unset=True),
            correlation_id=cid,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return service.serialize_preference(row, cid)


# ---------------------------------------------------------------------------
# On-call routing agents
# ---------------------------------------------------------------------------


@router.get("/on-call")
def list_oncall(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    rows = service.list_oncall(db, actor=current_user)
    return _envelope(
        cid,
        items=[service.serialize_oncall(row, cid) for row in rows],
        total=len(rows),
    )


@router.post("/on-call", status_code=status.HTTP_201_CREATED)
def create_oncall(
    payload: OncallCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_notification_admin),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        row = service.create_oncall(
            db,
            actor=current_user,
            principal_username=payload.principal_username,
            agent_username=payload.agent_username,
            starts_at=payload.starts_at,
            ends_at=payload.ends_at,
            enabled=payload.enabled,
            correlation_id=cid,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return service.serialize_oncall(row, cid)


@router.put("/on-call/{oncall_id}")
def update_oncall(
    oncall_id: int,
    payload: OncallUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_notification_admin),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        row = service.update_oncall(
            db,
            actor=current_user,
            oncall_id=oncall_id,
            changes=payload.model_dump(exclude_unset=True),
            correlation_id=cid,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return service.serialize_oncall(row, cid)


@router.delete("/on-call/{oncall_id}")
def delete_oncall(
    oncall_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_notification_admin),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        service.delete_oncall(db, actor=current_user, oncall_id=oncall_id, correlation_id=cid)
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(cid, deleted=True, id=oncall_id)


# ---------------------------------------------------------------------------
# Deliveries, attempts, digests, maintenance run
# ---------------------------------------------------------------------------


@router.get("/deliveries")
def list_deliveries(
    request: Request,
    recipient: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    event_type: Optional[str] = Query(default=None),
    channel: Optional[str] = Query(default=None),
    digest_id: Optional[int] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        rows, total = service.list_deliveries(
            db,
            actor=current_user,
            recipient=recipient,
            status=status_filter,
            event_type=event_type,
            channel=channel,
            digest_id=digest_id,
            limit=limit,
            offset=offset,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(
        cid,
        items=[service.serialize_delivery(row, cid) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/deliveries/{delivery_id}/attempts")
def list_delivery_attempts(
    delivery_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        rows = service.list_delivery_attempts(db, actor=current_user, delivery_id=delivery_id)
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(
        cid,
        items=[service.serialize_attempt(row, cid) for row in rows],
        total=len(rows),
    )


@router.get("/digests")
def list_digests(
    request: Request,
    username: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    cid = _correlation(request)
    try:
        rows, total = service.list_digests(
            db,
            actor=current_user,
            username=username,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
    except service.NotificationError as exc:
        raise _to_http(exc) from exc
    return _envelope(
        cid,
        items=[service.serialize_digest(row, cid) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("/digests/run")
def run_digests(
    request: Request,
    payload: Optional[DigestRunRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_notification_admin),
) -> dict[str, Any]:
    cid = _correlation(request)
    summary = run_notification_cycle(
        db=db,
        now=payload.now if payload is not None else None,
        correlation_id=cid,
        transport=None,
        digest_transport=None,
    )
    summary.pop("correlation_id", None)
    record_audit(
        db,
        username=current_user.username,
        module="NOTIFICATIONS",
        action="DIGEST_RUN",
        target="notification_digests",
        detail=(
            f"generated={summary.get('digests_generated', 0)}; "
            f"attempted={summary.get('digests_attempted', 0)}; "
            f"sent={summary.get('digests_sent', 0)}; "
            f"failures={summary.get('digest_failures', 0)}"
        ),
        client_ip=_client_ip(request),
        correlation_id=cid,
        commit=True,
    )
    return _envelope(cid, **summary)


__all__ = ["router"]
