"""DSH-3: release approval maker-checker SoD, atomic review and freeze windows."""
from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditLog, User
from backend.models.release_audit import ReleaseProductionApproval

APPROVAL_URL = "/api/v1/release-audit/approvals"


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _new_admin() -> tuple[str, str]:
    username = f"sod_{uuid.uuid4().hex[:12]}"
    password = "SoD-Admin-Pass-2026!"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                full_name="SoD Reviewer",
                role="admin",
                email=f"{username}@bank.local",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    return username, password


def _submit(client: TestClient, headers: dict[str, str], application: str) -> dict:
    response = client.post(
        APPROVAL_URL,
        headers=headers,
        json={
            "application": application,
            "release_date": "2026-12-31",
            "title": "Production change",
            "document_content": "Change and rollback plan",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["item"]


def _review(client: TestClient, headers: dict[str, str], approval_id: int, decision: str = "approved"):
    return client.post(
        f"{APPROVAL_URL}/{approval_id}/review",
        headers=headers,
        json={"decision": decision, "comment": "reviewed"},
    )


def test_same_user_cannot_self_approve_and_denial_is_audited():
    application = f"sod-self-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        approval = _submit(client, admin_headers, application)
        response = _review(client, admin_headers, approval["id"])
        assert response.status_code == 403, response.text
        assert "提交人" in response.json()["detail"]
    db = SessionLocal()
    try:
        row = db.get(ReleaseProductionApproval, approval["id"])
        assert row is not None and row.status == "pending" and row.reviewed_by is None
        denied = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "RELEASE_APPROVAL_SOD_DENIED",
                AuditLog.status == "failure",
                AuditLog.target == f"approval#{approval['id']}",
            )
            .all()
        )
        assert len(denied) == 1
    finally:
        db.close()


def test_different_admin_can_approve_pending_submission():
    application = f"sod-ok-{uuid.uuid4().hex[:8]}"
    reviewer, password = _new_admin()
    with TestClient(app) as client:
        submitter_headers = _login(client, "admin", "admin123")
        reviewer_headers = _login(client, reviewer, password)
        approval = _submit(client, submitter_headers, application)
        response = _review(client, reviewer_headers, approval["id"])
        assert response.status_code == 200, response.text
        item = response.json()["item"]
        assert item["status"] == "approved" and item["reviewed_by"] == reviewer
    db = SessionLocal()
    try:
        approved = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "RELEASE_APPROVAL_REVIEW",
                AuditLog.status == "success",
                AuditLog.target == f"{application}/2026-12-31#{approval['id']}",
            )
            .count()
        )
        assert approved >= 1
    finally:
        db.close()


def test_concurrent_review_allows_exactly_one_winner():
    application = f"sod-race-{uuid.uuid4().hex[:8]}"
    reviewer_count = 5
    credentials = [_new_admin() for _ in range(reviewer_count)]
    with TestClient(app) as client:
        approver_headers = _login(client, "admin", "admin123")
        approval = _submit(client, approver_headers, application)
        reviewer_headers = [_login(client, username, password) for username, password in credentials]
        barrier = threading.Barrier(reviewer_count)

        def attempt(headers: dict[str, str]):
            barrier.wait(timeout=10)
            response = _review(client, headers, approval["id"])
            return response.status_code

        with ThreadPoolExecutor(max_workers=reviewer_count) as pool:
            statuses = list(pool.map(attempt, reviewer_headers))
        assert statuses.count(200) == 1, statuses
        assert set(statuses) <= {200, 400, 409}, statuses
    db = SessionLocal()
    try:
        row = db.get(ReleaseProductionApproval, approval["id"])
        assert row is not None and row.status == "approved"
        success_audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "RELEASE_APPROVAL_REVIEW",
                AuditLog.target == f"{application}/2026-12-31#{approval['id']}",
            )
            .count()
        )
        assert success_audits == 1
    finally:
        db.close()


def test_freeze_window_blocks_production_releases_until_disabled():
    suffix = uuid.uuid4().hex[:8]
    application = f"freeze-app-{suffix}"
    now = datetime.now(UTC)
    with TestClient(app) as client:
        headers = _login(client, "admin", "admin123")
        created = client.post(
            "/api/v1/release-audit/freeze-windows",
            headers=headers,
            json={
                "name": f"Year-end freeze {suffix}",
                "reason": "Annual close",
                "application": application,
                "starts_at": (now - timedelta(minutes=1)).isoformat(),
                "ends_at": (now + timedelta(hours=1)).isoformat(),
            },
        )
        assert created.status_code == 201, created.text
        window = created.json()["item"]
        assert window["active"] is True
        current = client.get(
            "/api/v1/release-audit/freeze-windows/current",
            headers=headers,
            params={"application": application},
        )
        assert current.status_code == 200 and current.json()["frozen"] is True

        production = client.post(
            "/api/v1/release-audit/standard-pipelines",
            headers=headers,
            json={
                "name": f"prod-pipeline-{suffix}",
                "pipeline_type": "production",
                "description": "freeze hook",
                "stages": [{"name": "deploy", "duration_ms": 100}],
            },
        )
        assert production.status_code == 200, production.text
        blocked = client.post(
            f"/api/v1/release-audit/standard-pipelines/{production.json()['item']['id']}/deploy",
            headers=headers,
            json={"application": application, "release_date": "2026-12-31"},
        )
        assert blocked.status_code == 409 and "封板" in blocked.json()["detail"]
        blocked_batch = client.post(
            "/api/v1/release-audit/batch-deployments",
            headers=headers,
            json={
                "application": application,
                "release_date": "2026-12-31",
                "environment": "production",
                "hostnames": ["prod-node-1"],
            },
        )
        assert blocked_batch.status_code == 409 and "封板" in blocked_batch.json()["detail"]

        mock = client.post(
            "/api/v1/release-audit/standard-pipelines",
            headers=headers,
            json={
                "name": f"mock-pipeline-{suffix}",
                "pipeline_type": "mock_test",
                "description": "not a production release",
                "stages": [{"name": "test", "duration_ms": 100}],
            },
        )
        mock_run = client.post(
            f"/api/v1/release-audit/standard-pipelines/{mock.json()['item']['id']}/deploy",
            headers=headers,
            json={"application": application, "release_date": "2026-12-31"},
        )
        assert mock_run.status_code == 200, mock_run.text

        disabled = client.post(
            f"/api/v1/release-audit/freeze-windows/{window['id']}/disable",
            headers=headers,
        )
        assert disabled.status_code == 200 and disabled.json()["item"]["enabled"] is False
        current_after = client.get(
            "/api/v1/release-audit/freeze-windows/current",
            headers=headers,
            params={"application": application},
        )
        assert current_after.json()["frozen"] is False
        after = client.post(
            f"/api/v1/release-audit/standard-pipelines/{production.json()['item']['id']}/deploy",
            headers=headers,
            json={"application": application, "release_date": "2026-12-31"},
        )
        assert after.status_code == 409 and "投产" in after.json()["detail"]
