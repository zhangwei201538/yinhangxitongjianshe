import os
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import login_ip_limiter, login_limiter
from backend.main import app
from backend.services import batch_service
from backend.services.audit_service import record_audit
from backend.models.models import AuditLog


# ---------- P0-1: local batch execution environment ----------
def test_local_batch_exec_does_not_inherit_backend_secrets(monkeypatch):
    monkeypatch.setenv("OPS_SECRET_KEY", "leak-me-secret")
    monkeypatch.setenv("OPS_DATA_KEY", "leak-me-data-key")
    monkeypatch.setenv("OPS_DATABASE_URL", "postgresql://svc:S3cret@10.0.0.5/ops")
    monkeypatch.setenv("REDIS_PASSWORD", "redis-password")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))

    captured = {}

    def fake_popen(*args, **kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop before spawning")

    monkeypatch.setattr(batch_service.subprocess, "Popen", fake_popen)
    code, _out, _err = batch_service._execute_local("echo hello")
    assert code == 1
    env = captured["env"]
    for leaked in ("OPS_SECRET_KEY", "OPS_DATA_KEY", "OPS_DATABASE_URL", "REDIS_PASSWORD"):
        assert leaked not in env
    assert env.get("PATH") == os.environ.get("PATH")


# ---------- P0-3: login input bounds / audit truncation ----------
def test_login_rejects_oversized_username_and_password():
    with TestClient(app) as client:
        long_username = client.post(
            "/api/v1/auth/login", json={"username": "u" * 65, "password": "x"}
        )
        assert long_username.status_code == 422
        long_password = client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "p" * 257}
        )
        assert long_password.status_code == 422


def test_record_audit_truncates_attacker_controlled_username():
    long_name = "x" * 200
    db = SessionLocal()
    try:
        entry = record_audit(
            db,
            username=long_name,
            module="AUTH",
            action="USER_LOGIN_FAILED",
            target=long_name,
            status="failed",
        )
        assert entry.username == "x" * 64
        assert len(entry.username) == 64
    finally:
        db.query(AuditLog).filter(AuditLog.action == "USER_LOGIN_FAILED", AuditLog.username == "x" * 64).delete()
        db.commit()
        db.close()


def test_unknown_username_still_runs_a_dummy_password_verification(monkeypatch):
    calls = []
    from backend.api import auth as auth_api

    real_verify = auth_api.verify_password

    def recording_verify(password, stored_hash):
        calls.append(stored_hash)
        return real_verify(password, stored_hash)

    monkeypatch.setattr(auth_api, "verify_password", recording_verify)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/login",
            json={"username": f"no-such-user-{uuid.uuid4().hex[:8]}", "password": "whatever"},
        )
    assert resp.status_code == 401
    assert len(calls) == 1
    assert calls[0] == auth_api._DUMMY_PASSWORD_HASH


def test_per_ip_aggregate_login_limit_blocks_password_spraying(monkeypatch):
    monkeypatch.setattr(login_ip_limiter, "max_failures", 3)
    login_ip_limiter.reset("testclient")
    try:
        with TestClient(app) as client:
            for index in range(3):
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"username": f"spray-{index}-{uuid.uuid4().hex[:6]}", "password": "bad"},
                )
                assert resp.status_code == 401
            # Each username is far below its own limit; the aggregate IP budget blocks.
            blocked = client.post(
                "/api/v1/auth/login", json={"username": "admin", "password": "admin123"}
            )
            assert blocked.status_code == 429
    finally:
        login_ip_limiter.reset("testclient")
        login_limiter.reset("testclient|admin")
