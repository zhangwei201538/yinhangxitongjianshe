import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _login(client, "admin", "admin123")


def _operator(client: TestClient) -> dict:
    username = "pytest_remote_asset_operator"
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
    return _login(client, username, "pw-123456")


def _create_remote_asset(client: TestClient, headers: dict, auth_type: str = "password") -> tuple[int, str, str]:
    hostname = f"remote-asset-{uuid.uuid4().hex[:8]}"
    ip = f"10.87.{uuid.uuid4().int % 200}.10"
    payload = {
        "hostname": hostname,
        "ip": ip,
        "port": 22,
        "ssh_user": "root",
        "auth_type": auth_type,
        "ssh_password": "s3cret-for-test",
    }
    resp = client.post("/api/v1/cmdb/assets", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["id"], hostname, ip


def _delete_asset(client: TestClient, headers: dict, asset_id: int) -> None:
    client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)


def _permission_denied_audits(target: str) -> list:
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog)
            .filter(
                AuditLog.module == "AUTH",
                AuditLog.action == "PERMISSION_DENIED",
                AuditLog.target == target,
            )
            .order_by(AuditLog.id.asc())
            .all()
        )
    finally:
        db.close()


def test_operator_cannot_change_remote_asset_any_field_or_connection_endpoint():
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        asset_id, hostname, _ip = _create_remote_asset(client, admin)
        try:
            target = f"PUT /api/v1/cmdb/assets/{asset_id}"
            before = len(_permission_denied_audits(target))
            for change in (
                {"ip": "10.87.250.99"},
                {"port": 2222},
                {"ssh_user": "attacker"},
                {"auth_type": "key"},
            ):
                resp = client.put(f"/api/v1/cmdb/assets/{asset_id}", headers=operator, json=change)
                assert resp.status_code == 403, resp.text
                assert "admin" in resp.json()["detail"]

            current = next(
                asset for asset in client.get("/api/v1/cmdb/assets", headers=admin).json() if asset["id"] == asset_id
            )
            assert current["ip"] != "10.87.250.99"
            assert current["port"] == 22
            assert current["ssh_user"] == "root"
            assert current["auth_type"] == "password"

            audits = _permission_denied_audits(target)
            assert len(audits) - before == 4
            assert all(row.status == "failed" for row in audits)
            assert all("operator" in row.detail for row in audits)
        finally:
            _delete_asset(client, admin, asset_id)


def test_operator_cannot_update_non_endpoint_fields_on_remote_asset():
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        asset_id, hostname, ip = _create_remote_asset(client, admin)
        try:
            resp = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=operator,
                json={
                    "group_name": "operator-updated-remote-group",
                    "ip": ip,
                    "port": 22,
                    "ssh_user": "root",
                    "auth_type": "password",
                },
            )
            assert resp.status_code == 403, resp.text
            assert "admin" in resp.json()["detail"]
            current = next(a for a in client.get("/api/v1/cmdb/assets", headers=admin).json() if a["id"] == asset_id)
            assert current["group_name"] != "operator-updated-remote-group"
            assert current["ip"] == ip
        finally:
            _delete_asset(client, admin, asset_id)


def test_admin_can_change_remote_asset_endpoint():
    with TestClient(app) as client:
        admin = _admin(client)
        asset_id, _hostname, _ip = _create_remote_asset(client, admin)
        try:
            new_ip = "10.87.251.11"
            resp = client.put(f"/api/v1/cmdb/assets/{asset_id}", headers=admin, json={"ip": new_ip})
            assert resp.status_code == 200, resp.text
            assert resp.json()["ip"] == new_ip
        finally:
            _delete_asset(client, admin, asset_id)


def test_operator_cannot_convert_simulated_asset_to_remote_auth():
    """阻断 operator 先把 simulated 资产指向任意地址、再切回 password 复用已存凭据的绕过路径。"""
    with TestClient(app) as client:
        admin = _admin(client)
        operator = _operator(client)
        hostname = f"remote-flip-{uuid.uuid4().hex[:8]}"
        asset_id = client.post(
            "/api/v1/cmdb/assets",
            headers=admin,
            json={"hostname": hostname, "ip": "10.87.252.20", "auth_type": "simulated"},
        ).json()["id"]
        try:
            target = f"PUT /api/v1/cmdb/assets/{asset_id}"
            before = len(_permission_denied_audits(target))
            resp = client.put(
                f"/api/v1/cmdb/assets/{asset_id}",
                headers=operator,
                json={"auth_type": "password"},
            )
            assert resp.status_code == 403, resp.text
            assert "admin" in resp.json()["detail"]

            current = next(
                asset for asset in client.get("/api/v1/cmdb/assets", headers=admin).json() if asset["id"] == asset_id
            )
            assert current["auth_type"] == "simulated"

            audits = _permission_denied_audits(target)
            assert len(audits) - before == 1
            assert audits[0].status == "failed"
        finally:
            _delete_asset(client, admin, asset_id)
