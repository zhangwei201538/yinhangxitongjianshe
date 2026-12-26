"""AAM IGA, service accounts (machine identity), JML, recertification, and third-party routes."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.aam_portal.governance import get_user_identity_claims
from backend.aam_portal.models import (
    AamJmlRequest,
    AamOidcClient,
    AamRecertCampaign,
    AamServiceAccount,
    AamThirdPartyAccess,
    AamThirdPartyOrg,
)
from backend.aam_portal.routes.common import ensure_seeded, issuer_base
from backend.aam_portal.services.iga import (
    apply_jml_request,
    apply_recert_campaign,
    cancel_service_account_rotation,
    confirm_service_account_rotation,
    create_jml_request,
    create_recert_campaign,
    create_service_account,
    create_third_party_access,
    create_third_party_org,
    decide_jml_request,
    decide_recert_item,
    get_iga_provider_status,
    introspect_service_account_token,
    issue_service_account_token,
    revoke_service_account,
    revoke_third_party_access,
    serialize_jml,
    serialize_recert_campaign,
    serialize_service_account,
    serialize_third_party_access,
    serialize_third_party_org,
    start_service_account_rotation,
    sweep_expired_third_party_access,
    sweep_overdue_recert_campaigns,
    update_client_audiences,
)
from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_now
from backend.models.models import User

router = APIRouter(prefix="/iga", tags=["AAM IGA & Machine Identity"])

_READ_ROLES = {"admin", "auditor", "sec_admin", "sys_admin"}
_WRITE_ROLES = {"admin", "sec_admin", "sys_admin"}


def _effective_roles(db: Session, user: User) -> set[str]:
    roles = {(user.role or "").strip().lower()}
    claims = get_user_identity_claims(db, user.username, user.role)
    triad = (claims.get("triad_role") or "").strip().lower()
    if triad:
        roles.add(triad)
    return roles


def _require_iga_read(db: Session, user: User) -> None:
    if not (_effective_roles(db, user) & _READ_ROLES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="iga_read_forbidden")


def _require_iga_write(db: Session, user: User) -> None:
    if not (_effective_roles(db, user) & _WRITE_ROLES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="iga_write_forbidden")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


class ServiceAccountCreateIn(BaseModel):
    service_account_id: str = Field(..., min_length=3, max_length=96)
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field("", max_length=500)
    owner: str = Field(..., min_length=1, max_length=64)
    audiences: List[str] = Field(..., min_length=1)
    scopes: List[str] = Field(default_factory=list)
    token_ttl_minutes: int = Field(15, ge=1, le=60)
    expires_at: Optional[datetime] = None


class ServiceAccountTokenIn(BaseModel):
    client_secret: str = Field(..., min_length=1)
    audience: str = Field(..., min_length=1)
    scopes: Optional[List[str]] = None


class TokenIntrospectIn(BaseModel):
    token: str = Field(..., min_length=1)
    expected_audience: Optional[str] = None
    required_scope: Optional[str] = None


class ClientAudiencesIn(BaseModel):
    audiences: List[str] = Field(default_factory=list)


class JmlCreateIn(BaseModel):
    request_type: str = Field(..., min_length=4, max_length=16)
    target_username: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field("", max_length=128)
    email: str = Field("", max_length=128)
    department: str = Field("", max_length=128)
    business_line: str = Field("", max_length=128)
    requested_role: str = Field("viewer", max_length=32)
    requested_triad_role: str = Field("", max_length=32)
    reason: str = Field("", max_length=500)


class JmlDecideIn(BaseModel):
    approve: bool
    comment: str = Field("", max_length=500)


class RecertCampaignCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    reviewer: str = Field(..., min_length=1, max_length=64)
    due_at: datetime
    overdue_action: str = Field("flag_only", max_length=32)
    scope: Dict[str, Any] = Field(default_factory=dict)


class RecertItemDecideIn(BaseModel):
    decision: str = Field(..., min_length=4, max_length=24)
    target_role: Optional[str] = None
    comment: str = Field("", max_length=500)


class ThirdPartyOrgCreateIn(BaseModel):
    org_code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    org_type: str = Field("vendor", max_length=32)
    sponsor: str = Field(..., min_length=1, max_length=64)
    contact_name: str = Field("", max_length=64)
    contact_email: str = Field("", max_length=128)


class ThirdPartyAccessCreateIn(BaseModel):
    org_code: str = Field(..., min_length=2, max_length=64)
    username: str = Field(..., min_length=1, max_length=64)
    full_name: str = Field("", max_length=128)
    email: str = Field("", max_length=128)
    contract_ref: str = Field("", max_length=128)
    sponsor: str = Field(..., min_length=1, max_length=64)
    owner: str = Field(..., min_length=1, max_length=64)
    allowed_scopes: List[str] = Field(default_factory=list)
    valid_from: Optional[datetime] = None
    contract_expires_at: datetime


class RevokeReasonIn(BaseModel):
    reason: str = Field("", max_length=500)


@router.get("/overview")
def iga_overview(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    sweep_expired_third_party_access(db)
    sweep_overdue_recert_campaigns(db)
    return {
        "counts": {
            "service_accounts_active": db.query(AamServiceAccount)
            .filter(AamServiceAccount.status == "active")
            .count(),
            "service_accounts_revoked": db.query(AamServiceAccount)
            .filter(AamServiceAccount.status == "revoked")
            .count(),
            "jml_pending": db.query(AamJmlRequest).filter(AamJmlRequest.status == "pending").count(),
            "recert_open": db.query(AamRecertCampaign).filter(AamRecertCampaign.status == "open").count(),
            "recert_overdue": db.query(AamRecertCampaign).filter(AamRecertCampaign.status == "overdue").count(),
            "third_party_orgs": db.query(AamThirdPartyOrg).count(),
            "third_party_active": db.query(AamThirdPartyAccess)
            .filter(AamThirdPartyAccess.status == "active")
            .count(),
            "third_party_expired": db.query(AamThirdPartyAccess)
            .filter(AamThirdPartyAccess.status == "expired")
            .count(),
        },
        "providers": get_iga_provider_status(),
    }


@router.get("/service-accounts")
def list_service_accounts(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    rows = db.query(AamServiceAccount).order_by(AamServiceAccount.id.desc()).all()
    return {"items": [serialize_service_account(r) for r in rows]}


@router.post("/service-accounts", status_code=status.HTTP_201_CREATED)
def create_service_account_endpoint(
    body: ServiceAccountCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row, raw_secret = create_service_account(
            db,
            service_account_id=body.service_account_id,
            name=body.name,
            description=body.description,
            owner=body.owner,
            audiences=body.audiences,
            scopes=body.scopes,
            token_ttl_minutes=body.token_ttl_minutes,
            expires_at=body.expires_at,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except ValueError as exc:
        code = str(exc)
        http_status = 409 if code == "service_account_exists" else 400
        raise HTTPException(status_code=http_status, detail=code) from exc
    return {
        "item": serialize_service_account(row),
        "one_time_secret": raw_secret,
        "secret_warning": "此凭证仅在本次响应显示一次，不会再次返回。",
    }


@router.post("/service-accounts/{sa_id}/rotate/start")
def start_sa_rotation(
    sa_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row, raw_secret = start_service_account_rotation(
            db, service_account_id=sa_id, actor=current_user.username, ip_address=_client_ip(request)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "item": serialize_service_account(row),
        "one_time_pending_secret": raw_secret,
        "secret_warning": "确认切换前旧凭证保持有效；新凭证仅在本次响应显示一次。",
    }


@router.post("/service-accounts/{sa_id}/rotate/confirm")
def confirm_sa_rotation(
    sa_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = confirm_service_account_rotation(
            db, service_account_id=sa_id, actor=current_user.username, ip_address=_client_ip(request)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"item": serialize_service_account(row)}


@router.post("/service-accounts/{sa_id}/rotate/cancel")
def cancel_sa_rotation(
    sa_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = cancel_service_account_rotation(
            db, service_account_id=sa_id, actor=current_user.username, ip_address=_client_ip(request)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"item": serialize_service_account(row)}


@router.post("/service-accounts/{sa_id}/revoke")
def revoke_sa(
    sa_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = revoke_service_account(
            db, service_account_id=sa_id, actor=current_user.username, ip_address=_client_ip(request)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"item": serialize_service_account(row)}


@router.post("/service-accounts/{sa_id}/token")
def issue_sa_token(
    sa_id: str,
    body: ServiceAccountTokenIn,
    request: Request,
    db: Session = Depends(get_db),
):
    ensure_seeded(db)
    try:
        return issue_service_account_token(
            db,
            service_account_id=sa_id,
            client_secret=body.client_secret,
            audience=body.audience,
            scopes=body.scopes,
            issuer=issuer_base(request),
            ip_address=_client_ip(request),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/service-accounts/introspect")
def introspect_sa_token(body: TokenIntrospectIn, db: Session = Depends(get_db)):
    ensure_seeded(db)
    return introspect_service_account_token(
        db,
        token=body.token,
        expected_audience=body.expected_audience,
        required_scope=body.required_scope,
    )


@router.get("/clients")
def list_clients_audiences(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    rows = db.query(AamOidcClient).order_by(AamOidcClient.id.asc()).all()
    return {
        "items": [
            {
                "client_id": r.client_id,
                "client_name": r.client_name,
                "app_code": r.app_code,
                "audiences": list(r.audiences or []),
                "effective_default_audience": r.client_id,
                "status": r.status,
            }
            for r in rows
        ]
    }


@router.put("/clients/{client_id}/audiences")
def set_client_audiences(
    client_id: str,
    body: ClientAudiencesIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = update_client_audiences(
            db,
            client_id=client_id,
            audiences=body.audiences,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "client_id": row.client_id,
        "audiences": list(row.audiences or []),
        "effective_default_audience": row.client_id,
    }


@router.get("/jml")
def list_jml(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    rows = db.query(AamJmlRequest).order_by(AamJmlRequest.id.desc()).all()
    return {"items": [serialize_jml(r) for r in rows], "hr_feed_status": "unconfigured"}


@router.post("/jml", status_code=status.HTTP_201_CREATED)
def create_jml(
    body: JmlCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = create_jml_request(
            db,
            request_type=body.request_type,
            target_username=body.target_username,
            display_name=body.display_name,
            email=body.email,
            department=body.department,
            business_line=body.business_line,
            requested_role=body.requested_role,
            requested_triad_role=body.requested_triad_role,
            reason=body.reason,
            requester=current_user.username,
            ip_address=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": serialize_jml(row)}


@router.post("/jml/{request_id}/decide")
def decide_jml(
    request_id: str,
    body: JmlDecideIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = decide_jml_request(
            db,
            request_id=request_id,
            approve=body.approve,
            approver=current_user.username,
            comment=body.comment,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"item": serialize_jml(row)}


@router.post("/jml/{request_id}/apply")
def apply_jml(
    request_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = apply_jml_request(
            db,
            request_id=request_id,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"item": serialize_jml(row)}


@router.get("/recertifications")
def list_recertifications(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    sweep_overdue_recert_campaigns(db)
    rows = db.query(AamRecertCampaign).order_by(AamRecertCampaign.id.desc()).all()
    return {"items": [serialize_recert_campaign(db, r) for r in rows]}


@router.post("/recertifications", status_code=status.HTTP_201_CREATED)
def create_recertification(
    body: RecertCampaignCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = create_recert_campaign(
            db,
            name=body.name,
            reviewer=body.reviewer,
            due_at=body.due_at,
            overdue_action=body.overdue_action,
            scope=body.scope,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": serialize_recert_campaign(db, row)}


@router.post("/recertifications/{campaign_id}/items/{item_id}/decide")
def decide_recertification_item(
    campaign_id: str,
    item_id: int,
    body: RecertItemDecideIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        item = decide_recert_item(
            db,
            campaign_id=campaign_id,
            item_id=item_id,
            decision=body.decision,
            target_role=body.target_role,
            comment=body.comment,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"item_id": item.id, "decision": item.decision, "target_role": item.target_role}


@router.post("/recertifications/{campaign_id}/apply")
def apply_recertification(
    campaign_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = apply_recert_campaign(
            db, campaign_id=campaign_id, actor=current_user.username, ip_address=_client_ip(request)
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"item": serialize_recert_campaign(db, row)}


@router.post("/recertifications/sweep-overdue")
def sweep_overdue(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    affected = sweep_overdue_recert_campaigns(db, actor=current_user.username, now=utc_now())
    return {"overdue_campaigns": affected, "count": len(affected)}


@router.get("/third-party/orgs")
def list_tp_orgs(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    rows = db.query(AamThirdPartyOrg).order_by(AamThirdPartyOrg.id.desc()).all()
    return {"items": [serialize_third_party_org(r) for r in rows]}


@router.post("/third-party/orgs", status_code=status.HTTP_201_CREATED)
def create_tp_org(
    body: ThirdPartyOrgCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = create_third_party_org(
            db,
            org_code=body.org_code,
            name=body.name,
            org_type=body.org_type,
            sponsor=body.sponsor,
            contact_name=body.contact_name,
            contact_email=body.contact_email,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except ValueError as exc:
        code = str(exc)
        raise HTTPException(status_code=409 if code == "third_party_org_exists" else 400, detail=code) from exc
    return {"item": serialize_third_party_org(row)}


@router.get("/third-party/access")
def list_tp_access(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_read(db, current_user)
    sweep_expired_third_party_access(db)
    rows = db.query(AamThirdPartyAccess).order_by(AamThirdPartyAccess.id.desc()).all()
    return {"items": [serialize_third_party_access(r) for r in rows]}


@router.post("/third-party/access", status_code=status.HTTP_201_CREATED)
def create_tp_access(
    body: ThirdPartyAccessCreateIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = create_third_party_access(
            db,
            org_code=body.org_code,
            username=body.username,
            full_name=body.full_name,
            email=body.email,
            contract_ref=body.contract_ref,
            sponsor=body.sponsor,
            owner=body.owner,
            allowed_scopes=body.allowed_scopes,
            valid_from=body.valid_from,
            contract_expires_at=body.contract_expires_at,
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": serialize_third_party_access(row)}


@router.post("/third-party/access/{access_id}/revoke")
def revoke_tp_access(
    access_id: str,
    body: RevokeReasonIn,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    try:
        row = revoke_third_party_access(
            db,
            access_id=access_id,
            reason=body.reason or "管理员手动撤销",
            actor=current_user.username,
            ip_address=_client_ip(request),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"item": serialize_third_party_access(row)}


@router.post("/third-party/sweep-expired")
def sweep_tp_expired(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_seeded(db)
    _require_iga_write(db, current_user)
    revoked = sweep_expired_third_party_access(db, actor=current_user.username, now=utc_now())
    return {"revoked_access_ids": revoked, "count": len(revoked)}
