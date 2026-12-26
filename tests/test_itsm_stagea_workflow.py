"""D-89 knowledge/known-error state changes through the real workflow engine and outbox."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.domain_events.models import DomainEventDelivery, DomainEventOutbox
from backend.itsm_hub import workflow_adapter
from backend.itsm_hub.mvp_router import mvp_router
from backend.models.models import AuditLog, User
from backend.workflow import decide_stage, register_definition
from backend.workflow.models import WorkflowDecision, WorkflowEvent, WorkflowInstance
from backend.workflow.schemas import WorkflowStageSpec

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


def _z(value: datetime) -> str:
    return value.isoformat() + "Z"


def _now_naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None)


def _register_workflow(env: Any, key: str, *, version: int = 1, mode: str = "all") -> None:
    db = env.Session()
    try:
        register_definition(
            db,
            actor="mvp_admin",
            key=key,
            version=version,
            name=f"ITSM {key} v{version}",
            description="真实工作流引擎测试定义",
            stages=[
                WorkflowStageSpec(
                    stage_key="review",
                    name="负责人审核",
                    approval_mode=mode,
                    required_roles=["operator"],
                    required_count=1,
                )
            ],
            correlation_id=f"def-{key}-v{version}",
        )
    finally:
        db.close()


def _decide(
    env: Any,
    instance_id: int,
    decision: str,
    now: datetime,
    *,
    correlation: str,
    comment: str = "审核意见",
) -> None:
    db = env.Session()
    try:
        decide_stage(
            db,
            actor="mvp_reviewer",
            instance_id=instance_id,
            stage_key="review",
            decision=decision,
            comment=comment,
            idempotency_key=f"test-decision-{uuid.uuid4().hex}",
            correlation_id=correlation,
            now=_now_naive(now),
        )
    finally:
        db.close()


def _process(env: Any, now: datetime, *, batch_size: int = 100) -> Any:
    db = env.Session()
    try:
        return workflow_adapter.process_itsm_workflow_events(
            db, now=_now_naive(now), batch_size=batch_size
        )
    finally:
        db.close()


def _itsm_audits(
    env: Any, *, action: str | None = None, correlation: str | None = None
) -> list[AuditLog]:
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


def _create_knowledge(env: Any) -> dict[str, Any]:
    response = env.client.post(
        f"{API}/itsm/knowledge",
        headers=_with_corr(env.op, "corr-knowledge-create"),
        json={
            "title": "支付网关连接池排障手册",
            "summary": "从等待指标到临时切换",
            "content": "步骤一：确认连接池等待；步骤二：联系应用负责人。",
            "category": "runbook",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["item"]


def _submit_knowledge(env: Any, article_id: int, now: datetime, correlation: str) -> dict[str, Any]:
    response = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/submit-review",
        headers=_with_corr(env.op, correlation),
        json={"now": _z(now)},
    )
    assert response.status_code == 200, response.text
    return response.json()["item"]


def _instance(env: Any, instance_id: int) -> WorkflowInstance:
    db = env.Session()
    try:
        row = (
            db.query(WorkflowInstance)
            .filter(WorkflowInstance.id == instance_id)
            .execution_options(populate_existing=True)
            .one()
        )
        db.expunge(row)
        return row
    finally:
        db.close()


def _article(env: Any, article_id: int) -> dict[str, Any]:
    response = env.client.get(f"{API}/itsm/knowledge/{article_id}", headers=env.viewer)
    assert response.status_code == 200, response.text
    return response.json()["item"]


def _terminal_event(env: Any, instance_id: int, event_type: str) -> DomainEventOutbox:
    db = env.Session()
    try:
        row = (
            db.query(DomainEventOutbox)
            .filter(
                DomainEventOutbox.event_type == event_type,
                DomainEventOutbox.aggregate_id == str(instance_id),
            )
            .order_by(DomainEventOutbox.id.desc())
            .one()
        )
        db.expunge(row)
        return row
    finally:
        db.close()


def _handle_direct(env: Any, event: Any, now: datetime) -> dict[str, Any]:
    db = env.Session()
    try:
        result = workflow_adapter.handle_workflow_event(db, event, now=_now_naive(now))
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def test_knowledge_publish_and_retire_are_workflow_gated_with_real_engine_and_outbox(env):
    base = utc_now()
    article = _create_knowledge(env)
    assert article["status"] == "draft"
    assert article["workflow_instance_id"] is None
    article_id = article["id"]

    # No active definition yet: fail closed with 409, never fake publication.
    missing_definition = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/submit-review",
        headers=_with_corr(env.op, "corr-knowledge-missing-def"),
        json={"now": _z(base)},
    )
    assert missing_definition.status_code == 409
    assert _article(env, article_id)["status"] == "draft"
    assert _article(env, article_id)["workflow_instance_id"] is None
    db = env.Session()
    try:
        assert db.query(WorkflowInstance).count() == 0
    finally:
        db.close()

    _register_workflow(env, "itsm_knowledge_review")
    submit_corr = "corr-knowledge-submit"
    submitted = _submit_knowledge(env, article_id, base + timedelta(seconds=10), submit_corr)
    assert submitted["status"] == "in_review"
    publish_instance_id = submitted["workflow_instance_id"]
    assert isinstance(publish_instance_id, int) and publish_instance_id > 0
    publish_instance = _instance(env, publish_instance_id)
    assert publish_instance.business_type == "knowledge_publish"
    assert publish_instance.business_id == str(article_id)
    assert publish_instance.status == "running"
    assert publish_instance.outcome == "pending"
    assert publish_instance.correlation_id == submit_corr
    assert _itsm_audits(env, action="KNOWLEDGE_SUBMIT_REVIEW", correlation=submit_corr)

    # workflow.instance.started is durable outbox traffic, but it must never publish.
    before_decision = _process(env, base + timedelta(seconds=30))
    assert before_decision.claimed == 0
    assert before_decision.processed == 0
    assert _article(env, article_id)["status"] == "in_review"
    db = env.Session()
    try:
        started = (
            db.query(DomainEventOutbox)
            .filter(DomainEventOutbox.event_type == "workflow.instance.started")
            .one()
        )
        assert started.status == "pending"
        assert db.query(DomainEventDelivery).count() == 0
        real_instance = db.get(WorkflowInstance, publish_instance_id)
        assert real_instance is not None
        fake_payload = {
            "workflow_instance_id": publish_instance_id,
            "business_type": "knowledge_publish",
            "business_id": str(article_id),
            "correlation_id": real_instance.correlation_id,
            "status": "approved",
            "outcome": "approved",
        }
        fake_event = SimpleNamespace(
            event_type="workflow.completed",
            event_version=1,
            aggregate_type="workflow_instance",
            aggregate_id=str(publish_instance_id),
            correlation_id=real_instance.correlation_id,
            payload_json=json.dumps(fake_payload),
        )
        # A forged "approved" claim is rejected because the local instance is still running.
        with pytest.raises(workflow_adapter.WorkflowEventVerificationError):
            workflow_adapter.handle_workflow_event(db, fake_event, now=_now_naive(base))
        db.rollback()
    finally:
        db.close()
    assert _article(env, article_id)["status"] == "in_review"

    approve_time = base + timedelta(minutes=1)
    _decide(env, publish_instance_id, "approve", approve_time, correlation="corr-knowledge-approve")
    decided = _instance(env, publish_instance_id)
    assert decided.status == "approved"
    assert decided.outcome == "approved"
    # Engine decision alone does not mutate ITSM; only the verified consumer may.
    assert _article(env, article_id)["status"] == "in_review"
    assert not _itsm_audits(env, action="KNOWLEDGE_PUBLISHED")

    completed_event = _terminal_event(env, publish_instance_id, "workflow.completed")
    payload = json.loads(completed_event.payload_json)
    assert payload["business_type"] == "knowledge_publish"
    assert payload["business_id"] == str(article_id)
    assert payload["outcome"] == "approved"
    assert payload["correlation_id"] == submit_corr
    # Actual engine semantics: envelope carries the approving action's correlation,
    # while payload/instance carry the start correlation.  Both are durable evidence.
    assert completed_event.correlation_id == "corr-knowledge-approve"
    db = env.Session()
    try:
        evidence = (
            db.query(WorkflowEvent)
            .filter(
                WorkflowEvent.instance_id == publish_instance_id,
                WorkflowEvent.event_type == "workflow.completed",
                WorkflowEvent.correlation_id == "corr-knowledge-approve",
            )
            .one()
        )
        assert evidence is not None
        decisions = db.query(WorkflowDecision).filter(WorkflowDecision.instance_id == publish_instance_id).all()
        assert len(decisions) == 1 and decisions[0].reviewer == "mvp_reviewer"
    finally:
        db.close()

    processed = _process(env, approve_time + timedelta(seconds=5))
    assert processed.processed == 1
    assert processed.claimed == 1
    assert processed.unknown == 0
    published = _article(env, article_id)
    assert published["status"] == "published"
    assert published["workflow_instance_id"] == publish_instance_id
    assert published["reviewer"] == "mvp_reviewer"
    assert published["published_at"] == _z(approve_time + timedelta(seconds=5))
    assert published["retired_at"] is None

    audits = _itsm_audits(env, action="KNOWLEDGE_PUBLISHED", correlation=submit_corr)
    assert len(audits) == 1
    assert f"instance_id={publish_instance_id}" in audits[0].detail
    db = env.Session()
    try:
        outbox = db.get(DomainEventOutbox, completed_event.id)
        assert outbox.status == "processed"
        deliveries = (
            db.query(DomainEventDelivery)
            .filter(
                DomainEventDelivery.consumer_name == workflow_adapter.CONSUMER_NAME,
                DomainEventDelivery.event_id == completed_event.event_id,
            )
            .all()
        )
        assert len(deliveries) == 1 and deliveries[0].status == "processed"
        started = db.query(DomainEventOutbox).filter(DomainEventOutbox.event_type == "workflow.instance.started").one()
        assert started.status == "pending"  # other event types were not stolen by this consumer
    finally:
        db.close()

    # Direct replay is a state-level no-op; another worker pass claims nothing.
    replay_result = _handle_direct(env, completed_event, approve_time + timedelta(seconds=10))
    assert replay_result["status"] == "ignored"
    assert replay_result["reason"] == "already_published"
    replay_process = _process(env, approve_time + timedelta(seconds=20))
    assert replay_process.claimed == 0
    assert len(_itsm_audits(env, action="KNOWLEDGE_PUBLISHED")) == 1

    # Retirement definition is also required; a missing one leaves published state intact.
    missing_retire = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/retire",
        headers=_with_corr(env.op, "corr-knowledge-retire-missing-def"),
        json={"reason": "内容过期", "now": _z(base + timedelta(minutes=5))},
    )
    assert missing_retire.status_code == 409
    still_published = _article(env, article_id)
    assert still_published["status"] == "published"
    assert still_published["workflow_instance_id"] == publish_instance_id
    assert still_published["retire_reason"] is None

    _register_workflow(env, "itsm_knowledge_retire")
    retire_corr = "corr-knowledge-retire"
    retire_time = base + timedelta(minutes=10)
    retire_requested = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/retire",
        headers=_with_corr(env.op, retire_corr),
        json={"reason": "内容过期，需退役", "now": _z(retire_time)},
    )
    assert retire_requested.status_code == 200, retire_requested.text
    retiring = retire_requested.json()["item"]
    assert retiring["status"] == "in_review"
    assert retiring["retire_reason"] == "内容过期，需退役"
    retire_instance_id = retiring["workflow_instance_id"]
    assert retire_instance_id != publish_instance_id
    retire_instance = _instance(env, retire_instance_id)
    assert retire_instance.business_type == "knowledge_retire"
    assert retire_instance.business_id == str(article_id)
    assert retire_instance.correlation_id == retire_corr
    assert _itsm_audits(env, action="KNOWLEDGE_RETIRE_REQUESTED", correlation=retire_corr)

    assert _process(env, retire_time + timedelta(seconds=10)).claimed == 0
    assert _article(env, article_id)["status"] == "in_review"
    retire_decision_time = base + timedelta(minutes=11)
    _decide(env, retire_instance_id, "approve", retire_decision_time, correlation="corr-knowledge-retire-approve")
    assert _article(env, article_id)["status"] == "in_review"
    processed_retire = _process(env, retire_decision_time + timedelta(seconds=5))
    assert processed_retire.processed == 1
    retired = _article(env, article_id)
    assert retired["status"] == "retired"
    assert retired["retire_reason"] == "内容过期，需退役"
    assert retired["retired_at"] == _z(retire_decision_time + timedelta(seconds=5))
    assert retired["reviewer"] == "mvp_reviewer"
    assert retired["workflow_instance_id"] == retire_instance_id
    assert len(_itsm_audits(env, action="KNOWLEDGE_RETIRED", correlation=retire_corr)) == 1

    retired_event = _terminal_event(env, retire_instance_id, "workflow.completed")
    retired_replay = _handle_direct(
        env, retired_event, retire_decision_time + timedelta(seconds=10)
    )
    assert retired_replay["reason"] == "already_retired"
    # The earlier publish event cannot act on the new retirement instance id.
    stale = _handle_direct(env, completed_event, retire_decision_time + timedelta(seconds=15))
    assert stale["status"] == "ignored"
    assert stale["reason"] == "stale_or_unbound_instance"
    assert len(_itsm_audits(env, action="KNOWLEDGE_PUBLISHED")) == 1
    assert len(_itsm_audits(env, action="KNOWLEDGE_RETIRED")) == 1

    again = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/retire",
        headers=env.op,
        json={"reason": "重复退役"},
    )
    assert again.status_code == 409
    assert _article(env, article_id)["status"] == "retired"


def test_known_error_publication_and_retirement_use_same_real_workflow_gate(env):
    base = utc_now()
    created = env.client.post(
        f"{API}/itsm/known-errors",
        headers=_with_corr(env.op, "corr-ke-create"),
        json={
            "title": "连接池等待的已知规避方案",
            "symptom": "高峰时段上游超时",
            "root_cause": "连接池配置不足",
            "workaround": "切换备用连接池",
        },
    )
    assert created.status_code == 201, created.text
    item = created.json()["item"]
    ke_id = item["id"]
    assert item["status"] == "draft"
    assert item["known_error_no"].startswith("KE-")

    _register_workflow(env, "itsm_known_error_review")
    submit_corr = "corr-ke-submit"
    submitted = env.client.post(
        f"{API}/itsm/known-errors/{ke_id}/submit-review",
        headers=_with_corr(env.op, submit_corr),
        json={"now": _z(base)},
    )
    assert submitted.status_code == 200, submitted.text
    instance_id = submitted.json()["item"]["workflow_instance_id"]
    assert submitted.json()["item"]["status"] == "in_review"
    workflow_instance = _instance(env, instance_id)
    assert workflow_instance.business_type == "known_error_publish"
    assert workflow_instance.business_id == str(ke_id)

    _decide(env, instance_id, "approve", base + timedelta(minutes=1), correlation="corr-ke-approve")
    processed = _process(env, base + timedelta(minutes=1, seconds=5))
    assert processed.processed == 1
    published = env.client.get(f"{API}/itsm/known-errors/{ke_id}", headers=env.viewer).json()["item"]
    assert published["status"] == "published"
    assert published["reviewed_by"] == "mvp_reviewer"
    assert published["published_at"] is not None
    assert _itsm_audits(env, action="KNOWN_ERROR_PUBLISHED", correlation=submit_corr)

    _register_workflow(env, "itsm_known_error_retire")
    retire_corr = "corr-ke-retire"
    retire_time = base + timedelta(minutes=5)
    retiring = env.client.post(
        f"{API}/itsm/known-errors/{ke_id}/retire",
        headers=_with_corr(env.op, retire_corr),
        json={"reason": "规避方案已不再适用", "now": _z(retire_time)},
    )
    assert retiring.status_code == 200, retiring.text
    retire_item = retiring.json()["item"]
    assert retire_item["status"] == "in_review"
    assert retire_item["retire_reason"] == "规避方案已不再适用"
    retire_instance_id = retire_item["workflow_instance_id"]
    assert _instance(env, retire_instance_id).business_type == "known_error_retire"
    _decide(env, retire_instance_id, "approve", base + timedelta(minutes=6), correlation="corr-ke-retire-approve")
    assert _process(env, base + timedelta(minutes=6, seconds=5)).processed == 1
    retired = env.client.get(f"{API}/itsm/known-errors/{ke_id}", headers=env.viewer).json()["item"]
    assert retired["status"] == "retired"
    assert retired["retired_at"] is not None
    assert retired["retire_reason"] == "规避方案已不再适用"
    assert _itsm_audits(env, action="KNOWN_ERROR_RETIRED", correlation=retire_corr)


def test_rejected_publication_returns_to_draft_and_cancelled_is_conservative(env):
    base = utc_now()
    _register_workflow(env, "itsm_knowledge_review")
    article = _create_knowledge(env)
    article_id = article["id"]
    first = _submit_knowledge(env, article_id, base, "corr-reject-submit-1")
    first_instance_id = first["workflow_instance_id"]
    rejected_at = base + timedelta(minutes=1)
    _decide(env, first_instance_id, "reject", rejected_at, correlation="corr-reject-decision", comment="内容不足")
    rejected_instance = _instance(env, first_instance_id)
    assert rejected_instance.status == "rejected"
    assert rejected_instance.outcome == "rejected"
    processed = _process(env, rejected_at + timedelta(seconds=5))
    assert processed.processed == 1
    after_reject = _article(env, article_id)
    assert after_reject["status"] == "draft"
    assert after_reject["workflow_instance_id"] == first_instance_id
    assert after_reject["published_at"] is None
    assert after_reject["retired_at"] is None
    audit = _itsm_audits(env, action="KNOWLEDGE_REVIEW_NOT_APPROVED", correlation="corr-reject-submit-1")
    assert len(audit) == 1
    assert "conservative_state=draft" in audit[0].detail
    rejected_event = _terminal_event(env, first_instance_id, "workflow.rejected")
    replay = _handle_direct(env, rejected_event, rejected_at + timedelta(seconds=10))
    assert replay["reason"] == "already_conservative_draft"
    assert len(_itsm_audits(env, action="KNOWLEDGE_REVIEW_NOT_APPROVED")) == 1

    second = _submit_knowledge(
        env, article_id, base + timedelta(minutes=2), "corr-reject-submit-2"
    )
    assert second["status"] == "in_review"
    second_instance_id = second["workflow_instance_id"]
    assert second_instance_id != first_instance_id
    assert _instance(env, second_instance_id).status == "running"

    # The engine exposes rejected/timed-out terminals; cancellation is part of the
    # adapter contract and is exercised by projecting the durable instance to cancelled.
    db = env.Session()
    try:
        row = db.get(WorkflowInstance, second_instance_id)
        assert row is not None
        row.status = "cancelled"
        row.outcome = "unknown"
        db.commit()
        db.refresh(row)
        payload = {
            "workflow_instance_id": second_instance_id,
            "business_type": row.business_type,
            "business_id": row.business_id,
            "status": "cancelled",
            "outcome": "unknown",
            "correlation_id": row.correlation_id,
        }
        cancelled_event = SimpleNamespace(
            event_type="workflow.cancelled",
            event_version=1,
            aggregate_type="workflow_instance",
            aggregate_id=str(second_instance_id),
            correlation_id=row.correlation_id,
            payload_json=json.dumps(payload),
        )
    finally:
        db.close()
    cancelled_result = _handle_direct(env, cancelled_event, base + timedelta(minutes=3))
    assert cancelled_result["status"] == "applied"
    assert cancelled_result["action"] == "conservative_draft"
    after_cancel = _article(env, article_id)
    assert after_cancel["status"] == "draft"
    assert after_cancel["published_at"] is None
    assert len(_itsm_audits(env, action="KNOWLEDGE_REVIEW_NOT_APPROVED", correlation="corr-reject-submit-2")) == 1
    # A second delivery is also harmless.
    replay_cancel = _handle_direct(env, cancelled_event, base + timedelta(minutes=4))
    assert replay_cancel["reason"] == "already_conservative_draft"
    assert len(_itsm_audits(env, action="KNOWLEDGE_REVIEW_NOT_APPROVED")) == 2


def test_rejected_retirement_stays_in_review_withdraws_intent_and_can_resubmit(env):
    base = utc_now()
    _register_workflow(env, "itsm_knowledge_review")
    _register_workflow(env, "itsm_knowledge_retire")
    article = _create_knowledge(env)
    article_id = article["id"]
    submitted = _submit_knowledge(env, article_id, base, "corr-retire-reject-publish-submit")
    publish_instance_id = submitted["workflow_instance_id"]
    _decide(
        env,
        publish_instance_id,
        "approve",
        base + timedelta(minutes=1),
        correlation="corr-retire-reject-publish-approve",
    )
    assert _process(env, base + timedelta(minutes=1, seconds=5)).processed == 1
    assert _article(env, article_id)["status"] == "published"

    first_retire_at = base + timedelta(minutes=5)
    first_retire = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/retire",
        headers=_with_corr(env.op, "corr-retire-first-request"),
        json={"reason": "第一轮退役申请", "now": _z(first_retire_at)},
    )
    assert first_retire.status_code == 200, first_retire.text
    first_retire_instance_id = first_retire.json()["item"]["workflow_instance_id"]
    rejected_time = first_retire_at + timedelta(minutes=1)
    _decide(env, first_retire_instance_id, "reject", rejected_time, correlation="corr-retire-first-reject")
    result = _process(env, rejected_time + timedelta(seconds=5))
    assert result.processed == 1
    conservative = _article(env, article_id)
    assert conservative["status"] == "in_review"
    assert conservative["retire_reason"] is None
    assert conservative["workflow_instance_id"] == first_retire_instance_id
    assert conservative["published_at"] is not None
    audit = _itsm_audits(env, action="KNOWLEDGE_RETIRE_NOT_APPROVED", correlation="corr-retire-first-request")
    assert len(audit) == 1
    assert "conservative_state=in_review" in audit[0].detail
    rejected_event = _terminal_event(env, first_retire_instance_id, "workflow.rejected")
    rejected_replay = _handle_direct(
        env, rejected_event, rejected_time + timedelta(seconds=10)
    )
    assert rejected_replay["reason"] == "already_conservative_in_review"
    assert len(_itsm_audits(env, action="KNOWLEDGE_RETIRE_NOT_APPROVED")) == 1

    second_retire = env.client.post(
        f"{API}/itsm/knowledge/{article_id}/retire",
        headers=_with_corr(env.op, "corr-retire-second-request"),
        json={"reason": "补充材料后再次申请退役", "now": _z(base + timedelta(minutes=10))},
    )
    assert second_retire.status_code == 200, second_retire.text
    second_item = second_retire.json()["item"]
    assert second_item["status"] == "in_review"
    assert second_item["retire_reason"] == "补充材料后再次申请退役"
    second_instance_id = second_item["workflow_instance_id"]
    assert second_instance_id != first_retire_instance_id
    _decide(
        env,
        second_instance_id,
        "approve",
        base + timedelta(minutes=11),
        correlation="corr-retire-second-approve",
    )
    assert _process(env, base + timedelta(minutes=11, seconds=5)).processed == 1
    retired = _article(env, article_id)
    assert retired["status"] == "retired"
    assert retired["retire_reason"] == "补充材料后再次申请退役"
    assert retired["workflow_instance_id"] == second_instance_id
    assert len(_itsm_audits(env, action="KNOWLEDGE_RETIRED")) == 1
