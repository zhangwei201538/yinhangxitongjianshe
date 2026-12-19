"""Regression tests for A-7 runtime SoD (Segregation of Duties) enforcement."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog
from backend.aam_portal.service import (
    check_sod_conflicts,
    ensure_aam_essentials,
    verify_aam_audit_chain,
)
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_user_token
from backend.models.models import User


@pytest.fixture
def auth_headers():
    db = SessionLocal()
    try:
        ensure_aam_essentials(db)
        username = f"sod_tester_{uuid.uuid4().hex[:8]}"
        user = User(
            username=username,
            full_name="SoD Tester",
            email=f"{username}@bank.internal",
            password_hash=hash_password("SodStrong!123"),
            role="admin",
            is_active=True,
        )
        db.add(user)
        db.commit()
        token = issue_user_token(user, sid=f"sod-{uuid.uuid4().hex[:8]}")
        return {"Authorization": f"Bearer {token}"}, username
    finally:
        db.close()


def test_sod_mutually_exclusive_role_binding_rejected(auth_headers):
    headers, username = auth_headers
    client = TestClient(aam_app)
    resp = client.post(
        "/api/v1/aam/sod/check",
        headers=headers,
        json={
            "username": f"alice_{uuid.uuid4().hex[:6]}",
            "action_or_role": "qa",
            "held_roles": ["dev"],
            "target_resource": "release-ticket-1001",
        },
    )
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["allowed"] is False
    assert body["blocked"] is True
    assert body["rule_id"] == "SOD_ROLE_DEV_QA"
    assert body["conflicts"]

    db = SessionLocal()
    try:
        chain = verify_aam_audit_chain(db)
        assert chain["ok"] is True
        entry = (
            db.query(AamAuditLog)
            .filter(AamAuditLog.event_type == "SOD_BLOCKED", AamAuditLog.actor == username)
            .order_by(AamAuditLog.id.desc())
            .first()
        )
        assert entry is not None
        assert entry.status == "blocked"
        assert "SOD_ROLE_DEV_QA" in entry.detail
    finally:
        db.close()


def test_sod_self_approval_and_approver_executor_rejected(auth_headers):
    headers, _ = auth_headers
    client = TestClient(aam_app)
    dev_user = f"bob_{uuid.uuid4().hex[:6]}"

    r_self = client.post(
        "/api/v1/aam/sod/check",
        headers=headers,
        json={
            "username": dev_user,
            "action_or_role": "ticket:qa_approve",
            "applicant": dev_user,
            "approver": dev_user,
            "target_resource": "CR-2026-001",
        },
    )
    assert r_self.status_code == 403, r_self.text
    assert r_self.json()["rule_id"] == "SOD_SELF_APPROVAL"

    r_exec = client.post(
        "/api/v1/aam/sod/check",
        headers=headers,
        json={
            "username": dev_user,
            "action_or_role": "deploy:prod",
            "applicant": "other_dev",
            "approver": dev_user,
            "executor": dev_user,
            "target_resource": "CR-2026-002",
        },
    )
    assert r_exec.status_code == 403, r_exec.text
    assert r_exec.json()["rule_id"] == "SOD_APPROVER_EXECUTOR"


def test_sod_non_conflicting_role_and_flow_allowed(auth_headers):
    headers, _ = auth_headers
    client = TestClient(aam_app)

    r_ok = client.post(
        "/api/v1/aam/sod/check",
        headers=headers,
        json={
            "username": "qa_user",
            "action_or_role": "ticket:qa_approve",
            "held_roles": ["qa"],
            "applicant": "dev_user",
            "approver": "qa_user",
            "executor": "ops_user",
            "target_resource": "CR-2026-003",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    data = r_ok.json()
    assert data["allowed"] is True
    assert data["blocked"] is False
    assert data["conflicts"] == []

    db = SessionLocal()
    try:
        res = check_sod_conflicts(
            db,
            username="ops_user",
            action_or_role="ops",
            held_roles=["viewer"],
            record_audit=True,
        )
        assert res["allowed"] is True
        assert verify_aam_audit_chain(db)["ok"] is True
    finally:
        db.close()


def test_sod_conflicts_listing_endpoint(auth_headers):
    headers, _ = auth_headers
    client = TestClient(aam_app)
    resp = client.get("/api/v1/aam/sod/conflicts", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Rules exist and are audited when checked, but no runtime interception point calls
    # the engine by itself, so the listing must not claim automatic enforcement.
    assert body["enforced"] is False
    assert body["check_endpoint"] == "/api/v1/aam/sod/check"
    rule_ids = {r["rule_id"] for r in body["rules"]}
    assert "SOD_SELF_APPROVAL" in rule_ids
    assert "SOD_APPROVER_EXECUTOR" in rule_ids
    assert "SOD_ROLE_DEV_QA" in rule_ids
