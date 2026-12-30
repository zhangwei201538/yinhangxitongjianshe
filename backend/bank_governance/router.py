"""Python-only bank governance REST API.

The router provides four missing control domains and deliberately stays within
governance scope. It records every state-changing action in the existing audit
chain and enforces maker-checker separation for approvals and attestations.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from backend.bank_governance.models import (
    BankDataAccessRequest,
    BankDataAsset,
    BankRegulatoryReport,
    BankSecurityIncident,
    BankVendorRisk,
)
from backend.bank_governance.schemas import (
    AccessDecision,
    DataAccessCreate,
    DataAssetCreate,
    IncidentCreate,
    IncidentTransition,
    RegulatoryReportCreate,
    RegulatorySubmit,
    VendorAssessment,
    VendorCreate,
)
from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_auditor, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/bank", tags=["银行治理中心（Python）"])


def _ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _audit(
    db: Session,
    user: User,
    request: Request,
    action: str,
    target: str,
    detail: str,
    *,
    state: str = "success",
) -> None:
    record_audit(
        db,
        username=user.username,
        module="BANK_GOVERNANCE",
        action=action,
        target=target,
        detail=detail,
        client_ip=_ip(request),
        status=state,
        commit=False,
    )
    db.commit()


def _iso(value: Any) -> str | None:
    return utc_iso_z(value) if value else None


def _asset(row: BankDataAsset) -> dict[str, Any]:
    return {
        "id": row.id,
        "asset_code": row.asset_code,
        "name": row.name,
        "owner_unit": row.owner_unit,
        "classification": row.classification,
        "pii_category": row.pii_category,
        "residency": row.residency,
        "retention_days": row.retention_days,
        "status": row.status,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _effective_status(row: BankDataAccessRequest) -> str:
    if row.status in {"pending", "approved"} and row.expires_at and row.expires_at <= utc_now():
        return "expired"
    return row.status


def _access(row: BankDataAccessRequest) -> dict[str, Any]:
    return {
        "id": row.id,
        "request_no": row.request_no,
        "asset_id": row.asset_id,
        "asset_code": row.asset.asset_code if row.asset else None,
        "requester": row.requester,
        "purpose": row.purpose,
        "access_level": row.access_level,
        "status": _effective_status(row),
        "reviewer": row.reviewer,
        "review_comment": row.review_comment,
        "expires_at": _iso(row.expires_at),
        "reviewed_at": _iso(row.reviewed_at),
        "created_at": _iso(row.created_at),
    }


def _incident(row: BankSecurityIncident) -> dict[str, Any]:
    return {
        "id": row.id,
        "incident_no": row.incident_no,
        "title": row.title,
        "severity": row.severity,
        "category": row.category,
        "description": row.description,
        "status": row.status,
        "owner": row.owner,
        "detected_at": _iso(row.detected_at),
        "contained_at": _iso(row.contained_at),
        "resolved_at": _iso(row.resolved_at),
        "root_cause": row.root_cause,
        "regulator_reportable": row.regulator_reportable,
        "report_ref": row.report_ref,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _vendor(row: BankVendorRisk) -> dict[str, Any]:
    return {
        "id": row.id,
        "vendor_code": row.vendor_code,
        "name": row.name,
        "service": row.service,
        "criticality": row.criticality,
        "data_access": row.data_access,
        "owner": row.owner,
        "inherent_score": row.inherent_score,
        "residual_score": row.residual_score,
        "status": row.status,
        "findings": row.findings,
        "next_review_at": _iso(row.next_review_at),
        "last_assessed_at": _iso(row.last_assessed_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _report(row: BankRegulatoryReport) -> dict[str, Any]:
    return {
        "id": row.id,
        "report_code": row.report_code,
        "report_type": row.report_type,
        "period_start": _iso(row.period_start),
        "period_end": _iso(row.period_end),
        "status": row.status,
        "owner": row.owner,
        "evidence_hash": row.evidence_hash,
        "attestation_digest": row.attestation_digest,
        "attestation_note": row.attestation_note,
        "submitted_at": _iso(row.submitted_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


@router.get("/summary")
def governance_summary(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Return control-domain counts for the bank governance dashboard."""
    return {
        "data_assets": db.query(func.count(BankDataAsset.id)).scalar() or 0,
        "pending_access_requests": (
            db.query(func.count(BankDataAccessRequest.id))
            .filter(
                BankDataAccessRequest.status == "pending",
                or_(BankDataAccessRequest.expires_at.is_(None), BankDataAccessRequest.expires_at > utc_now()),
            )
            .scalar()
            or 0
        ),
        "open_security_incidents": (
            db.query(func.count(BankSecurityIncident.id))
            .filter(BankSecurityIncident.status.notin_(("resolved", "closed")))
            .scalar()
            or 0
        ),
        "high_risk_vendors": (
            db.query(func.count(BankVendorRisk.id))
            .filter(BankVendorRisk.status.in_(("mitigation_required", "pending")))
            .scalar()
            or 0
        ),
        "draft_regulatory_reports": (
            db.query(func.count(BankRegulatoryReport.id)).filter(BankRegulatoryReport.status == "draft").scalar() or 0
        ),
    }


@router.post("/data-assets", status_code=status.HTTP_201_CREATED)
def create_data_asset(
    payload: DataAssetCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if db.query(BankDataAsset).filter(BankDataAsset.asset_code == payload.asset_code).first():
        raise HTTPException(status_code=409, detail="数据资产编码已存在")
    row = BankDataAsset(**payload.model_dump(), created_by=user.username)
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DATA_ASSET_REGISTERED",
        row.asset_code,
        f"登记数据资产 {row.asset_code} 分类={row.classification}",
    )
    return _asset(row)


@router.get("/data-assets")
def list_data_assets(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.query(BankDataAsset).order_by(BankDataAsset.id.desc()).limit(200).all()
    return {"items": [_asset(row) for row in rows]}


@router.post("/data-access-requests", status_code=status.HTTP_201_CREATED)
def create_access_request(
    payload: DataAccessCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if payload.expires_at and payload.expires_at <= utc_now():
        raise HTTPException(422, "申请截止时间必须晚于当前时间")
    asset = db.get(BankDataAsset, payload.asset_id)
    if asset is None or asset.status != "active":
        raise HTTPException(status_code=404, detail="数据资产不存在或已停用")
    row = BankDataAccessRequest(
        request_no=f"DAR-{utc_now().strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}",
        requester=user.username,
        **payload.model_dump(),
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "DATA_ACCESS_REQUESTED",
        row.request_no,
        f"申请访问 {asset.asset_code} level={row.access_level}",
    )
    return _access(row)


@router.get("/data-access-requests")
def list_access_requests(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    query = (
        db.query(BankDataAccessRequest)
        .options(joinedload(BankDataAccessRequest.asset))
        .order_by(BankDataAccessRequest.id.desc())
    )
    if user.role not in {"admin", "auditor", "sec_admin", "sys_admin"}:
        query = query.filter(BankDataAccessRequest.requester == user.username)
    return {"items": [_access(row) for row in query.limit(200).all()]}


@router.post("/data-access-requests/{request_id}/approve")
def approve_access_request(
    request_id: int,
    payload: AccessDecision,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(BankDataAccessRequest, request_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="数据访问申请不存在")
    if _effective_status(row) != "pending":
        raise HTTPException(status_code=409, detail="只有 pending 申请可以审批")
    if row.requester == user.username:
        _audit(
            db,
            user,
            request,
            "DATA_ACCESS_APPROVAL_BLOCKED",
            row.request_no,
            "申请人不能审批自己的访问申请",
            state="blocked",
        )
        raise HTTPException(status_code=409, detail="申请人不能审批自己的访问申请")
    now = utc_now()
    deadline = payload.expires_at or now + timedelta(days=30)
    if row.expires_at:
        if payload.expires_at and payload.expires_at > row.expires_at:
            raise HTTPException(422, "审批期限不能超过申请期限")
        deadline = min(deadline, row.expires_at)
    if deadline <= now:
        raise HTTPException(422, "审批截止时间必须晚于当前时间")
    row.status = "approved"
    row.reviewer = user.username
    row.review_comment = payload.comment
    row.reviewed_at = utc_now()
    row.expires_at = deadline
    _audit(
        db,
        user,
        request,
        "DATA_ACCESS_APPROVED",
        row.request_no,
        f"审批通过，截止 {_iso(row.expires_at)}",
    )
    return _access(row)


@router.post("/data-access-requests/{request_id}/revoke")
def revoke_access_request(
    request_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(BankDataAccessRequest, request_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="数据访问申请不存在")
    if _effective_status(row) not in {"approved", "pending"}:
        raise HTTPException(status_code=409, detail="当前申请状态不能吊销")
    row.status = "revoked"
    row.reviewer = user.username
    row.reviewed_at = utc_now()
    _audit(db, user, request, "DATA_ACCESS_REVOKED", row.request_no, "管理员吊销数据访问权限")
    return _access(row)


@router.post("/security-incidents", status_code=status.HTTP_201_CREATED)
def create_security_incident(
    payload: IncidentCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = BankSecurityIncident(
        incident_no=f"SEC-{utc_now().strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}",
        created_by=user.username,
        **payload.model_dump(),
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "SECURITY_INCIDENT_OPENED",
        row.incident_no,
        f"{row.severity} {row.category} {row.title}",
    )
    return _incident(row)


@router.get("/security-incidents")
def list_security_incidents(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.query(BankSecurityIncident).order_by(BankSecurityIncident.id.desc()).limit(200).all()
    return {"items": [_incident(row) for row in rows]}


@router.post("/security-incidents/{incident_id}/transition")
def transition_security_incident(
    incident_id: int,
    payload: IncidentTransition,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(BankSecurityIncident, incident_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="安全事件不存在")
    allowed = {
        "detected": {"triaged"},
        "triaged": {"contained"},
        "contained": {"resolved"},
        "resolved": {"closed", "reopened"},
        "reopened": {"triaged"},
        "closed": {"reopened"},
    }
    if payload.status not in allowed.get(row.status, set()):
        raise HTTPException(status_code=409, detail=f"事件不能从 {row.status} 转移到 {payload.status}")
    if payload.status in {"resolved", "closed"} and not payload.root_cause and not row.root_cause:
        raise HTTPException(status_code=422, detail="事件解决或关闭前必须填写根因")
    if payload.status == "closed" and row.regulator_reportable and not (payload.report_ref or row.report_ref):
        raise HTTPException(422, "需报送事件关闭前必须填写报送编号")
    if payload.status == "reopened":
        row.contained_at = row.resolved_at = row.root_cause = None
    row.status = payload.status
    row.root_cause = payload.root_cause or row.root_cause
    row.owner = row.owner or user.username
    if payload.status == "contained":
        row.contained_at = utc_now()
    if payload.status == "resolved":
        row.resolved_at = utc_now()
    if payload.report_ref:
        row.report_ref = payload.report_ref
        row.regulator_reportable = True
    _audit(
        db,
        user,
        request,
        "SECURITY_INCIDENT_TRANSITION",
        row.incident_no,
        f"{row.status}: {payload.note}",
    )
    return _incident(row)


@router.post("/vendors", status_code=status.HTTP_201_CREATED)
def create_vendor(
    payload: VendorCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if db.query(BankVendorRisk).filter(BankVendorRisk.vendor_code == payload.vendor_code).first():
        raise HTTPException(status_code=409, detail="供应商编码已存在")
    row = BankVendorRisk(**payload.model_dump(), created_at=utc_now())
    db.add(row)
    db.flush()
    _audit(
        db, user, request, "VENDOR_REGISTERED", row.vendor_code, f"登记供应商 {row.name} criticality={row.criticality}"
    )
    return _vendor(row)


@router.get("/vendors")
def list_vendors(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.query(BankVendorRisk).order_by(BankVendorRisk.id.desc()).limit(200).all()
    return {"items": [_vendor(row) for row in rows]}


@router.post("/vendors/{vendor_id}/assess")
def assess_vendor(
    vendor_id: int,
    payload: VendorAssessment,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(BankVendorRisk, vendor_id)
    if row is None:
        raise HTTPException(status_code=404, detail="供应商不存在")
    row.inherent_score = payload.inherent_score
    row.residual_score = round(max(0.0, payload.inherent_score * (1 - payload.control_effectiveness / 100)), 2)
    row.findings = payload.findings
    row.next_review_at = payload.next_review_at
    row.last_assessed_at = utc_now()
    row.status = "accepted" if row.residual_score < 40 else "mitigation_required"
    _audit(
        db,
        user,
        request,
        "VENDOR_RISK_ASSESSED",
        row.vendor_code,
        f"inherent={row.inherent_score} residual={row.residual_score}",
    )
    return _vendor(row)


@router.post("/regulatory-reports", status_code=status.HTTP_201_CREATED)
def create_regulatory_report(
    payload: RegulatoryReportCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    if payload.owner != user.username:
        raise HTTPException(403, "报送编制人必须为当前用户")
    if db.query(BankRegulatoryReport).filter(BankRegulatoryReport.report_code == payload.report_code).first():
        raise HTTPException(status_code=409, detail="报送编号已存在")
    if (
        db.query(BankRegulatoryReport)
        .filter(
            BankRegulatoryReport.report_type == payload.report_type,
            BankRegulatoryReport.period_start == payload.period_start,
            BankRegulatoryReport.period_end == payload.period_end,
        )
        .first()
    ):
        raise HTTPException(status_code=409, detail="相同报送类型和期间的任务已存在")
    row = BankRegulatoryReport(**payload.model_dump())
    db.add(row)
    db.flush()
    _audit(db, user, request, "REGULATORY_REPORT_CREATED", row.report_code, f"创建报送 {row.report_type}")
    return _report(row)


@router.get("/regulatory-reports")
def list_regulatory_reports(db: Session = Depends(get_db), _: User = Depends(require_auditor)):
    rows = db.query(BankRegulatoryReport).order_by(BankRegulatoryReport.period_end.desc()).limit(200).all()
    return {"items": [_report(row) for row in rows]}


@router.post("/regulatory-reports/{report_id}/submit")
def submit_regulatory_report(
    report_id: int,
    payload: RegulatorySubmit,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    row = db.get(BankRegulatoryReport, report_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="监管报送不存在")
    if row.status != "draft":
        raise HTTPException(status_code=409, detail="只有 draft 报送可以提交")
    if row.owner == user.username:
        _audit(
            db,
            user,
            request,
            "REGULATORY_REPORT_SUBMIT_BLOCKED",
            row.report_code,
            "报送编制人不能进行最终提交",
            state="blocked",
        )
        raise HTTPException(status_code=409, detail="报送编制人不能进行最终提交")
    now = utc_now()
    row.evidence_hash = payload.evidence_hash.lower()
    row.attestation_note = payload.note
    row.attestation_digest = hashlib.sha256(
        f"{row.report_code}|{row.report_type}|{row.period_start.isoformat()}|{row.period_end.isoformat()}|"
        f"{row.evidence_hash}|{user.username}|{now.isoformat()}".encode()
    ).hexdigest()
    row.status = "submitted"
    row.submitted_at = now
    _audit(db, user, request, "REGULATORY_REPORT_SUBMITTED", row.report_code, f"提交报送 evidence={row.evidence_hash}")
    return _report(row)
