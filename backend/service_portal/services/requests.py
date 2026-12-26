"""Self-service catalog requests, progress nodes, and per-request audit hash chain."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application
from backend.models.models import User
from backend.service_portal.models import (
    ServiceCatalogAuditEvent,
    ServiceCatalogProgressNode,
    ServiceCatalogRequest,
)
from backend.service_portal.services.common import _clean_text, _naive_utc
from backend.services.audit_service import GENESIS_HASH, record_audit

REQUEST_TYPES = ("environment", "permission", "release_window")
REQUEST_TYPE_LABELS = {
    "environment": "环境申请",
    "permission": "权限申请",
    "release_window": "发布窗口申请",
}
REQUEST_PRIORITIES = ("low", "medium", "high")
REQUEST_STATUSES = ("pending", "in_progress", "completed", "rejected")
NODE_STATUSES = ("pending", "in_progress", "completed", "rejected")
REQUEST_NO_PREFIXES = {"environment": "ENV", "permission": "PERM", "release_window": "RELW"}

# (node_key, sequence, name, description) for each catalog type.
PROGRESS_PLANS: dict[str, list[tuple[str, int, str, str]]] = {
    "environment": [
        ("submitted", 1, "提交申请", "申请人提交环境申请，系统生成审计链。"),
        ("triage", 2, "服务台受理", "核验申请范围、环境用途与业务理由。"),
        ("provision", 3, "环境交付与验证", "按批复配置交付环境并完成可用性验证。"),
        ("confirm", 4, "申请人验收归档", "申请人确认交付结果并完成归档。"),
    ],
    "permission": [
        ("submitted", 1, "提交申请", "申请人提交权限申请，系统生成审计链。"),
        ("triage", 2, "权限合规审核", "核验最小权限、环境范围与有效期。"),
        ("grant", 3, "权限开通", "按批复范围开通权限并登记结果。"),
        ("confirm", 4, "申请人验收归档", "申请人确认权限可用并完成归档。"),
    ],
    "release_window": [
        ("submitted", 1, "提交申请", "申请人提交发布窗口申请，系统生成审计链。"),
        ("triage", 2, "窗口冲突与变更审核", "核验发布窗口、封网窗口与变更依赖。"),
        ("reserve", 3, "发布窗口预留", "为审批通过的发布计划预留窗口。"),
        ("confirm", 4, "申请人验收归档", "申请人确认窗口预留结果并完成归档。"),
    ],
}

NODE_ACTIONS: dict[str, tuple[str, ...]] = {
    "pending": ("start", "reject"),
    "in_progress": ("complete", "reject"),
    "completed": (),
    "rejected": (),
}


def _request_audit_digest(
    *,
    prev_hash: str,
    request_id: int,
    seq: int,
    action: str,
    node_id: Optional[int],
    node_key: str,
    actor_username: str,
    actor_role: str,
    from_status: str,
    to_status: str,
    detail: str,
    created_at: datetime,
) -> str:
    payload = {
        "version": 1,
        "prev_hash": prev_hash,
        "request_id": request_id,
        "seq": seq,
        "action": action,
        "node_id": node_id,
        "node_key": node_key,
        "actor_username": actor_username,
        "actor_role": actor_role,
        "from_status": from_status,
        "to_status": to_status,
        "detail": detail,
        "created_at": created_at.isoformat(),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_request_audit(
    db: Session,
    request_row: ServiceCatalogRequest,
    *,
    action: str,
    actor_username: str,
    actor_role: str,
    detail: str = "",
    node: Optional[ServiceCatalogProgressNode] = None,
    from_status: str = "",
    to_status: str = "",
) -> ServiceCatalogAuditEvent:
    """Append one hash-chained audit event; caller owns commit/rollback."""
    seq = int(request_row.audit_event_count or 0) + 1
    prev_hash = request_row.audit_head_hash or GENESIS_HASH
    created_at = utc_now()
    clean_detail = _clean_text(detail, 2000)
    node_id = int(node.id) if node is not None and node.id is not None else None
    node_key = str(node.node_key) if node is not None else ""
    digest = _request_audit_digest(
        prev_hash=prev_hash,
        request_id=int(request_row.id),
        seq=seq,
        action=action,
        node_id=node_id,
        node_key=node_key,
        actor_username=actor_username,
        actor_role=actor_role,
        from_status=from_status,
        to_status=to_status,
        detail=clean_detail,
        created_at=created_at,
    )
    event = ServiceCatalogAuditEvent(
        request_id=int(request_row.id),
        seq=seq,
        action=action,
        node_id=node_id,
        node_key=node_key,
        actor_username=actor_username,
        actor_role=actor_role,
        from_status=from_status,
        to_status=to_status,
        detail=clean_detail,
        prev_hash=prev_hash,
        entry_hash=digest,
        created_at=created_at,
    )
    db.add(event)
    db.flush()
    request_row.audit_head_hash = digest
    request_row.audit_event_count = seq
    db.flush()
    return event


def serialize_request_audit_event(event: ServiceCatalogAuditEvent) -> dict[str, Any]:
    return {
        "id": int(event.id),
        "seq": int(event.seq),
        "action": event.action,
        "node_id": int(event.node_id) if event.node_id is not None else None,
        "node_key": event.node_key or "",
        "actor_username": event.actor_username,
        "actor_role": event.actor_role or "",
        "from_status": event.from_status or "",
        "to_status": event.to_status or "",
        "detail": event.detail or "",
        "prev_hash": event.prev_hash,
        "entry_hash": event.entry_hash,
        "created_at": utc_iso_z(event.created_at),
    }


def verify_request_audit_chain(
    db: Session, request_row: ServiceCatalogRequest
) -> dict[str, Any]:
    events = (
        db.query(ServiceCatalogAuditEvent)
        .filter(ServiceCatalogAuditEvent.request_id == int(request_row.id))
        .order_by(ServiceCatalogAuditEvent.seq.asc(), ServiceCatalogAuditEvent.id.asc())
        .all()
    )
    expected_prev = GENESIS_HASH
    checked = 0
    first_break: Optional[dict[str, Any]] = None
    expected_seq = 1
    for event in events:
        checked += 1
        created_at = _naive_utc(event.created_at)
        digest_ok = False
        if created_at is not None:
            digest_ok = (
                _request_audit_digest(
                    prev_hash=event.prev_hash or "",
                    request_id=int(event.request_id),
                    seq=int(event.seq),
                    action=event.action,
                    node_id=int(event.node_id) if event.node_id is not None else None,
                    node_key=event.node_key or "",
                    actor_username=event.actor_username,
                    actor_role=event.actor_role or "",
                    from_status=event.from_status or "",
                    to_status=event.to_status or "",
                    detail=event.detail or "",
                    created_at=created_at,
                )
                == event.entry_hash
            )
        if int(event.seq) != expected_seq or (event.prev_hash or "") != expected_prev or not digest_ok:
            first_break = {"id": int(event.id), "seq": int(event.seq), "expected_seq": expected_seq}
            break
        expected_prev = event.entry_hash
        expected_seq += 1
    counters_ok = (
        int(request_row.audit_event_count or 0) == len(events)
        and (request_row.audit_head_hash or GENESIS_HASH) == expected_prev
    )
    if first_break is None and not counters_ok:
        first_break = {"id": None, "seq": expected_seq, "expected_seq": expected_seq}
    return {
        "ok": first_break is None,
        "checked": checked,
        "first_break": first_break,
        "head_hash": expected_prev,
        "counters_ok": counters_ok,
        "events": [serialize_request_audit_event(event) for event in events],
    }


def serialize_progress_node(node: ServiceCatalogProgressNode) -> dict[str, Any]:
    actions = NODE_ACTIONS.get(node.status, ()) if node.node_key != "submitted" else ()
    return {
        "id": int(node.id),
        "node_key": node.node_key,
        "sequence": int(node.sequence),
        "name": node.name,
        "description": node.description or "",
        "status": node.status,
        "actor_username": node.actor_username or "",
        "actor_role": node.actor_role or "",
        "comment": node.comment or "",
        "available_actions": list(actions),
        "started_at": utc_iso_z(node.started_at),
        "completed_at": utc_iso_z(node.completed_at),
        "created_at": utc_iso_z(node.created_at),
        "updated_at": utc_iso_z(node.updated_at),
    }


def load_progress_nodes_by_request(
    db: Session, request_ids: list[int]
) -> dict[int, list[ServiceCatalogProgressNode]]:
    """Prefetch and group ordered progress nodes for a page of requests."""
    grouped = {request_id: [] for request_id in request_ids}
    if not request_ids:
        return grouped
    nodes = (
        db.query(ServiceCatalogProgressNode)
        .filter(ServiceCatalogProgressNode.request_id.in_(request_ids))
        .order_by(
            ServiceCatalogProgressNode.request_id.asc(),
            ServiceCatalogProgressNode.sequence.asc(),
            ServiceCatalogProgressNode.id.asc(),
        )
        .all()
    )
    for node in nodes:
        grouped[int(node.request_id)].append(node)
    return grouped


def serialize_service_request(
    db: Session,
    row: ServiceCatalogRequest,
    *,
    include_audit: bool = False,
    progress_nodes: Optional[list[ServiceCatalogProgressNode]] = None,
) -> dict[str, Any]:
    nodes = progress_nodes
    if nodes is None:
        nodes = (
            db.query(ServiceCatalogProgressNode)
            .filter(ServiceCatalogProgressNode.request_id == int(row.id))
            .order_by(ServiceCatalogProgressNode.sequence.asc(), ServiceCatalogProgressNode.id.asc())
            .all()
        )
    counts = {status: 0 for status in NODE_STATUSES}
    for node in nodes:
        counts[node.status] = counts.get(node.status, 0) + 1
    actionable: Optional[ServiceCatalogProgressNode] = None
    if row.status not in ("completed", "rejected"):
        actionable = next((node for node in nodes if node.status in ("pending", "in_progress")), None)
    data: dict[str, Any] = {
        "id": int(row.id),
        "request_no": row.request_no,
        "request_type": row.request_type,
        "request_type_label": REQUEST_TYPE_LABELS.get(row.request_type, row.request_type),
        "title": row.title,
        "reason": row.reason or "",
        "application_id": int(row.application_id) if row.application_id is not None else None,
        "application_code": row.application_code or "",
        "application_name": row.application_name or "",
        "environment": row.environment or "",
        "permission_name": row.permission_name or "",
        "planned_start": utc_iso_z(row.planned_start),
        "planned_end": utc_iso_z(row.planned_end),
        "priority": row.priority,
        "status": row.status,
        "requester_user_id": int(row.requester_user_id) if row.requester_user_id is not None else None,
        "requester_username": row.requester_username or "",
        "requester_role": row.requester_role or "",
        "progress": [serialize_progress_node(node) for node in nodes],
        "progress_counts": counts,
        "current_node_id": int(actionable.id) if actionable is not None else None,
        "current_node_key": actionable.node_key if actionable is not None else None,
        "completed_at": utc_iso_z(row.completed_at),
        "audit_event_count": int(row.audit_event_count or 0),
        "audit_head_hash": row.audit_head_hash or GENESIS_HASH,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }
    if include_audit:
        verification = verify_request_audit_chain(db, row)
        data["audit_chain"] = verification["events"]
        data["audit_chain_valid"] = bool(verification["ok"])
        data["audit_chain_checked"] = int(verification["checked"])
    return data


def resolve_catalog_application(
    db: Session, *, application_id: Optional[int], application_code: Optional[str]
) -> Optional[Application]:
    code = str(application_code or "").strip()
    app_row: Optional[Application] = None
    if application_id is not None:
        app_row = db.get(Application, int(application_id))
        if app_row is None:
            raise HTTPException(status_code=404, detail="申请关联的应用不存在")
    if code:
        by_code = db.query(Application).filter(Application.code == code).first()
        if by_code is None:
            if app_row is None:
                raise HTTPException(status_code=404, detail="申请关联的应用不存在")
            raise HTTPException(status_code=400, detail="application_id 与 application_code 指向不同应用")
        if app_row is not None and int(app_row.id) != int(by_code.id):
            raise HTTPException(status_code=400, detail="application_id 与 application_code 指向不同应用")
        app_row = by_code
    return app_row


def create_service_request(
    db: Session,
    *,
    request_type: str,
    title: str,
    reason: str,
    application_id: Optional[int],
    application_code: str,
    environment: str,
    permission_name: str,
    planned_start: Optional[datetime],
    planned_end: Optional[datetime],
    priority: str,
    user: User,
    client_ip: str = "127.0.0.1",
) -> ServiceCatalogRequest:
    import secrets

    if request_type not in PROGRESS_PLANS:
        raise HTTPException(status_code=400, detail="request_type 只能是 environment / permission / release_window")
    app_row = resolve_catalog_application(db, application_id=application_id, application_code=application_code)
    now = utc_now()
    prefix = REQUEST_NO_PREFIXES[request_type]
    request_no = f"SR-{prefix}-{now:%Y%m%d}-{secrets.token_hex(3).upper()}"
    clean_title = _clean_text(title, 200)
    if not clean_title:
        suffix = (
            app_row.code
            if app_row is not None
            else (environment.strip() or permission_name.strip() or "未指定对象")
        )
        clean_title = f"{REQUEST_TYPE_LABELS[request_type]} - {suffix}"
    clean_reason = _clean_text(reason, 4000)
    row = ServiceCatalogRequest(
        request_no=request_no,
        request_type=request_type,
        title=clean_title,
        reason=clean_reason,
        application_id=int(app_row.id) if app_row is not None else None,
        application_code=app_row.code if app_row is not None else "",
        application_name=app_row.name if app_row is not None else "",
        environment=_clean_text(environment, 64),
        permission_name=_clean_text(permission_name, 128),
        planned_start=_naive_utc(planned_start),
        planned_end=_naive_utc(planned_end),
        priority=priority,
        status="pending",
        requester_user_id=int(user.id),
        requester_username=user.username,
        requester_role=user.role or "",
        audit_head_hash=GENESIS_HASH,
        audit_event_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    nodes: list[ServiceCatalogProgressNode] = []
    for node_key, sequence, name, description in PROGRESS_PLANS[request_type]:
        submitted = sequence == 1
        node = ServiceCatalogProgressNode(
            request_id=int(row.id),
            node_key=node_key,
            sequence=sequence,
            name=name,
            description=description,
            status="completed" if submitted else "pending",
            actor_username=user.username if submitted else "",
            actor_role=(user.role or "") if submitted else "",
            comment="申请已提交" if submitted else "",
            started_at=now if submitted else None,
            completed_at=now if submitted else None,
            created_at=now,
            updated_at=now,
        )
        db.add(node)
        nodes.append(node)
    db.flush()
    append_request_audit(
        db,
        row,
        action="REQUEST_CREATED",
        actor_username=user.username,
        actor_role=user.role or "",
        detail=f"创建{REQUEST_TYPE_LABELS[request_type]}：{clean_title}",
        from_status="",
        to_status="pending",
    )
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action="SERVICE_REQUEST_CREATE",
        target=row.request_no,
        detail=(
            f"创建自助申请 type={request_type}, app={row.application_code or '-'}, "
            f"env={row.environment or '-'}, permission={row.permission_name or '-'}, priority={priority}"
        ),
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return row


def transition_service_node(
    db: Session,
    *,
    request_id: int,
    node_id: int,
    action: str,
    comment: str,
    user: User,
    client_ip: str = "127.0.0.1",
) -> tuple[ServiceCatalogRequest, ServiceCatalogProgressNode]:
    if action not in ("start", "complete", "reject"):
        raise HTTPException(status_code=422, detail="action 只能是 start / complete / reject")
    request_row = (
        db.query(ServiceCatalogRequest)
        .filter(ServiceCatalogRequest.id == request_id)
        .with_for_update()
        .first()
    )
    if request_row is None:
        raise HTTPException(status_code=404, detail="自助申请不存在")
    node = (
        db.query(ServiceCatalogProgressNode)
        .filter(
            ServiceCatalogProgressNode.id == node_id,
            ServiceCatalogProgressNode.request_id == request_id,
        )
        .first()
    )
    if node is None:
        raise HTTPException(status_code=404, detail="进度节点不存在")
    if request_row.status in ("completed", "rejected"):
        raise HTTPException(status_code=409, detail=f"申请已处于终态 {request_row.status}，进度节点不可再操作")
    if node.node_key == "submitted":
        raise HTTPException(status_code=409, detail="提交节点为系统自动完成节点，不可人工操作")
    if node.status not in ("pending", "in_progress"):
        raise HTTPException(status_code=409, detail=f"进度节点已处于终态 {node.status}，不可重复操作")
    allowed = NODE_ACTIONS.get(node.status, ())
    if action not in allowed:
        if node.status == "pending" and action == "complete":
            raise HTTPException(status_code=409, detail="请先执行 start 启动节点，再执行 complete")
        raise HTTPException(status_code=409, detail=f"节点当前状态 {node.status} 不支持操作 {action}")

    current = (
        db.query(ServiceCatalogProgressNode)
        .filter(
            ServiceCatalogProgressNode.request_id == request_id,
            ServiceCatalogProgressNode.status.in_(("pending", "in_progress")),
        )
        .order_by(ServiceCatalogProgressNode.sequence.asc())
        .first()
    )
    if current is None or int(current.id) != int(node.id):
        raise HTTPException(status_code=409, detail="请先完成前置进度节点，再操作当前节点")
    if node.node_key == "confirm" and user.username != request_row.requester_username and user.role != "admin":
        raise HTTPException(status_code=403, detail="验收确认节点仅申请人本人或管理员可操作")

    now = utc_now()
    old_request_status = request_row.status
    old_node_status = node.status
    clean_comment = _clean_text(comment, 2000)
    node.actor_username = user.username
    node.actor_role = user.role or ""
    if clean_comment:
        node.comment = clean_comment
    if action == "start":
        node.status = "in_progress"
        node.started_at = now
        request_row.status = "in_progress"
        event_action = "NODE_STARTED"
    elif action == "complete":
        node.status = "completed"
        node.completed_at = now
        remaining = (
            db.query(ServiceCatalogProgressNode)
            .filter(
                ServiceCatalogProgressNode.request_id == request_id,
                ServiceCatalogProgressNode.id != node.id,
                ServiceCatalogProgressNode.status.notin_(("completed", "rejected")),
            )
            .count()
        )
        if remaining == 0:
            request_row.status = "completed"
            request_row.completed_at = now
        else:
            request_row.status = "in_progress"
        event_action = "NODE_COMPLETED"
    else:
        node.status = "rejected"
        node.completed_at = now
        request_row.status = "rejected"
        request_row.completed_at = now
        event_action = "NODE_REJECTED"
    request_row.updated_at = now
    node.updated_at = now
    db.flush()
    detail_text = f"节点[{node.sequence}.{node.node_key} {node.name}] {old_node_status} -> {node.status}"
    if clean_comment:
        detail_text += f"；意见：{clean_comment}"
    append_request_audit(
        db,
        request_row,
        action=event_action,
        actor_username=user.username,
        actor_role=user.role or "",
        detail=detail_text,
        node=node,
        from_status=old_request_status,
        to_status=request_row.status,
    )
    record_audit(
        db,
        username=user.username,
        module="SERVICE_PORTAL",
        action=f"SERVICE_REQUEST_NODE_{action.upper()}",
        target=request_row.request_no,
        detail=(
            f"操作进度节点 #{node.id} {node.node_key} {old_node_status}->{node.status}; "
            f"申请状态 {old_request_status}->{request_row.status}; 意见={clean_comment or '-'}"
        ),
        client_ip=client_ip,
        status="success",
        commit=False,
    )
    db.commit()
    db.refresh(request_row)
    db.refresh(node)
    return request_row, node
