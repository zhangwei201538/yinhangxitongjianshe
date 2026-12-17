from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password, login_limiter, role_at_least
from backend.main import app
from backend.models.models import User


def _ensure_user(username: str, role: str, password: str = "pw-123456"):
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.username == username).first()
        if not u:
            db.add(User(username=username, password_hash=hash_password(password), role=role, full_name=username))
            db.commit()
    finally:
        db.close()


def _headers(client: TestClient, username: str, password: str = "pw-123456") -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_role_hierarchy():
    assert role_at_least("admin", "operator")
    assert role_at_least("operator", "operator")
    assert not role_at_least("viewer", "operator")
    assert not role_at_least(None, "viewer")


def test_viewer_is_read_only_and_operator_cannot_create_update_or_delete_assets():
    with TestClient(app) as client:
        _ensure_user("pytest_viewer", "viewer")
        _ensure_user("pytest_operator", "operator")
        viewer = _headers(client, "pytest_viewer")
        operator = _headers(client, "pytest_operator")

        # viewer: can read, cannot write
        assert client.get("/api/v1/cmdb/assets", headers=viewer).status_code == 200
        body = {"hostname": "rbac-node-01", "ip": "10.98.0.1", "auth_type": "simulated"}
        assert client.post("/api/v1/cmdb/assets", headers=viewer, json=body).status_code == 403
        assert client.post("/api/v1/alerts/evaluate", headers=viewer).status_code == 403
        assert (
            client.post(
                "/api/v1/batch/jobs",
                headers=viewer,
                json={"name": "x", "execution_type": "command", "command": "id", "target_asset_ids": [1]},
            ).status_code
            == 403
        )

        # operator: asset create/update/delete are admin-only; probe is allowed.
        assert client.post("/api/v1/cmdb/assets", headers=operator, json=body).status_code == 403
        admin = _headers(client, "admin", "admin123")
        created = client.post("/api/v1/cmdb/assets", headers=admin, json=body)
        assert created.status_code == 200, created.text
        aid = created.json()["id"]
        assert client.put(f"/api/v1/cmdb/assets/{aid}", headers=operator, json={"description": "x"}).status_code == 403
        assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=operator).status_code == 403
        assert client.post(f"/api/v1/cmdb/assets/{aid}/probe", headers=operator).status_code == 200

        # operator cannot run commands on the control-plane host (auth_type=local)
        local_id = next(a["id"] for a in client.get("/api/v1/cmdb/assets", headers=operator).json() if a["auth_type"] == "local")
        assert (
            client.post(
                "/api/v1/batch/jobs",
                headers=operator,
                json={"name": "x", "execution_type": "command", "command": "id", "target_asset_ids": [local_id]},
            ).status_code
            == 403
        )

        # viewer cannot open a Web SSH session
        denied_ticket = client.post(
            "/api/v1/auth/ws-ticket",
            headers=viewer,
            json={"purpose": "ssh", "asset_id": aid},
        )
        assert denied_ticket.status_code == 403

        # admin cleanup
        assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=admin).status_code == 200


def test_login_rate_limit_locks_after_repeated_failures():
    with TestClient(app) as client:
        _ensure_user("pytest_locked", "viewer")
        login_limiter.reset("testclient|pytest_locked")
        for _ in range(5):
            assert client.post("/api/v1/auth/login", json={"username": "pytest_locked", "password": "bad"}).status_code == 401
        r = client.post("/api/v1/auth/login", json={"username": "pytest_locked", "password": "pw-123456"})
        assert r.status_code == 429
        login_limiter.reset("testclient|pytest_locked")


def test_unauthenticated_requests_rejected_and_readiness():
    with TestClient(app) as client:
        assert client.get("/api/v1/cmdb/assets").status_code == 401
        assert client.get("/health/ready").json()["status"] == "ready"
