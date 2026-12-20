"""Round-3 D-32: audit separation, streaming compliance storage, pool and password hardening."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal, build_engine_options
from backend.core.security import hash_password, password_needs_rehash, verify_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import AuditLog, User


def _ensure_user(role: str) -> tuple[str, str]:
    username = f"d32_{role}_{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=username,
                password_hash=hash_password("D32-Passw0rd!"),
                full_name=username,
                role=role,
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    return username, "D32-Passw0rd!"


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_viewer_cannot_read_pam_recordings_but_auditors_and_admins_can(tmp_path, monkeypatch):
    from backend.services.session_recording import AsciicastRecorder

    monkeypatch.setattr(settings, "SSH_RECORDING_DIR", tmp_path, raising=False)
    recorder = AsciicastRecorder(
        session_id="d32-recording-001",
        username="pam_user",
        asset_id=7,
        asset_name="core-pay-01",
        client_ip="127.0.0.1",
        output_dir=tmp_path,
    )
    recorder.record_output("$ echo audit-only\r\n")
    recorder.close()

    viewer_name, viewer_pw = _ensure_user("viewer")
    auditor_name, auditor_pw = _ensure_user("auditor")
    sec_name, sec_pw = _ensure_user("sec_admin")
    sys_name, sys_pw = _ensure_user("sys_admin")
    with TestClient(app) as client:
        viewer = _login(client, viewer_name, viewer_pw)
        auditor = _login(client, auditor_name, auditor_pw)
        sec_admin = _login(client, sec_name, sec_pw)
        sys_admin = _login(client, sys_name, sys_pw)
        admin = _login(client, "admin", "admin123")

        for url in (
            "/api/v1/pam/sessions",
            "/api/v1/pam/sessions/d32-recording-001/replay",
            "/api/v1/pam/sessions/d32-recording-001/download",
        ):
            denied = client.get(url, headers=viewer)
            assert denied.status_code == 403, (url, denied.text)
        assert client.get("/api/v1/audit/logs", headers=viewer).status_code == 403
        assert client.get("/api/v1/compliance/bundles", headers=viewer).status_code == 403

        for headers in (admin, auditor, sec_admin, sys_admin):
            assert client.get("/api/v1/pam/sessions", headers=headers).status_code == 200
        assert client.get("/api/v1/audit/logs", headers=auditor).status_code == 200
        assert client.get("/api/v1/audit/verify", headers=sec_admin).status_code == 200
        assert client.get("/api/v1/compliance/bundles", headers=sys_admin).status_code == 200
        # Audit-only roles cannot perform operator writes.
        assert (
            client.post(
                "/api/v1/batch/jobs",
                headers=auditor,
                json={"name": "auditor-write", "command": "id", "target_asset_ids": [1]},
            ).status_code
            == 403
        )

    db = SessionLocal()
    try:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.username == viewer_name, AuditLog.action == "RECORDING_ACCESS_DENIED")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert row is not None and row.module == "PAM" and row.status == "failed"
    finally:
        db.close()


def test_compliance_metadata_avoids_hashing_on_list_and_download_uses_ticket_once(tmp_path, monkeypatch):
    from backend.api import compliance as compliance_api
    from backend.release_audit.compliance_bundle import bundle_sidecar_path

    monkeypatch.setattr(settings, "COMPLIANCE_ARCHIVE_DIR", tmp_path, raising=False)
    now = utc_now()
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        exported = client.post(
            "/api/v1/compliance/bundles",
            headers=admin,
            json={"start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()},
        )
        assert exported.status_code == 201, exported.text
        item = exported.json()["item"]
        filename = item["filename"]
        archive = tmp_path / filename
        meta_path = bundle_sidecar_path(archive)
        assert meta_path.exists()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        assert meta["bundle_id"] == item["bundle_id"]
        assert meta["archive_sha256"] == item["archive_sha256"]
        assert meta["size_bytes"] == archive.stat().st_size
        assert meta["valid"] is True and meta["range"] == item["range"]

        def _must_not_rehash(_path):
            raise AssertionError("GET /compliance/bundles must not call full archive verification")

        original_verify = compliance_api.verify_compliance_bundle
        monkeypatch.setattr(compliance_api, "verify_compliance_bundle", _must_not_rehash)
        listed = client.get("/api/v1/compliance/bundles", headers=admin)
        assert listed.status_code == 200, listed.text
        cached = next(entry for entry in listed.json()["items"] if entry["filename"] == filename)
        assert cached["valid"] is True and cached["archive_sha256"] == item["archive_sha256"]
        assert cached["bundle_id"] == item["bundle_id"] and cached["range"] == item["range"]
        monkeypatch.setattr(compliance_api, "verify_compliance_bundle", original_verify)

        download_url = f"/api/v1/compliance/bundles/{filename}/download"
        ticket_response = client.post("/api/v1/auth/download-ticket", headers=admin, json={"path": download_url})
        assert ticket_response.status_code == 200, ticket_response.text
        ticket = ticket_response.json()["ticket"]
        assert ticket_response.json()["expires_in"] == 60
        native = client.get(download_url, params={"ticket": ticket})
        assert native.status_code == 200 and native.content[:2] == b"PK"
        assert native.headers.get("x-content-type-options") == "nosniff"
        assert native.headers.get("cache-control") == "no-store"
        replay = client.get(download_url, params={"ticket": ticket})
        assert replay.status_code == 401

        # A ticket is bound to the exact path; requesting another archive cannot consume it.
        export_second = client.post(
            "/api/v1/compliance/bundles",
            headers=admin,
            json={"start": (now - timedelta(hours=1)).isoformat(), "end": (now + timedelta(hours=1)).isoformat()},
        )
        second_url = f"/api/v1/compliance/bundles/{export_second.json()['item']['filename']}/download"
        ticket2 = client.post(
            "/api/v1/auth/download-ticket", headers=admin, json={"path": download_url}
        ).json()["ticket"]
        wrong = client.get(second_url, params={"ticket": ticket2})
        assert wrong.status_code == 401
        assert client.get(download_url, params={"ticket": ticket2}).status_code == 401

        # Ticket download still enforces the role, not just bearer issuance.
        viewer_name, viewer_pw = _ensure_user("viewer")
        viewer = _login(client, viewer_name, viewer_pw)
        viewer_ticket = client.post(
            "/api/v1/auth/download-ticket", headers=viewer, json={"path": download_url}
        ).json()["ticket"]
        denied = client.get(download_url, params={"ticket": viewer_ticket})
        assert denied.status_code == 403

    db = SessionLocal()
    try:
        assert (
            db.query(AuditLog)
            .filter(AuditLog.username == viewer_name, AuditLog.action == "DOWNLOAD_ACCESS_DENIED")
            .count()
            >= 1
        )
    finally:
        db.close()


def test_uploaded_bundle_is_streamed_with_hard_size_limit(monkeypatch):
    from backend.api import compliance as compliance_api

    monkeypatch.setattr(compliance_api, "MAX_BUNDLE_BYTES", 32)
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin123")
        response = client.post(
            "/api/v1/compliance/bundles/verify",
            headers=admin,
            content=b"x" * 64,
        )
        assert response.status_code == 413, response.text
        accepted = client.post(
            "/api/v1/compliance/bundles/verify",
            headers=admin,
            content=b"not-a-zip",
        )
        assert accepted.status_code == 200 and accepted.json()["ok"] is False


def test_pbkdf2_work_factor_and_legacy_login_upgrade(monkeypatch):
    salt = "legacy-salt"
    legacy_digest = hashlib.pbkdf2_hmac("sha256", b"Legacy-Pass1!", salt.encode(), 100_000).hex()
    legacy_hash = f"pbkdf2_sha256${salt}${legacy_digest}"
    assert verify_password("Legacy-Pass1!", legacy_hash)
    assert not verify_password("wrong", legacy_hash)
    assert password_needs_rehash(legacy_hash)

    current_hash = hash_password("Current-Pass1!")
    parts = current_hash.split("$")
    assert parts[0] == "pbkdf2_sha256" and int(parts[1]) == settings.PASSWORD_HASH_ITERATIONS == 600_000
    assert verify_password("Current-Pass1!", current_hash)
    assert not password_needs_rehash(current_hash)

    username = f"d32legacy_{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=username,
                password_hash=legacy_hash,
                full_name=username,
                role="viewer",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        response = client.post("/api/v1/auth/login", json={"username": username, "password": "Legacy-Pass1!"})
        assert response.status_code == 200, response.text
    db = SessionLocal()
    try:
        row = db.query(User).filter(User.username == username).first()
        assert row is not None and row.password_hash != legacy_hash
        assert int(row.password_hash.split("$")[1]) == settings.PASSWORD_HASH_ITERATIONS
        assert verify_password("Legacy-Pass1!", row.password_hash)
    finally:
        db.close()


def test_non_sqlite_engine_pool_and_statement_timeout_are_bounded(monkeypatch):
    monkeypatch.setattr(settings, "DB_POOL_SIZE", 12, raising=False)
    monkeypatch.setattr(settings, "DB_MAX_OVERFLOW", 7, raising=False)
    monkeypatch.setattr(settings, "DB_POOL_RECYCLE", 900, raising=False)
    monkeypatch.setattr(settings, "DB_POOL_TIMEOUT", 17, raising=False)
    monkeypatch.setattr(settings, "DB_STATEMENT_TIMEOUT_MS", 4500, raising=False)
    pg = build_engine_options("postgresql+psycopg2://u:p@db:5432/ops")
    assert pg["pool_size"] == 12 and pg["max_overflow"] == 7
    assert pg["pool_recycle"] == 900 and pg["pool_timeout"] == 17
    assert pg["connect_args"]["options"] == "-c statement_timeout=4500"
    sqlite = build_engine_options("sqlite:///tmp.db")
    assert "pool_size" not in sqlite and sqlite["connect_args"] == {"check_same_thread": False}
