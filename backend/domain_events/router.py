"""Admin-only REST surface for the durable domain-event outbox.

``router`` is exported with ``prefix="/domain-events"``; the host application
mounts it under ``settings.API_PREFIX`` like every other module.  Every route
requires the admin role (anonymous -> 401, operator/viewer/auditor -> 403).
There is deliberately no handler-execution or arbitrary-event-creation route:
enqueue belongs to the producing business transaction and consumption belongs
to a trusted worker process.
"""

from __future__ import annotations

import json
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from backend.core.correlation import get_correlation_id
from backend.core.database import get_db
from backend.core.security import require_admin
from backend.core.time_utils import utc_iso_z
from backend.domain_events.models import (
    DomainEventConsumerOffset,
    DomainEventDeadLetter,
    DomainEventDelivery,
    DomainEventOutbox,
)
from backend.domain_events.service import (
    DeadLetterAlreadyResolvedError,
    DeadLetterNotFoundError,
    DomainEventConflictError,
    DomainEventError,
    DomainEventNotFoundError,
    UnknownResolutionRequiredError,
    redrive_dead_letter,
)

OutboxStatus = Literal["pending", "processing", "processed", "failed", "dead_letter", "unknown"]
DeadLetterResolution = Literal["open", "redriven", "discarded"]


class RedriveRequest(BaseModel):
    """Explicit operator request to re-queue one open dead letter."""

    model_config = ConfigDict(extra="forbid")

    reason: Optional[str] = Field(default=None, max_length=1000)
    acknowledge_unknown: StrictBool = False
    resolution_note: Optional[str] = Field(default=None, max_length=1000)


def _json_payload(payload_json: Optional[str]) -> Any:
    if payload_json is None:
        return None
    try:
        return json.loads(payload_json)
    except (TypeError, ValueError):
        return payload_json


def serialize_outbox(event: DomainEventOutbox) -> dict[str, Any]:
    return {
        "id": event.id,
        "event_id": event.event_id,
        "event_type": event.event_type,
        "event_version": event.event_version,
        "aggregate_type": event.aggregate_type,
        "aggregate_id": event.aggregate_id,
        "payload_json": event.payload_json,
        "payload": _json_payload(event.payload_json),
        "correlation_id": event.correlation_id,
        "idempotency_key": event.idempotency_key,
        "status": event.status,
        "attempts": event.attempts,
        "max_attempts": event.max_attempts,
        "next_attempt_at": utc_iso_z(event.next_attempt_at),
        "lease_owner": event.lease_owner,
        "lease_expires_at": utc_iso_z(event.lease_expires_at),
        "last_error": event.last_error,
        "claim_reason": event.claim_reason,
        "created_at": utc_iso_z(event.created_at),
        "updated_at": utc_iso_z(event.updated_at),
        "processed_at": utc_iso_z(event.processed_at),
    }


def serialize_delivery(delivery: DomainEventDelivery) -> dict[str, Any]:
    return {
        "id": delivery.id,
        "consumer_name": delivery.consumer_name,
        "outbox_id": delivery.outbox_id,
        "event_id": delivery.event_id,
        "status": delivery.status,
        "attempts": delivery.attempts,
        "last_error": delivery.last_error,
        "correlation_id": delivery.correlation_id,
        "idempotency_key": delivery.idempotency_key,
        "created_at": utc_iso_z(delivery.created_at),
        "processed_at": utc_iso_z(delivery.processed_at),
    }


def serialize_dead_letter(letter: DomainEventDeadLetter) -> dict[str, Any]:
    return {
        "id": letter.id,
        "outbox_id": letter.outbox_id,
        "event_id": letter.event_id,
        "consumer_name": letter.consumer_name,
        "event_type": letter.event_type,
        "event_version": letter.event_version,
        "payload_json": letter.payload_json,
        "payload": _json_payload(letter.payload_json),
        "error": letter.error,
        "attempts": letter.attempts,
        "resolution_status": letter.resolution_status,
        "correlation_id": letter.correlation_id,
        "created_at": utc_iso_z(letter.created_at),
        "updated_at": utc_iso_z(letter.updated_at),
        "resolved_by": letter.resolved_by,
        "resolved_at": utc_iso_z(letter.resolved_at),
        "resolution_note": letter.resolution_note,
    }


def serialize_offset(offset: DomainEventConsumerOffset) -> dict[str, Any]:
    return {
        "id": offset.id,
        "consumer_name": offset.consumer_name,
        "event_type": offset.event_type,
        "last_event_id": offset.last_event_id,
        "last_outbox_id": offset.last_outbox_id,
        "updated_at": utc_iso_z(offset.updated_at),
    }


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


router = APIRouter(
    prefix="/domain-events",
    tags=["领域事件 Outbox (Domain Events)"],
    dependencies=[Depends(require_admin)],
)


def _list_outbox(
    db: Session,
    *,
    status: Optional[OutboxStatus],
    event_type: Optional[str],
    aggregate_type: Optional[str],
    aggregate_id: Optional[str],
    correlation_id: Optional[str],
    limit: int,
    offset: int,
) -> dict[str, Any]:
    query = db.query(DomainEventOutbox)
    if status is not None:
        query = query.filter(DomainEventOutbox.status == status)
    if event_type:
        query = query.filter(DomainEventOutbox.event_type == event_type)
    if aggregate_type:
        query = query.filter(DomainEventOutbox.aggregate_type == aggregate_type)
    if aggregate_id:
        query = query.filter(DomainEventOutbox.aggregate_id == aggregate_id)
    if correlation_id:
        query = query.filter(DomainEventOutbox.correlation_id == correlation_id)
    total = query.count()
    rows = query.order_by(DomainEventOutbox.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [serialize_outbox(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("", include_in_schema=False)
def list_outbox_root(
    db: Session = Depends(get_db),
    status: Optional[OutboxStatus] = Query(default=None),
    event_type: Optional[str] = Query(default=None, max_length=128),
    aggregate_type: Optional[str] = Query(default=None, max_length=64),
    aggregate_id: Optional[str] = Query(default=None, max_length=128),
    correlation_id: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return _list_outbox(
        db,
        status=status,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        correlation_id=correlation_id,
        limit=limit,
        offset=offset,
    )


@router.get("/outbox")
def list_outbox(
    db: Session = Depends(get_db),
    status: Optional[OutboxStatus] = Query(default=None),
    event_type: Optional[str] = Query(default=None, max_length=128),
    aggregate_type: Optional[str] = Query(default=None, max_length=64),
    aggregate_id: Optional[str] = Query(default=None, max_length=128),
    correlation_id: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List outbox rows (newest first) with optional equality filters."""
    return _list_outbox(
        db,
        status=status,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        correlation_id=correlation_id,
        limit=limit,
        offset=offset,
    )


def _event_bundle(db: Session, event: DomainEventOutbox) -> dict[str, Any]:
    deliveries = (
        db.query(DomainEventDelivery)
        .filter(DomainEventDelivery.outbox_id == event.id)
        .order_by(DomainEventDelivery.id.asc())
        .all()
    )
    letters = (
        db.query(DomainEventDeadLetter)
        .filter(DomainEventDeadLetter.outbox_id == event.id)
        .order_by(DomainEventDeadLetter.id.asc())
        .all()
    )
    offsets = (
        db.query(DomainEventConsumerOffset)
        .filter(DomainEventConsumerOffset.event_type == event.event_type)
        .order_by(DomainEventConsumerOffset.id.asc())
        .all()
    )
    return {
        "event": serialize_outbox(event),
        "deliveries": [serialize_delivery(item) for item in deliveries],
        "dead_letters": [serialize_dead_letter(item) for item in letters],
        "consumer_offsets": [serialize_offset(item) for item in offsets],
    }


@router.get("/outbox/{event_id}")
def get_outbox_event(event_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Inspect one event with its delivery ledger, dead letters and type offsets."""
    event = (
        db.query(DomainEventOutbox)
        .filter(DomainEventOutbox.event_id == event_id)
        .one_or_none()
    )
    if event is None:
        raise HTTPException(status_code=404, detail="领域事件不存在")
    return _event_bundle(db, event)


@router.get("/dead-letters")
def list_dead_letters(
    db: Session = Depends(get_db),
    resolution_status: Optional[DeadLetterResolution] = Query(default=None),
    consumer_name: Optional[str] = Query(default=None, max_length=128),
    event_type: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List dead letters (newest first), including resolved history."""
    query = db.query(DomainEventDeadLetter)
    if resolution_status is not None:
        query = query.filter(DomainEventDeadLetter.resolution_status == resolution_status)
    if consumer_name:
        query = query.filter(DomainEventDeadLetter.consumer_name == consumer_name)
    if event_type:
        query = query.filter(DomainEventDeadLetter.event_type == event_type)
    total = query.count()
    rows = query.order_by(DomainEventDeadLetter.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [serialize_dead_letter(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/unknown")
def list_unknown_events(
    db: Session = Depends(get_db),
    consumer_name: Optional[str] = Query(default=None, max_length=128),
    event_type: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List ambiguous outbox rows with their ledgers and open dead letters."""
    query = db.query(DomainEventOutbox).filter(DomainEventOutbox.status == "unknown")
    if event_type:
        query = query.filter(DomainEventOutbox.event_type == event_type)
    if consumer_name:
        query = query.filter(
            DomainEventOutbox.id.in_(
                db.query(DomainEventDeadLetter.outbox_id).filter(
                    DomainEventDeadLetter.resolution_status == "open",
                    DomainEventDeadLetter.consumer_name == consumer_name,
                )
            )
        )
    total = query.count()
    rows = query.order_by(DomainEventOutbox.id.desc()).offset(offset).limit(limit).all()
    return {
        "items": [_event_bundle(db, row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/dead-letters/{dead_letter_id}/redrive")
def redrive_dead_letter_endpoint(
    dead_letter_id: int,
    request: Request,
    body: Optional[RedriveRequest] = None,
    db: Session = Depends(get_db),
    user: Any = Depends(require_admin),
) -> dict[str, Any]:
    """Re-queue one open dead letter; unknown outcomes need explicit acknowledgement."""
    try:
        letter = redrive_dead_letter(
            db,
            dead_letter_id,
            user.username,
            reason=body.reason if body is not None else None,
            acknowledge_unknown=bool(body.acknowledge_unknown) if body is not None else False,
            resolution_note=body.resolution_note if body is not None else None,
            correlation_id=get_correlation_id(),
            client_ip=_client_ip(request),
        )
    except DeadLetterNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (UnknownResolutionRequiredError, DeadLetterAlreadyResolvedError, DomainEventConflictError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DomainEventNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DomainEventError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    event = db.query(DomainEventOutbox).filter(DomainEventOutbox.id == letter.outbox_id).one()
    return {"dead_letter": serialize_dead_letter(letter), "event": serialize_outbox(event)}


__all__ = [
    "DeadLetterResolution",
    "OutboxStatus",
    "RedriveRequest",
    "router",
    "serialize_dead_letter",
    "serialize_delivery",
    "serialize_offset",
    "serialize_outbox",
]
