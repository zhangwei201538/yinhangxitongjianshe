"""D-18: freeze windows, mandatory CR tickets and interactive SSH command blocking."""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.time_utils import utc_now
from backend.infra_ops.main import app as infra_app
from backend.models.infra_ops import ChangeTicket, ChangeWindow, InfraCluster, InfraHost
from backend.models.models import AuditLog


def _login(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _clear_change_control() -> None:
    db = SessionLocal()
    try:
        db.query(ChangeTicket).delete()
        db.query(ChangeWindow).delete()
        db.commit()
    finally:
        db.close()


def _cleanup_host(cluster_id: int, host_id: int) -> None:
    db = SessionLocal()
    try:
        host = db.get(InfraHost, host_id)
        if host is not None:
            db.delete(host)
            db.flush()
        cluster = db.get(InfraCluster, cluster_id)
        if cluster is not None:
            db.delete(cluster)
        db.commit()
    finally:
        db.close()


def _setup_host(client: TestClient, headers: dict) -> tuple[int, int]:
    suffix = uuid.uuid4().hex[:8]
    cluster = client.post(
        "/api/v1/infra/clusters",
        headers=headers,
        json={"code": f"CC-{suffix}", "name": f"change-control-{suffix}"},
    )
    assert cluster.status_code == 201, cluster.text
    cluster_id = cluster.json()["id"]
    host = client.post(
        "/api/v1/infra/hosts",
        headers=headers,
        json={
            "cluster_id": cluster_id,
            "hostname": f"cc-host-{suffix}",
            "ip": "10.44.0.10",
            "tofu_policy": "reject",
        },
    )
    assert host.status_code == 201, host.text
    return cluster_id, host.json()["id"]


def _create_window(client: TestClient, headers: dict, *, scope: str = "all") -> int:
    now = utc_now()
    resp = client.post(
        "/api/v1/infra/change-windows",
        headers=headers,
        json={
            "name": f"季度封网-{uuid.uuid4().hex[:6]}",
            "reason": "pytest freeze",
            "scope": scope,
            "starts_at": (now - timedelta(minutes=1)).isoformat() + "Z",
            "ends_at": (now + timedelta(minutes=10)).isoformat() + "Z",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]["id"]


def _create_ticket(
    client: TestClient,
    headers: dict,
    *,
    scope: str = "all",
    starts_delta: timedelta = timedelta(minutes=-1),
    ends_delta: timedelta = timedelta(minutes=10),
) -> tuple[int, str]:
    now = utc_now()
    ticket_no = f"CR-{uuid.uuid4().hex[:10].upper()}"
    resp = client.post(
        "/api/v1/infra/change-tickets",
        headers=headers,
        json={
            "ticket_no": ticket_no,
            "title": "approved change",
            "scope": scope,
            "valid_from": (now + starts_delta).isoformat() + "Z",
            "valid_until": (now + ends_delta).isoformat() + "Z",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["item"]["id"], ticket_no


def test_freeze_window_blocks_batch_and_infra_without_cr_and_valid_cr_exempts():
    _clear_change_control()
    with TestClient(infra_app) as client:
        headers = _login(client)
        cluster_id, host_id = _setup_host(client, headers)
        window_id = _create_window(client, headers)
        try:
            blocked_host = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"role": "should-not-apply"}
            )
            assert blocked_host.status_code == 409, blocked_host.text
            assert blocked_host.json()["detail"]["code"] == "CHANGE_FREEZE_ACTIVE"

            assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
            asset_id = next(a["id"] for a in assets if a["auth_type"] == "simulated")
            blocked_batch = client.post(
                "/api/v1/batch/jobs",
                headers=headers,
                json={
                    "name": f"freeze-batch-{uuid.uuid4().hex[:6]}",
                    "command": "uptime",
                    "target_asset_ids": [asset_id],
                },
            )
            assert blocked_batch.status_code == 409, blocked_batch.text
            assert blocked_batch.json()["detail"]["code"] == "CHANGE_FREEZE_ACTIVE"

            db = SessionLocal()
            try:
                blocked_audits = (
                    db.query(AuditLog)
                    .filter(AuditLog.action == "CHANGE_FREEZE_BLOCKED")
                    .order_by(AuditLog.id.desc())
                    .limit(4)
                    .all()
                )
                assert len(blocked_audits) >= 2
                assert all("should-not-apply" not in (row.detail or "") for row in blocked_audits)
            finally:
                db.close()

            ticket_id, ticket_no = _create_ticket(client, headers)
            allowed = client.put(
                f"/api/v1/infra/hosts/{host_id}",
                headers=headers,
                json={"role": "approved-role", "change_ticket": ticket_no},
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["role"] == "approved-role"

            allowed_batch = client.post(
                "/api/v1/batch/jobs",
                headers=headers,
                json={
                    "name": f"freeze-exempt-{uuid.uuid4().hex[:6]}",
                    "command": "uptime",
                    "target_asset_ids": [asset_id],
                    "change_ticket": ticket_no.lower(),
                },
            )
            assert allowed_batch.status_code == 200, allowed_batch.text

            db = SessionLocal()
            try:
                accepted = (
                    db.query(AuditLog)
                    .filter(AuditLog.action == "CHANGE_CONTROL_ALLOWED", AuditLog.detail.contains(ticket_no))
                    .count()
                )
                assert accepted >= 2
            finally:
                db.close()
            assert client.post(f"/api/v1/infra/change-tickets/{ticket_id}/revoke", headers=headers).status_code == 200
        finally:
            client.post(f"/api/v1/infra/change-windows/{window_id}/disable", headers=headers)
            _cleanup_host(cluster_id, host_id)
            _clear_change_control()


def test_require_change_ticket_switch_and_ticket_status_validation(monkeypatch):
    _clear_change_control()
    with TestClient(infra_app) as client:
        headers = _login(client)
        cluster_id, host_id = _setup_host(client, headers)
        monkeypatch.setattr(settings, "REQUIRE_CHANGE_TICKET", True)
        try:
            refused = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"role": "needs-cr"}
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["code"] == "CHANGE_TICKET_REQUIRED"

            assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
            asset_id = next(a["id"] for a in assets if a["auth_type"] == "simulated")
            refused_batch = client.post(
                "/api/v1/batch/jobs",
                headers=headers,
                json={
                    "name": f"cr-required-{uuid.uuid4().hex[:6]}",
                    "command": "reboot",
                    "target_asset_ids": [asset_id],
                    "confirm": True,
                },
            )
            assert refused_batch.status_code == 409, refused_batch.text
            assert refused_batch.json()["detail"]["code"] == "CHANGE_TICKET_REQUIRED"

            expired_id, expired_no = _create_ticket(
                client,
                headers,
                starts_delta=timedelta(minutes=-10),
                ends_delta=timedelta(minutes=-1),
            )
            expired = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"role": "x", "change_ticket": expired_no}
            )
            assert expired.status_code == 409 and expired.json()["detail"]["code"] == "CHANGE_TICKET_EXPIRED"

            unknown = client.put(
                f"/api/v1/infra/hosts/{host_id}",
                headers=headers,
                json={"role": "x", "change_ticket": "CR-DOES-NOT-EXIST"},
            )
            assert unknown.status_code == 409 and unknown.json()["detail"]["code"] == "CHANGE_TICKET_UNKNOWN"

            valid_id, valid_no = _create_ticket(client, headers)
            assert client.post(f"/api/v1/infra/change-tickets/{valid_id}/revoke", headers=headers).status_code == 200
            revoked = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"role": "x", "change_ticket": valid_no}
            )
            assert revoked.status_code == 409 and revoked.json()["detail"]["code"] == "CHANGE_TICKET_NOT_ACTIVE"

            allowed_id, allowed_no = _create_ticket(client, headers)
            allowed = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"role": "cr-role", "change_ticket": allowed_no}
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["role"] == "cr-role"
            assert expired_id != valid_id and allowed_id != valid_id
        finally:
            _cleanup_host(cluster_id, host_id)
            _clear_change_control()


def test_terminal_guard_neutralizes_blocked_lines_and_never_logs_raw_input():
    from backend.infra_ops.bastion_guard import TerminalInputGuard

    guard = TerminalInputGuard()
    safe, no_hits = guard.filter("uptime\r\n")
    assert safe == "uptime\r\n" and no_hits == []
    filtered, hits = guard.filter("rm -rf / # password=TOP-SECRET-123\r\n")
    assert hits and hits[0].rule_id.startswith("SSH-BLOCK-")
    assert "\x03" in filtered and "\r" not in filtered and "\n" not in filtered
    assert "TOP-SECRET-123" not in hits[0].reason


def test_interactive_ssh_blocks_high_risk_command_and_writes_session_rule_audit():
    marker = f"TopSecret{uuid.uuid4().hex}"
    safe_marker = f"safe-echo-{uuid.uuid4().hex[:8]}"
    with TestClient(infra_app) as client:
        headers = _login(client)
        assets = client.get("/api/v1/cmdb/assets", headers=headers).json()
        sim = next(a for a in assets if a["auth_type"] == "simulated" and a["status"] != "offline")
        ticket = client.post(
            "/api/v1/auth/ws-ticket",
            headers=headers,
            json={"purpose": "ssh", "asset_id": sim["id"]},
        ).json()["ticket"]
        with client.websocket_connect(f"/ws/ssh/{sim['id']}?ticket={ticket}") as ws:
            banner = ws.receive_text()
            assert "AETHER-OPS WEB SSH TERMINAL" in banner
            ws.send_text(f"rm -rf / # password={marker}\r")
            blocked_output = ""
            for _ in range(80):
                blocked_output += ws.receive_text()
                if "SECURITY" in blocked_output and "^C" in blocked_output:
                    break
            assert "SECURITY" in blocked_output
            assert "exit_code=0" not in blocked_output
            assert "Executed 'rm" not in blocked_output

            ws.send_text(f"echo {safe_marker}\r")
            safe_output = ""
            for _ in range(80):
                safe_output += ws.receive_text()
                if safe_marker in safe_output:
                    break
            assert safe_marker in safe_output

    db = SessionLocal()
    try:
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "SSH_COMMAND_BLOCKED", AuditLog.target == sim["hostname"])
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert audit is not None
        assert audit.status == "failed"
        assert "SSH-" in (audit.detail or "") and "session_id=" in (audit.detail or "")
        assert marker not in (audit.detail or "")
        assert "rm -rf" not in (audit.detail or "")
        leaked = db.query(AuditLog).filter(AuditLog.detail.contains(marker)).count()
        assert leaked == 0
        assert (
            db.query(AuditLog)
            .filter(AuditLog.action == "SSH_COMMAND", AuditLog.detail.contains(safe_marker))
            .count()
            >= 1
        )
    finally:
        db.close()
