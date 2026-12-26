"""QA gate evaluation shared by API endpoints and the production release admission path."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.bank_platform import Application
from backend.qa_gate.models import QualityWaiver, TestGateRecord, UatSignoff

TIER_CLASS = {
    "A": "core",
    "TIER1": "core",
    "1": "core",
    "B": "important",
    "TIER2": "important",
    "2": "important",
    "C": "general",
    "TIER3": "general",
    "3": "general",
}
TARGET_MODES = {"strict", "warn"}
VALID_STATUSES = {"passed", "failed", "unconfigured", "warning"}


class QualityGateBlockedError(ValueError):
    """Production admission was denied by QA evidence; carries the structured evaluation."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result
        reasons = result.get("failed_checks") or result.get("unconfigured_checks") or []
        message = result.get("status", "failed")
        if reasons:
            message += ": " + ", ".join(str(item) for item in reasons)
        super().__init__(f"质量门禁阻断生产发布（{message}）")


def _loads(raw: Optional[str]) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def application_class(tier: Optional[str]) -> str:
    return TIER_CLASS.get(str(tier or "tier3").strip().upper(), "general")


def find_application(db: Session, application: str) -> Optional[Application]:
    key = str(application or "").strip()
    if not key:
        return None
    return db.query(Application).filter((Application.code == key) | (Application.name == key)).first()


def gate_required_for_application(db: Session, application: str) -> tuple[bool, str]:
    app_obj = find_application(db, application)
    if app_obj is None:
        return False, "unregistered"
    classification = application_class(app_obj.tier)
    return classification in {"core", "important"}, classification


def serialize_gate(row: TestGateRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "application": row.application,
        "version": row.version,
        "image_digest": row.image_digest or "",
        "test_plan": row.test_plan or "",
        "automation_pass_rate": float(row.automation_pass_rate or 0),
        "coverage": float(row.coverage or 0),
        "sast_status": row.sast_status,
        "sast_summary": _loads(row.sast_summary_json),
        "sca_status": row.sca_status,
        "sca_summary": _loads(row.sca_summary_json),
        "image_scan_status": row.image_scan_status,
        "image_scan_summary": _loads(row.image_scan_summary_json),
        "sbom_attachment": row.sbom_attachment or "",
        "sbom_digest": row.sbom_digest or "",
        "signature_status": row.signature_status,
        "created_by": row.created_by,
        "created_at": utc_iso_z(row.created_at),
        "updated_at": utc_iso_z(row.updated_at),
    }


def uat_signature_payload(row: UatSignoff) -> str:
    return "|".join(
        [
            "uat-v1",
            str(row.application or ""),
            str(row.version or ""),
            str(row.image_digest or ""),
            str(row.test_gate_id if row.test_gate_id is not None else ""),
            str(row.business_owner or ""),
            str(row.qa_owner or ""),
            str(row.conclusion or ""),
            str(row.opinion or ""),
            row.signed_at.isoformat() if row.signed_at is not None else "",
            str(row.created_by or ""),
        ]
    )


def compute_uat_signature(row: UatSignoff) -> str:
    return hashlib.sha256(uat_signature_payload(row).encode("utf-8")).hexdigest()


def verify_uat_signature(row: UatSignoff) -> bool:
    return bool(row.signature_hash) and hmac.compare_digest(row.signature_hash, compute_uat_signature(row))


def serialize_uat(row: UatSignoff) -> dict[str, Any]:
    return {
        "id": row.id,
        "test_gate_id": row.test_gate_id,
        "application": row.application,
        "version": row.version,
        "image_digest": row.image_digest or "",
        "business_owner": row.business_owner,
        "qa_owner": row.qa_owner,
        "conclusion": row.conclusion,
        "opinion": row.opinion or "",
        "signed_at": utc_iso_z(row.signed_at),
        "created_by": row.created_by,
        "signature_hash": row.signature_hash,
        "signature_algorithm": "sha256",
    }


def serialize_reservation(row, include_token: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": row.id,
        "environment": row.environment,
        "application": row.application or "",
        "baseline_version": row.baseline_version,
        "image_digest": row.image_digest or "",
        "purpose": row.purpose or "",
        "owner": row.owner,
        "status": row.status,
        "acquired_at": utc_iso_z(row.acquired_at),
        "expires_at": utc_iso_z(row.expires_at),
        "released_at": utc_iso_z(row.released_at),
        "force_released": bool(row.force_released),
    }
    if include_token:
        data["lock_token"] = row.lock_token
    return data


def _status_check(status: str, summary: dict[str, Any]) -> tuple[str, str]:
    value = (status or "unconfigured").strip().lower()
    if value in {"passed", "pass", "ok", "success", "completed"}:
        return "passed", ""
    if value in {"warning", "warn"}:
        return "warning", "扫描器报告告警"
    if value in {"failed", "fail", "failure", "blocked"}:
        return "failed", "扫描器报告阻断项"
    if value in {"unconfigured", "not_configured", "not-configured", "skipped"}:
        return "unconfigured", "外部扫描器未配置或未执行，未形成有效证据"
    return "failed", f"无法识别的扫描状态: {value}"


def _latest_gate(
    db: Session, application: str, version: Optional[str], image_digest: Optional[str]
) -> Optional[TestGateRecord]:
    query = db.query(TestGateRecord).filter(TestGateRecord.application == application)
    if version:
        query = query.filter(TestGateRecord.version == version)
    if image_digest:
        query = query.filter(TestGateRecord.image_digest == image_digest)
    return query.order_by(TestGateRecord.id.desc()).first()


def _latest_uat(
    db: Session, application: str, version: str, image_digest: str, gate_id: Optional[int]
) -> Optional[UatSignoff]:
    query = db.query(UatSignoff).filter(UatSignoff.application == application, UatSignoff.version == version)
    query = query.filter(UatSignoff.image_digest == image_digest, UatSignoff.test_gate_id == gate_id)
    return query.order_by(UatSignoff.id.desc()).first()


def evaluate_quality_gate(
    db: Session,
    *,
    application: str,
    version: Optional[str] = None,
    image_digest: Optional[str] = None,
    mode: Optional[str] = None,
    require_registered: bool = False,
) -> dict[str, Any]:
    """Evaluate admission evidence; missing external scanners remain explicitly ``unconfigured``."""
    effective_mode = (mode or getattr(settings, "QA_GATE_MODE", "strict") or "strict").strip().lower()
    if effective_mode not in TARGET_MODES:
        raise ValueError("mode 只能是 strict 或 warn")
    app_obj = find_application(db, application)
    if app_obj is None and require_registered:
        raise ValueError("应用未在 CMDB 登记，无法应用质量门禁策略")
    classification = application_class(app_obj.tier) if app_obj is not None else "unregistered"
    if app_obj is not None and classification == "general":
        general_warnings = ["一般系统不强制 QA 生产准入门禁"]
        return {
            "application": application,
            "classification": classification,
            "required": False,
            "mode": effective_mode,
            "status": "passed",
            "allowed": True,
            "gate": None,
            "checks": {},
            "warnings": general_warnings,
        }
    gate = _latest_gate(db, application, version, image_digest)
    if gate is None:
        reason = "未提交测试门禁记录" if app_obj is None or classification != "general" else "一般系统"
        return {
            "application": application,
            "classification": classification,
            "required": app_obj is not None,
            "mode": effective_mode,
            "status": "unconfigured",
            "allowed": effective_mode == "warn",
            "gate": None,
            "checks": {"test_gate_record": {"status": "unconfigured", "detail": reason}},
            "warnings": [reason],
        }
    now = utc_now()
    checks: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    min_pass = float(getattr(settings, "QA_MIN_AUTOMATION_PASS_RATE", 95.0))
    min_coverage = float(getattr(settings, "QA_MIN_COVERAGE_PERCENT", 80.0))
    max_high = int(getattr(settings, "QA_MAX_HIGH_VULNERABILITIES", 0))

    pass_rate = float(gate.automation_pass_rate or 0)
    checks["automation_pass_rate"] = {
        "status": "passed" if pass_rate >= min_pass else "failed",
        "actual": pass_rate,
        "threshold": min_pass,
    }
    coverage = float(gate.coverage or 0)
    checks["coverage"] = {
        "status": "passed" if coverage >= min_coverage else "failed",
        "actual": coverage,
        "threshold": min_coverage,
    }
    scanner_specs = (
        ("sast", gate.sast_status, _loads(gate.sast_summary_json)),
        ("sca", gate.sca_status, _loads(gate.sca_summary_json)),
        ("image_scan", gate.image_scan_status, _loads(gate.image_scan_summary_json)),
    )
    total_critical = 0
    total_high = 0
    critical_finding_ids: set[str] = set()
    finding_evidence_errors: list[str] = []
    for name, raw_status, summary in scanner_specs:
        check_status, detail = _status_check(raw_status, summary)
        checks[name] = {"status": check_status, "detail": detail, "summary": summary}
        if check_status == "unconfigured":
            warnings.append(f"{name} 扫描器状态为 unconfigured")
        try:
            total_critical += max(0, int(summary.get("critical") or 0))
            total_high += max(0, int(summary.get("high") or 0))
        except (TypeError, ValueError):
            checks[name] = {"status": "failed", "detail": "扫描摘要计数格式无效", "summary": summary}
        candidates: list[tuple[str, Any]] = []
        for key in ("critical_findings", "findings", "vulnerabilities"):
            raw_items = summary.get(key)
            if isinstance(raw_items, list):
                candidates.extend((key, item) for item in raw_items)
        for source, item in candidates:
            if isinstance(item, str):
                if source == "critical_findings" and item.strip():
                    critical_finding_ids.add(item.strip())
                continue
            if not isinstance(item, dict):
                continue
            severity = str(item.get("severity") or item.get("Severity") or "").lower()
            if source == "critical_findings" or severity == "critical":
                finding_id = str(
                    item.get("vulnerability_id")
                    or item.get("id")
                    or item.get("rule_id")
                    or item.get("VulnerabilityID")
                    or ""
                ).strip()
                if finding_id:
                    critical_finding_ids.add(finding_id)
        try:
            declared_critical = max(0, int(summary.get("critical") or 0))
        except (TypeError, ValueError):
            declared_critical = 0
        if declared_critical and not candidates:
            finding_evidence_errors.append(f"{name} 缺少 critical finding ID 明细")

    waivers = db.query(QualityWaiver).filter(QualityWaiver.gate_id == gate.id, QualityWaiver.revoked_at.is_(None)).all()
    active_waivers = [
        waiver
        for waiver in waivers
        if (waiver.expires_at is None or waiver.expires_at > now) and str(waiver.vulnerability_id or "").strip()
    ]
    total_critical = max(total_critical, len(critical_finding_ids))
    waived_ids = {str(waiver.vulnerability_id).strip() for waiver in active_waivers}
    unwaived_ids = sorted(critical_finding_ids - waived_ids)
    unwaived = max(total_critical - len(critical_finding_ids & waived_ids), len(unwaived_ids))
    if finding_evidence_errors:
        unwaived = max(1, unwaived)
    checks["critical_vulnerabilities"] = {
        "status": "passed" if unwaived == 0 and not finding_evidence_errors else "failed",
        "total": total_critical,
        "waived": len(critical_finding_ids & waived_ids),
        "unwaived": unwaived,
        "finding_ids": sorted(critical_finding_ids),
        "unwaived_finding_ids": unwaived_ids,
        "waiver_ids": sorted(waived_ids),
        "detail": "; ".join(finding_evidence_errors),
    }
    checks["high_vulnerabilities"] = {
        "status": "passed" if total_high <= max_high else "failed",
        "total": total_high,
        "threshold": max_high,
    }

    sbom_ok = bool(
        gate.sbom_attachment
        and str(gate.sbom_digest or "").lower().startswith("sha256:")
        and len(gate.sbom_digest or "") >= 71
    )
    checks["sbom"] = {
        "status": "passed" if sbom_ok else "failed",
        "attachment": gate.sbom_attachment or "",
        "digest": gate.sbom_digest or "",
        "detail": "" if sbom_ok else "SBOM 附件或 sha256 摘要缺失",
    }
    sig = (gate.signature_status or "unconfigured").strip().lower()
    if sig in {"signed", "passed", "pass", "verified", "valid"}:
        checks["signature"] = {"status": "passed", "detail": sig}
    elif sig in {"invalid", "failed", "tampered", "unsigned", "unsigned_tampered"}:
        checks["signature"] = {"status": "failed", "detail": f"镜像/SBOM 验签状态异常: {sig}"}
    else:
        checks["signature"] = {"status": "unconfigured", "detail": "签名验签器未配置或未执行"}
        warnings.append("signature 验签状态为 unconfigured")

    uat = _latest_uat(db, application, gate.version, gate.image_digest or "", gate.id)
    if uat is None:
        checks["uat"] = {"status": "failed", "detail": "缺少 UAT 业务/测试负责人签字单"}
    else:
        verified = verify_uat_signature(uat)
        conclusion_ok = str(uat.conclusion or "").lower() in {"passed", "pass", "approved", "accepted"}
        checks["uat"] = {
            "status": "passed" if verified and conclusion_ok else "failed",
            "verified": verified,
            "conclusion": uat.conclusion,
            "signoff_id": uat.id,
            "detail": ""
            if verified and conclusion_ok
            else ("UAT 签字单完整性校验失败（疑似篡改）" if not verified else "UAT 结论不是通过"),
        }

    failed = [name for name, check in checks.items() if check["status"] == "failed"]
    unconfigured = [name for name, check in checks.items() if check["status"] == "unconfigured"]
    if failed:
        status = "failed"
    elif unconfigured:
        status = "unconfigured"
    else:
        status = "passed"
    if status == "unconfigured":
        warnings.append("存在未接入/未配置校验项，严格模式阻断；告警模式放行并记录警告")
    allowed = status == "passed" or (status == "unconfigured" and effective_mode == "warn")
    return {
        "application": application,
        "classification": classification,
        "required": app_obj is not None,
        "mode": effective_mode,
        "status": status,
        "allowed": allowed,
        "gate": serialize_gate(gate),
        "checks": checks,
        "warnings": warnings,
        "failed_checks": failed,
        "unconfigured_checks": unconfigured,
    }


def enforce_release_quality_gate(
    db: Session,
    *,
    application: str,
    requested_version: Optional[str] = None,
    requested_image_digest: Optional[str] = None,
) -> dict[str, Any]:
    """Call before a production deployment of a registered core/important application."""
    if not str(requested_version or "").strip() or not str(requested_image_digest or "").strip():
        raise ValueError("生产发布必须显式携带不可变 version 和 image_digest")
    required, classification = gate_required_for_application(db, application)
    if not required:
        if classification == "unregistered":
            raise ValueError("生产发布应用未在 CMDB 登记，无法绑定 QA 证据")
        return {"required": False, "classification": classification, "status": "not_required", "allowed": True}
    result = evaluate_quality_gate(
        db,
        application=application,
        version=str(requested_version).strip(),
        image_digest=str(requested_image_digest).strip(),
        require_registered=True,
    )
    gate = result.get("gate") or {}
    if (
        result.get("application") != application
        or gate.get("version") != str(requested_version).strip()
        or gate.get("image_digest") != str(requested_image_digest).strip()
    ):
        raise QualityGateBlockedError(
            {**result, "allowed": False, "status": "failed", "failed_checks": ["release_binding"]}
        )
    if not result["allowed"]:
        raise QualityGateBlockedError(result)
    return result
