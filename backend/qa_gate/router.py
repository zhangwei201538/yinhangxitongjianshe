"""QA quality-gate REST API."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.database import get_db
from backend.core.security import get_current_user, require_admin, require_operator
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User
from backend.qa_gate.gate import (
    compute_uat_signature,
    evaluate_quality_gate,
    serialize_gate,
    serialize_reservation,
    serialize_uat,
    verify_uat_signature,
)
from backend.qa_gate.models import QualityWaiver, TestEnvReservation, TestGateRecord, UatSignoff
from backend.qa_gate.parsers import parse_cyclonedx, parse_sarif, parse_trivy
from backend.services.audit_service import record_audit

router = APIRouter(prefix="/qa", tags=["QA 质量门禁与测试准入"])

SCAN_STATUSES = {"passed", "failed", "warning", "unconfigured"}
UAT_PASS_CONCLUSIONS = {"passed", "approved", "pass", "accepted"}
UAT_FAIL_CONCLUSIONS = {"failed", "rejected", "fail", "declined"}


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
    status: str = "success",
) -> None:
    record_audit(
        db,
        username=user.username,
        module="QA",
        action=action,
        target=target,
        detail=detail,
        client_ip=_ip(request),
        status=status,
        commit=False,
    )
    db.commit()


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _normalize_status(raw: str, label: str) -> str:
    value = (raw or "unconfigured").strip().lower()
    aliases = {
        "ok": "passed",
        "pass": "passed",
        "fail": "failed",
        "not_configured": "unconfigured",
        "skipped": "unconfigured",
    }
    value = aliases.get(value, value)
    if value not in SCAN_STATUSES:
        raise HTTPException(status_code=400, detail=f"{label} 状态只能是 passed / failed / warning / unconfigured")
    return value


class _StrictRequest(BaseModel):
    """Reject unknown request fields instead of silently dropping them."""

    model_config = ConfigDict(extra="forbid")


class GateCreate(_StrictRequest):
    application: str = Field(..., min_length=1, max_length=128)
    version: str = Field(..., min_length=1, max_length=128)
    image_digest: str = Field("", max_length=160)
    test_plan: str = Field("", max_length=20000)
    automation_pass_rate: float = Field(0, ge=0, le=100)
    coverage: float = Field(0, ge=0, le=100)
    sast_status: str = Field("unconfigured", max_length=24)
    sast_summary: dict[str, Any] = Field(default_factory=dict)
    sca_status: str = Field("unconfigured", max_length=24)
    sca_summary: dict[str, Any] = Field(default_factory=dict)
    image_scan_status: str = Field("unconfigured", max_length=24)
    image_scan_summary: dict[str, Any] = Field(default_factory=dict)
    sbom_attachment: str = Field("", max_length=512)
    sbom_digest: str = Field("", max_length=160)
    signature_status: str = Field("unconfigured", max_length=24)


class WaiverCreate(_StrictRequest):
    vulnerability_id: str = Field(..., min_length=1, max_length=160)
    reason: str = Field(..., min_length=8, max_length=4000)
    expires_at: Optional[datetime] = None


class UatCreate(_StrictRequest):
    test_gate_id: Optional[int] = Field(None, ge=1)
    application: str = Field(..., min_length=1, max_length=128)
    version: str = Field(..., min_length=1, max_length=128)
    image_digest: str = Field("", max_length=160)
    business_owner: str = Field(..., min_length=1, max_length=128)
    qa_owner: str = Field(..., min_length=1, max_length=128)
    conclusion: str = Field(..., max_length=24)
    opinion: str = Field("", max_length=8000)

    @field_validator("conclusion")
    @classmethod
    def _normalize_conclusion(cls, value: str) -> str:
        key = (value or "").strip().lower()
        if key in UAT_PASS_CONCLUSIONS:
            return "passed"
        if key in UAT_FAIL_CONCLUSIONS:
            return "rejected"
        raise ValueError("UAT 结论只能是 passed/approved/pass/accepted 或 failed/rejected/fail/declined")


class ReserveIn(_StrictRequest):
    environment: str = Field(..., min_length=1, max_length=64)
    application: str = Field("", max_length=128)
    baseline_version: str = Field(..., min_length=1, max_length=128)
    image_digest: str = Field("", max_length=160)
    purpose: str = Field("", max_length=512)
    ttl_minutes: int = Field(60, ge=1, le=1440)


class ReleaseIn(_StrictRequest):
    lock_token: str = Field(..., min_length=8, max_length=256)
    force: bool = False


@router.post("/gates", status_code=201)
def create_gate(
    payload: GateCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    now = utc_now()
    row = TestGateRecord(
        application=payload.application.strip(),
        version=payload.version.strip(),
        image_digest=payload.image_digest.strip(),
        test_plan=payload.test_plan.strip(),
        automation_pass_rate=payload.automation_pass_rate,
        coverage=payload.coverage,
        sast_status=_normalize_status(payload.sast_status, "sast_status"),
        sast_summary_json=json.dumps(payload.sast_summary, ensure_ascii=False),
        sca_status=_normalize_status(payload.sca_status, "sca_status"),
        sca_summary_json=json.dumps(payload.sca_summary, ensure_ascii=False),
        image_scan_status=_normalize_status(payload.image_scan_status, "image_scan_status"),
        image_scan_summary_json=json.dumps(payload.image_scan_summary, ensure_ascii=False),
        sbom_attachment=payload.sbom_attachment.strip(),
        sbom_digest=payload.sbom_digest.strip().lower(),
        signature_status=payload.signature_status.strip().lower() or "unconfigured",
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "QA_GATE_SUBMIT",
        f"{row.application}/{row.version}#{row.id}",
        f"提交测试门禁记录：覆盖率={row.coverage}%，自动化通过率={row.automation_pass_rate}%，"
        f"SAST/SCA/镜像扫描={row.sast_status}/{row.sca_status}/{row.image_scan_status}",
    )
    db.refresh(row)
    return {"item": serialize_gate(row)}


@router.get("/gates")
def list_gates(
    application: Optional[str] = Query(None, max_length=128),
    version: Optional[str] = Query(None, max_length=128),
    limit: int = Query(100, ge=1, le=300),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(TestGateRecord)
    if application:
        query = query.filter(TestGateRecord.application == application)
    if version:
        query = query.filter(TestGateRecord.version == version)
    rows = query.order_by(TestGateRecord.id.desc()).limit(limit).all()
    return {"items": [serialize_gate(row) for row in rows], "total": len(rows)}


@router.get("/gates/evaluate")
def evaluate_gate(
    application: str = Query(..., min_length=1, max_length=128),
    version: Optional[str] = Query(None, max_length=128),
    image_digest: Optional[str] = Query(None, max_length=160),
    mode: Optional[str] = Query(None, max_length=16),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    try:
        result = evaluate_quality_gate(
            db, application=application, version=version, image_digest=image_digest, mode=mode
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"result": result}


@router.get("/gates/{gate_id}")
def get_gate(gate_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    row = db.get(TestGateRecord, gate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="测试门禁记录不存在")
    return {"item": serialize_gate(row)}


@router.post("/gates/{gate_id}/waivers", status_code=201)
def approve_waiver(
    gate_id: int,
    payload: WaiverCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    gate = db.get(TestGateRecord, gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="测试门禁记录不存在")
    expires = _naive_utc(payload.expires_at)
    if expires is not None and expires <= utc_now():
        raise HTTPException(status_code=400, detail="豁免到期时间必须晚于当前时间")
    row = QualityWaiver(
        gate_id=gate_id,
        vulnerability_id=payload.vulnerability_id.strip(),
        reason=payload.reason.strip(),
        approved_by=user.username,
        expires_at=expires,
        created_at=utc_now(),
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "QA_WAIVER_APPROVE",
        f"{gate.application}/{gate.version}#{gate.id}/{row.vulnerability_id}",
        f"批准 Critical 漏洞豁免至 {utc_iso_z(expires) or '长期'}；理由={row.reason}",
    )
    db.refresh(row)
    return {
        "item": {
            "id": row.id,
            "gate_id": row.gate_id,
            "vulnerability_id": row.vulnerability_id,
            "reason": row.reason,
            "approved_by": row.approved_by,
            "expires_at": utc_iso_z(row.expires_at),
            "created_at": utc_iso_z(row.created_at),
        }
    }


@router.get("/gates/{gate_id}/waivers")
def list_waivers(gate_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    rows = db.query(QualityWaiver).filter(QualityWaiver.gate_id == gate_id).order_by(QualityWaiver.id.desc()).all()
    return {
        "items": [
            {
                "id": row.id,
                "vulnerability_id": row.vulnerability_id,
                "reason": row.reason,
                "approved_by": row.approved_by,
                "expires_at": utc_iso_z(row.expires_at),
                "revoked_at": utc_iso_z(row.revoked_at),
                "created_at": utc_iso_z(row.created_at),
            }
            for row in rows
        ]
    }


@router.post("/uat-signoffs", status_code=201)
def create_uat_signoff(
    payload: UatCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    gate = db.get(TestGateRecord, payload.test_gate_id) if payload.test_gate_id is not None else None
    if payload.test_gate_id is not None and gate is None:
        raise HTTPException(status_code=404, detail="关联的测试门禁记录不存在")
    if gate is not None and (
        gate.application != payload.application.strip() or gate.version != payload.version.strip()
    ):
        raise HTTPException(status_code=400, detail="UAT 签字单的应用/版本与关联门禁记录不一致")
    now = utc_now()
    row = UatSignoff(
        test_gate_id=gate.id if gate is not None else None,
        application=payload.application.strip(),
        version=payload.version.strip(),
        image_digest=payload.image_digest.strip() or (gate.image_digest if gate is not None else ""),
        business_owner=payload.business_owner.strip(),
        qa_owner=payload.qa_owner.strip(),
        conclusion=payload.conclusion.strip().lower(),
        opinion=payload.opinion.strip(),
        signed_at=now,
        created_by=user.username,
        created_at=now,
        signature_hash="",
    )
    row.signature_hash = compute_uat_signature(row)
    db.add(row)
    db.flush()
    _audit(
        db,
        user,
        request,
        "QA_UAT_SIGNOFF",
        f"{row.application}/{row.version}#{row.id}",
        f"UAT 签字单留痕：业务负责人={row.business_owner}，测试负责人={row.qa_owner}，结论={row.conclusion}",
    )
    db.refresh(row)
    return {"item": serialize_uat(row)}


@router.get("/uat-signoffs")
def list_uat_signoffs(
    application: Optional[str] = Query(None, max_length=128),
    version: Optional[str] = Query(None, max_length=128),
    limit: int = Query(100, ge=1, le=300),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(UatSignoff)
    if application:
        query = query.filter(UatSignoff.application == application)
    if version:
        query = query.filter(UatSignoff.version == version)
    rows = query.order_by(UatSignoff.id.desc()).limit(limit).all()
    return {"items": [{**serialize_uat(row), "valid": verify_uat_signature(row)} for row in rows]}


@router.get("/uat-signoffs/{signoff_id}/verify")
def verify_signoff(signoff_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    row = db.get(UatSignoff, signoff_id)
    if row is None:
        raise HTTPException(status_code=404, detail="UAT 签字单不存在")
    valid = verify_uat_signature(row)
    return {
        "id": row.id,
        "valid": valid,
        "algorithm": "sha256",
        "stored_signature": row.signature_hash if valid else None,
        "expected_signature": compute_uat_signature(row) if not valid else row.signature_hash,
    }


@router.post("/reports/parse/{report_type}")
def parse_offline_report(
    report_type: str,
    payload: Any,
    _: User = Depends(require_operator),
):
    parsers = {"sarif": parse_sarif, "cyclonedx": parse_cyclonedx, "trivy": parse_trivy}
    parser = parsers.get(report_type.lower())
    if parser is None:
        raise HTTPException(status_code=400, detail="report_type 只能是 sarif / cyclonedx / trivy")
    try:
        return {"report": parser(payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"报告解析失败：{exc}") from exc


@router.post("/environments/reserve", status_code=201)
def reserve_environment(
    payload: ReserveIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    environment = payload.environment.strip().upper()
    now = utc_now()
    active = (
        db.query(TestEnvReservation)
        .with_for_update()
        .filter(TestEnvReservation.environment == environment, TestEnvReservation.status == "active")
        .order_by(TestEnvReservation.id.desc())
        .all()
    )
    for row in active:
        if row.expires_at <= now:
            row.status = "expired"
            row.released_at = now
            row.force_released = True
            continue
        same = (
            row.baseline_version == payload.baseline_version.strip()
            and (row.image_digest or "") == (payload.image_digest.strip() or "")
            and (not payload.application or row.application == payload.application.strip())
        )
        if same and row.owner == user.username:
            db.commit()
            response.status_code = 200
            return {"item": serialize_reservation(row, include_token=True), "reused": True}
        db.commit()
        raise HTTPException(
            status_code=409,
            detail=(
                f"测试环境 {environment} 已被 {row.owner} 占用，基线版本={row.baseline_version}，"
                "禁止并行冲突版本；请等待释放或使用其他环境"
            ),
        )
    row = TestEnvReservation(
        environment=environment,
        application=payload.application.strip(),
        baseline_version=payload.baseline_version.strip(),
        image_digest=payload.image_digest.strip(),
        purpose=payload.purpose.strip(),
        owner=user.username,
        lock_token=secrets.token_urlsafe(24),
        status="active",
        acquired_at=now,
        expires_at=now + timedelta(minutes=payload.ttl_minutes),
        created_at=now,
    )
    try:
        db.add(row)
        db.flush()
        _audit(
            db,
            user,
            request,
            "QA_ENV_RESERVE",
            f"{environment}#{row.id}",
            f"占用 {environment} 环境基线 {row.baseline_version}，TTL={payload.ttl_minutes} 分钟，用途={row.purpose}",
        )
        db.refresh(row)
        return {"item": serialize_reservation(row, include_token=True), "reused": False}
    except IntegrityError as exc:
        db.rollback()
        existing = (
            db.query(TestEnvReservation)
            .filter(TestEnvReservation.environment == environment, TestEnvReservation.status == "active")
            .first()
        )
        if (
            existing is not None
            and existing.owner == user.username
            and existing.baseline_version == payload.baseline_version.strip()
            and (existing.image_digest or "") == payload.image_digest.strip()
        ):
            response.status_code = 200
            return {"item": serialize_reservation(existing, include_token=True), "reused": True}
        raise HTTPException(status_code=409, detail=f"测试环境 {environment} 已被占用") from exc


@router.get("/environments")
def list_environment_reservations(
    environment: Optional[str] = Query(None, max_length=64),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = db.query(TestEnvReservation)
    if environment:
        query = query.filter(TestEnvReservation.environment == environment.strip().upper())
    if status_filter:
        query = query.filter(TestEnvReservation.status == status_filter)
    rows = query.order_by(TestEnvReservation.id.desc()).limit(300).all()
    return {"items": [serialize_reservation(row) for row in rows], "total": len(rows)}


@router.post("/environments/{reservation_id}/release")
def release_environment(
    reservation_id: int,
    payload: ReleaseIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_operator),
):
    row = db.get(TestEnvReservation, reservation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="测试环境占用记录不存在")
    if row.status != "active":
        raise HTTPException(status_code=409, detail=f"该环境占用锁当前状态为 {row.status}，不可重复释放")
    if not secrets.compare_digest(row.lock_token, payload.lock_token):
        raise HTTPException(status_code=403, detail="环境占用锁令牌不匹配")
    if row.owner != user.username and user.role != "admin":
        raise HTTPException(status_code=403, detail="仅锁持有者或管理员可释放环境")
    now = utc_now()
    row.status = "released"
    row.released_at = now
    row.force_released = bool(payload.force and user.role == "admin" and row.owner != user.username)
    _audit(
        db,
        user,
        request,
        "QA_ENV_RELEASE",
        f"{row.environment}#{row.id}",
        f"释放环境占用锁：baseline={row.baseline_version}，owner={row.owner}，强制={row.force_released}",
    )
    db.refresh(row)
    return {"item": serialize_reservation(row)}
