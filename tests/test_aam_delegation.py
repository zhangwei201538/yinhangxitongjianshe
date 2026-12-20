"""Regression tests for A-25 AAM approval delegation (self/cycle rejection, expiry, audit chain)."""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.aam_portal.governance import resolve_active_delegatees
from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamApprovalDelegation, AamAuditLog
from backend.aam_portal.service import ensure_aam_essentials, verify_aam_audit_chain
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_user_token
from backend.core.time_utils import utc_iso_z, utc_now
from backend.models.models import User


def _make_user(role: str = "operator"):
    db = SessionLocal()
    try:
        ensure_aam_essentials(db)
        username = f"dlg_{role}_{uuid.uuid4().hex[:6]}"
        user = User(
            username=username,
            full_name=f"DLG {role}",
            email=f"{username}@bank.internal",
            password_hash=hash_password("BankDlg!2026"),
            role=role,
            is_active=True,
        )
        db.add(user)
        db.commit()
        token = issue_user_token(user, sid=f"dlg-{uuid.uuid4().hex[:8]}")
        return {
            "username": username,
            "headers": {"Authorization": f"Bearer {token}"},
        }
    finally:
        db.close()


def test_delegation_lifecycle_prevents_self_and_cycles():
    user_a = _make_user("operator")
    user_b = _make_user("operator")
    user_c = _make_user("operator")
    now = utc_now()
    starts = utc_iso_z(now - timedelta(minutes=5))
    ends = utc_iso_z(now + timedelta(days=3))

    client = TestClient(aam_app)

    # 1. Self-delegation blocked
    r_self = client.post(
        "/api/v1/aam/delegations",
        headers=user_a["headers"],
        json={
            "delegatee": user_a["username"],
            "scopes": ["change_approval"],
            "starts_at": starts,
            "ends_at": ends,
            "reason": "自代理拦截测试",
        },
    )
    assert r_self.status_code == 400, r_self.text
    assert r_self.json()["error"] == "self_delegation_forbidden"

    # 2. Valid chain: A -> B, B -> C
    r_ab = client.post(
        "/api/v1/aam/delegations",
        headers=user_a["headers"],
        json={
            "delegatee": user_b["username"],
            "scopes": ["change_approval", "dual_control"],
            "starts_at": starts,
            "ends_at": ends,
            "reason": "年假期间临时授权",
        },
    )
    assert r_ab.status_code == 201, r_ab.text
    dlg_ab_id = r_ab.json()["delegation_id"]

    r_bc = client.post(
        "/api/v1/aam/delegations",
        headers=user_b["headers"],
        json={
            "delegatee": user_c["username"],
            "scopes": ["change_approval"],
            "starts_at": starts,
            "ends_at": ends,
            "reason": "转交代理链测试",
        },
    )
    assert r_bc.status_code == 201, r_bc.text

    # 3. Closing the cycle C -> A must be rejected with 409
    r_ca = client.post(
        "/api/v1/aam/delegations",
        headers=user_c["headers"],
        json={
            "delegatee": user_a["username"],
            "scopes": ["change_approval"],
            "starts_at": starts,
            "ends_at": ends,
            "reason": "循环代理拦截测试",
        },
    )
    assert r_ca.status_code == 409, r_ca.text
    assert r_ca.json()["error"] == "circular_delegation_forbidden"

    # 4. Active resolver returns B for A's change_approval
    db = SessionLocal()
    try:
        assert user_b["username"] in resolve_active_delegatees(
            db, delegator=user_a["username"], scope="change_approval", at_time=now
        )
        # Expire A -> B in DB and verify resolver & list endpoint mark it expired
        row = (
            db.query(AamApprovalDelegation)
            .filter(AamApprovalDelegation.delegation_id == dlg_ab_id)
            .first()
        )
        row.ends_at = now - timedelta(seconds=10)
        db.commit()
        assert (
            resolve_active_delegatees(
                db, delegator=user_a["username"], scope="change_approval", at_time=now
            )
            == []
        )
    finally:
        db.close()

    r_list = client.get("/api/v1/aam/delegations", headers=user_a["headers"])
    assert r_list.status_code == 200
    found = [d for d in r_list.json()["items"] if d["delegation_id"] == dlg_ab_id]
    assert len(found) == 1
    assert found[0]["status"] == "expired"

    # 5. Revoke B -> C
    dlg_bc_id = r_bc.json()["delegation_id"]
    r_rev = client.delete(f"/api/v1/aam/delegations/{dlg_bc_id}", headers=user_b["headers"])
    assert r_rev.status_code == 200
    assert r_rev.json()["status"] == "revoked"

    # Verify audit chain integrity and recorded events
    db = SessionLocal()
    try:
        assert verify_aam_audit_chain(db)["ok"] is True
        cycle_log = (
            db.query(AamAuditLog)
            .filter(AamAuditLog.event_type == "DELEGATION_CYCLE_BLOCKED")
            .first()
        )
        assert cycle_log is not None
    finally:
        db.close()
