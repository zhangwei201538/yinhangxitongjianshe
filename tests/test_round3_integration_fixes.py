"""Round-3 merge-rehearsal integration regression checks.

Covers cross-branch gaps found when merging feat/standalone-dsh and
feat/standalone-antigravity: standalone host router mounts, dual-control verifier
contract, auditor audit-chain verification, and the WORM export endpoint.
"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from backend.aam_portal.main import app as aam_app
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.infra_ops.main import app as infra_app
from backend.models.models import User
from backend.obs_collab.main import app as obs_app
from backend.release_audit_hub.main import app as audit_app

USER_PASS = "BankInteg!2026"


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _make_user(role: str) -> dict[str, str]:
    db = SessionLocal()
    try:
        username = f"int_{role}_{uuid.uuid4().hex[:6]}"
        db.add(
            User(
                username=username,
                full_name=f"Integration {role}",
                email=f"{username}@bank.internal",
                password_hash=hash_password(USER_PASS),
                role=role,
                is_active=True,
            )
        )
        db.commit()
        return {"username": username, "password": USER_PASS}
    finally:
        db.close()


def test_standalone_hosts_mount_round3_cross_domain_routes():
    # obs renders ServicePortalView -> must serve /api/v1/portal/*
    with TestClient(obs_app) as client:
        assert client.get("/api/v1/portal/status-page").status_code == 401
        headers = _login(client)
        assert client.get("/api/v1/portal/status-page", headers=headers).status_code == 200

    # audit renders the compliance/audit workbench and change approval dual-control modal
    with TestClient(audit_app) as client:
        assert client.get("/api/v1/pam/sessions").status_code == 401
        headers = _login(client)
        assert client.get("/api/v1/pam/sessions", headers=headers).status_code == 200
        assert client.get("/api/v1/aam/audit/verify", headers=headers).status_code == 200
        # AAM management APIs stay AAM-only
        assert client.get("/api/v1/aam/clients", headers=headers).status_code == 404

    # infra renders SshView (dual-control modal) -> shared AAM endpoints mounted
    with TestClient(infra_app) as client:
        headers = _login(client)
        created = client.post(
            "/api/v1/aam/dual-control/challenge",
            headers=headers,
            json={"action": "ssh:prod_login", "resource_id": f"prod-int-{uuid.uuid4().hex[:4]}"},
        )
        assert created.status_code == 201, created.text
        assert client.get("/api/v1/aam/clients", headers=headers).status_code == 404
        assert client.get("/api/v1/aam/triad-roles", headers=headers).status_code == 404


def test_dual_control_verify_accepts_hard_gate_approver_token_and_aliases():
    requester = _make_user("operator")
    approver = _make_user("operator")
    resource = f"prod-int-{uuid.uuid4().hex[:4]}"
    with TestClient(aam_app) as client:
        req_h = _login(client, requester["username"], requester["password"])
        app_h = _login(client, approver["username"], approver["password"])
        challenge = client.post(
            "/api/v1/aam/dual-control/challenge",
            headers=req_h,
            json={"action": "ssh:prod_login", "resource_id": resource},
        )
        assert challenge.status_code == 201, challenge.text
        approved = client.post(
            "/api/v1/aam/dual-control/approve",
            headers=app_h,
            json={
                "challenge_id": challenge.json()["challenge_id"],
                "approver_password": approver["password"],
                "comment": "合并演练双人复核",
            },
        )
        assert approved.status_code == 200, approved.text
        token = approved.json()["approval_token"]

        # Shape sent by backend.services.dual_control.AamDualControlVerifier:
        # the opaque approval token itself is the bearer and operation/target/username are aliases.
        verified = client.post(
            "/api/v1/aam/dual-control/verify",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "token": token,
                "approval_token": token,
                "username": requester["username"],
                "operation": "ssh:prod_login",
                "target": resource,
            },
        )
        assert verified.status_code == 200, verified.text
        body = verified.json()
        assert body["valid"] is True and body["consumed"] is True

        replay = client.post(
            "/api/v1/aam/dual-control/verify",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "approval_token": token,
                "operation": "ssh:prod_login",
                "target": resource,
                "username": requester["username"],
            },
        )
        assert replay.status_code == 409, replay.text


def test_aam_audit_verify_allows_auditor_role_but_not_viewer():
    auditor = _make_user("auditor")
    viewer = _make_user("viewer")
    with TestClient(aam_app) as client:
        auditor_h = _login(client, auditor["username"], auditor["password"])
        viewer_h = _login(client, viewer["username"], viewer["password"])
        ok = client.get("/api/v1/aam/audit/verify", headers=auditor_h)
        assert ok.status_code == 200, ok.text
        assert "ok" in ok.json()
        assert client.get("/api/v1/aam/audit/verify", headers=viewer_h).status_code == 403


def test_existing_download_endpoints_accept_one_time_download_ticket():
    # api.download() always mints a ticket and then lets the browser GET without a bearer header.
    with TestClient(audit_app) as client:
        headers = _login(client)
        for path in ("/api/v1/audit/export", "/api/v1/variables/excel/template"):
            issued = client.post("/api/v1/auth/download-ticket", headers=headers, json={"path": path})
            assert issued.status_code == 200, issued.text
            ticket = issued.json()["ticket"]
            downloaded = client.get(path, params={"ticket": ticket})
            assert downloaded.status_code == 200, (path, downloaded.text[:200])
            assert client.get(path, params={"ticket": ticket}).status_code == 401


def test_worm_export_streams_archive_via_bearer_and_download_ticket(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "COMPLIANCE_ARCHIVE_DIR", tmp_path, raising=False)
    with TestClient(audit_app) as client:
        headers = _login(client)
        direct = client.get("/api/v1/compliance/worm/export", headers=headers)
        assert direct.status_code == 200, direct.text
        assert direct.headers["content-type"] == "application/zip"
        assert direct.content[:2] == b"PK"

        issued = client.post(
            "/api/v1/auth/download-ticket",
            headers=headers,
            json={"path": "/api/v1/compliance/worm/export"},
        )
        assert issued.status_code == 200, issued.text
        ticket = issued.json()["ticket"]
        streamed = client.get("/api/v1/compliance/worm/export", params={"ticket": ticket})
        assert streamed.status_code == 200, streamed.text
        assert streamed.content[:2] == b"PK"
        # One-time ticket cannot be replayed
        assert client.get("/api/v1/compliance/worm/export", params={"ticket": ticket}).status_code == 401
