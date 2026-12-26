"""Admin API tests for ``/domain-events`` mounted on the real auth router."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import backend.domain_events.models  # noqa: F401 - register metadata
from backend.core.correlation import install_correlation_middleware
from backend.core.security import hash_password, issue_user_token
from backend.core.time_utils import utc_now
from backend.core.token_service import new_session_id
from backend.domain_events.models import DomainEventDeadLetter, DomainEventDelivery, DomainEventOutbox
from backend.domain_events.router import router as domain_events_router
from backend.domain_events.service import (
    AmbiguousSideEffect,
    TransientError,
    enqueue_domain_event,
    process_pending_events,
)
from backend.models.models import AuditLog, User

API = "/api/v1/domain-events"
NOW = datetime(2026, 12, 26, 0, 0, 0)
PASSWORD = "Domain-Events-Pass123!"
_PASSWORD_HASH = hash_password(PASSWORD)


@pytest.fixture
def api(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(domain_events_router)
    install_correlation_middleware(app_obj)
    db = session_local()
    tokens = {}
    try:
        for username, role in (("admin", "admin"), ("ops", "operator"), ("viewer", "viewer")):
            user = User(
                username=username,
                password_hash=_PASSWORD_HASH,
                full_name=f"域事件{role}",
                role=role,
                email=f"{username}@domain-events.test",
                is_active=True,
            )
            db.add(user)
            db.flush()
            tokens[username] = {"Authorization": f"Bearer {issue_user_token(user, new_session_id())}"}
        db.commit()
    finally:
        db.close()
    with TestClient(app_obj) as client:
        yield SimpleNamespace(
            client=client,
            session_local=session_local,
            admin=tokens["admin"],
            operator=tokens["ops"],
            viewer=tokens["viewer"],
        )


def _seed_mixed(api):
    """One processed, one ambiguous unknown and one exhausted transient dead letter."""
    db = api.session_local()
    try:
        ok = enqueue_domain_event(
            db, "api.ok", {"n": 1}, aggregate_type="api", aggregate_id="ok", idempotency_key="api-key-ok",
            correlation_id="corr-api-ok", created_at=NOW,
        )
        unknown = enqueue_domain_event(
            db,
            "api.unknown",
            {"n": 2},
            aggregate_type="api",
            aggregate_id="unknown",
            idempotency_key="api-key-unknown",
            correlation_id="corr-api-unknown",
            created_at=NOW,
        )
        dead = enqueue_domain_event(
            db, "api.dead", {"n": 3}, aggregate_type="api", aggregate_id="dead", idempotency_key="api-key-dead",
            correlation_id="corr-api-dead", created_at=NOW, max_attempts=1,
        )
        db.commit()

        def ok_handler(event):
            return None

        def ambiguous_handler(event):
            raise AmbiguousSideEffect("gateway timeout after submit; outcome unknown")

        def transient_handler(event):
            raise TransientError("dependency 503 before side effect")

        result = process_pending_events(
            db,
            {"api.ok": ok_handler, "api.unknown": ambiguous_handler, "api.dead": transient_handler},
            "api-consumer",
            "api-seed-worker",
            now=NOW,
            batch_size=10,
        )
        assert (result.processed, result.unknown, result.dead_lettered) == (1, 1, 1)
        db.expire_all()
        letters = db.query(DomainEventDeadLetter).order_by(DomainEventDeadLetter.id.asc()).all()
        assert [(item.event_id, item.resolution_status) for item in letters] == [
            (unknown.event_id, "open"),
            (dead.event_id, "open"),
        ]
        return SimpleNamespace(
            ok_id=ok.id,
            ok_event_id=ok.event_id,
            unknown_id=unknown.id,
            unknown_event_id=unknown.event_id,
            dead_id=dead.id,
            dead_event_id=dead.event_id,
            unknown_letter_id=letters[0].id,
            dead_letter_id=letters[1].id,
        )
    finally:
        db.close()


def _audits(api, action="REDRIVE_DEAD_LETTER"):
    db = api.session_local()
    try:
        return (
            db.query(AuditLog)
            .filter(AuditLog.module == "DOMAIN_EVENTS", AuditLog.action == action)
            .order_by(AuditLog.id.asc())
            .all()
        )
    finally:
        db.close()


def test_all_domain_event_routes_are_admin_only(api):
    client = api.client
    for suffix in ("/outbox", "/dead-letters", "/unknown"):
        assert client.get(f"{API}{suffix}").status_code == 401
    assert client.post(f"{API}/dead-letters/1/redrive", json={}).status_code == 401

    for headers in (api.operator, api.viewer):
        for suffix in ("/outbox", "/dead-letters", "/unknown", "/outbox/00000000-0000-4000-8000-000000000000"):
            response = client.get(f"{API}{suffix}", headers=headers)
            assert response.status_code == 403, (suffix, response.text)
        denied = client.post(f"{API}/dead-letters/999/redrive", headers=headers, json={"reason": "not allowed"})
        assert denied.status_code == 403
    assert _audits(api) == []

    empty = client.get(f"{API}/outbox", headers=api.admin)
    assert empty.status_code == 200
    assert empty.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
    assert client.get(f"{API}/dead-letters", headers=api.admin).json()["items"] == []
    assert client.get(f"{API}/unknown", headers=api.admin).json()["items"] == []
    # Root alias lists the same outbox collection.
    root = client.get(API, headers=api.admin)
    assert root.status_code == 200 and root.json()["total"] == 0
    assert client.get(f"{API}/outbox/00000000-0000-4000-8000-000000000000", headers=api.admin).status_code == 404


def test_admin_lists_filters_bundles_unknown_and_redrives_with_audit(api):
    seeded = _seed_mixed(api)
    client = api.client

    listing = client.get(f"{API}/outbox", headers=api.admin)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 3 and body["limit"] == 50 and body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [seeded.dead_id, seeded.unknown_id, seeded.ok_id]
    serialized_unknown = body["items"][1]
    assert serialized_unknown["status"] == "unknown"
    assert serialized_unknown["payload"] == {"n": 2}
    assert serialized_unknown["payload_json"] == '{"n":2}'
    assert serialized_unknown["idempotency_key"] == "api-key-unknown"
    assert serialized_unknown["correlation_id"] == "corr-api-unknown"
    assert serialized_unknown["event_version"] == 1
    assert serialized_unknown["attempts"] == 1 and serialized_unknown["processed_at"] is None
    assert serialized_unknown["created_at"] == "2026-12-26T00:00:00Z"
    assert serialized_unknown["next_attempt_at"] is None
    assert body["items"][0]["status"] == "dead_letter" and body["items"][2]["status"] == "processed"

    filtered = client.get(f"{API}/outbox", headers=api.admin, params={"status": "unknown"})
    assert filtered.status_code == 200
    assert [item["event_id"] for item in filtered.json()["items"]] == [seeded.unknown_event_id]
    by_type = client.get(
        f"{API}/outbox",
        headers=api.admin,
        params={"event_type": "api.dead", "aggregate_type": "api", "aggregate_id": "dead"},
    )
    assert by_type.status_code == 200
    assert [item["event_id"] for item in by_type.json()["items"]] == [seeded.dead_event_id]
    by_correlation = client.get(f"{API}/outbox", headers=api.admin, params={"correlation_id": "corr-api-ok"})
    assert [item["event_id"] for item in by_correlation.json()["items"]] == [seeded.ok_event_id]
    paged = client.get(f"{API}/outbox", headers=api.admin, params={"limit": 1, "offset": 1})
    assert paged.status_code == 200
    assert paged.json()["total"] == 3 and paged.json()["limit"] == 1 and paged.json()["offset"] == 1
    assert [item["event_id"] for item in paged.json()["items"]] == [seeded.unknown_event_id]
    assert client.get(f"{API}/outbox", headers=api.admin, params={"status": "bogus"}).status_code == 422
    assert client.get(f"{API}/outbox", headers=api.admin, params={"limit": 0}).status_code == 422
    assert client.get(API, headers=api.admin, params={"status": "processed"}).json()["total"] == 1

    detail = client.get(f"{API}/outbox/{seeded.unknown_event_id}", headers=api.admin)
    assert detail.status_code == 200
    bundle = detail.json()
    assert bundle["event"]["status"] == "unknown"
    assert len(bundle["deliveries"]) == 1
    assert bundle["deliveries"][0]["status"] == "unknown" and bundle["deliveries"][0]["attempts"] == 1
    assert bundle["deliveries"][0]["consumer_name"] == "api-consumer"
    assert bundle["dead_letters"][0]["resolution_status"] == "open"
    assert bundle["consumer_offsets"] == []
    ok_bundle = client.get(f"{API}/outbox/{seeded.ok_event_id}", headers=api.admin).json()
    assert ok_bundle["event"]["status"] == "processed"
    assert ok_bundle["deliveries"][0]["idempotency_key"] == f"api-consumer:{seeded.ok_event_id}"
    assert [offset["event_type"] for offset in ok_bundle["consumer_offsets"]] == ["api.ok"]
    assert ok_bundle["consumer_offsets"][0]["last_event_id"] == seeded.ok_event_id

    open_letters = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "open"})
    assert open_letters.status_code == 200
    assert open_letters.json()["total"] == 2
    assert [item["id"] for item in open_letters.json()["items"]] == [seeded.dead_letter_id, seeded.unknown_letter_id]
    only_unknown = client.get(
        f"{API}/dead-letters",
        headers=api.admin,
        params={"event_type": "api.unknown", "consumer_name": "api-consumer"},
    )
    assert only_unknown.status_code == 200
    assert [item["id"] for item in only_unknown.json()["items"]] == [seeded.unknown_letter_id]
    assert only_unknown.json()["items"][0]["error"].startswith("AmbiguousSideEffect:")
    invalid_letters = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "bogus"})
    assert invalid_letters.status_code == 422
    redriven_letters = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "redriven"})
    assert redriven_letters.json()["total"] == 0

    unknown_list = client.get(f"{API}/unknown", headers=api.admin)
    assert unknown_list.status_code == 200
    assert unknown_list.json()["total"] == 1
    unknown_bundle = unknown_list.json()["items"][0]
    assert unknown_bundle["event"]["event_id"] == seeded.unknown_event_id
    assert unknown_bundle["deliveries"][0]["status"] == "unknown"
    assert unknown_bundle["dead_letters"][0]["id"] == seeded.unknown_letter_id
    assert client.get(f"{API}/unknown", headers=api.admin, params={"event_type": "api.unknown"}).json()["total"] == 1
    assert client.get(f"{API}/unknown", headers=api.admin, params={"event_type": "api.dead"}).json()["total"] == 0
    own_unknown = client.get(f"{API}/unknown", headers=api.admin, params={"consumer_name": "api-consumer"})
    assert own_unknown.json()["total"] == 1
    other_unknown = client.get(f"{API}/unknown", headers=api.admin, params={"consumer_name": "someone-else"})
    assert other_unknown.json()["total"] == 0

    redrive_url = f"{API}/dead-letters/{seeded.unknown_letter_id}/redrive"
    # No acknowledgement / bare acknowledgement / blank note / non-boolean are
    # all refused before any state change or audit.
    assert client.post(redrive_url, headers=api.admin).status_code == 409
    assert client.post(redrive_url, headers=api.admin, json={"reason": "looks failed maybe"}).status_code == 409
    refused_bodies = [
        ({"acknowledge_unknown": False, "resolution_note": "note"}, 409),
        ({"acknowledge_unknown": True, "resolution_note": "   "}, 409),
        ({"acknowledge_unknown": "true", "resolution_note": "note"}, 422),
        ({"acknowledge_unknown": True, "resolution_note": "note", "extra": 1}, 422),
    ]
    for body, expected_status in refused_bodies:
        assert client.post(redrive_url, headers=api.admin, json=body).status_code == expected_status
    assert _audits(api) == []
    db = api.session_local()
    try:
        letter_row = db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == seeded.unknown_letter_id).one()
        assert letter_row.resolution_status == "open"
        assert db.query(DomainEventOutbox).filter(DomainEventOutbox.id == seeded.unknown_id).one().status == "unknown"
        delivery_row = (
            db.query(DomainEventDelivery).filter(DomainEventDelivery.event_id == seeded.unknown_event_id).one()
        )
        assert delivery_row.status == "unknown"
    finally:
        db.close()

    note = "confirmed with gateway ledger req-7: original submit was rejected; operator approves one retry"
    correlation = "corr-admin-redrive-unknown"
    response = client.post(
        redrive_url,
        headers={**api.admin, "X-Correlation-ID": correlation},
        json={
            "acknowledge_unknown": True,
            "resolution_note": note,
            "reason": "gateway ledger verified no side effect",
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-Correlation-ID"] == correlation
    payload = response.json()
    assert payload["dead_letter"]["id"] == seeded.unknown_letter_id
    assert payload["dead_letter"]["resolution_status"] == "redriven"
    assert payload["dead_letter"]["resolved_by"] == "admin"
    assert payload["dead_letter"]["resolved_at"].endswith("Z")
    assert payload["dead_letter"]["resolution_note"] == note
    assert payload["event"]["event_id"] == seeded.unknown_event_id
    assert payload["event"]["status"] == "pending"
    assert payload["event"]["attempts"] == 0
    assert payload["event"]["last_error"] is None
    assert payload["event"]["lease_owner"] is None
    assert payload["event"]["next_attempt_at"].endswith("Z")

    audits = _audits(api)
    assert len(audits) == 1
    assert audits[0].username == "admin"
    assert audits[0].target == seeded.unknown_event_id
    assert audits[0].correlation_id == correlation
    detail = json.loads(audits[0].detail)
    assert detail["dead_letter_id"] == seeded.unknown_letter_id
    assert detail["ambiguous_outcome"] is True
    assert detail["acknowledge_unknown"] is True
    assert detail["resolution_note"] == note
    assert detail["reason"] == "gateway ledger verified no side effect"

    # Unknown and open queues are now empty; history remains queryable.
    assert client.get(f"{API}/unknown", headers=api.admin).json()["total"] == 0
    open_after = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "open"}).json()
    assert [item["id"] for item in open_after["items"]] == [seeded.dead_letter_id]
    redriven = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "redriven"}).json()
    assert [item["id"] for item in redriven["items"]] == [seeded.unknown_letter_id]
    # Repeating the redrive is a conflict and adds no audit row.
    repeated = client.post(
        redrive_url, headers=api.admin, json={"acknowledge_unknown": True, "resolution_note": "again"}
    )
    assert repeated.status_code == 409
    assert len(_audits(api)) == 1

    # Exhausted transient dead letters are unambiguously retryable and need no
    # unknown acknowledgement, but still get operator/audit attribution.
    dead_url = f"{API}/dead-letters/{seeded.dead_letter_id}/redrive"
    dead_response = client.post(
        dead_url,
        headers={**api.admin, "X-Correlation-ID": "corr-admin-redrive-dead"},
        json={"reason": "dependency recovered"},
    )
    assert dead_response.status_code == 200, dead_response.text
    dead_payload = dead_response.json()
    assert dead_payload["dead_letter"]["resolution_status"] == "redriven"
    assert dead_payload["dead_letter"]["resolved_by"] == "admin"
    assert dead_payload["dead_letter"]["resolution_note"] == "dependency recovered"
    assert dead_payload["event"]["status"] == "pending" and dead_payload["event"]["attempts"] == 0
    audits = _audits(api)
    assert len(audits) == 2
    assert audits[1].target == seeded.dead_event_id and audits[1].correlation_id == "corr-admin-redrive-dead"
    dead_detail = json.loads(audits[1].detail)
    assert dead_detail["ambiguous_outcome"] is False
    assert dead_detail["acknowledge_unknown"] is False
    assert dead_detail["reason"] == "dependency recovered"
    open_final = client.get(f"{API}/dead-letters", headers=api.admin, params={"resolution_status": "open"}).json()
    assert open_final["total"] == 0

    # The processed event was never reset by either admin action.
    db = api.session_local()
    try:
        db.expire_all()
        ok_row = db.query(DomainEventOutbox).filter(DomainEventOutbox.id == seeded.ok_id).one()
        assert ok_row.status == "processed" and ok_row.attempts == 1 and ok_row.processed_at == NOW
        ok_delivery = db.query(DomainEventDelivery).filter(DomainEventDelivery.event_id == seeded.ok_event_id).one()
        assert ok_delivery.status == "processed"
    finally:
        db.close()
    assert client.get(f"{API}/outbox", headers=api.admin, params={"status": "processed"}).json()["total"] == 1


def test_api_redrive_refuses_completed_event_and_unknown_letter_ids(api):
    db = api.session_local()
    try:
        event = enqueue_domain_event(
            db,
            "api.completed",
            {"done": True},
            aggregate_type="api",
            aggregate_id="done",
            idempotency_key="api-completed-key",
            correlation_id="corr-api-completed",
            created_at=NOW,
        )
        db.commit()
        calls = []
        seeded_run = process_pending_events(
            db, lambda item: calls.append(item.event_id), "api-consumer", "seed", now=NOW
        )
        assert seeded_run.processed == 1
        assert calls == [event.event_id]
        stale = DomainEventDeadLetter(
            outbox_id=event.id,
            event_id=event.event_id,
            consumer_name="api-consumer",
            event_type=event.event_type,
            event_version=event.event_version,
            payload_json=event.payload_json,
            error="stale dead letter for already completed work",
            attempts=1,
            resolution_status="open",
            correlation_id=event.correlation_id,
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(stale)
        db.commit()
        stale_id = stale.id
        completed_uuid = event.event_id
    finally:
        db.close()

    response = api.client.post(
        f"{API}/dead-letters/{stale_id}/redrive",
        headers=api.admin,
        json={"acknowledge_unknown": True, "resolution_note": "attempt to repeat completed work"},
    )
    assert response.status_code == 409
    assert "already processed" in response.json()["detail"]
    assert _audits(api) == []
    db = api.session_local()
    try:
        db.expire_all()
        row = db.query(DomainEventOutbox).filter(DomainEventOutbox.event_id == completed_uuid).one()
        assert row.status == "processed" and row.attempts == 1 and row.processed_at == NOW
        completed_delivery = (
            db.query(DomainEventDelivery).filter(DomainEventDelivery.event_id == completed_uuid).one()
        )
        assert completed_delivery.status == "processed"
        letter = db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == stale_id).one()
        assert letter.resolution_status == "open" and letter.resolved_by is None and letter.resolved_at is None
    finally:
        db.close()
    # No second handler call happened and none is pending.
    remainder = api.client.get(f"{API}/outbox", headers=api.admin, params={"status": "pending"}).json()
    assert remainder["total"] == 0
    assert calls == [completed_uuid]

    missing = api.client.post(f"{API}/dead-letters/999999/redrive", headers=api.admin, json={})
    assert missing.status_code == 404
    assert len(_audits(api)) == 0


def test_redriven_events_are_claimed_again_only_after_admin_action(api):
    seeded = _seed_mixed(api)
    response = api.client.post(
        f"{API}/dead-letters/{seeded.dead_letter_id}/redrive",
        headers=api.admin,
        json={"reason": "dependency recovered"},
    )
    assert response.status_code == 200
    db = api.session_local()
    try:
        completed = []
        result = process_pending_events(
            db,
            {"api.dead": lambda item: completed.append(item.event_id)},
            "api-consumer",
            "api-worker-after-redrive",
            now=utc_now() + timedelta(seconds=5),
            batch_size=10,
            event_types=("api.dead",),
        )
        assert result.processed == 1 and completed == [seeded.dead_event_id]
        db.expire_all()
        row = db.query(DomainEventOutbox).filter(DomainEventOutbox.id == seeded.dead_id).one()
        assert row.status == "processed" and row.attempts == 1
        # The unknown event was not redriven, so the typed worker never saw it.
        unknown_row = db.query(DomainEventOutbox).filter(DomainEventOutbox.id == seeded.unknown_id).one()
        assert unknown_row.status == "unknown" and unknown_row.attempts == 1
        dead_letter = db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == seeded.dead_letter_id).one()
        assert dead_letter.resolution_status == "redriven"
        unknown_letter = (
            db.query(DomainEventDeadLetter).filter(DomainEventDeadLetter.id == seeded.unknown_letter_id).one()
        )
        assert unknown_letter.resolution_status == "open"
    finally:
        db.close()
