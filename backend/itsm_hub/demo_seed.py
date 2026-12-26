"""Explicit demo-only seed for the v39 ITSM MVP tables.

This module has no import-time side effects and is never called by the MVP services or
router.  The caller must already have confirmed ``OPS_SEED_DEMO=true`` (normally inside
``seed_service``).  Every row is recognizable by a ``DEMO`` code/number and inserts are
idempotent without adding non-contract columns.
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.itsm_hub.mvp_models import (
    ItsmBusinessCalendar,
    ItsmImprovementAction,
    ItsmKnowledgeArticle,
    ItsmKnownError,
    ItsmProblem,
    ItsmProblemIncidentLink,
    ItsmSlaPolicy,
    ItsmSlaTracker,
)

CALENDAR_CODE = "DEMO-ITSM-CALENDAR"
POLICY_CODE = "DEMO-ITSM-SLA"
PROBLEM_NO = "PRB-DEMO-0001"
KNOWN_ERROR_NO = "KE-DEMO-0001"
ARTICLE_NO = "KB-DEMO-0001"
ACTION_NO = "IMP-DEMO-0001"
INCIDENT_REF = "DEMO-INC-0001"


def _demo_digest() -> str:
    return "sha256:" + hashlib.sha256(b"itsm-stage-a-demo-incident-evidence").hexdigest()


def seed_itsm_stage_a_demo(db: Session) -> dict[str, Any]:
    """Insert a small, deterministic and idempotent demo dataset for all eight tables."""

    clock = utc_now()
    created: dict[str, int] = {}

    calendar = (
        db.query(ItsmBusinessCalendar)
        .filter(ItsmBusinessCalendar.code == CALENDAR_CODE)
        .first()
    )
    if calendar is None:
        calendar = ItsmBusinessCalendar(
            code=CALENDAR_CODE,
            name="[DEMO] 工作日历（上海 09:00-17:00）",
            timezone="Asia/Shanghai",
            weekly_schedule_json='{"mon":[["09:00","17:00"]],"tue":[["09:00","17:00"]],"wed":[["09:00","17:00"]],"thu":[["09:00","17:00"]],"fri":[["09:00","17:00"]]}',
            holidays_json="[]",
            enabled=True,
            created_at=clock,
            updated_at=clock,
        )
        db.add(calendar)
        db.flush()
        created["calendars"] = 1

    policy = db.query(ItsmSlaPolicy).filter(ItsmSlaPolicy.code == POLICY_CODE).first()
    if policy is None:
        policy = ItsmSlaPolicy(
            code=POLICY_CODE,
            name="[DEMO] 生产事件响应与解决 SLA",
            description="演示数据：仅用于显式启用的演示安装，不代表生产承诺。",
            service_id=None,
            severity="P2",
            response_minutes=60,
            resolution_minutes=480,
            calendar_id=calendar.id,
            pause_statuses_json='["paused"]',
            escalation_rules_json='[{"at_percent":75,"level":1,"notify_roles":["operator","admin"]},{"at_percent":100,"level":2,"notify_roles":["admin"]}]',
            enabled=True,
            created_by="demo-seed",
            created_at=clock,
            updated_at=clock,
        )
        db.add(policy)
        db.flush()
        created["sla_policies"] = 1

    problem = db.query(ItsmProblem).filter(ItsmProblem.problem_no == PROBLEM_NO).first()
    if problem is None:
        problem = ItsmProblem(
            problem_no=PROBLEM_NO,
            title="[DEMO] 支付网关间歇性超时问题",
            description="演示数据：支付网关在高峰时段偶发上游连接池等待。",
            severity="P2",
            status="assessing",
            application_id=None,
            service_id=None,
            owner="demo-ops",
            assigned_to="demo-ops",
            root_cause="",
            workaround="切换至备用连接池并观察。",
            evidence_json='[{"source":"demo-monitoring","summary":"连接池等待时间升高"}]',
            change_ref=None,
            execution_ref=None,
            execution_evidence_digest=None,
            resolution_summary="",
            reopen_reason=None,
            reopen_count=0,
            workflow_instance_id=None,
            correlation_id="demo-itsm-stage-a",
            created_by="demo-seed",
            created_at=clock,
            updated_at=clock,
        )
        db.add(problem)
        db.flush()
        created["problems"] = 1

    link = (
        db.query(ItsmProblemIncidentLink)
        .filter(
            ItsmProblemIncidentLink.problem_id == problem.id,
            ItsmProblemIncidentLink.incident_source == "external",
            ItsmProblemIncidentLink.incident_ref == INCIDENT_REF,
        )
        .first()
    )
    if link is None:
        db.add(
            ItsmProblemIncidentLink(
                problem_id=problem.id,
                incident_source="external",
                incident_id=None,
                incident_ref=INCIDENT_REF,
                evidence_digest=_demo_digest(),
                linked_by="demo-seed",
                created_at=clock,
            )
        )
        created["problem_incident_links"] = 1

    known_error = (
        db.query(ItsmKnownError).filter(ItsmKnownError.known_error_no == KNOWN_ERROR_NO).first()
    )
    if known_error is None:
        db.add(
            ItsmKnownError(
                known_error_no=KNOWN_ERROR_NO,
                problem_id=problem.id,
                title="[DEMO] 支付网关连接池等待的临时规避",
                symptom="高峰时段偶发上游超时与连接池等待升高。",
                root_cause="连接池配置未覆盖高峰并发。",
                workaround="切换至备用连接池并观察。",
                status="draft",
                workflow_instance_id=None,
                created_by="demo-seed",
                reviewed_by=None,
                published_at=None,
                retired_at=None,
                retire_reason=None,
                created_at=clock,
                updated_at=clock,
            )
        )
        created["known_errors"] = 1

    article = (
        db.query(ItsmKnowledgeArticle)
        .filter(ItsmKnowledgeArticle.article_no == ARTICLE_NO)
        .first()
    )
    if article is None:
        db.add(
            ItsmKnowledgeArticle(
                article_no=ARTICLE_NO,
                title="[DEMO] 支付网关连接池排障手册",
                summary="演示数据：从连接池等待指标定位到临时切换的步骤。",
                content="演示内容：先核对连接池等待指标，再按值班手册联系应用负责人；本系统不执行生产命令。",
                category="runbook",
                status="draft",
                workflow_instance_id=None,
                author="demo-seed",
                reviewer=None,
                published_at=None,
                retired_at=None,
                retire_reason=None,
                created_at=clock,
                updated_at=clock,
            )
        )
        created["knowledge_articles"] = 1

    action = (
        db.query(ItsmImprovementAction)
        .filter(ItsmImprovementAction.action_no == ACTION_NO)
        .first()
    )
    if action is None:
        db.add(
            ItsmImprovementAction(
                action_no=ACTION_NO,
                title="[DEMO] 复核支付网关连接池容量配置",
                description="演示数据：结合容量基线与高峰并发评估连接池配置，仅作为人工改进任务。",
                source_type="problem",
                source_ref=problem.problem_no,
                problem_id=problem.id,
                owner="demo-ops",
                priority="medium",
                status="open",
                due_at=None,
                completed_at=None,
                created_by="demo-seed",
                created_at=clock,
                updated_at=clock,
            )
        )
        created["improvement_actions"] = 1

    tracker = (
        db.query(ItsmSlaTracker)
        .filter(
            ItsmSlaTracker.policy_id == policy.id,
            ItsmSlaTracker.subject_type == "problem",
            ItsmSlaTracker.subject_id == problem.id,
        )
        .first()
    )
    if tracker is None:
        db.add(
            ItsmSlaTracker(
                policy_id=policy.id,
                subject_type="problem",
                subject_id=problem.id,
                started_at=clock,
                paused_at=None,
                pause_reason=None,
                paused_seconds_total=0,
                last_state="active",
                escalation_level=0,
                last_evaluated_at=None,
                created_at=clock,
                updated_at=clock,
            )
        )
        created["sla_trackers"] = 1

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    return created


__all__ = [
    "ACTION_NO",
    "ARTICLE_NO",
    "CALENDAR_CODE",
    "INCIDENT_REF",
    "KNOWN_ERROR_NO",
    "POLICY_CODE",
    "PROBLEM_NO",
    "seed_itsm_stage_a_demo",
]
