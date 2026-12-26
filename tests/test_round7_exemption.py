"""Round-7 D-73: both freeze gates require a formal, matching active exemption."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.itsm_hub.models import ChangeRequest, EmergencyExemption
from backend.itsm_hub.router import authoritative_write_router as itsm_write_router
from backend.itsm_hub.router import router as itsm_router
from backend.models.models import AuditLog, User
from backend.release_audit.freeze import ChangeFreezeWindow
from backend.services.prod_gate import ProdGateError, evaluate_prod_gate

_OPERATOR = "round7_operator"
_ADMIN = "round7_admin"
_PASSWORD = "Round7-Exemption-123!"
_INVALID_CASES = ("legacy_text", "expired", "revoked", "number_mismatch", "ticket_mismatch")


def _change(change_no: str, now: datetime, *, status: str, exemption_no: str) -> ChangeRequest:
    return ChangeRequest(
        change_no=change_no,
        title=f"Round-7 exemption regression {change_no}",
        description="Temporary isolated database fixture",
        change_type="emergency",
        application="round7-core",
        system_tier="B",
        rollback_plan="Restore the previous release",
        planned_start=now - timedelta(minutes=5),
        planned_end=now + timedelta(hours=1),
        status=status,
        applicant=_OPERATOR,
        cab_approvers_json=json.dumps([_ADMIN]),
        approval_mode="legacy",
        emergency_exemption_no=exemption_no,
        emergency_exemption_note="Legacy text is not an approval",
        created_at=now,
        updated_at=now,
    )


def _seed_case(db, kind: str, now: datetime, *, status: str) -> ChangeRequest:
    change_no = f"CR-R7-{kind.upper().replace('_', '-')}"
    stored_no = "MANUAL-TEXT-ONLY" if kind == "legacy_text" else f"EX-R7-{kind.upper()}"
    change = _change(change_no, now, status=status, exemption_no=stored_no)
    db.add(change)
    db.flush()
    if kind != "legacy_text":
        ticket_id = change.id
        if kind == "ticket_mismatch":
            decoy = _change(f"{change_no}-DECOY", now, status="draft", exemption_no="")
            db.add(decoy)
            db.flush()
            ticket_id = decoy.id
        db.add(
            EmergencyExemption(
                exemption_no=f"{stored_no}-OTHER" if kind == "number_mismatch" else stored_no,
                ticket_id=ticket_id,
                reason=f"Round-7 {kind} fixture",
                expires_at=now - timedelta(minutes=1) if kind == "expired" else now + timedelta(hours=1),
                reviewer=_ADMIN,
                status="revoked" if kind == "revoked" else "active",
                created_by=_ADMIN,
                created_at=now,
                updated_at=now,
            )
        )
    db.commit()
    db.refresh(change)
    return change


def _add_freeze(db, now: datetime) -> None:
    db.add(
        ChangeFreezeWindow(
            name="round7-active-freeze",
            reason="D-73 isolated regression",
            application=None,
            starts_at=now - timedelta(minutes=5),
            ends_at=now + timedelta(hours=1),
            enabled=True,
            created_by="pytest",
            created_at=now,
        )
    )


def _seed_submit_fixture(session_local) -> tuple[dict[str, int], int]:
    db = session_local()
    try:
        now = utc_now()
        db.add_all(
            [
                User(
                    username=_OPERATOR,
                    password_hash=hash_password(_PASSWORD),
                    role="operator",
                    is_active=True,
                ),
                User(
                    username=_ADMIN,
                    password_hash=hash_password(_PASSWORD),
                    role="admin",
                    is_active=True,
                ),
            ]
        )
        _add_freeze(db, now)
        ids = {kind: _seed_case(db, kind, now, status="draft").id for kind in _INVALID_CASES}
        valid_id = _seed_case(db, "valid", now, status="draft").id
        return ids, valid_id
    finally:
        db.close()


@pytest.mark.shared_database
def test_change_submit_rejects_unofficial_exemptions_and_accepts_formal_one(isolated_api_factory):
    app_obj, session_local = isolated_api_factory(itsm_router, itsm_write_router)
    invalid_ids, valid_id = _seed_submit_fixture(session_local)
    with TestClient(app_obj) as client:
        login = client.post("/api/v1/auth/login", json={"username": _OPERATOR, "password": _PASSWORD})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        for kind, change_id in invalid_ids.items():
            response = client.post(f"/api/v1/itsm/changes/{change_id}/submit", headers=headers, json={})
            assert response.status_code == 409, (kind, response.text)
            db = session_local()
            try:
                change = db.get(ChangeRequest, change_id)
                assert change is not None and change.status == "draft"
                expected_formal_count = 0 if kind in {"legacy_text", "ticket_mismatch"} else 1
                assert (
                    db.query(EmergencyExemption).filter(EmergencyExemption.ticket_id == change_id).count()
                    == expected_formal_count
                )
                audit = (
                    db.query(AuditLog)
                    .filter(AuditLog.action == "CHANGE_FREEZE_BLOCKED", AuditLog.target == change.change_no)
                    .one()
                )
                assert audit.status == "failed" and audit.username == _OPERATOR
            finally:
                db.close()

        submitted = client.post(f"/api/v1/itsm/changes/{valid_id}/submit", headers=headers, json={})
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["item"]["status"] == "pending_cab"
        assert submitted.json()["item"]["emergency_exemption_no"] == "EX-R7-VALID"

    db = session_local()
    try:
        valid = db.get(ChangeRequest, valid_id)
        assert valid is not None
        formal = db.query(EmergencyExemption).filter(EmergencyExemption.ticket_id == valid_id).one()
        assert formal.exemption_no == valid.emergency_exemption_no
        assert formal.status == "active" and formal.expires_at > utc_now()
        assert db.query(AuditLog).filter(
            AuditLog.action == "CHANGE_SUBMIT", AuditLog.target == valid.change_no, AuditLog.status == "success"
        ).count() == 1
    finally:
        db.close()


@pytest.mark.shared_database
def test_prod_gate_rejects_unofficial_exemptions_and_accepts_formal_one(isolated_api_factory):
    _app_obj, session_local = isolated_api_factory()
    now = utc_now()
    db = session_local()
    try:
        _add_freeze(db, now)
        invalid_nos = {
            kind: _seed_case(db, kind, now, status="approved").change_no for kind in _INVALID_CASES
        }
        valid_no = _seed_case(db, "valid", now, status="approved").change_no
        db.commit()
    finally:
        db.close()

    for change_no in invalid_nos.values():
        db = session_local()
        try:
            change = db.query(ChangeRequest).filter(ChangeRequest.change_no == change_no).one()
            before_count = db.query(EmergencyExemption).filter(EmergencyExemption.ticket_id == change.id).count()
            with pytest.raises(ProdGateError) as caught:
                evaluate_prod_gate(
                    db,
                    username=_OPERATOR,
                    operation="batch.execute",
                    change_ticket=change_no,
                    application="round7-core",
                    target_label=change_no,
                    force_required=True,
                    now=now,
                )
            assert caught.value.code == "CHANGE_FREEZE_EXEMPTION_REQUIRED"
            assert (
                db.query(EmergencyExemption).filter(EmergencyExemption.ticket_id == change.id).count()
                == before_count
            )
            audit = db.query(AuditLog).filter(
                AuditLog.module == "PROD_GATE",
                AuditLog.action == "PROD_GATE_DENIED",
                AuditLog.target == f"batch.execute:{change_no}",
            ).one()
            assert audit.status == "failed" and "CHANGE_FREEZE_EXEMPTION_REQUIRED" in (audit.detail or "")
        finally:
            db.close()

    db = session_local()
    try:
        decision = evaluate_prod_gate(
            db,
            username=_OPERATOR,
            operation="batch.execute",
            change_ticket=valid_no,
            application="round7-core",
            target_label=valid_no,
            force_required=True,
            now=now,
        )
        assert decision.evaluated is True
        assert decision.change_no == valid_no and decision.freeze_exemption_no == "EX-R7-VALID"
        allowed = db.query(AuditLog).filter(
            AuditLog.module == "PROD_GATE",
            AuditLog.action == "PROD_GATE_ALLOWED",
            AuditLog.target == f"batch.execute:{valid_no}",
        ).one()
        assert allowed.status == "success" and "exemption=EX-R7-VALID" in (allowed.detail or "")
    finally:
        db.close()
