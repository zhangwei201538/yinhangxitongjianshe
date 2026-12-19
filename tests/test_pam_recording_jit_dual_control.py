"""D-21 regression: asciicast recording/redaction, JIT expiry and dual-control hooks."""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.infra_ops.bastion_guard import TerminalInputGuard
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _ensure_user(username: str, role: str) -> None:
    db = SessionLocal()
    try:
        if db.query(User).filter(User.username == username).first() is None:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password("PamPass-123!"),
                    full_name=username,
                    role=role,
                    email=f"{username}@bank.test",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()


def test_asciicast_v2_recording_redacts_password_lines_and_search_api(tmp_path, monkeypatch):
    from backend.services.session_recording import AsciicastRecorder, load_recording, search_recordings

    monkeypatch.setattr(settings, "SSH_RECORDING_DIR", tmp_path, raising=False)
    recorder = AsciicastRecorder(
        session_id="sess-demo-001",
        username="pam_alice",
        asset_id=7,
        asset_name="core-pay-01",
        client_ip="10.0.0.8",
        output_dir=tmp_path,
    )
    recorder.record_output("Welcome to core-pay-01\r\n$ ")
    recorder.record_input("export API_TOKEN=TopSecretValue123\r")
    recorder.record_output("\r\n$ passwd\r\nCurrent password: ")
    recorder.record_input("OldPassword#999\r")
    recorder.record_output("\r\nNew password: ")
    recorder.record_input("NewPassword#777\r")
    recorder.record_output("\r\npassword updated\r\n$ ")
    path = recorder.close()
    assert path is not None and path.exists()
    raw = path.read_text(encoding="utf-8")
    assert "TopSecretValue123" not in raw
    assert "OldPassword#999" not in raw
    assert "NewPassword#777" not in raw
    assert "[REDACTED]" in raw
    lines = [json.loads(line) for line in raw.splitlines()]
    assert lines[0]["version"] == 2
    assert lines[0]["session_id"] == "sess-demo-001"
    assert all(len(event) == 3 and event[1] in {"i", "o"} for event in lines[1:])
    parsed = load_recording("sess-demo-001", search_recordings(output_dir=tmp_path)[0].path)
    assert parsed["version"] == 2 and parsed["events"] == lines[1:]

    hits = search_recordings(output_dir=tmp_path, username="pam_alice", asset_id=7, session_id="sess-demo")
    assert len(hits) == 1 and hits[0].session_id == "sess-demo-001"

    # API is read-only for admins/auditors (viewer); operators cannot inspect recordings.
    _ensure_user("pam_operator", "operator")
    with TestClient(app, raise_server_exceptions=False) as client:
        admin = _login(client, "admin", "admin123")
        operator = _login(client, "pam_operator", "PamPass-123!")
        listing = client.get("/api/v1/pam/sessions", headers=admin)
        assert listing.status_code == 200, listing.text
        assert any(item["session_id"] == "sess-demo-001" for item in listing.json()["items"])
        replay = client.get("/api/v1/pam/sessions/sess-demo-001/replay", headers=admin)
        assert replay.status_code == 200, replay.text
        assert replay.json()["header"]["version"] == 2
        assert "OldPassword#999" not in replay.text
        denied = client.get("/api/v1/pam/sessions", headers=operator)
        assert denied.status_code == 403


def test_jit_privilege_grant_requires_separate_approver_and_expires_automatically():
    suffix = uuid.uuid4().hex[:6]
    username = f"jit_operator_{suffix}"
    _ensure_user(username, "operator")
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        operator = _login(client, username, "PamPass-123!")
        too_long = client.post(
            "/api/v1/pam/grants",
            headers=operator,
            json={"asset_id": 1, "operation": "ssh.sudo", "reason": "排障", "duration_minutes": 121},
        )
        assert too_long.status_code == 422
        requested = client.post(
            "/api/v1/pam/grants",
            headers=operator,
            json={
                "asset_id": 1,
                "asset_name": "core-bank-node-01",
                "operation": "ssh.sudo",
                "reason": "紧急排查支付超时，需要临时 root 只读诊断",
                "duration_minutes": 30,
            },
        )
        assert requested.status_code == 201, requested.text
        grant = requested.json()["item"]
        assert grant["status"] == "pending" and grant["max_duration_minutes"] == 120
        gid = grant["id"]

        # Pending grants never authorize an action.
        not_yet = client.get(
            "/api/v1/pam/grants/check", headers=operator, params={"asset_id": 1, "operation": "ssh.sudo"}
        )
        assert not_yet.status_code == 200
        assert not_yet.json()["active"] is False

        approved = client.post(
            f"/api/v1/pam/grants/{gid}/approve",
            headers=admin,
            json={"comment": "仅限本次排障，到期自动回收"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["item"]["status"] == "active"
        checked = client.get(
            "/api/v1/pam/grants/check", headers=operator, params={"asset_id": 1, "operation": "ssh.sudo"}
        )
        assert checked.json()["active"] is True

        # Another operator cannot use the grant; wrong asset/operation is also denied.
        _ensure_user(f"jit_other_{suffix}", "operator")
        other = _login(client, f"jit_other_{suffix}", "PamPass-123!")
        assert client.get(
            "/api/v1/pam/grants/check", headers=other, params={"asset_id": 1, "operation": "ssh.sudo"}
        ).json()["active"] is False
        assert client.get(
            "/api/v1/pam/grants/check", headers=operator, params={"asset_id": 2, "operation": "ssh.sudo"}
        ).json()["active"] is False

        db = SessionLocal()
        try:
            from backend.models.pam import PrivilegeGrant

            row = db.get(PrivilegeGrant, gid)
            assert row is not None
            row.expires_at = utc_now() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()
        expired = client.get(
            "/api/v1/pam/grants/check", headers=operator, params={"asset_id": 1, "operation": "ssh.sudo"}
        )
        assert expired.status_code == 200
        assert expired.json()["active"] is False
        db = SessionLocal()
        try:
            row = db.get(PrivilegeGrant, gid)
            assert row.status == "expired"
            assert db.query(AuditLog).filter(AuditLog.action == "JIT_GRANT_EXPIRED").count() >= 1
        finally:
            db.close()


def test_dual_control_verifier_hooks_for_batch_and_ssh_confirm(monkeypatch):
    from backend.services import dual_control

    calls: list[dict] = []

    class FakeVerifier:
        name = "local-test"

        def verify(self, token: str, *, username: str, operation: str, target: str) -> dict:
            calls.append({"token": token, "username": username, "operation": operation, "target": target})
            if token == "valid-dual-token":
                return {"valid": True, "ticket_id": "dc-001", "approvers": ["admin", "checker"]}
            return {"valid": False, "reason": "令牌无效或已过期"}

    monkeypatch.setattr(dual_control, "get_dual_control_verifier", lambda: FakeVerifier())
    monkeypatch.setattr(settings, "DUAL_CONTROL_REQUIRED", False, raising=False)

    db = SessionLocal()
    try:
        asset = ServerAsset(
            hostname=f"pam-batch-{uuid.uuid4().hex[:6]}",
            ip="10.95.0.20",
            auth_type="simulated",
            status="online",
        )
        db.add(asset)
        db.commit()
        db.refresh(asset)
        asset_id = asset.id
    finally:
        db.close()

    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        payload = {
            "name": "重启诊断服务",
            "command": "systemctl stop demo-service",
            "target_asset_ids": [asset_id],
            "confirm": True,
            "dual_control_token": "bad-token",
        }
        bad = client.post("/api/v1/batch/jobs", headers=admin, json=payload)
        assert bad.status_code == 403, bad.text
        assert calls and calls[-1]["operation"] == "batch.execute.high_risk"

        payload["dual_control_token"] = "valid-dual-token"
        good = client.post("/api/v1/batch/jobs", headers=admin, json=payload)
        assert good.status_code == 200, good.text
        job_id = good.json()["id"]
        detail = client.get(f"/api/v1/batch/jobs/{job_id}", headers=admin)
        assert detail.status_code == 200

    # Confirm-level SSH commands are blocked by default, released only with a valid token.
    blocked_guard = TerminalInputGuard()
    filtered, hits = blocked_guard.filter("reboot\r")
    assert hits and filtered.endswith("\x03")
    allowed_guard = TerminalInputGuard(confirm_allowed=True)
    filtered, hits = allowed_guard.filter("reboot\r")
    assert not hits and filtered == "reboot\r"
    dangerous_guard = TerminalInputGuard(confirm_allowed=True)
    filtered, hits = dangerous_guard.filter("rm -rf /\r")
    assert hits and hits[0].rule_id.startswith("SSH-BLOCK") and filtered.endswith("\x03")
