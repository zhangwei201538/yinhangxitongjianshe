"""D-80 query-count and large-graph regressions on isolated SQLite databases."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import pytest
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.core.database import Base
from backend.core.time_utils import utc_now
from backend.models.bank_platform import Application
from backend.models.infra_ops import CmdbDependency
from backend.models.models import AlertEvent, User
from backend.models.obs_collab import (
    ObsAlertEscalationEvent,
    ObsAlertEscalationPolicy,
    ObsIncident,
    ObsIncidentResponder,
)
from backend.obs_collab.escalation import evaluate_alert_escalations
from backend.service_portal.models import ServiceCatalogProgressNode, ServiceCatalogRequest
from backend.service_portal.router import list_service_requests
from backend.services.cmdb_topology import query_impact


@contextmanager
def _capture_sql(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _selects(statements: list[str]) -> list[str]:
    return [statement for statement in statements if statement.upper().startswith("SELECT")]


def _escalation_key_lookups(statements: list[str]) -> list[str]:
    """Count business-key lookups, excluding the existing per-row PK refresh."""
    lookups = []
    for statement in _selects(statements):
        if "FROM obs_alert_escalation_events" not in statement or " WHERE " not in statement:
            continue
        where = statement.split(" WHERE ", 1)[1]
        if "obs_alert_escalation_events.policy_id" in where:
            lookups.append(statement)
    return lookups


@pytest.fixture
def isolated_db(tmp_path) -> Iterator[tuple[Engine, Session]]:
    engine = create_engine(f"sqlite:///{(tmp_path / 'round7_performance.db').as_posix()}")
    with engine.connect() as connection:
        # Keep large insertmany temporaries inside the SQLite connection; the
        # Windows sandbox may deny SQLite's own on-disk temporary files.
        connection.exec_driver_sql("PRAGMA temp_store=MEMORY")
    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, expire_on_commit=False)
    db = session_local()
    try:
        yield engine, db
    finally:
        db.close()
        engine.dispose()


def test_service_request_list_progress_prefetch_has_constant_sql_count(isolated_db) -> None:
    engine, db = isolated_db
    now = utc_now()
    user = User(username="round7-performance", password_hash="test-only", role="operator", is_active=True)
    db.add(user)
    db.flush()
    requests = [
        ServiceCatalogRequest(
            request_no=f"SR-PERF-{index:03d}",
            request_type="environment",
            title=f"Performance request {index}",
            reason="query count regression",
            status="pending",
            requester_user_id=user.id,
            requester_username=user.username,
            requester_role=user.role,
            created_at=now + timedelta(microseconds=index),
            updated_at=now,
        )
        for index in range(500)
    ]
    db.add_all(requests)
    db.flush()
    for request_row in requests:
        for sequence, node_key in enumerate(("submitted", "triage", "provision", "confirm"), start=1):
            db.add(
                ServiceCatalogProgressNode(
                    request_id=request_row.id,
                    node_key=node_key,
                    sequence=sequence,
                    name=node_key,
                    status="completed" if sequence == 1 else "pending",
                    created_at=now,
                    updated_at=now,
                )
            )
    db.commit()

    def list_page(limit: int) -> tuple[dict, list[str]]:
        with _capture_sql(engine) as statements:
            result = list_service_requests(
                status_filter=None,
                request_type=None,
                application_id=None,
                mine_only=False,
                limit=limit,
                db=db,
                user=user,
            )
        return result, _selects(statements)

    single, single_sql = list_page(1)
    largest, largest_sql = list_page(500)
    assert single["total"] == largest["total"] == 500
    assert len(single["items"]) == 1
    assert len(largest["items"]) == 500
    assert sum(len(item["progress"]) for item in largest["items"]) == 2000
    assert single["items"][0] == largest["items"][0]
    # One COUNT, one page of requests, and one batched progress query.
    assert len(single_sql) == len(largest_sql) == 3


def test_large_cmdb_graph_reuses_loaded_applications_and_adjacency(isolated_db) -> None:
    engine, db = isolated_db
    app_count = 240
    applications = [
        Application(
            code=f"PERF-APP-{index:03d}",
            name=f"Performance app {index:03d}",
            tier="A" if index == 0 else "C",
        )
        for index in range(app_count)
    ]
    db.add_all(applications)
    db.flush()
    for source, target in zip(applications, applications[1:], strict=False):
        db.add(
            CmdbDependency(
                source_type="application",
                source_id=source.code,
                source_name=source.code,
                target_type="application",
                target_id=target.code,
                target_name=target.code,
                relation_type="calls",
                criticality="high",
            )
        )
    db.commit()

    with _capture_sql(engine) as statements:
        impact = query_impact(db, node_type="application", node_id=applications[-1].code)

    selects = _selects(statements)
    application_reads = [statement for statement in selects if "FROM applications" in statement]
    # Load applications and edges once; source codes must not trigger per-edge application reads.
    assert len(application_reads) == 1
    assert len(selects) == 2
    assert impact["edges_traversed"] == app_count - 1
    assert impact["affected_count"] == app_count
    assert impact["highest_tier"] == "A"
    affected = {item["code"]: item for item in impact["affected_applications"]}
    assert affected[applications[-1].code]["depth"] == 0
    assert affected[applications[0].code]["depth"] == app_count - 1
    assert affected[applications[0].code]["path"][-1] == applications[-1].name


def test_escalation_prefetches_existing_events_for_alerts_and_incidents(isolated_db) -> None:
    engine, db = isolated_db
    now = utc_now()
    source_count = 16
    policy = ObsAlertEscalationPolicy(
        name="round7-performance-policy",
        severity="critical",
        ack_timeout_seconds=60,
        notify_secondary=True,
        notify_manager=True,
        secondary_target="external-secondary",
        manager_target="external-manager",
        enabled=True,
        created_by="round7-test",
    )
    db.add(policy)
    alerts = [
        AlertEvent(
            rule_name=f"round7-alert-{index}",
            severity="critical",
            message="overdue unacknowledged alert",
            status="firing",
            fired_at=now - timedelta(minutes=10),
        )
        for index in range(source_count)
    ]
    incidents = [
        ObsIncident(
            code=f"INC-PERF-{index:03d}",
            title=f"Performance incident {index}",
            severity="critical",
            status="open",
            created_at=now - timedelta(minutes=10),
        )
        for index in range(source_count)
    ]
    db.add_all([*alerts, *incidents])
    db.flush()
    for incident in incidents:
        db.add(ObsIncidentResponder(incident_id=incident.id, name="pending-responder", state="pending"))
    db.add_all(
        [
            ObsAlertEscalationEvent(
                source_type="alert",
                source_id=alerts[0].id,
                policy_id=policy.id,
                stage="secondary",
                notified_to="external-secondary",
                channel="oncall_roster",
                detail="existing alert notice",
                created_at=now,
            ),
            ObsAlertEscalationEvent(
                source_type="incident",
                source_id=incidents[0].id,
                policy_id=policy.id,
                stage="manager",
                notified_to="external-manager",
                channel="oncall_roster",
                detail="existing incident notice",
                created_at=now,
            ),
        ]
    )
    db.commit()

    with _capture_sql(engine) as first_statements:
        first = evaluate_alert_escalations(db=db, now=now)
    assert first["new"] == source_count * 4 - 2
    assert len(_escalation_key_lookups(first_statements)) == 1

    with _capture_sql(engine) as second_statements:
        second = evaluate_alert_escalations(db=db, now=now)
    assert second["new"] == 0
    assert second["items"] == []
    assert len(_escalation_key_lookups(second_statements)) == 1
    assert db.query(ObsAlertEscalationEvent).count() == source_count * 4
