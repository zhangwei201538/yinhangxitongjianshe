"""D-88 versioned workflow engine: real SQLite, API, outbox and concurrency tests."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

import backend.domain_events.service as domain_events_service
import backend.workflow.service as workflow_service
from backend.core.correlation import install_correlation_middleware
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_user_token
from backend.domain_events.models import DomainEventOutbox
from backend.models.models import AuditLog, User
from backend.workflow import (
    WorkflowBadRequest,
    WorkflowConflict,
    WorkflowDecision,
    WorkflowDefinition,
    WorkflowDelegation,
    WorkflowEngineUnavailable,
    WorkflowEvent,
    WorkflowForbidden,
    WorkflowInstance,
    WorkflowInstanceStage,
    create_delegation,
    decide_stage,
    get_definition,
    get_instance_view,
    list_definitions,
    list_due_stages,
    register_definition,
    start_instance,
    sweep_due_stages,
)
from backend.workflow import (
    router as workflow_router,
)

BASE = datetime(2026, 12, 26, 10, 0, 0)
PASSWORD = "Workflow!2026"


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def workflow_client():
    app = FastAPI()
    install_correlation_middleware(app)
    app.include_router(workflow_router)
    with TestClient(app) as client:
        yield client


def _create_user(db, role: str, prefix: str) -> tuple[User, str, dict[str, str]]:
    username = f"{prefix}_{uuid.uuid4().hex[:8]}"
    user = User(
        username=username,
        full_name=f"WF {prefix}",
        email=f"{username}@bank.internal",
        password_hash=hash_password(PASSWORD),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = issue_user_token(user, sid=f"wf-{uuid.uuid4().hex[:10]}")
    return user, token, {"Authorization": f"Bearer {token}"}


def _key(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _register(
    db,
    admin: User,
    key: str,
    *,
    version: int = 1,
    stages: list[dict[str, Any]] | None = None,
    name: str = "Workflow Test",
    description: str = "",
) -> WorkflowDefinition:
    return register_definition(
        db,
        actor=admin,
        key=key,
        version=version,
        name=name,
        description=description,
        stages=stages
        or [
            {
                "stage_key": "approve",
                "name": "Approval",
                "approval_mode": "any",
                "required_roles": ["operator"],
                "due_minutes": 120,
                "escalation_target": "ops_manager",
            }
        ],
        correlation_id=f"def-{key}-{version}",
    )


def _events(db, instance_id: int, event_type: str | None = None) -> list[WorkflowEvent]:
    query = db.query(WorkflowEvent).filter(WorkflowEvent.instance_id == instance_id)
    if event_type is not None:
        query = query.filter(WorkflowEvent.event_type == event_type)
    return query.order_by(WorkflowEvent.id.asc()).all()


def _outbox(db, event_type: str | None = None) -> list[DomainEventOutbox]:
    query = db.query(DomainEventOutbox)
    if event_type is not None:
        query = query.filter(DomainEventOutbox.event_type == event_type)
    return query.order_by(DomainEventOutbox.id.asc()).all()


def test_definition_versions_are_immutable_and_start_expands_latest_active(db):
    admin, _, _ = _create_user(db, "admin", "wf_def_admin")
    operator, _, _ = _create_user(db, "operator", "wf_def_op")
    key = _key("review_flow")

    v1 = _register(
        db,
        admin,
        key,
        version=1,
        name="Review v1",
        stages=[
            {
                "stage_key": "single",
                "name": "Single review",
                "approval_mode": "any",
                "required_roles": ["operator"],
                "due_minutes": 15,
            }
        ],
    )
    v2 = _register(
        db,
        admin,
        key,
        version=2,
        name="Review v2",
        stages=[
            {
                "stage_key": "cab",
                "name": "CAB review",
                "approval_mode": "all",
                "required_roles": ["operator", "operator"],
                "required_count": 2,
                "due_minutes": 30,
                "escalation_target": "ops_manager",
            },
            {
                "stage_key": "publish",
                "name": "Director publish",
                "approval_mode": "any",
                "required_roles": ["admin"],
                "required_count": 9,
                "due_minutes": 60,
                "escalation_target": "ciso",
            },
        ],
    )
    assert [v1.version, v2.version] == [1, 2]

    # Same key/version is always a conflict, even with byte-identical content.
    for description in ("", "different content"):
        with pytest.raises(WorkflowConflict) as exc:
            _register(
                db,
                admin,
                key,
                version=2,
                name="Review v2 changed" if description else "Review v2",
                description=description,
                stages=[
                    {
                        "stage_key": "cab",
                        "name": "CAB review",
                        "approval_mode": "all",
                        "required_roles": ["operator"],
                        "required_count": 2,
                    }
                ],
            )
        assert exc.value.code == "definition_exists"
    db.expire_all()
    rows, total = list_definitions(db, key=key)
    assert total == 2
    assert [row.version for row in rows] == [2, 1]
    old = get_definition(db, key, 1)
    assert old.name == "Review v1"
    assert json.loads(old.stages_json)[0]["stage_key"] == "single"
    latest = get_definition(db, key)
    assert latest.id == v2.id
    assert json.loads(old.stages_json) != json.loads(latest.stages_json)

    started = start_instance(
        db,
        actor=operator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id=481,
        title="Publish KB-481",
        context={"ticket": "CHG-481", "nested": {"safe": True}},
        correlation_id="corr-start-latest",
        idempotency_key=f"idem-{uuid.uuid4().hex}",
        now=BASE,
    )
    assert started.definition_id == v2.id
    assert started.definition_version == 2
    assert started.status == "running"
    assert started.outcome == "pending"
    assert started.current_stage == "cab"
    assert started.business_id == "481"
    assert started.created_by == operator.username
    assert json.loads(started.context_json)["ticket"] == "CHG-481"

    stages = (
        db.query(WorkflowInstanceStage)
        .filter(WorkflowInstanceStage.instance_id == started.id)
        .order_by(WorkflowInstanceStage.position.asc())
        .all()
    )
    assert [(row.stage_key, row.status) for row in stages] == [("cab", "active"), ("publish", "pending")]
    assert stages[0].required_count == 2
    assert json.loads(stages[0].required_roles_json) == ["operator"]
    assert stages[0].due_at == BASE + timedelta(minutes=30)
    assert stages[1].required_count == 1  # any-mode is normalized to the first valid approval
    assert stages[1].due_at is None
    assert json.loads(stages[1].required_roles_json) == ["admin"]

    # A key with no active definition fails closed rather than running a retired/unknown flow.
    with pytest.raises(WorkflowConflict) as exc:
        start_instance(
            db,
            actor=operator,
            definition_key=_key("missing"),
            business_type="knowledge_publish",
            business_id="missing",
            now=BASE,
        )
    assert exc.value.code == "no_active_definition"


def test_all_mode_reject_and_any_mode_emit_correlated_atomic_state(db):
    admin, _, _ = _create_user(db, "admin", "wf_flow_admin")
    creator, _, _ = _create_user(db, "operator", "wf_flow_creator")
    reviewer_a, _, _ = _create_user(db, "operator", "wf_flow_a")
    reviewer_b, _, _ = _create_user(db, "operator", "wf_flow_b")
    outsider, _, _ = _create_user(db, "operator", "wf_flow_outsider")
    director, _, _ = _create_user(db, "admin", "wf_flow_director")
    key = _key("publish_all_any")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "cab",
                "name": "Two-person CAB",
                "approval_mode": "all",
                "required_roles": ["operator"],
                "required_count": 2,
                "due_minutes": 30,
                "escalation_target": "ops_manager",
            },
            {
                "stage_key": "publish",
                "name": "Director approval",
                "approval_mode": "any",
                "required_roles": ["admin"],
                "due_minutes": 45,
                "escalation_target": "ciso",
            },
        ],
    )
    instance = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id=9001,
        title="Publish KB-9001",
        correlation_id="corr-flow-start",
        now=BASE,
    )
    instance_id = instance.id
    decision_corr = "corr-flow-decisions"

    first = decide_stage(
        db,
        actor=reviewer_a,
        instance_id=instance_id,
        stage_key="cab",
        decision="approve",
        comment="TOP-SECRET-COMMENT",
        evidence={"digest": "sha256:evidence", "private_note": "TOP-SECRET-EVIDENCE"},
        correlation_id=decision_corr,
        now=BASE + timedelta(minutes=1),
    )
    assert first.reviewer == reviewer_a.username
    assert first.acted_as is None
    db.expire_all()
    cab = db.query(WorkflowInstanceStage).filter_by(instance_id=instance_id, stage_key="cab").one()
    current = db.get(WorkflowInstance, instance_id)
    assert cab.status == "active"
    assert cab.decided_count == 1
    assert current.status == "running"
    assert current.current_stage == "cab"

    # Duplicate reviewer decision is a conflict with no workflow/outbox side effects.
    decision_count = db.query(WorkflowDecision).filter_by(instance_id=instance_id).count()
    event_count = db.query(WorkflowEvent).filter_by(instance_id=instance_id).count()
    outbox_count = db.query(DomainEventOutbox).count()
    with pytest.raises(WorkflowConflict) as exc:
        decide_stage(
            db,
            actor=reviewer_a,
            instance_id=instance_id,
            stage_key="cab",
            decision="approve",
            now=BASE + timedelta(minutes=1, seconds=10),
        )
    assert exc.value.code == "duplicate_decision"
    db.expire_all()
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == decision_count
    assert db.query(WorkflowEvent).filter_by(instance_id=instance_id).count() == event_count
    assert db.query(DomainEventOutbox).count() == outbox_count
    cab = db.query(WorkflowInstanceStage).filter_by(instance_id=instance_id, stage_key="cab").one()
    assert cab.decided_count == 1

    # All-mode does not advance until the configured count is reached.
    second = decide_stage(
        db,
        actor=reviewer_b,
        instance_id=instance_id,
        stage_key="cab",
        decision="approve",
        correlation_id=decision_corr,
        now=BASE + timedelta(minutes=2),
    )
    assert second.reviewer == reviewer_b.username
    db.expire_all()
    stages = (
        db.query(WorkflowInstanceStage)
        .filter_by(instance_id=instance_id)
        .order_by(WorkflowInstanceStage.position.asc())
        .all()
    )
    assert [(row.stage_key, row.status, row.decided_count) for row in stages] == [
        ("cab", "approved", 2),
        ("publish", "active", 0),
    ]
    assert stages[1].due_at == BASE + timedelta(minutes=47)
    current = db.get(WorkflowInstance, instance_id)
    assert current.status == "running"
    assert current.outcome == "pending"
    assert current.current_stage == "publish"

    # An operator outside the admin role is denied and leaves no trace in workflow state.
    before_decisions = db.query(WorkflowDecision).filter_by(instance_id=instance_id).count()
    before_outbox = db.query(DomainEventOutbox).count()
    with pytest.raises(WorkflowForbidden) as exc:
        decide_stage(
            db,
            actor=outsider,
            instance_id=instance_id,
            stage_key="publish",
            decision="approve",
            now=BASE + timedelta(minutes=3),
        )
    assert exc.value.code == "stage_role_forbidden"
    db.expire_all()
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == before_decisions
    assert db.query(DomainEventOutbox).count() == before_outbox

    final = decide_stage(
        db,
        actor=director,
        instance_id=instance_id,
        stage_key="publish",
        decision="approve",
        comment="TOP-SECRET-FINAL-COMMENT",
        evidence={"digest": "sha256:final", "secret": "TOP-SECRET-FINAL-EVIDENCE"},
        correlation_id=decision_corr,
        now=BASE + timedelta(minutes=4),
    )
    assert final.decision == "approve"
    db.expire_all()
    view = get_instance_view(db, instance_id)
    assert view.instance.status == "approved"
    assert view.instance.outcome == "approved"
    assert view.instance.current_stage is None
    assert view.instance.completed_at == BASE + timedelta(minutes=4)
    assert [row.status for row in view.stages] == ["approved", "approved"]
    assert [row.reviewer for row in view.decisions] == [
        reviewer_a.username,
        reviewer_b.username,
        director.username,
    ]

    # Any-mode: a second approval attempt after completion is conflict/no-op.
    with pytest.raises(WorkflowConflict):
        decide_stage(
            db,
            actor=director,
            instance_id=instance_id,
            stage_key="publish",
            decision="approve",
            now=BASE + timedelta(minutes=5),
        )

    db.expire_all()
    events = _events(db, instance_id)
    assert [event.event_type for event in events] == [
        "workflow.instance.started",
        "workflow.decision.recorded",
        "workflow.stage.advanced",
        "workflow.completed",
    ]
    assert all(event.correlation_id in {"corr-flow-start", decision_corr} for event in events)
    assert all(event.correlation_id == decision_corr for event in events[1:])
    assert all("TOP-SECRET" not in event.payload_json for event in events)

    outbox = _outbox(db)
    types = [row.event_type for row in outbox]
    assert types == [
        "workflow.instance.started",
        "workflow.decision.recorded",
        "workflow.stage.advanced",
        "workflow.completed",
    ]
    completed = outbox[-1]
    assert completed.status == "pending"
    assert completed.event_version == 1
    assert completed.aggregate_type == "workflow_instance"
    assert completed.aggregate_id == str(instance_id)
    assert completed.correlation_id == decision_corr
    completed_payload = json.loads(completed.payload_json)
    assert completed_payload["workflow_instance_id"] == instance_id
    assert completed_payload["business_type"] == "knowledge_publish"
    assert completed_payload["business_id"] == "9001"
    assert completed_payload["definition_key"] == key
    assert completed_payload["status"] == "approved"
    assert completed_payload["outcome"] == "approved"
    assert completed_payload["current_stage"] is None
    assert completed_payload["reviewer"] == director.username
    assert completed_payload["decision_id"] == final.id
    assert len(completed_payload["evidence_digest"]) == 64
    assert "TOP-SECRET" not in completed.payload_json

    audits = (
        db.query(AuditLog)
        .filter(AuditLog.module == "WORKFLOW", AuditLog.correlation_id == decision_corr)
        .order_by(AuditLog.id.asc())
        .all()
    )
    assert [row.action for row in audits] == [
        "WORKFLOW_DECISION_RECORDED",
        "WORKFLOW_DECISION_RECORDED",
        "WORKFLOW_DECISION_RECORDED",
    ]
    assert all("TOP-SECRET" not in (row.detail or "") for row in audits)
    start_audit = (
        db.query(AuditLog)
        .filter(AuditLog.module == "WORKFLOW", AuditLog.correlation_id == "corr-flow-start")
        .one()
    )
    assert start_audit.action == "WORKFLOW_INSTANCE_STARTED"

    # Rejection is terminal, skips later stages, and emits only workflow.rejected.
    reject_key = _key("reject_flow")
    _register(
        db,
        admin,
        reject_key,
        stages=[
            {
                "stage_key": "first",
                "name": "First",
                "approval_mode": "all",
                "required_roles": ["operator"],
                "required_count": 2,
                "due_minutes": 30,
            },
            {"stage_key": "second", "name": "Second", "approval_mode": "any", "required_roles": ["admin"]},
        ],
    )
    rejected_instance = start_instance(
        db,
        actor=creator,
        definition_key=reject_key,
        business_type="knowledge_retire",
        business_id="RET-1",
        correlation_id="corr-reject-start",
        now=BASE,
    )
    reject_decision = decide_stage(
        db,
        actor=reviewer_a,
        instance_id=rejected_instance.id,
        stage_key="first",
        decision="reject",
        comment="missing evidence",
        correlation_id="corr-reject-decision",
        now=BASE + timedelta(minutes=1),
    )
    assert reject_decision.decision == "reject"
    db.expire_all()
    rejected_view = get_instance_view(db, rejected_instance.id)
    assert rejected_view.instance.status == "rejected"
    assert rejected_view.instance.outcome == "rejected"
    assert rejected_view.instance.current_stage is None
    assert rejected_view.instance.completed_at == BASE + timedelta(minutes=1)
    assert [row.status for row in rejected_view.stages] == ["rejected", "skipped"]
    reject_events = _events(db, rejected_instance.id, "workflow.rejected")
    assert len(reject_events) == 1
    assert [event.event_type for event in _events(db, rejected_instance.id)].count("workflow.completed") == 0
    rejected_outbox = _outbox(db, "workflow.rejected")
    assert len(rejected_outbox) == 1
    reject_payload = json.loads(rejected_outbox[0].payload_json)
    assert reject_payload["business_type"] == "knowledge_retire"
    assert reject_payload["outcome"] == "rejected"
    assert reject_payload["decision"] == "reject"
    with pytest.raises(WorkflowConflict):
        decide_stage(
            db,
            actor=reviewer_b,
            instance_id=rejected_instance.id,
            stage_key="first",
            decision="approve",
            now=BASE + timedelta(minutes=2),
        )
    assert db.query(WorkflowDecision).filter_by(instance_id=rejected_instance.id).count() == 1


def test_delegation_window_scope_role_cycle_and_acted_as(db):
    admin, _, _ = _create_user(db, "admin", "wf_dlg_admin")
    authority, _, _ = _create_user(db, "admin", "wf_dlg_authority")
    creator, _, _ = _create_user(db, "operator", "wf_dlg_creator")
    delegate, _, _ = _create_user(db, "operator", "wf_dlg_delegate")
    wrong_scope_delegate, _, _ = _create_user(db, "operator", "wf_dlg_scope")
    window_delegate, _, _ = _create_user(db, "operator", "wf_dlg_window")
    role_delegate, _, _ = _create_user(db, "operator", "wf_dlg_role")
    low_authority, _, _ = _create_user(db, "operator", "wf_dlg_low")
    late_delegate, _, _ = _create_user(db, "operator", "wf_dlg_late")
    key = _key("delegation_flow")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "approve",
                "name": "Admin approval",
                "approval_mode": "any",
                "required_roles": ["admin"],
                "due_minutes": 300,
            }
        ],
    )

    def new_instance(*, actor: User = creator, tag: str = "x") -> WorkflowInstance:
        return start_instance(
            db,
            actor=actor,
            definition_key=key,
            business_type="knowledge_publish",
            business_id=f"DLG-{tag}-{uuid.uuid4().hex[:6]}",
            correlation_id=f"corr-delegation-{tag}",
            now=BASE,
        )

    valid_instance = new_instance(tag="valid")
    other_scope = new_instance(tag="scope")
    before_window = new_instance(tag="window")
    wrong_role = new_instance(tag="role")
    creator_owned = new_instance(actor=authority, tag="creator")
    after_expiry = new_instance(tag="expired")

    # Self-delegation and delegation on behalf of another user without admin are rejected.
    with pytest.raises(WorkflowBadRequest) as exc:
        create_delegation(
            db,
            actor=authority,
            delegate=authority.username,
            starts_at=BASE - timedelta(minutes=5),
            ends_at=BASE + timedelta(hours=1),
            workflow_key=key,
            now=BASE,
        )
    assert exc.value.code == "self_delegation_forbidden"
    with pytest.raises(WorkflowForbidden) as exc:
        create_delegation(
            db,
            actor=delegate,
            delegator=authority.username,
            delegate=wrong_scope_delegate.username,
            starts_at=BASE - timedelta(minutes=5),
            ends_at=BASE + timedelta(hours=1),
            workflow_key=key,
            now=BASE,
        )
    assert exc.value.code == "delegation_forbidden"

    valid = create_delegation(
        db,
        actor=authority,
        delegate=delegate.username,
        starts_at=BASE - timedelta(minutes=5),
        ends_at=BASE + timedelta(hours=1),
        workflow_key=key,
        reason="annual leave",
        correlation_id="corr-delegation-create",
        now=BASE,
    )
    assert valid.delegator == authority.username
    assert valid.delegate == delegate.username
    assert valid.workflow_key == key
    assert valid.enabled is True

    decision = decide_stage(
        db,
        actor=delegate,
        instance_id=valid_instance.id,
        stage_key="approve",
        decision="approve",
        correlation_id="corr-delegated-decision",
        now=BASE + timedelta(minutes=10),
    )
    assert decision.reviewer == delegate.username
    assert decision.acted_as == authority.username
    db.expire_all()
    valid_done = db.get(WorkflowInstance, valid_instance.id)
    assert (valid_done.status, valid_done.outcome) == ("approved", "approved")
    delegated_outbox = _outbox(db, "workflow.completed")[-1]
    delegated_payload = json.loads(delegated_outbox.payload_json)
    assert delegated_payload["reviewer"] == delegate.username
    assert delegated_payload["acted_as"] == authority.username
    delegated_audit = (
        db.query(AuditLog)
        .filter(AuditLog.action == "WORKFLOW_DECISION_RECORDED", AuditLog.correlation_id == "corr-delegated-decision")
        .one()
    )
    assert json.loads(delegated_audit.detail)["acted_as"] == authority.username

    # Scope mismatch (wrong workflow_key) does not grant authority.
    create_delegation(
        db,
        actor=authority,
        delegate=wrong_scope_delegate.username,
        starts_at=BASE - timedelta(minutes=5),
        ends_at=BASE + timedelta(hours=1),
        workflow_key=_key("another_flow"),
        now=BASE,
    )
    with pytest.raises(WorkflowForbidden):
        decide_stage(
            db,
            actor=wrong_scope_delegate,
            instance_id=other_scope.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(minutes=10),
        )

    # Time window is half-open [starts_at, ends_at): before and after both deny.
    create_delegation(
        db,
        actor=authority,
        delegate=window_delegate.username,
        starts_at=BASE + timedelta(minutes=20),
        ends_at=BASE + timedelta(minutes=40),
        workflow_key=key,
        now=BASE,
    )
    with pytest.raises(WorkflowForbidden):
        decide_stage(
            db,
            actor=window_delegate,
            instance_id=before_window.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(minutes=19, seconds=59),
        )
    with pytest.raises(WorkflowForbidden):
        decide_stage(
            db,
            actor=window_delegate,
            instance_id=before_window.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(minutes=40),
        )

    # A delegator can only transfer authority they actually hold for the stage role.
    create_delegation(
        db,
        actor=low_authority,
        delegate=role_delegate.username,
        starts_at=BASE - timedelta(minutes=5),
        ends_at=BASE + timedelta(hours=1),
        workflow_key=key,
        now=BASE,
    )
    with pytest.raises(WorkflowForbidden) as exc:
        decide_stage(
            db,
            actor=role_delegate,
            instance_id=wrong_role.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(minutes=10),
        )
    assert exc.value.code == "stage_role_forbidden"

    # The instance creator cannot use a delegate to launder self-review.
    with pytest.raises(WorkflowForbidden) as exc:
        decide_stage(
            db,
            actor=delegate,
            instance_id=creator_owned.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(minutes=10),
        )
    assert exc.value.code == "stage_role_forbidden"
    assert db.query(WorkflowDecision).filter_by(instance_id=creator_owned.id).count() == 0

    # Once the window ends, the same delegate is denied on a still-running instance.
    create_delegation(
        db,
        actor=authority,
        delegate=late_delegate.username,
        starts_at=BASE - timedelta(minutes=5),
        ends_at=BASE + timedelta(hours=1),
        workflow_key=key,
        now=BASE,
    )
    with pytest.raises(WorkflowForbidden):
        decide_stage(
            db,
            actor=late_delegate,
            instance_id=after_expiry.id,
            stage_key="approve",
            decision="approve",
            now=BASE + timedelta(hours=2),
        )
    assert db.query(WorkflowDecision).filter_by(instance_id=after_expiry.id).count() == 0

    # Overlapping reverse delegation creates a cycle and is rejected; disabled drafts do not count.
    create_delegation(
        db,
        actor=low_authority,
        delegate=late_delegate.username,
        starts_at=BASE,
        ends_at=BASE + timedelta(hours=2),
        workflow_key=None,
        now=BASE,
    )
    with pytest.raises(WorkflowConflict) as exc:
        create_delegation(
            db,
            actor=late_delegate,
            delegate=low_authority.username,
            starts_at=BASE + timedelta(minutes=30),
            ends_at=BASE + timedelta(minutes=90),
            workflow_key=None,
            now=BASE,
        )
    assert exc.value.code == "circular_delegation_forbidden"
    disabled = create_delegation(
        db,
        actor=late_delegate,
        delegate=low_authority.username,
        starts_at=BASE + timedelta(minutes=30),
        ends_at=BASE + timedelta(minutes=90),
        workflow_key=None,
        enabled=False,
        now=BASE,
    )
    assert disabled.enabled is False
    assert db.query(WorkflowDelegation).filter_by(id=valid.id).count() == 1


def test_due_stage_sweep_is_atomic_unknown_and_emits_once(db, workflow_client):
    admin, _, _ = _create_user(db, "admin", "wf_due_admin")
    creator, _, creator_headers = _create_user(db, "operator", "wf_due_creator")
    reviewer, _, _ = _create_user(db, "operator", "wf_due_reviewer")
    key = _key("due_flow")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "overdue",
                "name": "Overdue review",
                "approval_mode": "all",
                "required_roles": ["operator"],
                "required_count": 2,
                "due_minutes": 10,
                "escalation_target": "ops_manager",
            },
            {"stage_key": "later", "name": "Later", "approval_mode": "any", "required_roles": ["admin"]},
        ],
    )
    instance = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="DUE-1",
        correlation_id="corr-due-start",
        now=BASE,
    )
    instance_id = instance.id
    assert list_due_stages(db, now=BASE + timedelta(minutes=9, seconds=59)) == []
    assert [row.id for row in list_due_stages(db, now=BASE + timedelta(minutes=10))]

    # At/after due_at a normal decision is conflict and does not emit a decision event.
    with pytest.raises(WorkflowConflict) as exc:
        decide_stage(
            db,
            actor=reviewer,
            instance_id=instance_id,
            stage_key="overdue",
            decision="approve",
            now=BASE + timedelta(minutes=10),
        )
    assert exc.value.code == "stage_overdue"
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == 0
    assert _outbox(db, "workflow.completed") == []

    swept = sweep_due_stages(
        db,
        now=BASE + timedelta(minutes=10),
        correlation_id="corr-due-sweep",
    )
    assert [row.id for row in swept] == [instance_id]
    db.expire_all()
    view = get_instance_view(db, instance_id)
    assert (view.instance.status, view.instance.outcome, view.instance.current_stage) == (
        "timed_out",
        "unknown",
        None,
    )
    assert view.instance.completed_at == BASE + timedelta(minutes=10)
    assert [row.status for row in view.stages] == ["timed_out", "skipped"]
    overdue = view.stages[0]
    assert overdue.escalated_at == BASE + timedelta(minutes=10)
    assert overdue.escalation_target == "ops_manager"
    assert overdue.completed_at == BASE + timedelta(minutes=10)

    timeout_events = _events(db, instance_id, "workflow.timed_out")
    assert len(timeout_events) == 1
    timeout_payload = json.loads(timeout_events[0].payload_json)
    assert timeout_payload["status"] == "timed_out"
    assert timeout_payload["outcome"] == "unknown"
    assert timeout_payload["escalation_target"] == "ops_manager"
    timeout_outbox = _outbox(db, "workflow.timed_out")
    assert len(timeout_outbox) == 1
    assert json.loads(timeout_outbox[0].payload_json)["outcome"] == "unknown"
    assert timeout_outbox[0].correlation_id == "corr-due-sweep"
    timeout_audit = (
        db.query(AuditLog)
        .filter(AuditLog.action == "WORKFLOW_STAGE_TIMED_OUT", AuditLog.correlation_id == "corr-due-sweep")
        .one()
    )
    assert json.loads(timeout_audit.detail)["escalation_target"] == "ops_manager"

    # Repeated scan returns no winner and never duplicates the event or audit.
    assert sweep_due_stages(db, now=BASE + timedelta(minutes=11), correlation_id="corr-due-sweep") == []
    assert list_due_stages(db, now=BASE + timedelta(minutes=11)) == []
    db.expire_all()
    assert len(_events(db, instance_id, "workflow.timed_out")) == 1
    assert len(_outbox(db, "workflow.timed_out")) == 1
    assert (
        db.query(AuditLog)
        .filter(AuditLog.action == "WORKFLOW_STAGE_TIMED_OUT", AuditLog.correlation_id == "corr-due-sweep")
        .count()
        == 1
    )

    # Timed-out / unknown is queryable through both the instance and list APIs.
    response = workflow_client.get(f"/workflow/instances/{instance_id}", headers=creator_headers)
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    assert item["status"] == "timed_out"
    assert item["outcome"] == "unknown"
    assert item["stages"][0]["escalation_target"] == "ops_manager"
    assert item["stages"][0]["escalated_at"].endswith("Z")
    listed = workflow_client.get(
        "/workflow/instances",
        params={"status": "timed_out", "outcome": "unknown"},
        headers=creator_headers,
    )
    assert listed.status_code == 200, listed.text
    assert instance_id in [row["id"] for row in listed.json()["items"]]


def test_two_threads_race_same_any_stage_only_one_effective_completion(db):
    admin, _, _ = _create_user(db, "admin", "wf_race_admin")
    creator, _, _ = _create_user(db, "operator", "wf_race_creator")
    reviewer_a, _, _ = _create_user(db, "operator", "wf_race_a")
    reviewer_b, _, _ = _create_user(db, "operator", "wf_race_b")
    key = _key("race_flow")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "approve",
                "name": "Race approval",
                "approval_mode": "any",
                "required_roles": ["operator"],
                "due_minutes": 60,
            }
        ],
    )
    instance = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="RACE-1",
        correlation_id="corr-race-start",
        now=BASE,
    )
    instance_id = instance.id
    reviewer_a_name = reviewer_a.username
    reviewer_b_name = reviewer_b.username
    db.close()  # this fixture session must not hold a snapshot while workers race

    barrier = threading.Barrier(2)
    outcomes: list[dict[str, Any]] = []
    outcomes_lock = threading.Lock()

    def worker(reviewer_name: str) -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            try:
                row = decide_stage(
                    session,
                    actor=reviewer_name,
                    instance_id=instance_id,
                    stage_key="approve",
                    decision="approve",
                    correlation_id="corr-race-decision",
                    now=BASE + timedelta(minutes=1),
                )
                result: dict[str, Any] = {"ok": True, "decision_id": row.id, "reviewer": reviewer_name}
            except Exception as exc:  # collected and asserted below
                result = {
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "code": getattr(exc, "code", None),
                    "detail": str(exc),
                    "reviewer": reviewer_name,
                }
            with outcomes_lock:
                outcomes.append(result)
        finally:
            session.close()

    threads = [
        threading.Thread(target=worker, args=(reviewer_a_name,)),
        threading.Thread(target=worker, args=(reviewer_b_name,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads)
    assert len(outcomes) == 2
    winners = [item for item in outcomes if item["ok"]]
    losers = [item for item in outcomes if not item["ok"]]
    assert len(winners) == 1, outcomes
    assert len(losers) == 1, outcomes
    assert losers[0]["error_type"] == "WorkflowConflict", outcomes
    assert losers[0]["code"] in {"decision_race_lost", "duplicate_decision", "instance_race_lost"}, outcomes

    check = SessionLocal()
    try:
        decisions = check.query(WorkflowDecision).filter_by(instance_id=instance_id).all()
        assert len(decisions) == 1
        assert decisions[0].id == winners[0]["decision_id"]
        assert decisions[0].reviewer == winners[0]["reviewer"]
        final = check.get(WorkflowInstance, instance_id)
        assert (final.status, final.outcome, final.current_stage) == ("approved", "approved", None)
        stage = check.query(WorkflowInstanceStage).filter_by(instance_id=instance_id, stage_key="approve").one()
        assert (stage.status, stage.decided_count) == ("approved", 1)
        completed_events = (
            check.query(WorkflowEvent)
            .filter_by(instance_id=instance_id, event_type="workflow.completed")
            .all()
        )
        assert len(completed_events) == 1
        completed_outbox = (
            check.query(DomainEventOutbox)
            .filter_by(event_type="workflow.completed", aggregate_id=str(instance_id))
            .all()
        )
        assert len(completed_outbox) == 1
        payload = json.loads(completed_outbox[0].payload_json)
        assert payload["reviewer"] == winners[0]["reviewer"]
        assert payload["decision_id"] == winners[0]["decision_id"]
        recorded = (
            check.query(AuditLog)
            .filter(
                AuditLog.module == "WORKFLOW",
                AuditLog.action == "WORKFLOW_DECISION_RECORDED",
                AuditLog.correlation_id == "corr-race-decision",
            )
            .all()
        )
        assert len(recorded) == 1
        denied = (
            check.query(AuditLog)
            .filter(
                AuditLog.module == "WORKFLOW",
                AuditLog.action == "WORKFLOW_DECISION_DENIED",
                AuditLog.correlation_id == "corr-race-decision",
            )
            .all()
        )
        assert len(denied) == 1
        assert [row.event_type for row in check.query(WorkflowEvent).filter_by(instance_id=instance_id)] == [
            "workflow.instance.started",
            "workflow.completed",
        ]
    finally:
        check.close()


def test_two_threads_sweep_same_due_stage_emit_once(db):
    admin, _, _ = _create_user(db, "admin", "wf_sweep_race_admin")
    creator, _, _ = _create_user(db, "operator", "wf_sweep_race_creator")
    key = _key("sweep_race_flow")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "approve",
                "name": "Due race",
                "approval_mode": "all",
                "required_roles": ["operator"],
                "required_count": 2,
                "due_minutes": 10,
                "escalation_target": "ops_manager",
            }
        ],
    )
    instance = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="SWEEP-RACE",
        correlation_id="corr-sweep-race-start",
        now=BASE,
    )
    instance_id = instance.id
    db.close()

    barrier = threading.Barrier(2)
    outcomes: list[dict[str, Any]] = []
    outcomes_lock = threading.Lock()

    def sweep_worker() -> None:
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            try:
                swept_ids = [
                    row.id
                    for row in sweep_due_stages(
                        session,
                        now=BASE + timedelta(minutes=10),
                        correlation_id="corr-sweep-race",
                    )
                ]
                result: dict[str, Any] = {"ok": True, "ids": swept_ids}
            except Exception as exc:  # collected and asserted below
                result = {
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "code": getattr(exc, "code", None),
                    "detail": str(exc),
                }
            with outcomes_lock:
                outcomes.append(result)
        finally:
            session.close()

    threads = [threading.Thread(target=sweep_worker), threading.Thread(target=sweep_worker)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads)
    assert len(outcomes) == 2
    assert all(item["ok"] for item in outcomes), outcomes
    assert sorted(len(item["ids"]) for item in outcomes) == [0, 1]
    assert [row_id for item in outcomes for row_id in item["ids"]] == [instance_id]

    check = SessionLocal()
    try:
        final = check.get(WorkflowInstance, instance_id)
        assert (final.status, final.outcome) == ("timed_out", "unknown")
        stage = check.query(WorkflowInstanceStage).filter_by(instance_id=instance_id).one()
        assert (stage.status, stage.escalation_target) == ("timed_out", "ops_manager")
        assert (
            check.query(WorkflowEvent)
            .filter_by(instance_id=instance_id, event_type="workflow.timed_out")
            .count()
            == 1
        )
        assert (
            check.query(DomainEventOutbox)
            .filter_by(event_type="workflow.timed_out", aggregate_id=str(instance_id))
            .count()
            == 1
        )
        assert (
            check.query(AuditLog)
            .filter_by(action="WORKFLOW_STAGE_TIMED_OUT", correlation_id="corr-sweep-race")
            .count()
            == 1
        )
    finally:
        check.close()


def test_api_permissions_strict_dto_replay_and_read_only_routes(db, workflow_client):
    assert workflow_router.prefix == "/workflow"
    admin, _, admin_headers = _create_user(db, "admin", "wf_api_admin")
    operator, _, operator_headers = _create_user(db, "operator", "wf_api_op")
    reviewer, _, reviewer_headers = _create_user(db, "operator", "wf_api_reviewer")
    _, _, viewer_headers = _create_user(db, "viewer", "wf_api_viewer")
    key = _key("api_flow")
    definition_body = {
        "key": key,
        "version": 1,
        "name": "API Workflow",
        "description": "strict DTO flow",
        "stages": [
            {
                "stage_key": "approve",
                "name": "Operator review",
                "approval_mode": "all",
                "required_roles": ["operator"],
                "required_count": 1,
                "due_minutes": 60,
                "escalation_target": "ops_manager",
            }
        ],
    }

    assert workflow_client.get("/workflow/definitions").status_code == 401
    assert workflow_client.get("/workflow/definitions", headers=viewer_headers).status_code == 200
    assert (
        workflow_client.post("/workflow/definitions", json=definition_body, headers=operator_headers).status_code
        == 403
    )
    assert (
        workflow_client.post("/workflow/definitions", json=definition_body, headers=viewer_headers).status_code
        == 403
    )

    # Strict DTO: numeric strings and unknown fields are rejected, not coerced.
    bad_version = dict(definition_body, key=_key("bad_version"), version="1")
    assert workflow_client.post("/workflow/definitions", json=bad_version, headers=admin_headers).status_code == 422
    extra_stage = dict(definition_body, key=_key("bad_extra"))
    extra_stage["stages"] = [dict(definition_body["stages"][0], hidden=True)]
    assert workflow_client.post("/workflow/definitions", json=extra_stage, headers=admin_headers).status_code == 422

    created = workflow_client.post(
        "/workflow/definitions",
        json=definition_body,
        headers={**admin_headers, "X-Correlation-ID": "api-corr-definition"},
    )
    assert created.status_code == 201, created.text
    definition_item = created.json()["item"]
    assert definition_item["key"] == key
    assert definition_item["status"] == "active"
    assert definition_item["created_at"].endswith("Z")
    assert definition_item["stages"][0]["stage_key"] == "approve"
    assert definition_item["stages"][0]["required_count"] == 1
    assert "password_hash" not in json.dumps(definition_item)

    duplicate_definition = workflow_client.post(
        "/workflow/definitions",
        json=dict(definition_body, description="changed"),
        headers=admin_headers,
    )
    assert duplicate_definition.status_code == 409
    assert duplicate_definition.headers.get("X-Workflow-Error-Code") == "definition_exists"

    idem = f"api-idem-{uuid.uuid4().hex}"
    start_body = {
        "definition_key": key,
        "business_type": "knowledge_publish",
        "business_id": 501,
        "title": "API KB-501",
        "context": {"ticket": "CHG-501"},
    }
    started = workflow_client.post(
        "/workflow/instances",
        json=start_body,
        headers={
            **operator_headers,
            "Idempotency-Key": idem,
            "X-Correlation-ID": "api-corr-start",
        },
    )
    assert started.status_code == 201, started.text
    instance_item = started.json()["item"]
    instance_id = instance_item["id"]
    assert instance_item["definition_version"] == 1
    assert instance_item["status"] == "running"
    assert instance_item["current_stage"] == "approve"
    assert instance_item["stages"][0]["due_at"].endswith("Z")
    assert instance_item["stages"][0]["status"] == "active"
    assert "password_hash" not in json.dumps(instance_item)

    # Same idempotency key + same request returns the same instance and creates no event.
    replay = workflow_client.post(
        "/workflow/instances",
        json=start_body,
        headers={**operator_headers, "Idempotency-Key": idem},
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["item"]["id"] == instance_id
    assert len(_outbox(db, "workflow.instance.started")) == 1
    reused = workflow_client.post(
        "/workflow/instances",
        json=dict(start_body, business_id=999),
        headers={**operator_headers, "Idempotency-Key": idem},
    )
    assert reused.status_code == 409
    assert reused.headers.get("X-Workflow-Error-Code") == "idempotency_key_reused"
    cross_user_replay = workflow_client.post(
        "/workflow/instances",
        json=start_body,
        headers={**reviewer_headers, "Idempotency-Key": idem},
    )
    assert cross_user_replay.status_code == 409
    assert cross_user_replay.headers.get("X-Workflow-Error-Code") == "idempotency_key_reused"

    # read login, write operator+, definitions admin, viewer globally read-only
    assert workflow_client.get(f"/workflow/instances/{instance_id}", headers=viewer_headers).status_code == 200
    assert workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "approve"},
        headers={**viewer_headers, "X-Correlation-ID": "api-corr-one"},
    ).status_code == 403
    self_review = workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "approve"},
        headers={**operator_headers, "X-Correlation-ID": "api-corr-self"},
    )
    assert self_review.status_code == 403, self_review.text
    assert self_review.headers.get("X-Workflow-Error-Code") == "self_review_forbidden"

    # Decision body strictly allows only decision/comment/evidence.
    extra_decision = workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "approve", "reviewer": reviewer.username},
        headers=reviewer_headers,
    )
    assert extra_decision.status_code == 422
    bad_decision = workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "APPROVE", "evidence": []},
        headers=reviewer_headers,
    )
    assert bad_decision.status_code == 422

    decided = workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "approve", "comment": "ok", "evidence": {"ticket": "CHG-501"}},
        headers={**reviewer_headers, "X-Correlation-ID": "api-corr-decision"},
    )
    assert decided.status_code == 201, decided.text
    decided_body = decided.json()
    assert decided_body["item"]["decision"] == "approve"
    assert decided_body["item"]["reviewer"] == reviewer.username
    assert decided_body["item"]["acted_as"] is None
    assert decided_body["item"]["evidence"] == {"ticket": "CHG-501"}
    assert decided_body["instance"]["status"] == "approved"
    assert decided_body["instance"]["outcome"] == "approved"
    assert decided_body["instance"]["completed_at"].endswith("Z")
    assert [event["event_type"] for event in decided_body["instance"]["events"]] == [
        "workflow.instance.started",
        "workflow.completed",
    ]

    duplicate_decision = workflow_client.post(
        f"/workflow/instances/{instance_id}/stages/approve/decisions",
        json={"decision": "approve"},
        headers={**reviewer_headers, "X-Correlation-ID": "api-corr-duplicate"},
    )
    assert duplicate_decision.status_code == 409
    assert duplicate_decision.headers.get("X-Workflow-Error-Code") == "duplicate_decision"

    db.expire_all()
    started_outbox = _outbox(db, "workflow.instance.started")
    assert len(started_outbox) == 1
    assert started_outbox[0].correlation_id == "api-corr-start"
    completed_outbox = _outbox(db, "workflow.completed")
    assert len(completed_outbox) == 1
    assert completed_outbox[0].correlation_id == "api-corr-decision"
    assert (
        db.query(AuditLog)
        .filter(AuditLog.module == "WORKFLOW", AuditLog.correlation_id == "api-corr-decision")
        .filter(AuditLog.action == "WORKFLOW_DECISION_RECORDED")
        .count()
        == 1
    )
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == 1

    detail = workflow_client.get(f"/workflow/instances/{instance_id}", headers=viewer_headers)
    assert detail.status_code == 200
    assert detail.json()["item"]["status"] == "approved"
    listed = workflow_client.get("/workflow/instances", params={"outcome": "approved"}, headers=viewer_headers)
    assert listed.status_code == 200
    assert instance_id in [row["id"] for row in listed.json()["items"]]

    # Version history is exposed read-only: no PUT/PATCH/DELETE route exists.
    for method in ("put", "patch", "delete"):
        response = getattr(workflow_client, method)(
            f"/workflow/definitions/{key}", params={"version": 1}, headers=admin_headers
        )
        assert response.status_code == 405, (method, response.text)
    old = workflow_client.get(f"/workflow/definitions/{key}", params={"version": 1}, headers=viewer_headers)
    assert old.status_code == 200
    assert old.json()["item"]["name"] == "API Workflow"

    # Instance-scoped delegation endpoint fixes workflow_key to that instance's definition.
    second = workflow_client.post(
        "/workflow/instances",
        json=dict(start_body, business_id=777),
        headers=operator_headers,
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["item"]["id"]
    now = datetime.now(UTC)
    delegation_response = workflow_client.post(
        f"/workflow/instances/{second_id}/delegate",
        json={
            "delegate": reviewer.username,
            "starts_at": (now - timedelta(minutes=1)).isoformat(),
            "ends_at": (now + timedelta(hours=1)).isoformat(),
            "reason": "shift handover",
        },
        headers=admin_headers,
    )
    assert delegation_response.status_code == 201, delegation_response.text
    delegation_item = delegation_response.json()["item"]
    assert delegation_item["delegator"] == admin.username
    assert delegation_item["delegate"] == reviewer.username
    assert delegation_item["workflow_key"] == key
    delegation_list = workflow_client.get(
        "/workflow/delegations",
        params={"delegator": admin.username, "active_only": True},
        headers=viewer_headers,
    )
    assert delegation_list.status_code == 200
    assert delegation_item["id"] in [row["id"] for row in delegation_list.json()["items"]]


def test_outbox_audit_failures_fail_closed_and_retry_is_exactly_once(db, monkeypatch):
    admin, _, _ = _create_user(db, "admin", "wf_fail_admin")
    creator, _, _ = _create_user(db, "operator", "wf_fail_creator")
    reviewer, _, _ = _create_user(db, "operator", "wf_fail_reviewer")
    key = _key("fail_closed_flow")
    _register(
        db,
        admin,
        key,
        stages=[
            {
                "stage_key": "approve",
                "name": "Atomic approval",
                "approval_mode": "any",
                "required_roles": ["operator"],
                "due_minutes": 60,
            }
        ],
    )
    idem = f"fail-idem-{uuid.uuid4().hex}"

    def boom(*_args, **_kwargs):
        raise RuntimeError("injected dependency outage")

    # 1) Outbox unavailable during start: instance, stages, event, outbox and audit all roll back.
    with monkeypatch.context() as patch:
        patch.setattr(domain_events_service, "enqueue_domain_event", boom)
        with pytest.raises(WorkflowEngineUnavailable):
            start_instance(
                db,
                actor=creator,
                definition_key=key,
                business_type="knowledge_publish",
                business_id="FAIL-1",
                correlation_id="corr-fail-start-outbox",
                idempotency_key=idem,
                now=BASE,
            )
    db.expire_all()
    assert db.query(WorkflowInstance).filter_by(idempotency_key=idem).count() == 0
    assert db.query(WorkflowInstanceStage).count() == 0
    assert db.query(WorkflowEvent).count() == 0
    assert db.query(DomainEventOutbox).count() == 0
    assert db.query(AuditLog).filter_by(action="WORKFLOW_INSTANCE_STARTED").count() == 0

    # 2) Audit unavailable during start rolls back the already-enqueued outbox too.
    with monkeypatch.context() as patch:
        patch.setattr(workflow_service, "record_audit", boom)
        with pytest.raises(WorkflowEngineUnavailable):
            start_instance(
                db,
                actor=creator,
                definition_key=key,
                business_type="knowledge_publish",
                business_id="FAIL-1",
                correlation_id="corr-fail-start-audit",
                idempotency_key=idem,
                now=BASE,
            )
    db.expire_all()
    assert db.query(WorkflowInstance).filter_by(idempotency_key=idem).count() == 0
    assert db.query(WorkflowInstanceStage).count() == 0
    assert db.query(WorkflowEvent).count() == 0
    assert db.query(DomainEventOutbox).count() == 0
    assert db.query(AuditLog).filter_by(action="WORKFLOW_INSTANCE_STARTED").count() == 0

    # 3) Retry after recovery succeeds exactly once with the same idempotency key.
    instance = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="FAIL-1",
        correlation_id="corr-recover-start",
        idempotency_key=idem,
        now=BASE,
    )
    instance_id = instance.id
    assert instance.status == "running"
    assert db.query(WorkflowEvent).filter_by(instance_id=instance_id).count() == 1
    assert len(_outbox(db)) == 1

    # 4) Outbox unavailable during decision: stage claim, decision row and event all roll back.
    with monkeypatch.context() as patch:
        patch.setattr(domain_events_service, "enqueue_domain_event", boom)
        with pytest.raises(WorkflowEngineUnavailable):
            decide_stage(
                db,
                actor=reviewer,
                instance_id=instance_id,
                stage_key="approve",
                decision="approve",
                correlation_id="corr-fail-decision-outbox",
                now=BASE + timedelta(minutes=1),
            )
    db.expire_all()
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == 0
    stage = db.query(WorkflowInstanceStage).filter_by(instance_id=instance_id, stage_key="approve").one()
    assert (stage.status, stage.decided_count, stage.completed_at) == ("active", 0, None)
    current = db.get(WorkflowInstance, instance_id)
    assert (current.status, current.outcome, current.current_stage) == ("running", "pending", "approve")
    assert db.query(WorkflowEvent).filter_by(instance_id=instance_id).count() == 1
    assert len(_outbox(db)) == 1
    assert db.query(AuditLog).filter_by(action="WORKFLOW_DECISION_RECORDED").count() == 0

    # 5) Audit unavailable during decision rolls back stage, decision, event and outbox.
    with monkeypatch.context() as patch:
        patch.setattr(workflow_service, "record_audit", boom)
        with pytest.raises(WorkflowEngineUnavailable):
            decide_stage(
                db,
                actor=reviewer,
                instance_id=instance_id,
                stage_key="approve",
                decision="approve",
                correlation_id="corr-fail-decision-audit",
                now=BASE + timedelta(minutes=1),
            )
    db.expire_all()
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == 0
    stage = db.query(WorkflowInstanceStage).filter_by(instance_id=instance_id, stage_key="approve").one()
    assert (stage.status, stage.decided_count) == ("active", 0)
    assert db.get(WorkflowInstance, instance_id).status == "running"
    assert len(_events(db, instance_id)) == 1
    assert len(_outbox(db)) == 1
    assert db.query(AuditLog).filter_by(action="WORKFLOW_DECISION_RECORDED").count() == 0

    # 6) Recovery retry commits exactly one decision and one completion side effect.
    decision = decide_stage(
        db,
        actor=reviewer,
        instance_id=instance_id,
        stage_key="approve",
        decision="approve",
        correlation_id="corr-recover-decision",
        now=BASE + timedelta(minutes=2),
    )
    db.expire_all()
    assert db.query(WorkflowDecision).filter_by(instance_id=instance_id).count() == 1
    assert db.query(WorkflowDecision).filter_by(id=decision.id).one().decision == "approve"
    final = db.get(WorkflowInstance, instance_id)
    assert (final.status, final.outcome) == ("approved", "approved")
    assert len(_outbox(db, "workflow.completed")) == 1
    assert len(_events(db, instance_id, "workflow.completed")) == 1
    assert db.query(AuditLog).filter_by(action="WORKFLOW_DECISION_RECORDED").count() == 1


def test_start_instance_commit_false_joins_caller_transaction(db):
    admin, _, _ = _create_user(db, "admin", "wf_join_admin")
    creator, _, _ = _create_user(db, "operator", "wf_join_creator")
    key = _key("join_flow")
    _register(db, admin, key)
    original_name = creator.full_name
    rollback_idem = f"join-rollback-{uuid.uuid4().hex}"
    rollback_corr = f"corr-join-{uuid.uuid4().hex}"

    staged = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="JOIN-ROLLBACK",
        correlation_id=rollback_corr,
        idempotency_key=rollback_idem,
        now=BASE,
        commit=False,
    )
    assert staged.id is not None
    assert db.query(WorkflowInstance).filter_by(id=staged.id).count() == 1
    creator.full_name = "must-roll-back-with-workflow"
    db.flush()
    db.rollback()
    db.expire_all()
    assert db.query(WorkflowInstance).filter_by(idempotency_key=rollback_idem).count() == 0
    assert db.query(WorkflowInstanceStage).filter_by(instance_id=staged.id).count() == 0
    assert db.query(WorkflowEvent).filter_by(correlation_id=rollback_corr).count() == 0
    assert db.query(DomainEventOutbox).filter_by(correlation_id=rollback_corr).count() == 0
    assert db.query(AuditLog).filter_by(correlation_id=rollback_corr).count() == 0
    assert db.get(User, creator.id).full_name == original_name

    commit_idem = f"join-commit-{uuid.uuid4().hex}"
    commit_corr = f"corr-join-{uuid.uuid4().hex}"
    committed = start_instance(
        db,
        actor=creator,
        definition_key=key,
        business_type="knowledge_publish",
        business_id="JOIN-COMMIT",
        correlation_id=commit_corr,
        idempotency_key=commit_idem,
        now=BASE,
        commit=False,
    )
    creator_row = db.get(User, creator.id)
    assert creator_row is not None
    creator_row.full_name = "committed-with-workflow"
    db.commit()
    db.expire_all()
    assert db.query(WorkflowInstance).filter_by(id=committed.id, idempotency_key=commit_idem).count() == 1
    assert db.query(WorkflowEvent).filter_by(correlation_id=commit_corr).count() == 1
    assert db.query(DomainEventOutbox).filter_by(correlation_id=commit_corr).count() == 1
    assert db.query(AuditLog).filter_by(correlation_id=commit_corr).count() == 1
    assert db.get(User, creator.id).full_name == "committed-with-workflow"


def test_workflow_orm_metadata_matches_contract_and_compiles_portable_ddl():
    expected_columns = {
        "workflow_definitions": {
            "id", "key", "version", "name", "description", "stages_json", "status", "created_by", "created_at"
        },
        "workflow_instances": {
            "id", "instance_no", "definition_id", "definition_key", "definition_version", "business_type",
            "business_id", "title", "status", "outcome", "current_stage", "context_json", "correlation_id",
            "idempotency_key", "created_by", "created_at", "updated_at", "completed_at",
        },
        "workflow_instance_stages": {
            "id", "instance_id", "stage_key", "name", "position", "approval_mode", "required_roles_json",
            "status", "required_count", "decided_count", "due_at", "escalated_at", "escalation_target",
            "completed_at", "created_at", "updated_at",
        },
        "workflow_decisions": {
            "id", "instance_id", "stage_id", "reviewer", "acted_as", "decision", "comment", "evidence_json",
            "correlation_id", "idempotency_key", "created_at",
        },
        "workflow_delegations": {
            "id", "delegator", "delegate", "workflow_key", "starts_at", "ends_at", "enabled", "reason",
            "created_by", "created_at", "updated_at",
        },
        "workflow_events": {
            "id", "instance_id", "stage_id", "event_type", "payload_json", "correlation_id", "created_at",
        },
    }
    for table_name, columns in expected_columns.items():
        table = WorkflowDefinition.metadata.tables[table_name]
        assert set(table.columns.keys()) == columns
        index_names = [index.name for index in table.indexes]
        assert len(index_names) == len(set(index_names))
        for dialect in (sqlite.dialect(), postgresql.dialect()):
            ddl = str(CreateTable(table).compile(dialect=dialect))
            assert f"CREATE TABLE {table_name}" in ddl
            assert "AUTOINCREMENT" not in ddl.upper()
