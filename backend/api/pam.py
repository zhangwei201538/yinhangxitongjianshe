"""PAM REST API: SSH recording search/replay and JIT privilege grants."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.models.pam import PrivilegeGrant
from backend.services.audit_service import record_audit
from backend.services.privilege_grants import (
    MAX_JIT_MINUTES,
    approve_grant_fields,
    check_active_grant,
    expire_privilege_grants,
    grant_request_no,
)
from backend.services.session_recording import find_recording, load_recording, search_recordings

router = APIRouter(prefix="/pam", tags=["PAM 堡垒机与 JIT 提权"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _require_auditor(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> User:
    if user.role not in {"admin", "viewer"}:
        record_audit(
            db,
            username=user.username,
            module="PAM",
            action="RECORDING_ACCESS_DENIED",
            target=request.url.path,
            detail="SSH 会话录像仅允许管理员/审计员只读查询",
            client_ip=_client_ip(request),
            status="failed",
        )
        raise HTTPException(status_code=403, detail="SSH 会话录像仅允许管理员/审计员只读查询")
    return user


def _parse_time(raw: Optional[str], label: str) -> Optional[datetime]:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{label} 必须为 ISO-8601 时间") from exc
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value


@router.get("/sessions")
def list_recordings(
    session_id: Optional[str] = Query(None, max_length=128),
    username: Optional[str] = Query(None, max_length=64),
    asset_id: Optional[int] = Query(None, ge=1),
    start: Optional[str] = Query(None, max_length=64),
    end: Optional[str] = Query(None, max_length=64),
    limit: int = Query(100, ge=1, le=500),
    _: User = Depends(_require_auditor),
):
    rows = search_recordings(
        session_id=session_id,
        username=username,
        asset_id=asset_id,
        start=_parse_time(start, "start"),
        end=_parse_time(end, "end"),
        limit=limit,
    )
    return {"items": [item.to_dict() for item in rows], "total": len(rows), "read_only": True}


def _recording_info_or_404(session_id: str):
    info = find_recording(session_id)
    if info is None:
        raise HTTPException(status_code=404, detail="SSH 会话录像不存在")
    return info


@router.get("/sessions/{session_id}/replay")
def replay_recording(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(_require_auditor),
):
    info = _recording_info_or_404(session_id)
    try:
        payload = load_recording(session_id, info.path)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=500, detail=f"录像文件损坏或无法解析: {type(exc).__name__}") from exc
    record_audit(
        db,
        username=user.username,
        module="PAM",
        action="RECORDING_REPLAY",
        target=f"session:{session_id[:64]}",
        detail=f"只读回放 SSH 会话录像：user={info.username}, asset={info.asset_name or info.asset_id}",
        client_ip=_client_ip(request),
    )
    return {"session": info.to_dict(include_header=True), "header": payload["header"], "events": payload["events"]}


@router.get("/sessions/{session_id}/download", response_class=PlainTextResponse)
def download_recording(
    session_id: str,
    _: User = Depends(_require_auditor),
):
    info = _recording_info_or_404(session_id)
    try:
        return PlainTextResponse(
            info.path.read_text(encoding="utf-8"),
            media_type="application/x-asciicast",
            headers={"Content-Disposition": f'attachment; filename="{info.path.name}"'},
        )
    except OSError as exc:
        raise HTTPException(status_code=500, detail="录像文件读取失败") from exc


class GrantCreate(BaseModel):
    asset_id: int = Field(..., ge=1)
    asset_name: str = Field("", max_length=160)
    operation: str = Field(..., min_length=1, max_length=128)
    reason: str = Field(..., min_length=4, max_length=2000)
    duration_minutes: int = Field(60, ge=1, le=MAX_JIT_MINUTES)
    high_risk: bool = True


class GrantDecision(BaseModel):
    comment: str = Field("", max_length=2000)


class GrantRevoke(BaseModel):
    reason: str = Field(..., min_length=1, max_length=2000)


def _serialize_grant(row: PrivilegeGrant) -> dict:
    return {
        "id": row.id,
        "request_no": row.request_no,
        "applicant": row.applicant,
        "asset_id": row.asset_id,
        "asset_name": row.asset_name or "",
        "operation": row.operation,
        "reason": row.reason,
        "duration_minutes": row.duration_minutes,
        "max_duration_minutes": MAX_JIT_MINUTES,
        "high_risk": bool(row.high_risk),
        "status": row.status,
        "approved_by": row.approved_by,
        "approval_comment": row.approval_comment or "",
        "rejected_by": row.rejected_by,
        "approved_at": utc_iso_z(row.approved_at),
        "starts_at": utc_iso_z(row.starts_at),
        "expires_at": utc_iso_z(row.expires_at),
        "revoked_at": utc_iso_z(row.revoked_at),
        "revoked_by": row.revoked_by,
        "revoke_reason": row.revoke_reason or "",
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def _get_grant(db: Session, grant_id: int) -> PrivilegeGrant:
    row = db.get(PrivilegeGrant, grant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="JIT 授权申请不存在")
    return row


@router.post("/grants", status_code=201)
def request_grant(
    payload: GrantCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    now = utc_now()
    row = PrivilegeGrant(
        request_no=grant_request_no(now),
        applicant=user.username,
        asset_id=payload.asset_id,
        asset_name=payload.asset_name.strip(),
        operation=payload.operation.strip(),
        reason=payload.reason.strip(),
        duration_minutes=payload.duration_minutes,
        high_risk=payload.high_risk,
        status="pending",
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        username=user.username,
        module="PAM",
        action="JIT_GRANT_REQUEST",
        target=row.request_no,
        detail=(
            f"申请 JIT 临时提权：asset={row.asset_id}, operation={row.operation}, "
            f"duration={row.duration_minutes} 分钟，原因={row.reason}"
        ),
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return {"item": _serialize_grant(row)}


@router.get("/grants")
def list_grants(
    status_filter: Optional[str] = Query(None, alias="status"),
    all_users: bool = Query(False, alias="all"),
    limit: int = Query(100, ge=1, le=300),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    query = db.query(PrivilegeGrant)
    if not (all_users and user.role == "admin"):
        query = query.filter(PrivilegeGrant.applicant == user.username)
    if status_filter:
        query = query.filter(PrivilegeGrant.status == status_filter)
    rows = query.order_by(PrivilegeGrant.id.desc()).limit(limit).all()
    return {"items": [_serialize_grant(row) for row in rows], "total": len(rows)}


@router.get("/grants/check")
def check_grant(
    asset_id: int = Query(..., ge=1),
    operation: str = Query(..., min_length=1, max_length=128),
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = check_active_grant(db, username=user.username, asset_id=asset_id, operation=operation)
    return {"active": row is not None, "grant": _serialize_grant(row) if row is not None else None}


@router.get("/grants/{grant_id}")
def get_grant(grant_id: int, db: Session = Depends(get_db), user: User = Depends(require_operator)):
    row = _get_grant(db, grant_id)
    if row.applicant != user.username and user.role != "admin":
        raise HTTPException(status_code=403, detail="仅申请人或管理员可查看该 JIT 授权")
    return {"item": _serialize_grant(row)}


@router.post("/grants/{grant_id}/approve")
def approve_grant(
    grant_id: int,
    payload: GrantDecision,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_grant(db, grant_id)
    if row.applicant == user.username:
        record_audit(
            db, username=user.username, module="PAM", action="JIT_GRANT_SOD_DENIED", target=row.request_no,
            detail="申请人不能审批自己的 JIT 提权申请", client_ip=_client_ip(request), status="failed",
        )
        raise HTTPException(status_code=403, detail="职责分离：JIT 提权审批人必须不同于申请人")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"该 JIT 申请已处理，当前状态 {row.status}")
    approve_grant_fields(row, approver=user.username, comment=payload.comment.strip())
    record_audit(
        db, username=user.username, module="PAM", action="JIT_GRANT_APPROVE", target=row.request_no,
        detail=(
            f"批准 JIT 提权：user={row.applicant}, asset={row.asset_id}, operation={row.operation}, "
            f"expires_at={utc_iso_z(row.expires_at)}"
        ),
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return {"item": _serialize_grant(row)}


@router.post("/grants/{grant_id}/reject")
def reject_grant(
    grant_id: int,
    payload: GrantDecision,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = _get_grant(db, grant_id)
    if row.applicant == user.username:
        record_audit(
            db, username=user.username, module="PAM", action="JIT_GRANT_SOD_DENIED", target=row.request_no,
            detail="申请人不能处理自己的 JIT 提权申请", client_ip=_client_ip(request), status="failed",
        )
        raise HTTPException(status_code=403, detail="职责分离：JIT 提权审批人必须不同于申请人")
    if row.status != "pending":
        raise HTTPException(status_code=409, detail=f"该 JIT 申请已处理，当前状态 {row.status}")
    now = utc_now()
    row.status = "rejected"
    row.rejected_by = user.username
    row.approval_comment = payload.comment.strip()
    row.updated_at = now
    record_audit(
        db, username=user.username, module="PAM", action="JIT_GRANT_REJECT", target=row.request_no,
        detail=f"驳回 JIT 提权申请：{row.approval_comment}",
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return {"item": _serialize_grant(row)}


@router.post("/grants/{grant_id}/revoke")
def revoke_grant(
    grant_id: int,
    payload: GrantRevoke,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = _get_grant(db, grant_id)
    if row.applicant != user.username and user.role != "admin":
        raise HTTPException(status_code=403, detail="仅申请人或管理员可回收该 JIT 授权")
    if row.status not in {"pending", "active"}:
        raise HTTPException(status_code=409, detail=f"当前状态 {row.status} 不可回收")
    now = utc_now()
    row.status = "revoked"
    row.revoked_at = now
    row.revoked_by = user.username
    row.revoke_reason = payload.reason.strip()
    row.updated_at = now
    record_audit(
        db, username=user.username, module="PAM", action="JIT_GRANT_REVOKE", target=row.request_no,
        detail=f"提前回收 JIT 提权：{row.revoke_reason}",
        client_ip=_client_ip(request),
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return {"item": _serialize_grant(row)}


@router.post("/grants/expire")
def expire_grants(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    reclaimed = expire_privilege_grants(db, client_ip=_client_ip(request))
    record_audit(
        db, username=user.username, module="PAM", action="JIT_GRANT_SWEEP", target="all",
        detail=f"手动触发 JIT 到期回收，回收 {reclaimed} 条", client_ip=_client_ip(request),
    )
    return {"reclaimed": reclaimed}
