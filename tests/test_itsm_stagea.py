"""D-89 ITSM MVP: lifecycle, cross-domain references, SLA, improvements and demo seed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.database import Base
from backend.core.security import hash_password
from backend.itsm_hub import demo_seed
from backend.itsm_hub import sla as sla_core
from backend.itsm_hub.models import ChangePostReview, ChangeRequest, MajorIncidentReport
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
from backend.itsm_hub.mvp_router import mvp_router
from backend.models.models import AuditLog, User

PASS = "StageAPass-123!"
API = "/api/v1"
pytestmark = pytest.mark.shared_database


@pytest.fixture
def env(isolated_api_factory):
    app, session_local = isolated_api_factory(mvp_router)
    db = session_local()
    try:
        for username, role in (
            ("mvp_admin", "admin"),
            ("mvp_operator", "operator"),
            ("mvp_reviewer", "operator"),
            ("mvp_viewer", "viewer"),
        ):
            db.add(
                User(
                    username=username,
                    password_hash=hash_password(PASS),
                    full_name=username,
                    role=role,
                    email=f"{username}@itsm.test",
                    is_active=True,
                )
            )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        headers: dict[str, dict[str, str]] = {}
        for username in ("mvp_admin", "mvp_operator", "mvp_reviewer", "mvp_viewer"):
            response = client.post(
                f"{API}/auth/login",
                json={"username": username, "password": PASS},
            )
            assert response.status_code == 200, response.text
            headers[username] = {"Authorization": f"Bearer {response.json()['access_token']}"}
        yield SimpleNamespace(
            client=client,
            headers=headers,
            Session=session_local,
            admin=headers["mvp_admin"],
            op=headers["mvp_operator"],
            reviewer=headers["mvp_reviewer"],
            viewer=headers["mvp_viewer"],
        )


def _with_corr(headers: dict[str, str], correlation: str) -> dict[str, str]:
    return {**headers, "X-Correlation-ID": correlation}


def _create_problem(env: Any, correlation: str = "corr-problem-create", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "支付网关高峰超时",
        "description": "定位超时的共同根因",
        "severity": "P2",
        "evidence": [{"source": "monitoring", "summary": "连接池等待时长升高"}],
    }
    payload.update(overrides)
    response = env.client.post(
        f"{API}/itsm/problems",
        headers=_with_corr(env.op, correlation),
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()["item"]


def _itsm_audits(env: Any, *, action: str | None = None, correlation: str | None = None) -> list[AuditLog]:
    db = env.Session()
    try:
        query = db.query(AuditLog).filter(AuditLog.module == "ITSM")
        if action is not None:
            query = query.filter(AuditLog.action == action)
        if correlation is not None:
            query = query.filter(AuditLog.correlation_id == correlation)
        return query.order_by(AuditLog.id.asc()).all()
    finally:
        db.close()


def test_problem_adjacent_state_machine_reopen_reason_and_audit(env):
    created = _create_problem(env, "corr-problem-create")
    problem_id = created["id"]
    assert created["problem_no"].startswith("PRB-")
    assert created["status"] == "new"
    assert created["correlation_id"] == "corr-problem-create"
    assert created["evidence"] == [{"source": "monitoring", "summary": "连接池等待时长升高"}]

    # A generic status write is rejected by strict DTO validation.
    bypass = env.client.post(
        f"{API}/itsm/problems",
        headers=_with_corr(env.op, "corr-problem-invalid-create"),
        json={"title": "绕过尝试", "status": "published"},
    )
    assert bypass.status_code == 422

    illegal = env.client.post(
        f"{API}/itsm/problems/{problem_id}/transition",
        headers=_with_corr(env.op, "corr-problem-illegal"),
        json={"status": "root_cause_known"},
    )
    assert illegal.status_code == 409
    assert env.client.get(f"{API}/itsm/problems/{problem_id}", headers=env.viewer).json()["item"]["status"] == "new"

    unknown = env.client.post(
        f"{API}/itsm/problems/{problem_id}/transition",
        headers=env.op,
        json={"status": "not-a-state"},
    )
    assert unknown.status_code == 409

    transitions = [
        ("assessing", {}, "corr-problem-assessing"),
        (
            "root_cause_known",
            {
                "root_cause": "连接池上限低于高峰并发",
                "evidence": [{"source": "profiling", "summary": "等待队列在连接池上限饱和"}],
            },
            "corr-problem-rca",
        ),
        ("change_in_progress", {}, "corr-problem-change"),
        (
            "resolved",
            {"resolution_summary": "调整连接池上限并完成观察"},
            "corr-problem-resolved",
        ),
        ("closed", {}, "corr-problem-closed"),
    ]
    for target, extra, corr in transitions:
        payload = {"target_status": target, **extra}
        response = env.client.post(
            f"{API}/itsm/problems/{problem_id}/transition",
            headers=_with_corr(env.op, corr),
            json=payload,
        )
        assert response.status_code == 200, response.text
        item = response.json()["item"]
        assert item["status"] == target
        if target == "root_cause_known":
            assert item["root_cause"] == "连接池上限低于高峰并发"
        if target == "resolved":
            assert item["resolved_at"] is not None
            assert item["resolution_summary"] == "调整连接池上限并完成观察"
        if target == "closed":
            assert item["closed_at"] is not None

    closed_back = env.client.post(
        f"{API}/itsm/problems/{problem_id}/transition",
        headers=env.op,
        json={"status": "assessing"},
    )
    assert closed_back.status_code == 409
    assert env.client.get(f"{API}/itsm/problems/{problem_id}", headers=env.viewer).json()["item"]["status"] == "closed"

    missing_reason = env.client.post(
        f"{API}/itsm/problems/{problem_id}/reopen",
        headers=env.op,
        json={},
    )
    assert missing_reason.status_code == 422
    blank_reason = env.client.post(
        f"{API}/itsm/problems/{problem_id}/reopen",
        headers=env.op,
        json={"reason": "   "},
    )
    assert blank_reason.status_code == 422

    reopened = env.client.post(
        f"{API}/itsm/problems/{problem_id}/reopen",
        headers=_with_corr(env.op, "corr-problem-reopen"),
        json={"reopen_reason": "监控显示超时再次出现"},
    )
    assert reopened.status_code == 200, reopened.text
    item = reopened.json()["item"]
    assert item["status"] == "assessing"
    assert item["reopen_reason"] == "监控显示超时再次出现"
    assert item["reopen_count"] == 1
    assert item["resolved_at"] is None
    assert item["closed_at"] is None

    not_closed_reopen = env.client.post(
        f"{API}/itsm/problems/{problem_id}/reopen",
        headers=env.op,
        json={"reason": "尚未解决时不能重开"},
    )
    assert not_closed_reopen.status_code == 409

    # Walk to closed again and prove reopen count accumulates with the second reason.
    for target in ("root_cause_known", "change_in_progress", "resolved", "closed"):
        response = env.client.post(
            f"{API}/itsm/problems/{problem_id}/transition",
            headers=env.op,
            json={"status": target},
        )
        assert response.status_code == 200, response.text
    second = env.client.post(
        f"{API}/itsm/problems/{problem_id}/reopen",
        headers=_with_corr(env.op, "corr-problem-reopen-2"),
        json={"reason": "第二次复发，需重新评估根因"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["item"]["reopen_count"] == 2
    assert second.json()["item"]["reopen_reason"] == "第二次复发，需重新评估根因"

    listed = env.client.get(f"{API}/itsm/problems?status=assessing", headers=env.viewer)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == problem_id

    actions = [
        "PROBLEM_CREATE", "PROBLEM_TRANSITION", "PROBLEM_REOPEN",
    ]
    for action in actions:
        rows = _itsm_audits(env, action=action)
        assert rows, f"missing audit {action}"
        assert all(row.correlation_id for row in rows)
    assert _itsm_audits(env, action="PROBLEM_REOPEN", correlation="corr-problem-reopen")[0].detail.find(
        "监控显示超时再次出现"
    ) >= 0
    assert _itsm_audits(env, action="PROBLEM_TRANSITION", correlation="corr-problem-resolved")


def test_problem_incident_links_and_change_reference_store_only_stable_refs_and_digests(env):
    problem = _create_problem(env)
    db = env.Session()
    try:
        change = ChangeRequest(
            change_no="CR-REF-DEMO-001",
            title="连接池配置变更",
            change_type="standard",
            system_tier="B",
            status="approved",
            applicant="mvp_operator",
        )
        report = MajorIncidentReport(
            incident_no="MIR-REF-DEMO-001",
            title="支付网关重大故障",
            severity="P1",
            status="closed",
            created_by="mvp_operator",
        )
        db.add_all([change, report])
        db.commit()
        change_id, change_no = change.id, change.change_no
        report_id, report_no = report.id, report.incident_no
    finally:
        db.close()

    major = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=_with_corr(env.op, "corr-link-major"),
        json={
            "incident_source": "major_incident_report",
            "incident_ref": report_no,
            "incident_id": report_id,
            "evidence_digest": "a" * 64,
        },
    )
    assert major.status_code == 201, major.text
    assert major.json()["item"]["incident_id"] == report_id
    assert major.json()["item"]["incident_ref"] == report_no

    obs = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "obs_incident",
            "incident_ref": "OBS-REF-0042",
            "incident_id": 999999,
            "evidence_digest": "sha256:" + "b" * 64,
        },
    )
    assert obs.status_code == 201, obs.text
    assert obs.json()["item"]["incident_source"] == "obs_incident"
    assert obs.json()["item"]["incident_id"] == 999999

    external = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "external",
            "incident_ref": "vendor-ticket:7781",
            "evidence_digest": "c" * 64,
        },
    )
    assert external.status_code == 201, external.text

    duplicate = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "obs_incident",
            "incident_ref": "OBS-REF-0042",
            "evidence_digest": "d" * 64,
        },
    )
    assert duplicate.status_code == 409

    bad_source = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "fabricated_incident",
            "incident_ref": "X-1",
            "evidence_digest": "a" * 64,
        },
    )
    assert bad_source.status_code == 422
    short_digest = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "external",
            "incident_ref": "vendor-ticket:7782",
            "evidence_digest": "too-short",
        },
    )
    assert short_digest.status_code == 422
    command_payload = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "external",
            "incident_ref": "vendor-ticket:7783",
            "evidence_digest": "a" * 64,
            "command": "rm -rf /",
        },
    )
    assert command_payload.status_code == 422
    missing_report = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/incidents",
        headers=env.op,
        json={
            "incident_source": "major_incident_report",
            "incident_id": 987654,
            "incident_ref": "missing",
            "evidence_digest": "a" * 64,
        },
    )
    assert missing_report.status_code == 404

    links = env.client.get(f"{API}/itsm/problems/{problem['id']}/incidents", headers=env.viewer)
    assert links.status_code == 200
    assert links.json()["total"] == 3
    assert {item["incident_source"] for item in links.json()["items"]} == {
        "major_incident_report", "obs_incident", "external",
    }

    # Change reference accepts only a real change id/number plus stable execution id and digest.
    unknown_change = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={"change_ref": "CHG-NOT-EXIST"},
    )
    assert unknown_change.status_code == 422
    execution_without_digest = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={"execution_ref": "pipeline-run:778"},
    )
    assert execution_without_digest.status_code == 422
    short_ref_digest = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={"execution_ref": "pipeline-run:778", "evidence_digest": "sha256:abc"},
    )
    assert short_ref_digest.status_code == 422
    command_ref = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={
            "execution_ref": "exec: kubectl delete pod",
            "evidence_digest": "b" * 64,
        },
    )
    assert command_ref.status_code == 422
    extra_secret = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={
            "change_ref": change_no,
            "execution_ref": "pipeline-run:778",
            "evidence_digest": "b" * 64,
            "secret": "do-not-store",
        },
    )
    assert extra_secret.status_code == 422

    digest = "sha256:" + "e" * 64
    valid = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=_with_corr(env.op, "corr-change-ref"),
        json={
            "change_ref": change_no,
            "execution_ref": "pipeline-run:778",
            "evidence_digest": digest,
        },
    )
    assert valid.status_code == 200, valid.text
    item = valid.json()["item"]
    assert item["change_ref"] == change_no
    assert item["execution_ref"] == "pipeline-run:778"
    assert item["execution_evidence_digest"] == digest

    # Numeric change IDs are accepted and resolved against the existing authoritative table.
    by_id = env.client.post(
        f"{API}/itsm/problems/{problem['id']}/change-reference",
        headers=env.op,
        json={"change_ref": str(change_id)},
    )
    assert by_id.status_code == 200, by_id.text
    assert by_id.json()["item"]["change_ref"] == str(change_id)

    db = env.Session()
    try:
        stored = db.get(ItsmProblem, problem["id"])
        assert stored is not None
        assert stored.change_ref == str(change_id)
        assert stored.execution_ref == "pipeline-run:778"
        assert stored.execution_evidence_digest == digest
        serialized = repr(stored.__dict__)
        assert "do-not-store" not in serialized
        assert "rm -rf" not in serialized
        assert db.query(ChangeRequest).count() == 1
        assert db.query(MajorIncidentReport).count() == 1
        assert (
            db.query(ItsmProblemIncidentLink)
            .filter(ItsmProblemIncidentLink.problem_id == problem["id"])
            .count()
            == 3
        )
    finally:
        db.close()

    assert _itsm_audits(env, action="PROBLEM_INCIDENT_LINK", correlation="corr-link-major")
    assert _itsm_audits(env, action="PROBLEM_CHANGE_REFERENCE", correlation="corr-change-ref")
    assert set(ItsmProblemIncidentLink.__table__.columns.keys()) == {
        "id", "problem_id", "incident_source", "incident_id", "incident_ref",
        "evidence_digest", "linked_by", "created_at",
    }
    assert "command" not in ItsmProblem.__table__.columns
    assert "secret" not in ItsmProblem.__table__.columns


def test_sla_calendar_arithmetic_holidays_cross_midnight_and_dst():
    ny_week = {
        "mon": [["09:00", "17:00"]],
        "tue": [["09:00", "17:00"]],
        "wed": [["09:00", "17:00"]],
        "thu": [["09:00", "17:00"]],
        "fri": [["09:00", "17:00"]],
    }
    # 2026-03-08 is the US spring-forward date; Tuesday 2026-03-03 is a holiday.
    spec = sla_core.make_calendar_spec("America/New_York", ny_week, ["2026-03-03"])
    monday_est = datetime(2026, 3, 2, 14, tzinfo=UTC)  # 09:00 EST
    tue_evening = datetime(2026, 3, 3, 21, tzinfo=UTC)  # holiday Tuesday 16:00 EST
    wednesday_afternoon = datetime(2026, 3, 4, 18, tzinfo=UTC)  # Wednesday 13:00 EST

    assert sla_core.business_seconds_between(spec, monday_est, tue_evening) == 8 * 3600
    assert sla_core.business_seconds_between(spec, monday_est, wednesday_afternoon) == 12 * 3600
    # Exactly 8h of business from Friday 09:00 EST closes at 17:00 EST.
    friday_open = datetime(2026, 3, 6, 14, tzinfo=UTC)
    assert sla_core.add_business_seconds(spec, friday_open, 8 * 3600) == datetime(
        2026, 3, 6, 22, tzinfo=UTC
    )
    # One second more crosses the weekend and opens Monday at 09:00 EDT (13:00 UTC),
    # not at the pre-DST 14:00 UTC wall-clock offset.
    crossed = sla_core.add_business_seconds(spec, friday_open, 8 * 3600 + 1)
    assert crossed == datetime(2026, 3, 9, 13, 0, 1, tzinfo=UTC)
    assert crossed.astimezone(sla_core.ZoneInfo("America/New_York")).hour == 9
    # Friday 09:00 EST through Monday 17:00 EDT contains exactly two 8-hour weekdays.
    monday_close_edt = datetime(2026, 3, 9, 21, tzinfo=UTC)
    holiday_free = sla_core.make_calendar_spec("America/New_York", ny_week, [])
    assert sla_core.business_seconds_between(holiday_free, friday_open, monday_close_edt) == 16 * 3600

    # Monday night-shift window crosses into Tuesday.  A Tuesday holiday trims it at
    # local midnight, so Monday 22:00-24:00 contributes only two hours.
    overnight = sla_core.make_calendar_spec(
        "UTC", {"mon": [["22:00", "06:00"]]}, ["2026-03-03"]
    )
    start = datetime(2026, 3, 2, 22, tzinfo=UTC)
    assert sla_core.business_seconds_between(overnight, start, datetime(2026, 3, 4, 6, tzinfo=UTC)) == 2 * 3600
    without_holiday = sla_core.make_calendar_spec("UTC", {"mon": [["22:00", "06:00"]]}, [])
    assert sla_core.business_seconds_between(
        without_holiday, start, datetime(2026, 3, 4, 6, tzinfo=UTC)
    ) == 8 * 3600
    consecutive_nights = sla_core.make_calendar_spec(
        "UTC", {"mon": [["22:00", "06:00"]], "tue": [["22:00", "06:00"]]}, []
    )
    assert sla_core.add_business_seconds(consecutive_nights, start, 9 * 3600) == datetime(
        2026, 3, 3, 23, tzinfo=UTC
    )

    # Response and resolution targets are evaluated separately; escalation is based on
    # resolution-target consumption and is idempotent against the persisted level.
    always = sla_core.make_calendar_spec(
        "UTC", {day: [["00:00", "24:00"]] for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}, []
    )
    rules = sla_core.parse_escalation_rules(
        [
            {"at_percent": 25, "level": 1, "notify_roles": ["operator"]},
            {"at_percent": 50, "level": 2, "notify_roles": ["admin"]},
        ]
    )
    start = datetime(2026, 3, 2, 0, tzinfo=UTC)
    first = sla_core.evaluate_sla(
        calendar=always,
        response_minutes=60,
        resolution_minutes=480,
        escalation_rules=rules,
        started_at=start,
        paused_at=None,
        paused_seconds_total=0,
        current_escalation_level=0,
        now=start + timedelta(hours=2),
        tracker_id=7,
        policy_id=3,
        subject_type="problem",
        subject_id=11,
    )
    assert first.elapsed_seconds == 7200
    assert first.response_breached is True
    assert first.resolution_breached is False
    assert first.breached is True
    assert first.remaining_seconds == 480 * 60 - 7200
    assert first.escalation_level == 1
    assert [event["level"] for event in first.new_escalations] == [1]
    assert first.new_escalations[0]["notify_roles"] == ["operator"]
    assert first.next_escalation is not None and first.next_escalation["level"] == 2
    replay = sla_core.evaluate_sla(
        calendar=always,
        response_minutes=60,
        resolution_minutes=480,
        escalation_rules=rules,
        started_at=start,
        paused_at=None,
        paused_seconds_total=0,
        current_escalation_level=first.escalation_level,
        now=start + timedelta(hours=2),
        tracker_id=7,
        policy_id=3,
        subject_type="problem",
        subject_id=11,
    )
    assert replay.new_escalations == ()
    assert replay.escalation_level == 1


def _sla_policy_payload(calendar_id: int, code: str, *, response: int, resolution: int, rules: list[dict]) -> dict:
    return {
        "code": code,
        "name": f"SLA {code}",
        "description": "测试政策",
        "severity": "P2",
        "response_minutes": response,
        "resolution_minutes": resolution,
        "calendar_id": calendar_id,
        "pause_statuses": ["paused"],
        "escalation_rules": rules,
        "enabled": True,
    }


def test_sla_api_thresholds_pause_resume_escalation_idempotence_and_validation(env):
    calendar_payload = {
        "code": "SLA-NY-WORKWEEK",
        "name": "纽约工作日 09-17",
        "timezone": "America/New_York",
        "weekly_schedule": {
            "mon": [["09:00", "17:00"]],
            "tue": [["09:00", "17:00"]],
            "wed": [["09:00", "17:00"]],
            "thu": [["09:00", "17:00"]],
            "fri": [["09:00", "17:00"]],
        },
        "holidays": [],
        "enabled": True,
    }
    calendar_response = env.client.post(
        f"{API}/itsm/sla/calendars",
        headers=_with_corr(env.op, "corr-sla-calendar"),
        json=calendar_payload,
    )
    assert calendar_response.status_code == 201, calendar_response.text
    calendar = calendar_response.json()["item"]
    assert calendar["weekly_schedule"]["mon"] == [["09:00", "17:00"]]
    assert calendar["holidays"] == []
    calendar_id = calendar["id"]

    assert env.client.get(f"{API}/itsm/sla/calendars/{calendar_id}", headers=env.viewer).status_code == 200
    assert env.client.get(f"{API}/itsm/sla/calendars", headers=env.viewer).json()["total"] == 1
    assert env.client.get(f"{API}/itsm/sla/calendars/987654", headers=env.viewer).status_code == 404

    invalid_tz = env.client.post(
        f"{API}/itsm/sla/calendars",
        headers=env.op,
        json={**calendar_payload, "code": "BAD-TZ", "timezone": "Mars/Olympus"},
    )
    assert invalid_tz.status_code == 422
    invalid_schedule = env.client.post(
        f"{API}/itsm/sla/calendars",
        headers=env.op,
        json={**calendar_payload, "code": "BAD-SCHEDULE", "weekly_schedule": {"mon": [["09:00", "09:00"]]}},
    )
    assert invalid_schedule.status_code == 422
    duplicate_calendar = env.client.post(
        f"{API}/itsm/sla/calendars",
        headers=env.op,
        json=calendar_payload,
    )
    assert duplicate_calendar.status_code == 409

    rules = [
        {"at_percent": 25, "level": 1, "notify_roles": ["operator"]},
        {"at_percent": 50, "level": 2, "notify_roles": ["operator", "admin"]},
        {"at_percent": 75, "level": 3, "notify_roles": ["admin"]},
        {"at_percent": 75, "level": 4, "notify_roles": ["admin"]},
    ]
    policy_payload = _sla_policy_payload(
        calendar_id, "SLA-RESP-60-RES-480", response=60, resolution=480, rules=rules
    )
    policy_response = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=_with_corr(env.op, "corr-sla-policy"),
        json=policy_payload,
    )
    assert policy_response.status_code == 201, policy_response.text
    policy = policy_response.json()["item"]
    policy_id = policy["id"]
    assert policy["response_minutes"] == 60
    assert policy["pause_statuses"] == ["paused"]
    assert [rule["level"] for rule in policy["escalation_rules"]] == [1, 2, 3, 4]
    assert env.client.get(f"{API}/itsm/sla/policies/{policy_id}", headers=env.viewer).status_code == 200
    assert env.client.get(f"{API}/itsm/sla/policies", headers=env.viewer).json()["total"] == 1
    assert env.client.get(f"{API}/itsm/sla/policies/987654", headers=env.viewer).status_code == 404

    bad_calendar = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=env.op,
        json={**policy_payload, "code": "BAD-CAL", "calendar_id": 987654},
    )
    assert bad_calendar.status_code == 422
    inverted_targets = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=env.op,
        json={**policy_payload, "code": "BAD-TARGET", "response_minutes": 500},
    )
    assert inverted_targets.status_code == 422
    bad_rule = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=env.op,
        json={
            **policy_payload,
            "code": "BAD-RULE",
            "escalation_rules": [{"at_percent": 150, "level": 1, "notify_roles": []}],
        },
    )
    assert bad_rule.status_code == 422
    duplicate_policy = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=env.op,
        json=policy_payload,
    )
    assert duplicate_policy.status_code == 409

    problem_one = _create_problem(env, title="SLA 阈值升级对象")
    problem_two = _create_problem(env, title="SLA 暂停恢复对象")
    start = "2026-03-06T16:00:00Z"  # Friday 11:00 EST, after DST-shifted Monday open
    started = env.client.post(
        f"{API}/itsm/sla/trackers",
        headers=_with_corr(env.op, "corr-sla-start"),
        json={
            "policy_id": policy_id,
            "subject_type": "problem",
            "subject_id": problem_one["id"],
            "started_at": start,
            "now": start,
        },
    )
    assert started.status_code == 201, started.text
    tracker = started.json()["item"]
    tracker_id = tracker["id"]
    assert tracker["elapsed_seconds"] == 0
    assert tracker["remaining_seconds"] == 480 * 60
    assert tracker["response_target_seconds"] == 60 * 60
    assert tracker["resolution_target_seconds"] == 480 * 60
    assert tracker["breached"] is False
    assert tracker["escalated"] is False
    assert tracker["escalation_level"] == 0
    assert tracker["next_escalation"]["level"] == 1

    duplicate_start = env.client.post(
        f"{API}/itsm/sla/trackers",
        headers=env.op,
        json={
            "policy_id": policy_id,
            "subject_type": "problem",
            "subject_id": problem_one["id"],
            "started_at": start,
            "now": start,
        },
    )
    assert duplicate_start.status_code == 409
    missing_subject = env.client.post(
        f"{API}/itsm/sla/trackers",
        headers=env.op,
        json={
            "policy_id": policy_id,
            "subject_type": "problem",
            "subject_id": 987654,
            "started_at": start,
            "now": start,
        },
    )
    assert missing_subject.status_code == 404
    missing_policy = env.client.post(
        f"{API}/itsm/sla/trackers",
        headers=env.op,
        json={
            "policy_id": 987654,
            "subject_type": "problem",
            "subject_id": problem_one["id"],
            "started_at": start,
            "now": start,
        },
    )
    assert missing_policy.status_code == 404
    start_read = env.client.get(
        f"{API}/itsm/sla/trackers/{tracker_id}", headers=env.viewer, params={"now": start}
    )
    assert start_read.json()["item"]["escalation_level"] == 0

    one_quarter = "2026-03-06T18:00:00Z"  # Friday 13:00 EST, 2h elapsed = 25%
    read_only = env.client.get(
        f"{API}/itsm/sla/trackers/{tracker_id}", headers=env.viewer, params={"now": one_quarter}
    )
    assert read_only.status_code == 200, read_only.text
    read_state = read_only.json()["item"]
    assert read_state["elapsed_seconds"] == 2 * 3600
    assert read_state["consumed_percent"] == 25.0
    assert read_state["escalation_level"] == 0
    assert read_state["escalated"] is False
    assert read_state["new_escalations"] == []
    assert read_state["response_breached"] is True  # response target was 60 min
    assert read_state["resolution_breached"] is False
    assert read_state["breached"] is True
    assert read_state["remaining_seconds"] == 6 * 3600
    assert read_state["next_escalation"]["level"] == 1

    paused_after_breach = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/pause",
        headers=env.op,
        json={"reason": "已经响应超时后禁止暂停", "now": one_quarter},
    )
    assert paused_after_breach.status_code == 409
    after_breach_read = env.client.get(
        f"{API}/itsm/sla/trackers/{tracker_id}", headers=env.viewer, params={"now": one_quarter}
    )
    assert after_breach_read.json()["item"]["paused"] is False

    evaluated_one = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-eval-1"),
        json={"now": one_quarter},
    )
    assert evaluated_one.status_code == 200, evaluated_one.text
    item = evaluated_one.json()["item"]
    assert item["escalation_level"] == 1
    assert item["escalated"] is True
    assert [event["level"] for event in item["new_escalations"]] == [1]
    assert item["new_escalations"][0]["tracker_id"] == tracker_id
    assert item["last_evaluated_at"] == "2026-03-06T18:00:00Z"

    replay = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-eval-replay"),
        json={"now": one_quarter},
    )
    assert replay.status_code == 200
    assert replay.json()["item"]["escalation_level"] == 1
    assert replay.json()["item"]["new_escalations"] == []

    half = "2026-03-06T20:00:00Z"
    evaluated_two = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-eval-2"),
        json={"now": half},
    )
    assert evaluated_two.json()["item"]["elapsed_seconds"] == 4 * 3600
    assert evaluated_two.json()["item"]["escalation_level"] == 2
    assert [event["level"] for event in evaluated_two.json()["item"]["new_escalations"]] == [2]

    three_quarters = "2026-03-06T22:00:00Z"
    evaluated_many = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-eval-3"),
        json={"now": three_quarters},
    )
    assert evaluated_many.status_code == 200, evaluated_many.text
    item = evaluated_many.json()["item"]
    assert item["elapsed_seconds"] == 6 * 3600
    assert item["consumed_percent"] == 75.0
    assert item["escalation_level"] == 4
    assert [event["level"] for event in item["new_escalations"]] == [3, 4]
    assert item["next_escalation"] is None

    # DST Monday opens at 09:00 EDT = 13:00 UTC.  At 15:00 UTC (11:00 EDT) the
    # Friday-only six hours plus two Monday hours exhaust the 8h resolution target.
    dst_monday = "2026-03-09T15:00:00Z"
    exhausted = env.client.post(
        f"{API}/itsm/sla/trackers/{tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-eval-exhausted"),
        json={"now": dst_monday},
    )
    assert exhausted.status_code == 200, exhausted.text
    item = exhausted.json()["item"]
    assert item["elapsed_seconds"] == 480 * 60
    assert item["remaining_seconds"] == 0
    assert item["resolution_breached"] is True
    assert item["escalation_level"] == 4
    assert item["new_escalations"] == []

    # Second policy: equal targets and one threshold.  Verify pause freezes the clock and
    # suppresses escalation until an explicit post-resume evaluation.
    pause_policy_response = env.client.post(
        f"{API}/itsm/sla/policies",
        headers=env.op,
        json=_sla_policy_payload(
            calendar_id,
            "SLA-PAUSE-TEST",
            response=480,
            resolution=480,
            rules=[{"at_percent": 75, "level": 1, "notify_roles": ["operator"]}],
        ),
    )
    assert pause_policy_response.status_code == 201, pause_policy_response.text
    pause_policy_id = pause_policy_response.json()["item"]["id"]
    pause_start = "2026-03-06T14:00:00Z"  # Friday 09:00 EST
    pause_tracker_response = env.client.post(
        f"{API}/itsm/sla/trackers",
        headers=env.op,
        json={
            "policy_id": pause_policy_id,
            "subject_type": "problem",
            "subject_id": problem_two["id"],
            "started_at": pause_start,
            "now": pause_start,
        },
    )
    assert pause_tracker_response.status_code == 201, pause_tracker_response.text
    pause_tracker_id = pause_tracker_response.json()["item"]["id"]

    friday_1500 = "2026-03-06T20:00:00Z"
    before_pause = env.client.get(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}", headers=env.viewer, params={"now": friday_1500}
    ).json()["item"]
    assert before_pause["elapsed_seconds"] == 6 * 3600
    assert before_pause["remaining_seconds"] == 2 * 3600
    assert before_pause["escalation_level"] == 0

    paused = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/pause",
        headers=_with_corr(env.op, "corr-sla-pause"),
        json={"reason": "等待供应商补丁", "status": "paused", "now": friday_1500},
    )
    assert paused.status_code == 200, paused.text
    item = paused.json()["item"]
    assert item["paused"] is True
    assert item["paused_at"] == friday_1500
    assert item["pause_reason"] == "等待供应商补丁"
    assert item["remaining_seconds"] == 2 * 3600
    assert item["state"] == "paused"

    duplicate_pause = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/pause",
        headers=env.op,
        json={"reason": "重复暂停", "now": "2026-03-06T20:10:00Z"},
    )
    assert duplicate_pause.status_code == 409

    monday_1000 = "2026-03-09T14:00:00Z"  # Monday 10:00 EDT, still paused
    while_paused = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-paused-eval"),
        json={"now": monday_1000},
    )
    assert while_paused.status_code == 200, while_paused.text
    item = while_paused.json()["item"]
    assert item["paused"] is True
    assert item["elapsed_seconds"] == 6 * 3600
    assert item["remaining_seconds"] == 2 * 3600
    assert item["escalation_level"] == 0
    assert item["new_escalations"] == []
    # Friday 15:00-17:00 (2h) + Monday 10:00-10:00 didn't accrue yet; paused business
    # seconds through Friday 17:00 only at this exact 10:00 EDT boundary? Monday opens 09:00,
    # so 10:00 includes one Monday hour too: total 3h.
    assert item["paused_business_seconds_now"] == 3 * 3600

    resumed = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/resume",
        headers=_with_corr(env.op, "corr-sla-resume"),
        json={"now": monday_1000},
    )
    assert resumed.status_code == 200, resumed.text
    item = resumed.json()["item"]
    assert item["paused"] is False
    assert item["paused_at"] is None
    assert item["pause_reason"] is None
    assert item["paused_seconds_total"] == 3 * 3600
    assert item["elapsed_seconds"] == 6 * 3600
    assert item["remaining_seconds"] == 2 * 3600
    assert item["escalation_level"] == 0

    duplicate_resume = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/resume",
        headers=env.op,
        json={"now": "2026-03-09T14:05:00Z"},
    )
    assert duplicate_resume.status_code == 409

    half_past = "2026-03-09T14:30:00Z"  # Monday 10:30 EDT: 6.5h active
    evaluated_after_resume = env.client.post(
        f"{API}/itsm/sla/trackers/{pause_tracker_id}/evaluate",
        headers=_with_corr(env.op, "corr-sla-resume-eval"),
        json={"now": half_past},
    )
    assert evaluated_after_resume.status_code == 200, evaluated_after_resume.text
    item = evaluated_after_resume.json()["item"]
    assert item["elapsed_seconds"] == 6 * 3600 + 1800
    assert item["remaining_seconds"] == 5400
    assert item["consumed_percent"] == 81.25
    assert item["escalation_level"] == 1
    assert len(item["new_escalations"]) == 1

    # Calendar/policy/tracker misses are all 404, never silent defaults.
    assert env.client.post(f"{API}/itsm/sla/trackers/987654/evaluate", headers=env.op, json={}).status_code == 404
    assert env.client.post(
        f"{API}/itsm/sla/trackers/987654/pause", headers=env.op, json={"reason": "x"}
    ).status_code == 404
    assert env.client.post(f"{API}/itsm/sla/trackers/987654/resume", headers=env.op, json={}).status_code == 404
    assert env.client.get(f"{API}/itsm/sla/trackers/987654", headers=env.viewer).status_code == 404

    for action, corr in [
        ("SLA_CALENDAR_CREATE", "corr-sla-calendar"),
        ("SLA_POLICY_CREATE", "corr-sla-policy"),
        ("SLA_TRACKER_START", "corr-sla-start"),
        ("SLA_TRACKER_PAUSE", "corr-sla-pause"),
        ("SLA_TRACKER_RESUME", "corr-sla-resume"),
        ("SLA_TRACKER_EVALUATE", "corr-sla-eval-1"),
    ]:
        assert _itsm_audits(env, action=action, correlation=corr), (action, corr)
    assert len(_itsm_audits(env, action="SLA_TRACKER_EVALUATE")) >= 7


def test_improvement_actions_from_local_review_and_major_incident_plus_patch(env):
    problem = _create_problem(env, title="改进项来源问题")
    known = env.client.post(
        f"{API}/itsm/known-errors",
        headers=env.op,
        json={"title": "已知错误来源", "symptom": "超时", "problem_id": problem["id"]},
    )
    assert known.status_code == 201, known.text
    known_id = known.json()["item"]["id"]

    db = env.Session()
    try:
        change = ChangeRequest(
            change_no="CR-POSTREVIEW-001",
            title="支付路由变更",
            change_type="standard",
            system_tier="B",
            status="closed",
            applicant="mvp_operator",
        )
        db.add(change)
        db.flush()
        review = ChangePostReview(
            change_id=change.id,
            outcome="failed",
            incident_ref="INC-PR-1",
            lesson="回滚脚本缺少连接池参数校验",
            action_items_json='[{"item":"补充回滚前检查"}]',
            reviewed_by="mvp_reviewer",
        )
        report = MajorIncidentReport(
            incident_no="MIR-IMPROVE-001",
            title="清算队列堆积重大故障",
            severity="P1",
            summary="队列堆积",
            root_cause="消费者并发上限过低",
            rca="容量规划未覆盖峰值",
            status="closed",
            created_by="mvp_operator",
        )
        db.add_all([review, report])
        db.commit()
        review_id = review.id
        report_id = report.id
        before = (
            db.query(ChangePostReview).count(),
            db.query(MajorIncidentReport).count(),
            review.lesson,
            report.root_cause,
        )
    finally:
        db.close()

    from_review = env.client.post(
        f"{API}/itsm/improvement-actions/from-event",
        headers=_with_corr(env.op, "corr-improve-review"),
        json={"source_type": "post_review", "source_ref": str(review_id), "due_at": "2026-12-31T10:00:00Z"},
    )
    assert from_review.status_code == 201, from_review.text
    item = from_review.json()["item"]
    assert item["action_no"].startswith("IMP-")
    assert "回滚脚本缺少连接池参数校验" in item["title"] or "回滚脚本缺少连接池参数校验" in item["description"]
    assert item["source_type"] == "post_review"
    assert item["source_ref"] == str(review_id)
    assert item["status"] == "open"
    assert item["priority"] == "medium"
    assert item["owner"] == "mvp_operator"
    assert item["due_at"] == "2026-12-31T10:00:00Z"

    from_incident = env.client.post(
        f"{API}/itsm/improvement-actions/from-event",
        headers=_with_corr(env.op, "corr-improve-incident"),
        json={"source_type": "incident", "source_ref": str(report_id), "priority": "high"},
    )
    assert from_incident.status_code == 201, from_incident.text
    incident_item = from_incident.json()["item"]
    assert "清算队列堆积重大故障" in incident_item["title"]
    assert "容量规划未覆盖峰值" in incident_item["description"]
    assert incident_item["priority"] == "high"

    from_problem = env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=env.op,
        json={"title": "问题改进输入生成", "source_type": "problem", "source_ref": problem["problem_no"]},
    )
    assert from_problem.status_code == 201, from_problem.text
    assert from_problem.json()["item"]["problem_id"] == problem["id"]

    from_known = env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=env.op,
        json={"title": "已知错误改进输入生成", "source_type": "known_error", "source_ref": str(known_id)},
    )
    assert from_known.status_code == 201, from_known.text
    assert from_known.json()["item"]["problem_id"] == problem["id"]

    from_obs = env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=env.op,
        json={"title": "外部事件改进输入生成", "source_type": "incident", "source_ref": "obs:INC-778"},
    )
    assert from_obs.status_code == 201, from_obs.text
    assert from_obs.json()["item"]["source_ref"] == "obs:INC-778"

    invalid_review = env.client.post(
        f"{API}/itsm/improvement-actions/from-event",
        headers=env.op,
        json={"source_type": "post_review", "source_ref": "987654"},
    )
    assert invalid_review.status_code == 422
    invalid_source = env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=env.op,
        json={"title": "非法来源", "source_type": "release", "source_ref": "release:1"},
    )
    assert invalid_source.status_code == 422
    missing_problem = env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=env.op,
        json={"title": "不存在问题", "source_type": "problem", "source_ref": "PRB-NOT-FOUND"},
    )
    assert missing_problem.status_code == 422

    listed = env.client.get(f"{API}/itsm/improvement-actions?source_type=post_review", headers=env.viewer)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert len(env.client.get(f"{API}/itsm/improvement-actions", headers=env.viewer).json()["items"]) == 5

    action_id = item["id"]
    detail = env.client.get(f"{API}/itsm/improvement-actions/{action_id}", headers=env.viewer)
    assert detail.status_code == 200
    assert detail.json()["item"]["id"] == action_id

    completed = env.client.patch(
        f"{API}/itsm/improvement-actions/{action_id}",
        headers=_with_corr(env.op, "corr-improve-patch"),
        json={"status": "completed", "owner": "mvp_reviewer", "priority": "critical"},
    )
    assert completed.status_code == 200, completed.text
    item = completed.json()["item"]
    assert item["status"] == "completed"
    assert item["owner"] == "mvp_reviewer"
    assert item["priority"] == "critical"
    assert item["completed_at"] is not None

    reopened = env.client.patch(
        f"{API}/itsm/improvement-actions/{action_id}",
        headers=env.op,
        json={"status": "in_progress"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["item"]["status"] == "in_progress"
    assert reopened.json()["item"]["completed_at"] is None

    immutable = env.client.patch(
        f"{API}/itsm/improvement-actions/{action_id}",
        headers=env.op,
        json={"source_ref": "tamper"},
    )
    assert immutable.status_code == 422
    empty_patch = env.client.patch(
        f"{API}/itsm/improvement-actions/{action_id}",
        headers=env.op,
        json={},
    )
    assert empty_patch.status_code == 422
    assert env.client.get(f"{API}/itsm/improvement-actions/987654", headers=env.viewer).status_code == 404
    assert env.client.patch(
        f"{API}/itsm/improvement-actions/987654", headers=env.op, json={"status": "open"}
    ).status_code == 404

    db = env.Session()
    try:
        after = (
            db.query(ChangePostReview).count(),
            db.query(MajorIncidentReport).count(),
            db.get(ChangePostReview, review_id).lesson,
            db.get(MajorIncidentReport, report_id).root_cause,
        )
        assert after == before
    finally:
        db.close()
    assert _itsm_audits(env, action="IMPROVEMENT_CREATE", correlation="corr-improve-review")
    assert _itsm_audits(env, action="IMPROVEMENT_CREATE", correlation="corr-improve-incident")
    assert _itsm_audits(env, action="IMPROVEMENT_PATCH", correlation="corr-improve-patch")


def test_demo_seed_is_not_default_and_is_idempotent_across_all_eight_tables():
    import backend.itsm_hub.mvp_models  # noqa: F401
    import backend.master_data.models  # noqa: F401
    import backend.models.bank_platform  # noqa: F401
    import backend.models.infra_ops  # noqa: F401

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    local = sessionmaker(bind=engine)
    models = [
        ItsmBusinessCalendar,
        ItsmSlaPolicy,
        ItsmSlaTracker,
        ItsmProblem,
        ItsmProblemIncidentLink,
        ItsmKnownError,
        ItsmKnowledgeArticle,
        ItsmImprovementAction,
    ]
    db = local()
    try:
        assert [db.query(model).count() for model in models] == [0] * 8
        first = demo_seed.seed_itsm_stage_a_demo(db)
        assert first == {
            "calendars": 1,
            "sla_policies": 1,
            "problems": 1,
            "problem_incident_links": 1,
            "known_errors": 1,
            "knowledge_articles": 1,
            "improvement_actions": 1,
            "sla_trackers": 1,
        }
        counts = [db.query(model).count() for model in models]
        assert counts == [1] * 8
        assert db.query(ItsmBusinessCalendar).one().code == demo_seed.CALENDAR_CODE
        assert db.query(ItsmSlaPolicy).one().code == demo_seed.POLICY_CODE
        assert db.query(ItsmProblem).one().problem_no == demo_seed.PROBLEM_NO
        assert db.query(ItsmKnownError).one().known_error_no == demo_seed.KNOWN_ERROR_NO
        assert db.query(ItsmKnowledgeArticle).one().article_no == demo_seed.ARTICLE_NO
        assert db.query(ItsmImprovementAction).one().action_no == demo_seed.ACTION_NO
        tracker = db.query(ItsmSlaTracker).one()
        assert (tracker.subject_type, tracker.subject_id) == (
            "problem", db.query(ItsmProblem).one().id
        )
        link = db.query(ItsmProblemIncidentLink).one()
        assert link.incident_source == "external"
        assert "DEMO" in db.query(ItsmProblem).one().title or "演示" in db.query(ItsmProblem).one().description

        second = demo_seed.seed_itsm_stage_a_demo(db)
        assert second == {}
        assert [db.query(model).count() for model in models] == counts
    finally:
        db.close()
        engine.dispose()


def test_authentication_and_operator_rbac_on_reads_and_writes(env):
    assert env.client.get(f"{API}/itsm/problems").status_code == 401
    assert env.client.post(
        f"{API}/itsm/problems", json={"title": "匿名创建"}
    ).status_code == 401
    assert env.client.get(f"{API}/itsm/knowledge").status_code == 401
    assert env.client.get(f"{API}/itsm/sla/calendars").status_code == 401
    assert env.client.get(f"{API}/itsm/improvement-actions").status_code == 401

    viewer = _with_corr(env.viewer, "corr-viewer-denied")
    problem_payload = {"title": "viewer 不应写入"}
    denied_problem = env.client.post(f"{API}/itsm/problems", headers=viewer, json=problem_payload)
    assert denied_problem.status_code == 403
    assert env.client.post(
        f"{API}/itsm/knowledge", headers=viewer, json={"title": "x", "content": "x"}
    ).status_code == 403
    assert env.client.post(
        f"{API}/itsm/known-errors", headers=viewer, json={"title": "x"}
    ).status_code == 403
    assert env.client.post(
        f"{API}/itsm/improvement-actions",
        headers=viewer,
        json={"title": "x", "source_type": "incident", "source_ref": "obs:x"},
    ).status_code == 403
    assert env.client.post(
        f"{API}/itsm/sla/calendars",
        headers=viewer,
        json={
            "code": "VIEWER-CAL",
            "name": "viewer",
            "timezone": "UTC",
            "weekly_schedule": {"mon": [["09:00", "17:00"]]},
        },
    ).status_code == 403

    assert env.client.get(f"{API}/itsm/problems", headers=env.viewer).status_code == 200
    assert env.client.get(f"{API}/itsm/problems", headers=env.op).status_code == 200
    created = _create_problem(env, title="operator 可写")
    assert created["created_by"] == "mvp_operator"
    # Standard user writes have no DELETE route at all.
    assert env.client.delete(f"{API}/itsm/problems/{created['id']}", headers=env.admin).status_code == 405
    assert env.client.put(f"{API}/itsm/problems/{created['id']}", headers=env.admin, json={}).status_code == 405


def test_problem_resolution_stops_sla_until_reopen(env, monkeypatch):
    clock = datetime(2026, 3, 2, 9)
    monkeypatch.setattr("backend.itsm_hub.mvp_service.utc_now", lambda: clock)

    def post(path, **data):
        response = env.client.post(f"{API}/itsm/{path}", headers=env.op, json=data)
        assert response.is_success, response.text
        return response.json()["item"]

    problem = _create_problem(env)["id"]
    calendar = post(
        "sla/calendars",
        code="CLK-MON",
        name="周一工作时间",
        timezone="UTC",
        weekly_schedule={"mon": [["09:00", "17:00"]]},
        holidays=[],
        enabled=True,
    )
    policy = post(
        "sla/policies", **_sla_policy_payload(calendar["id"], "CLK-TEST", response=60, resolution=120, rules=[])
    )
    tracker = post(
        "sla/trackers",
        policy_id=policy["id"],
        subject_type="problem",
        subject_id=problem,
        now=clock.isoformat(),
        started_at=clock.isoformat(),
    )
    path = f"sla/trackers/{tracker['id']}"
    clock += timedelta(minutes=10)
    for state in ("assessing", "root_cause_known", "change_in_progress", "resolved", "closed"):
        post(f"problems/{problem}/transition", status=state, root_cause="系统容量不足", resolution_summary="完成扩容")
    clock += timedelta(hours=3)
    assert post(path + "/evaluate", now=clock.isoformat())["elapsed_seconds"] == 600
    assert (
        env.client.post(f"{API}/itsm/{path}/resume", headers=env.op, json={"now": clock.isoformat()}).status_code == 409
    )
    post(f"problems/{problem}/reopen", reason="需要继续观察")
    clock += timedelta(minutes=5)
    assert post(path + "/evaluate", now=clock.isoformat())["elapsed_seconds"] == 900
