"""Regression tests for A-14 AAM single-use dual-control approval tokens."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import AamAuditLog, AamDualControlChallenge, AamMfaCredential
from backend.aam_portal.service import (
    ensure_aam_essentials,
    generate_totp_secret,
    totp_code,
    verify_aam_audit_chain,
)
from backend.core.crypto import encrypt_text
from backend.core.database import SessionLocal
from backend.core.security import hash_password, issue_user_token, login_ip_limiter, login_limiter
from backend.core.time_utils import utc_now
from backend.models.models import User


def _make_user(role: str, password: str = "BankStrong!2026", *, with_totp: bool = False):
    db = SessionLocal()
    try:
        ensure_aam_essentials(db)
        username = f"dc_{role}_{uuid.uuid4().hex[:8]}"
        user = User(
            username=username,
            full_name=f"DC {role}",
            email=f"{username}@bank.internal",
            password_hash=hash_password(password),
            role=role,
            is_active=True,
        )
        db.add(user)
        db.flush()
        secret = None
        if with_totp:
            secret = generate_totp_secret()
            db.add(
                AamMfaCredential(
                    username=username,
                    secret_encrypted=encrypt_text(secret),
                    confirmed_at=utc_now(),
                    last_used_step=-1,
                )
            )
        db.commit()
        token = issue_user_token(user, sid=f"dc-{uuid.uuid4().hex[:8]}")
        return {
            "username": username,
            "password": password,
            "headers": {"Authorization": f"Bearer {token}"},
            "totp_secret": secret,
        }
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _reset_limiters():
    login_limiter.reset_all() if hasattr(login_limiter, "reset_all") else None
    login_ip_limiter.reset_all() if hasattr(login_ip_limiter, "reset_all") else None


def test_dual_control_happy_path_and_atomic_single_use():
    requester = _make_user("operator")
    approver = _make_user("operator", with_totp=True)
    executor = _make_user("admin")
    client = TestClient(aam_app)

    # 1. Initiate challenge
    r_ch = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=requester["headers"],
        json={
            "action": "deploy:prod",
            "resource_id": "CORE-LEDGER/v3.2.0",
            "change_request_id": "CR-2026-8801",
            "reason": "核心账务生产发布双人复核",
            "ttl_seconds": 300,
        },
    )
    assert r_ch.status_code == 201, r_ch.text
    ch = r_ch.json()
    challenge_id = ch["challenge_id"]
    assert ch["status"] == "pending"
    assert ch["requester"] == requester["username"]
    assert "approval_token" not in ch

    # 2. Approver with confirmed TOTP must supply valid OTP
    r_no_otp = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=approver["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_password": approver["password"],
            "comment": "核验变更与回退方案完整",
        },
    )
    assert r_no_otp.status_code == 401, r_no_otp.text

    otp = totp_code(approver["totp_secret"])
    r_app = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=approver["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_password": approver["password"],
            "otp": otp,
            "comment": "已核对预演结果与回退脚本",
        },
    )
    assert r_app.status_code == 200, r_app.text
    approved = r_app.json()
    token = approved["approval_token"]
    assert token.startswith("aam_dc_")
    assert approved["approver"] == approver["username"]
    assert approved["mfa_verified"] is True

    # Verify DB stores only SHA-256 hash, never plaintext token
    db = SessionLocal()
    try:
        row = (
            db.query(AamDualControlChallenge)
            .filter(AamDualControlChallenge.challenge_id == challenge_id)
            .first()
        )
        assert row is not None
        assert row.approval_token_hash
        assert row.approval_token_hash != token
    finally:
        db.close()

    # Listing endpoint must never leak token or token hash
    r_list = client.get("/api/v1/aam/dual-control/challenges", headers=executor["headers"])
    assert r_list.status_code == 200, r_list.text
    matched = [i for i in r_list.json()["items"] if i["challenge_id"] == challenge_id]
    assert len(matched) == 1
    assert "approval_token" not in matched[0]
    assert "approval_token_hash" not in matched[0]

    # 3. Verify & atomically consume
    r_ver = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=executor["headers"],
        json={
            "approval_token": token,
            "action": "deploy:prod",
            "resource_id": "CORE-LEDGER/v3.2.0",
            "requester": requester["username"],
            "executor": executor["username"],
        },
    )
    assert r_ver.status_code == 200, r_ver.text
    vdata = r_ver.json()
    assert vdata["valid"] is True
    assert vdata["consumed"] is True
    assert vdata["approver"] == approver["username"]
    assert vdata["change_request_id"] == "CR-2026-8801"

    # 4. Replay must be blocked with 409
    r_replay = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=executor["headers"],
        json={
            "approval_token": token,
            "action": "deploy:prod",
            "resource_id": "CORE-LEDGER/v3.2.0",
        },
    )
    assert r_replay.status_code == 409, r_replay.text
    assert r_replay.json()["valid"] is False
    assert r_replay.json()["error"] == "token_replayed"

    db = SessionLocal()
    try:
        assert verify_aam_audit_chain(db)["ok"] is True
        replay_log = (
            db.query(AamAuditLog)
            .filter(
                AamAuditLog.event_type == "DUAL_CONTROL_REPLAY_BLOCKED",
                AamAuditLog.client_id == challenge_id,
            )
            .first()
        )
        assert replay_log is not None
        assert replay_log.status == "blocked"
    finally:
        db.close()


def test_dual_control_rejects_self_approval_and_sod_conflict():
    requester = _make_user("operator")
    reviewer = _make_user("operator")
    client = TestClient(aam_app)

    r_ch = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=requester["headers"],
        json={"action": "ticket:qa_approve", "resource_id": "CR-2026-9001"},
    )
    assert r_ch.status_code == 201, r_ch.text
    challenge_id = r_ch.json()["challenge_id"]

    # Self-approval attempt via requester session
    r_self = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=requester["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_password": requester["password"],
            "comment": "试图自行审批通过变更",
        },
    )
    assert r_self.status_code == 403, r_self.text
    assert r_self.json()["rule_id"] == "SOD_SELF_APPROVAL"

    # Mutually exclusive role conflict (holding dev trying to perform qa approval)
    r_role_conflict = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=reviewer["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_password": reviewer["password"],
            "action_or_role": "qa",
            "held_roles": ["dev"],
            "comment": "兼任角色尝试审批冲突检查",
        },
    )
    assert r_role_conflict.status_code == 403, r_role_conflict.text
    assert r_role_conflict.json()["rule_id"] == "SOD_ROLE_DEV_QA"

    # Audit chain still intact and both blocks recorded
    db = SessionLocal()
    try:
        assert verify_aam_audit_chain(db)["ok"] is True
        sod_blocks = (
            db.query(AamAuditLog)
            .filter(
                AamAuditLog.event_type == "SOD_BLOCKED",
                AamAuditLog.client_id == "CR-2026-9001",
            )
            .all()
        )
        assert len(sod_blocks) >= 2
    finally:
        db.close()


def test_dual_control_in_person_second_reviewer_and_scope_mismatch():
    requester = _make_user("operator")
    reviewer = _make_user("operator")
    client = TestClient(aam_app)

    r_ch = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=requester["headers"],
        json={"action": "ssh:dangerous_cmd", "resource_id": "prod-db-01"},
    )
    assert r_ch.status_code == 201
    challenge_id = r_ch.json()["challenge_id"]

    # Wrong password for second reviewer rejected
    r_bad_pw = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=requester["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_username": reviewer["username"],
            "approver_password": "WrongPassword!1",
            "comment": "密码错误测试",
        },
    )
    assert r_bad_pw.status_code == 401

    # Correct credentials for second reviewer succeeds
    r_ok = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=requester["headers"],
        json={
            "challenge_id": challenge_id,
            "approver_username": reviewer["username"],
            "approver_password": reviewer["password"],
            "comment": "现场第二人核验口令通过",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    token = r_ok.json()["approval_token"]

    # Scope mismatch must fail closed without consuming the token
    r_mismatch = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=requester["headers"],
        json={
            "approval_token": token,
            "action": "deploy:prod",
            "resource_id": "prod-db-99",
        },
    )
    assert r_mismatch.status_code == 403
    assert r_mismatch.json()["error"] == "scope_mismatch"

    # Approver cannot execute the same approved action (SOD_APPROVER_EXECUTOR)
    r_exec_self = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=reviewer["headers"],
        json={
            "approval_token": token,
            "action": "ssh:dangerous_cmd",
            "resource_id": "prod-db-01",
            "executor": reviewer["username"],
        },
    )
    assert r_exec_self.status_code == 403
    assert r_exec_self.json()["rule_id"] == "SOD_APPROVER_EXECUTOR"

    # Original valid scope still succeeds
    r_ver = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=requester["headers"],
        json={
            "approval_token": token,
            "action": "ssh:dangerous_cmd",
            "resource_id": "prod-db-01",
            "executor": requester["username"],
        },
    )
    assert r_ver.status_code == 200, r_ver.text
    assert r_ver.json()["valid"] is True


def test_dual_control_rejects_expired_challenge_and_expired_token():
    requester = _make_user("operator")
    reviewer = _make_user("operator")
    client = TestClient(aam_app)

    # Expired challenge
    r_ch1 = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=requester["headers"],
        json={"action": "batch:exec", "resource_id": "cluster-core-01"},
    )
    ch1_id = r_ch1.json()["challenge_id"]
    db = SessionLocal()
    try:
        row = db.query(AamDualControlChallenge).filter(AamDualControlChallenge.challenge_id == ch1_id).first()
        row.expires_at = utc_now() - timedelta(seconds=5)
        db.commit()
    finally:
        db.close()

    r_exp_ch = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=reviewer["headers"],
        json={
            "challenge_id": ch1_id,
            "approver_password": reviewer["password"],
            "comment": "已过期复核单测试",
        },
    )
    assert r_exp_ch.status_code == 410
    assert r_exp_ch.json()["error"] == "challenge_expired"

    # Expired approval token
    r_ch2 = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=requester["headers"],
        json={"action": "batch:exec", "resource_id": "cluster-core-02"},
    )
    ch2_id = r_ch2.json()["challenge_id"]
    r_app2 = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=reviewer["headers"],
        json={
            "challenge_id": ch2_id,
            "approver_password": reviewer["password"],
            "comment": "签发后人工过期测试",
        },
    )
    token2 = r_app2.json()["approval_token"]
    db = SessionLocal()
    try:
        row2 = db.query(AamDualControlChallenge).filter(AamDualControlChallenge.challenge_id == ch2_id).first()
        row2.token_expires_at = utc_now() - timedelta(seconds=5)
        db.commit()
    finally:
        db.close()

    r_exp_tok = client.post(
        "/api/v1/aam/dual-control/verify",
        headers=requester["headers"],
        json={"approval_token": token2, "action": "batch:exec", "resource_id": "cluster-core-02"},
    )
    assert r_exp_tok.status_code == 410
    assert r_exp_tok.json()["valid"] is False
    assert r_exp_tok.json()["error"] == "token_expired"


def test_dual_control_rbac_guards_viewer_and_spoofing():
    viewer = _make_user("viewer")
    op = _make_user("operator")
    client = TestClient(aam_app)

    # Viewer cannot create challenge
    r_v = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=viewer["headers"],
        json={"action": "deploy:prod", "resource_id": "app-1"},
    )
    assert r_v.status_code == 403

    # Non-admin operator cannot spoof requester
    r_spoof = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=op["headers"],
        json={"action": "deploy:prod", "resource_id": "app-1", "requester": "someone_else"},
    )
    assert r_spoof.status_code == 403

    # Viewer cannot approve even with valid password
    r_ch = client.post(
        "/api/v1/aam/dual-control/challenge",
        headers=op["headers"],
        json={"action": "deploy:prod", "resource_id": "app-1"},
    )
    assert r_ch.status_code == 201
    ch_id = r_ch.json()["challenge_id"]
    r_v_app = client.post(
        "/api/v1/aam/dual-control/approve",
        headers=viewer["headers"],
        json={
            "challenge_id": ch_id,
            "approver_password": viewer["password"],
            "comment": "只读角色尝试复核",
        },
    )
    assert r_v_app.status_code == 403
