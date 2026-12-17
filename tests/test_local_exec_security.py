import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core import config
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User

ROOT = Path(__file__).resolve().parents[1]


def _headers(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _headers(client, "admin", "admin123")


def _ensure_operator(username: str = "pytest_local_operator") -> dict:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if not user:
            db.add(
                User(
                    username=username,
                    password_hash=hash_password("pw-123456"),
                    role="operator",
                    full_name=username,
                )
            )
            db.commit()
    finally:
        db.close()
    return {"username": username, "password": "pw-123456"}


def _operator(client: TestClient) -> dict:
    creds = _ensure_operator()
    return _headers(client, creds["username"], creds["password"])


def _create_asset(client: TestClient, headers: dict, hostname: str, auth_type: str, ip: str) -> int:
    resp = client.post(
        "/api/v1/cmdb/assets",
        headers=headers,
        json={"hostname": hostname, "ip": ip, "auth_type": auth_type},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _delete_asset(client: TestClient, headers: dict, asset_id: int) -> None:
    client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)


def _latest_permission_denied(target: str):
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog.status, AuditLog.detail, AuditLog.target)
            .filter(
                AuditLog.module == "AUTH",
                AuditLog.action == "PERMISSION_DENIED",
                AuditLog.target == target,
            )
            .order_by(AuditLog.id.desc())
            .first()
        )
    finally:
        db.close()


def test_env_bool_parsing_and_defaults(monkeypatch):
    monkeypatch.delenv("OPS_TEST_BOOL_SETTING", raising=False)
    assert config._env_bool("OPS_TEST_BOOL_SETTING", False) is False
    assert config._env_bool("OPS_TEST_BOOL_SETTING", True) is True

    for raw in ("true", "True", "TRUE", " true "):
        monkeypatch.setenv("OPS_TEST_BOOL_SETTING", raw)
        assert config._env_bool("OPS_TEST_BOOL_SETTING", False) is True

    for raw in ("false", "False", "FALSE", " false "):
        monkeypatch.setenv("OPS_TEST_BOOL_SETTING", raw)
        assert config._env_bool("OPS_TEST_BOOL_SETTING", True) is False

    for raw in ("", "  ", "abc", "1", "yes"):
        monkeypatch.setenv("OPS_TEST_BOOL_SETTING", raw)
        assert config._env_bool("OPS_TEST_BOOL_SETTING", False) is False
        assert config._env_bool("OPS_TEST_BOOL_SETTING", True) is True


def test_allow_local_exec_default_is_false():
    env = dict(os.environ)
    env.pop("OPS_ALLOW_LOCAL_EXEC", None)
    result = subprocess.run(
        [sys.executable, "-c", "from backend.core.config import Settings; print(Settings.ALLOW_LOCAL_EXEC)"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


def test_insecure_defaults_warn_only_when_local_exec_enabled(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True)
    assert any("OPS_ALLOW_LOCAL_EXEC" in warning for warning in settings.insecure_defaults())

    monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False)
    assert not any("OPS_ALLOW_LOCAL_EXEC" in warning for warning in settings.insecure_defaults())


def test_operator_cannot_create_local_asset_and_audit_is_written():
    with TestClient(app) as client:
        operator = _operator(client)
        hostname = f"local-create-{uuid.uuid4().hex[:8]}"
        resp = client.post(
            "/api/v1/cmdb/assets",
            headers=operator,
            json={"hostname": hostname, "ip": "10.86.0.1", "auth_type": "local"},
        )
        assert resp.status_code == 403, resp.text
        assert "admin" in resp.json()["detail"]

        db = SessionLocal()
        try:
            assert db.query(ServerAsset).filter(ServerAsset.hostname == hostname).count() == 0
        finally:
            db.close()

        audit = _latest_permission_denied("POST /api/v1/cmdb/assets")
        assert audit is not None
        assert audit[0] == "failed"
        assert "operator" in audit[1] and "admin" in audit[1]


def test_operator_cannot_convert_asset_to_local_and_audit_is_written():
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        hostname = f"local-convert-{uuid.uuid4().hex[:8]}"
        asset_id = _create_asset(client, admin, hostname, "simulated", "10.86.0.2")
        try:
            resp = client.put(f"/api/v1/cmdb/assets/{asset_id}", headers=operator, json={"auth_type": "local"})
            assert resp.status_code == 403, resp.text
            assert "admin" in resp.json()["detail"]

            current = next(a for a in client.get("/api/v1/cmdb/assets", headers=admin).json() if a["id"] == asset_id)
            assert current["auth_type"] == "simulated"

            audit = _latest_permission_denied(f"PUT /api/v1/cmdb/assets/{asset_id}")
            assert audit is not None
            assert audit[0] == "failed"
            assert "operator" in audit[1] and "admin" in audit[1]
        finally:
            _delete_asset(client, admin, asset_id)


def test_operator_cannot_modify_existing_local_asset_but_admin_can():
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        hostname = f"local-edit-{uuid.uuid4().hex[:8]}"
        asset_id = _create_asset(client, admin, hostname, "local", "127.0.0.1")
        try:
            denied = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=operator,
                json={"description": "operator should not change this"},
            )
            assert denied.status_code == 403, denied.text
            assert "admin" in denied.json()["detail"]

            current = next(a for a in client.get("/api/v1/cmdb/assets", headers=admin).json() if a["id"] == asset_id)
            assert current["auth_type"] == "local"
            assert current["description"] != "operator should not change this"

            audit = _latest_permission_denied(f"PUT /api/v1/cmdb/assets/{asset_id}")
            assert audit is not None
            assert audit[0] == "failed"
            assert "operator" in audit[1] and "admin" in audit[1]

            allowed = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=admin,
                json={"description": "admin updated"},
            )
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["auth_type"] == "local"
            assert allowed.json()["description"] == "admin updated"
        finally:
            _delete_asset(client, admin, asset_id)


def test_operator_cannot_update_non_local_asset():
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        hostname = f"normal-edit-{uuid.uuid4().hex[:8]}"
        asset_id = _create_asset(client, admin, hostname, "simulated", "10.86.0.3")
        try:
            resp = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=operator,
                json={"group_name": "operator-updated-group"},
            )
            assert resp.status_code == 403, resp.text
            current = next(a for a in client.get("/api/v1/cmdb/assets", headers=admin).json() if a["id"] == asset_id)
            assert current["group_name"] != "operator-updated-group"
            assert current["auth_type"] == "simulated"
        finally:
            _delete_asset(client, admin, asset_id)


def test_batch_on_local_asset_still_forbidden_when_switch_is_off(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False)
    with TestClient(app) as client:
        admin = _admin(client)
        hostname = f"local-batch-{uuid.uuid4().hex[:8]}"
        asset_id = _create_asset(client, admin, hostname, "local", "127.0.0.1")
        try:
            resp = client.post(
                "/api/v1/batch/jobs",
                headers=admin,
                json={
                    "name": f"local-batch-{hostname}",
                    "execution_type": "command",
                    "command": "echo ok",
                    "target_asset_ids": [asset_id],
                },
            )
            assert resp.status_code == 403, resp.text
            assert "本机执行" in resp.json()["detail"]
        finally:
            _delete_asset(client, admin, asset_id)
