"""Executive DORA/compliance metrics and release-journey aggregation."""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backend.aam_portal.models import AamPasswordPolicyState, AamPolicyConfig
from backend.aam_portal.service import verify_aam_audit_chain
from backend.core.database import get_db
from backend.core.security import get_current_user
from backend.core.time_utils import utc_iso_z, utc_now
from backend.itsm_hub.models import ChangeRequest, MajorIncidentReport
from backend.models.bank_platform import Application, ImageRecord, PipelineRun
from backend.models.infra_ops import ChangeWindow
from backend.models.models import ServerAsset, User
from backend.models.obs_collab import ObsIncident
from backend.models.release_audit import ReleaseBatchDeployment, ReleaseProductionApproval
from backend.qa_gate.gate import evaluate_quality_gate
from backend.qa_gate.models import TestGateRecord
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.audit_service import verify_audit_chain

router = APIRouter(prefix="/metrics", tags=["管理度量与发布全景"])

_DORA_WINDOW_DAYS = 28
_DEPLOY_FREQUENCY_DAYS = 7
_QUERY_LIMIT = 10000
_CANDIDATE_SCAN_LIMIT = 200
_JOURNEY_LIMIT = 20
_STAGE_ORDER = ("cr", "build", "qa_uat", "audit", "canary", "prod_verify")
_STAGE_LABELS = {
    "cr": "变更单 CR",
    "build": "镜像构建",
    "qa_uat": "QA / UAT 门禁",
    "audit": "合规审核",
    "canary": "灰度发布",
    "prod_verify": "生产指标验证",
}
_STAGE_EMPTY_SUMMARY = {
    "cr": "未采集到关联该版本的变更单",
    "build": "未采集到关联该版本的流水线运行记录",
    "qa_uat": "未采集到关联该版本的 QA / UAT 门禁记录",
    "audit": "未采集到该应用的投产审批记录",
    "canary": "未采集到该应用的发布部署记录",
    "prod_verify": "未采集到关联该版本的 PVT 生产验证记录",
}


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _round_median(values: list[float]) -> Optional[float]:
    if not values:
        return None
    return round(float(statistics.median(values)), 2)


def _failure_rate(deployments: list[dict[str, Any]]) -> Optional[float]:
    ended = [row for row in deployments if row["status"] != "running"]
    if not ended:
        return None
    failed = sum(1 for row in ended if row["status"] != "success")
    return round(failed / len(ended) * 100, 2)


def _iso_week_period(value: datetime) -> str:
    iso = value.date().isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _collect_production_deployments(
    db: Session, window_start: datetime, now: datetime
) -> tuple[list[dict[str, Any]], dict[int, list[tuple[int, datetime]]]]:
    deploy_time = func.coalesce(ReleaseBatchDeployment.finished_at, ReleaseBatchDeployment.created_at)
    rows = (
        db.query(ReleaseBatchDeployment)
        .filter(
            ReleaseBatchDeployment.environment == "production",
            deploy_time >= window_start,
            deploy_time <= now,
        )
        .order_by(deploy_time.desc(), ReleaseBatchDeployment.id.desc())
        .limit(_QUERY_LIMIT)
        .all()
    )
    deployments = [
        {
            "id": row.id,
            "application": row.application or "",
            "release_date": row.release_date or "",
            "status": (row.status or "").strip().lower(),
            "approval_id": row.approval_id,
            "finished_at": _naive_utc(row.finished_at),
            "created_at": _naive_utc(row.created_at),
            "time": _naive_utc(row.finished_at or row.created_at),
        }
        for row in rows
    ]
    # Approvals are associated strictly by application + release_date; a deployment's
    # explicit approval_id only disambiguates multiple approvals for the same pair.
    approval_rows = (
        db.query(
            ReleaseBatchDeployment.id,
            ReleaseProductionApproval.id,
            ReleaseProductionApproval.created_at,
        )
        .join(
            ReleaseProductionApproval,
            and_(
                ReleaseProductionApproval.application == ReleaseBatchDeployment.application,
                ReleaseProductionApproval.release_date == ReleaseBatchDeployment.release_date,
            ),
        )
        .filter(
            ReleaseBatchDeployment.environment == "production",
            ReleaseBatchDeployment.finished_at.is_not(None),
            ReleaseBatchDeployment.finished_at >= window_start,
            ReleaseBatchDeployment.finished_at <= now,
        )
        .order_by(ReleaseBatchDeployment.finished_at.desc(), ReleaseBatchDeployment.id.desc())
        .limit(_QUERY_LIMIT)
        .all()
    )
    by_deployment: dict[int, list[tuple[int, datetime]]] = {}
    for deployment_id, approval_id, created_at in approval_rows:
        if created_at is None:
            continue
        by_deployment.setdefault(int(deployment_id), []).append((int(approval_id), _naive_utc(created_at)))
    return deployments, by_deployment


def _lead_time_hours(
    deployments: list[dict[str, Any]], approvals: dict[int, list[tuple[int, datetime]]]
) -> list[tuple[datetime, float]]:
    """Return (finished_at, hours) for deployments linked to a production approval."""
    linked: list[tuple[datetime, float]] = []
    for row in deployments:
        finished_at = row["finished_at"]
        matches = approvals.get(row["id"]) or []
        if finished_at is None or not matches:
            continue
        chosen = next((created for approval_id, created in matches if approval_id == row["approval_id"]), None)
        if chosen is None:
            chosen = min(created for _, created in matches)
        linked.append((finished_at, (finished_at - chosen).total_seconds() / 3600.0))
    return linked


def _collect_incident_durations(
    db: Session, window_start: datetime, now: datetime
) -> list[tuple[datetime, float]]:
    """Return (resolved_at, minutes) for resolved P1/P2 incidents in the window."""
    result: list[tuple[datetime, float]] = []
    obs_rows = (
        db.query(ObsIncident)
        .filter(
            ObsIncident.severity.in_(("P1", "P2")),
            ObsIncident.resolved_at.is_not(None),
            ObsIncident.resolved_at >= window_start,
            ObsIncident.resolved_at <= now,
        )
        .order_by(ObsIncident.resolved_at.desc(), ObsIncident.id.desc())
        .limit(_QUERY_LIMIT)
        .all()
    )
    for row in obs_rows:
        resolved = _naive_utc(row.resolved_at)
        detected = _naive_utc(row.created_at)
        if resolved is None or detected is None or resolved < detected:
            continue
        result.append((resolved, (resolved - detected).total_seconds() / 60.0))
    major_rows = (
        db.query(MajorIncidentReport)
        .filter(
            MajorIncidentReport.severity.in_(("P1", "P2")),
            MajorIncidentReport.resolved_at.is_not(None),
            MajorIncidentReport.resolved_at >= window_start,
            MajorIncidentReport.resolved_at <= now,
        )
        .order_by(MajorIncidentReport.resolved_at.desc(), MajorIncidentReport.id.desc())
        .limit(_QUERY_LIMIT)
        .all()
    )
    for row in major_rows:
        resolved = _naive_utc(row.resolved_at)
        detected = _naive_utc(row.detected_at or row.created_at)
        if resolved is None or detected is None or resolved < detected:
            continue
        result.append((resolved, (resolved - detected).total_seconds() / 60.0))
    return result


def _dora_summary(
    deployments: list[dict[str, Any]],
    approvals: dict[int, list[tuple[int, datetime]]],
    incidents: list[tuple[datetime, float]],
    now: datetime,
) -> dict[str, Any]:
    recent_start = now - timedelta(days=_DEPLOY_FREQUENCY_DAYS)
    deploy_frequency: Optional[int] = None
    if deployments:
        deploy_frequency = sum(
            1 for row in deployments if row["time"] >= recent_start and row["status"] == "success"
        )
    linked = _lead_time_hours(deployments, approvals)
    lead_time_hours = _round_median([hours for _, hours in linked])
    failure_rate = _failure_rate(deployments)
    mttr_minutes = _round_median([minutes for _, minutes in incidents])
    main_values = (deploy_frequency, lead_time_hours, failure_rate, mttr_minutes)
    status = "live" if all(value is not None for value in main_values) else "unconfigured"

    week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    bucket_starts = [week_start - timedelta(weeks=offset) for offset in range(3, -1, -1)]
    trend: list[dict[str, Any]] = []
    any_bucket_data = False
    for start in bucket_starts:
        end = start + timedelta(days=7)
        bucket_deployments = [row for row in deployments if row["time"] >= start and row["time"] < end]
        bucket_lead = [hours for finished, hours in linked if finished >= start and finished < end]
        bucket_incidents = [minutes for resolved, minutes in incidents if resolved >= start and resolved < end]
        if bucket_deployments or bucket_incidents:
            any_bucket_data = True
        trend.append(
            {
                "period": _iso_week_period(start),
                "deploy_frequency": (
                    sum(1 for row in bucket_deployments if row["status"] == "success")
                    if bucket_deployments
                    else None
                ),
                "lead_time_hours": _round_median(bucket_lead),
                "change_failure_rate": _failure_rate(bucket_deployments),
                "mttr_minutes": _round_median(bucket_incidents),
            }
        )
    if not any_bucket_data:
        trend = []
    return {
        "deploy_frequency_per_week": deploy_frequency,
        "lead_time_hours": lead_time_hours,
        "change_failure_rate_pct": failure_rate,
        "mttr_minutes": mttr_minutes,
        "trend": trend,
        "status": status,
    }


def _compliance_health(db: Session, now: datetime) -> dict[str, Any]:
    unconfirmed_ssh_hosts = (
        db.query(func.count(ServerAsset.id))
        .filter(
            ServerAsset.auth_type.in_(("password", "key")),
            or_(ServerAsset.ssh_host_key_fingerprint.is_(None), ServerAsset.ssh_host_key_fingerprint == ""),
        )
        .scalar()
        or 0
    )
    policy = db.query(AamPolicyConfig).filter(AamPolicyConfig.policy_key == "default").first()
    rotation_days = int(policy.password_rotation_days) if policy and policy.password_rotation_days else 90
    cutoff = now - timedelta(days=rotation_days)
    overdue_password_users = (
        db.query(func.count(AamPasswordPolicyState.id))
        .join(User, User.username == AamPasswordPolicyState.username)
        .filter(
            User.is_active.is_(True),
            or_(
                AamPasswordPolicyState.must_change_password.is_(True),
                AamPasswordPolicyState.password_changed_at < cutoff,
            ),
        )
        .scalar()
        or 0
    )
    freeze = (
        db.query(ChangeFreezeWindow)
        .filter(
            ChangeFreezeWindow.enabled.is_(True),
            ChangeFreezeWindow.starts_at <= now,
            ChangeFreezeWindow.ends_at > now,
        )
        .order_by(ChangeFreezeWindow.ends_at.asc(), ChangeFreezeWindow.id.asc())
        .limit(1)
        .first()
    )
    if freeze is not None:
        freeze_active, freeze_name = True, freeze.name
    else:
        legacy = (
            db.query(ChangeWindow)
            .filter(
                ChangeWindow.enabled.is_(True),
                ChangeWindow.starts_at <= now,
                ChangeWindow.ends_at >= now,
            )
            .order_by(ChangeWindow.ends_at.asc(), ChangeWindow.id.asc())
            .limit(1)
            .first()
        )
        freeze_active, freeze_name = legacy is not None, ""
    return {
        "unconfirmed_ssh_hosts": int(unconfirmed_ssh_hosts),
        "overdue_password_users": int(overdue_password_users),
        "freeze_window_active": freeze_active,
        "freeze_window_name": freeze_name or "",
        "aam_audit_chain_ok": bool(verify_aam_audit_chain(db)["ok"]),
        "business_audit_chain_ok": bool(verify_audit_chain(db)["ok"]),
        "updated_at": utc_iso_z(now),
    }


@router.get("/executive")
def executive_metrics(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    now = utc_now()
    window_start = now - timedelta(days=_DORA_WINDOW_DAYS)
    deployments, approvals = _collect_production_deployments(db, window_start, now)
    incidents = _collect_incident_durations(db, window_start, now)
    dora = _dora_summary(deployments, approvals, incidents, now)
    tier_sla = [
        {
            "tier": "A",
            "label": "核心系统（A 类）",
            "target_sla_pct": 99.99,
            "actual_sla_pct": None,
            "error_budget_used_pct": None,
            "status": "unconfigured",
        },
        {
            "tier": "B",
            "label": "重要系统（B 类）",
            "target_sla_pct": 99.9,
            "actual_sla_pct": None,
            "error_budget_used_pct": None,
            "status": "unconfigured",
        },
        {
            "tier": "C",
            "label": "一般系统（C 类）",
            "target_sla_pct": 99.5,
            "actual_sla_pct": None,
            "error_budget_used_pct": None,
            "status": "unconfigured",
        },
    ]
    compliance = _compliance_health(db, now)
    sla_has_actual = any(
        row["actual_sla_pct"] is not None or row["error_budget_used_pct"] is not None for row in tier_sla
    )
    compliance_complete = all(value is not None for value in compliance.values())
    main_any = any(
        dora[key] is not None
        for key in ("deploy_frequency_per_week", "lead_time_hours", "change_failure_rate_pct", "mttr_minutes")
    )
    any_value = main_any or bool(dora["trend"]) or sla_has_actual or any(
        value is not None for value in compliance.values()
    )
    if dora["status"] == "live" and compliance_complete and sla_has_actual:
        source = "live"
    elif any_value:
        source = "partial"
    else:
        source = "unconfigured"
    missing: list[str] = []
    dora_labels = {
        "deploy_frequency_per_week": "部署频率",
        "lead_time_hours": "变更前置时间",
        "change_failure_rate_pct": "变更失败率",
        "mttr_minutes": "MTTR",
    }
    for key, label in dora_labels.items():
        if dora[key] is None:
            missing.append(f"DORA {label}")
    if not dora["trend"]:
        missing.append("DORA 近四周趋势")
    if not sla_has_actual:
        missing.append("SLA 实际可用率与错误预算（当前无可用数据源）")
    missing.extend(f"合规项 {key}" for key, value in compliance.items() if value is None)
    message = (
        "所有指标均已接入并处于实时状态"
        if source == "live"
        else "以下指标尚未采集或数据不足：" + "、".join(missing)
    )
    return {
        "dora": dora,
        "tier_sla": tier_sla,
        "compliance": compliance,
        "source": source,
        "message": message,
    }


def _app_aliases(db: Session, app_code: str) -> set[str]:
    aliases = {app_code.lower()}
    app_obj = db.query(Application).filter(func.lower(Application.code) == app_code.lower()).first()
    if app_obj is not None:
        aliases.add((app_obj.code or "").lower())
        aliases.add((app_obj.name or "").lower())
    aliases.discard("")
    return aliases


def _latest_candidates(db: Session, app_filter: Optional[str]) -> list[tuple[str, str]]:
    candidates: dict[tuple[str, str], datetime] = {}
    pipeline_time = func.coalesce(PipelineRun.finished_at, PipelineRun.started_at)
    pipeline_query = db.query(
        PipelineRun.version_ref, pipeline_time, Application.code
    ).join(Application, Application.id == PipelineRun.app_id)
    if app_filter:
        pipeline_query = pipeline_query.filter(
            or_(
                func.lower(Application.code) == app_filter.lower(),
                func.lower(Application.name) == app_filter.lower(),
            )
        )
    for version_ref, changed_at, code in (
        pipeline_query.order_by(pipeline_time.desc(), PipelineRun.id.desc()).limit(_CANDIDATE_SCAN_LIMIT).all()
    ):
        version = str(version_ref or "").strip()
        app_code = str(code or "").strip()
        if not version or not app_code:
            continue
        key = (app_code, version)
        stamp = _naive_utc(changed_at) or datetime.min
        if key not in candidates or stamp > candidates[key]:
            candidates[key] = stamp

    gate_query = db.query(
        TestGateRecord.application,
        TestGateRecord.version,
        TestGateRecord.updated_at,
        TestGateRecord.created_at,
    )
    if app_filter:
        matched_apps = (
            db.query(Application.code, Application.name)
            .filter(
                or_(
                    func.lower(Application.code) == app_filter.lower(),
                    func.lower(Application.name) == app_filter.lower(),
                )
            )
            .limit(20)
            .all()
        )
        identifiers = {app_filter.lower()}
        for code, name in matched_apps:
            if code:
                identifiers.add(str(code).lower())
            if name:
                identifiers.add(str(name).lower())
        gate_query = gate_query.filter(func.lower(TestGateRecord.application).in_(sorted(identifiers)))
    gate_time = func.coalesce(TestGateRecord.updated_at, TestGateRecord.created_at)
    gate_rows = gate_query.order_by(gate_time.desc(), TestGateRecord.id.desc()).limit(_CANDIDATE_SCAN_LIMIT).all()
    app_cache: dict[str, str] = {}
    for application, version_ref, updated_at, created_at in gate_rows:
        version = str(version_ref or "").strip()
        raw_app = str(application or "").strip()
        if not version or not raw_app:
            continue
        key_text = raw_app.lower()
        if key_text not in app_cache:
            resolved = (
                db.query(Application.code)
                .filter(
                    or_(
                        func.lower(Application.code) == key_text,
                        func.lower(Application.name) == key_text,
                    )
                )
                .order_by(Application.id.asc())
                .limit(1)
                .first()
            )
            app_cache[key_text] = resolved[0] if resolved is not None else raw_app
        app_code = app_cache[key_text]
        key = (app_code, version)
        stamp = _naive_utc(updated_at or created_at) or datetime.min
        if key not in candidates or stamp > candidates[key]:
            candidates[key] = stamp
    ordered = sorted(candidates.items(), key=lambda item: item[1], reverse=True)
    return [key for key, _ in ordered[:_JOURNEY_LIMIT]]


def _empty_stage(key: str) -> dict[str, Any]:
    return {
        "key": key,
        "label": _STAGE_LABELS[key],
        "status": "unconfigured",
        "owner": "未接入",
        "ref": "—",
        "timestamp": None,
        "summary": _STAGE_EMPTY_SUMMARY[key],
    }


def _overall_status(stages: list[dict[str, Any]]) -> str:
    statuses = [stage["status"] for stage in stages]
    if "blocked" in statuses:
        return "blocked"
    if "in_progress" in statuses:
        return "in_progress"
    if statuses and all(status == "passed" for status in statuses):
        return "passed"
    if "pending" in statuses:
        return "pending"
    return "unconfigured"


def _build_stage(db: Session, app_code: str, version: str) -> dict[str, Any]:
    row = (
        db.query(PipelineRun)
        .join(Application, Application.id == PipelineRun.app_id)
        .filter(
            func.lower(Application.code) == app_code.lower(),
            PipelineRun.version_ref == version,
        )
        .order_by(func.coalesce(PipelineRun.finished_at, PipelineRun.started_at).desc(), PipelineRun.id.desc())
        .limit(1)
        .first()
    )
    if row is None:
        return _empty_stage("build")
    status_map = {
        "succeeded": "passed",
        "failed": "blocked",
        "rolled_back": "blocked",
        "running": "in_progress",
        "waiting_qa": "in_progress",
        "waiting_approval": "in_progress",
    }
    image_id = row.prod_image_id or row.preprod_image_id or row.dev_image_id
    image = db.get(ImageRecord, image_id) if image_id is not None else None
    ref = image.image_digest if image is not None and image.image_digest else f"RUN-{row.id}"
    submitter = db.get(User, row.submitted_by) if row.submitted_by is not None else None
    owner = submitter.username if submitter is not None else "未接入"
    summary = f"流水线运行状态：{row.status}"
    if row.change_summary:
        summary += f" · {str(row.change_summary).strip()[:160]}"
    timestamp = utc_iso_z(row.finished_at or row.started_at)
    return {
        "key": "build",
        "label": _STAGE_LABELS["build"],
        "status": status_map.get((row.status or "").strip().lower(), "blocked"),
        "owner": owner,
        "ref": ref,
        "timestamp": timestamp,
        "summary": summary,
    }


def _gate_stage(db: Session, aliases: set[str], version: str) -> tuple[dict[str, Any], Optional[TestGateRecord]]:
    gate = (
        db.query(TestGateRecord)
        .filter(
            func.lower(TestGateRecord.application).in_(sorted(aliases)),
            TestGateRecord.version == version,
        )
        .order_by(TestGateRecord.id.desc())
        .limit(1)
        .first()
    )
    if gate is None:
        return _empty_stage("qa_uat"), None
    result = evaluate_quality_gate(db, application=gate.application, version=gate.version)
    raw_status = result.get("status")
    status = {"passed": "passed", "failed": "blocked", "unconfigured": "unconfigured"}.get(raw_status, "unconfigured")
    parts: list[str] = []
    if result.get("failed_checks"):
        parts.append("失败校验项：" + ", ".join(str(item) for item in result["failed_checks"]))
    if result.get("unconfigured_checks"):
        parts.append("未配置校验项：" + ", ".join(str(item) for item in result["unconfigured_checks"]))
    summary = "；".join(parts) or "质量门禁校验通过"
    stage = {
        "key": "qa_uat",
        "label": _STAGE_LABELS["qa_uat"],
        "status": status,
        "owner": gate.created_by or "未接入",
        "ref": f"GATE-{gate.id}",
        "timestamp": utc_iso_z(gate.updated_at or gate.created_at),
        "summary": summary,
    }
    return stage, gate


def _latest_change_request(db: Session, aliases: set[str], version: str) -> Optional[ChangeRequest]:
    return (
        db.query(ChangeRequest)
        .filter(
            func.lower(ChangeRequest.application).in_(sorted(aliases)),
            or_(
                ChangeRequest.title.contains(version),
                ChangeRequest.description.contains(version),
            ),
        )
        .order_by(ChangeRequest.updated_at.desc(), ChangeRequest.id.desc())
        .limit(1)
        .first()
    )


def _change_stages(change: Optional[ChangeRequest], version: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if change is None:
        return _empty_stage("cr"), _empty_stage("prod_verify")
    cr_status_map = {
        "draft": "pending",
        "pending_cab": "in_progress",
        "approved": "passed",
        "executing": "passed",
        "pvt_pending": "passed",
        "closed": "passed",
        "rejected": "blocked",
        "rolled_back": "blocked",
    }
    common_ref = change.change_no
    common_time = utc_iso_z(change.updated_at or change.created_at)
    cr_stage = {
        "key": "cr",
        "label": _STAGE_LABELS["cr"],
        "status": cr_status_map.get((change.status or "").strip().lower(), "pending"),
        "owner": change.applicant or "未接入",
        "ref": common_ref,
        "timestamp": common_time,
        "summary": f"{change.title} · 状态 {change.status}",
    }
    pvt_result = str(change.pvt_result or "").strip().lower()
    if pvt_result == "passed":
        pvt_status = "passed"
    elif pvt_result in {"failed", "rolled_back"}:
        pvt_status = "blocked"
    elif pvt_result == "" or change.status == "pvt_pending":
        pvt_status = "pending"
    else:
        pvt_status = "pending"
    pvt_summary = str(change.pvt_summary or "").strip()
    if not pvt_summary:
        pvt_summary = "待生产指标验证" if pvt_status == "pending" else f"PVT 结果：{pvt_result or '未登记'}"
    pvt_stage = {
        "key": "prod_verify",
        "label": _STAGE_LABELS["prod_verify"],
        "status": pvt_status,
        "owner": change.pvt_verified_by or change.applicant or "未接入",
        "ref": common_ref,
        "timestamp": utc_iso_z(change.pvt_verified_at) or common_time,
        "summary": pvt_summary,
    }
    return cr_stage, pvt_stage


def _audit_stage(db: Session, aliases: set[str], version: str) -> dict[str, Any]:
    base = db.query(ReleaseProductionApproval).filter(
        func.lower(ReleaseProductionApproval.application).in_(sorted(aliases))
    )
    row = (
        base.filter(ReleaseProductionApproval.title.contains(version))
        .order_by(ReleaseProductionApproval.created_at.desc(), ReleaseProductionApproval.id.desc())
        .limit(1)
        .first()
    )
    if row is None:
        row = (
            base.order_by(ReleaseProductionApproval.created_at.desc(), ReleaseProductionApproval.id.desc())
            .limit(1)
            .first()
        )
    if row is None:
        return _empty_stage("audit")
    status_map = {"approved": "passed", "rejected": "blocked", "pending": "in_progress"}
    return {
        "key": "audit",
        "label": _STAGE_LABELS["audit"],
        "status": status_map.get((row.status or "").strip().lower(), "in_progress"),
        "owner": row.reviewed_by or row.submitted_by or "未接入",
        "ref": f"APR-{row.id}",
        "timestamp": utc_iso_z(row.reviewed_at or row.created_at),
        "summary": f"{row.title} · 投产日期 {row.release_date} · 状态 {row.status}",
    }


def _canary_stage(db: Session, aliases: set[str]) -> dict[str, Any]:
    row = (
        db.query(ReleaseBatchDeployment)
        .filter(func.lower(ReleaseBatchDeployment.application).in_(sorted(aliases)))
        .order_by(
            func.coalesce(ReleaseBatchDeployment.finished_at, ReleaseBatchDeployment.created_at).desc(),
            ReleaseBatchDeployment.id.desc(),
        )
        .limit(1)
        .first()
    )
    if row is None:
        return _empty_stage("canary")
    status = {"success": "passed", "running": "in_progress"}.get((row.status or "").strip().lower(), "blocked")
    return {
        "key": "canary",
        "label": _STAGE_LABELS["canary"],
        "status": status,
        "owner": row.requested_by or "未接入",
        "ref": f"DEP-{row.id}",
        "timestamp": utc_iso_z(row.finished_at or row.started_at or row.created_at),
        "summary": (
            f"{row.environment} · {row.release_date} · 状态 {row.status} · "
            f"{row.success_count}/{row.total_hosts} 主机成功"
        ),
    }


def _build_journey_item(db: Session, app_code: str, version: str) -> dict[str, Any]:
    aliases = _app_aliases(db, app_code)
    change = _latest_change_request(db, aliases, version)
    cr_stage, pvt_stage = _change_stages(change, version)
    qa_stage, _gate = _gate_stage(db, aliases, version)
    stages = {
        "cr": cr_stage,
        "build": _build_stage(db, app_code, version),
        "qa_uat": qa_stage,
        "audit": _audit_stage(db, aliases, version),
        "canary": _canary_stage(db, aliases),
        "prod_verify": pvt_stage,
    }
    ordered = [stages[key] for key in _STAGE_ORDER]
    return {
        "version_ref": version,
        "app_code": app_code,
        "overall_status": _overall_status(ordered),
        "stages": ordered,
    }


@router.get("/release-journey")
def release_journey(
    app_code: Optional[str] = Query(None, max_length=128),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    app_filter = (app_code or "").strip() or None
    candidates = _latest_candidates(db, app_filter)
    return {"items": [_build_journey_item(db, code, version) for code, version in candidates]}
