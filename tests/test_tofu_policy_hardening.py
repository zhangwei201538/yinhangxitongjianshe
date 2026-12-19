"""D-13: ``tofu_policy='auto'`` is retired and never silently accepted."""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.core import migrations
from backend.core.database import SessionLocal
from backend.infra_ops import router as infra_router_module
from backend.infra_ops.main import app as infra_app
from backend.infra_ops.seed import seed_infra_demo
from backend.models.infra_ops import InfraCluster, InfraHost
from backend.models.models import AuditLog


def _login(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _cluster_id() -> int:
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    try:
        row = InfraCluster(code=f"TOFU-{suffix}", name=f"TOFU test {suffix}")
        db.add(row)
        db.commit()
        db.refresh(row)
        return int(row.id)
    finally:
        db.close()


def test_model_default_and_seed_never_use_auto_policy():
    db = SessionLocal()
    try:
        cluster = InfraCluster(code=f"TOFU-DEF-{uuid.uuid4().hex[:8]}", name="default policy")
        db.add(cluster)
        db.flush()
        host = InfraHost(cluster_id=cluster.id, hostname=f"tofu-default-{uuid.uuid4().hex[:8]}", ip="10.10.0.1")
        db.add(host)
        db.flush()
        assert host.tofu_policy == "reject"
        db.rollback()

        seed_infra_demo(db)
        assert db.query(InfraHost).filter(InfraHost.tofu_policy == "auto").count() == 0
    finally:
        db.close()


def test_create_and_update_reject_auto_and_write_audit():
    with TestClient(infra_app) as client:
        headers = _login(client)
        cluster_id = _cluster_id()
        hostname = f"tofu-api-{uuid.uuid4().hex[:8]}"
        payload = {
            "cluster_id": cluster_id,
            "hostname": hostname,
            "ip": "10.10.0.11",
            "tofu_policy": "auto",
            "fingerprint": "SHA256:" + "A" * 43,
        }
        denied = client.post("/api/v1/infra/hosts", headers=headers, json=payload)
        assert denied.status_code in (400, 422), denied.text
        assert "auto" in denied.text.lower()

        db = SessionLocal()
        try:
            row = (
                db.query(AuditLog)
                .filter(AuditLog.action == "TOFU_POLICY_AUTO_FORBIDDEN", AuditLog.target == hostname)
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert row is not None
            assert row.status == "failed"
            assert "auto" in row.detail.lower()
            assert db.query(InfraHost).filter(InfraHost.hostname == hostname).first() is None
        finally:
            db.close()

        allowed = client.post(
            "/api/v1/infra/hosts",
            headers=headers,
            json={**payload, "tofu_policy": "reject"},
        )
        assert allowed.status_code == 201, allowed.text
        host_id = allowed.json()["id"]
        try:
            updated = client.put(
                f"/api/v1/infra/hosts/{host_id}", headers=headers, json={"tofu_policy": "auto"}
            )
            assert updated.status_code in (400, 422), updated.text
            db = SessionLocal()
            try:
                current = db.get(InfraHost, host_id)
                assert current is not None and current.tofu_policy == "reject"
                audit = (
                    db.query(AuditLog)
                    .filter(AuditLog.action == "TOFU_POLICY_AUTO_FORBIDDEN", AuditLog.target == hostname)
                    .order_by(AuditLog.id.desc())
                    .first()
                )
                assert audit is not None and audit.status == "failed"
            finally:
                db.close()
        finally:
            client.delete(f"/api/v1/infra/hosts/{host_id}", headers=headers)


def test_retire_auto_tofu_migration_is_idempotent_and_marks_pending():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE infra_hosts ("
                "id INTEGER PRIMARY KEY, hostname VARCHAR(128), tofu_policy VARCHAR(32), "
                "key_state VARCHAR(32), fingerprint VARCHAR(128))"
            )
        )
        conn.execute(
            text(
                "INSERT INTO infra_hosts VALUES "
                "(1, 'legacy-auto', 'auto', 'trusted', 'aa'),"
                "(2, 'already-reject', 'reject', 'pending', ''),"
                "(3, 'record-ok', 'record', 'trusted', 'bb')"
            )
        )
        migrations._m025_retire_auto_tofu_policy(conn)
        migrations._m025_retire_auto_tofu_policy(conn)
        rows = {
            row.hostname: (row.tofu_policy, row.key_state, row.fingerprint)
            for row in conn.execute(
                text("SELECT hostname, tofu_policy, key_state, fingerprint FROM infra_hosts")
            )
        }
    assert rows["legacy-auto"] == ("reject", "pending", "aa")
    assert rows["already-reject"] == ("reject", "pending", "")
    assert rows["record-ok"] == ("record", "trusted", "bb")
    assert infra_router_module.TOFU_POLICIES == {"record", "reject"}
