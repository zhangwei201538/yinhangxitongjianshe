import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.crypto import (
    PREFIX,
    CredentialDecryptionError,
    decrypt_text,
    encrypt_legacy_credentials,
    encrypt_text,
)
from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import AlertEvent, AlertRule, AuditLog, MetricSnapshot, ServerAsset
from backend.services.alert_service import evaluate_alert_rules
from backend.services.retention_service import purge_old_data


def _admin(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_crypto_roundtrip_and_legacy_plaintext():
    ct = encrypt_text("s3cret")
    assert ct.startswith(PREFIX) and "s3cret" not in ct
    assert decrypt_text(ct) == "s3cret"
    assert encrypt_text(ct) == ct  # idempotent
    assert decrypt_text("plain-legacy") == "plain-legacy"
    with pytest.raises(CredentialDecryptionError):
        decrypt_text(PREFIX + "not-a-valid-token")


def test_asset_credentials_encrypted_at_rest_and_legacy_migrated():
    with TestClient(app) as client:
        h = _admin(client)
        host = f"enc-{uuid.uuid4().hex[:8]}"
        r = client.post(
            "/api/v1/cmdb/assets",
            headers=h,
            json={"hostname": host, "ip": "10.97.0.1", "auth_type": "password", "ssh_password": "Pa55word!"},
        )
        assert r.status_code == 200, r.text
        aid = r.json()["id"]
        assert "ssh_password" not in r.json()

        db = SessionLocal()
        try:
            raw = db.execute(text("SELECT ssh_password FROM server_assets WHERE id=:i"), {"i": aid}).scalar()
            assert raw.startswith(PREFIX) and "Pa55word!" not in raw
            assert db.query(ServerAsset).get(aid).ssh_password == "Pa55word!"

            # simulate a legacy plaintext row, then migrate
            db.execute(text("UPDATE server_assets SET ssh_password='legacy-pw' WHERE id=:i"), {"i": aid})
            db.commit()
            assert encrypt_legacy_credentials(db) >= 1
            raw2 = db.execute(text("SELECT ssh_password FROM server_assets WHERE id=:i"), {"i": aid}).scalar()
            assert raw2.startswith(PREFIX)
            db.expire_all()
            assert db.query(ServerAsset).get(aid).ssh_password == "legacy-pw"
        finally:
            db.close()
        assert client.delete(f"/api/v1/cmdb/assets/{aid}", headers=h).status_code == 200


def test_alert_auto_resolves_when_condition_clears():
    with TestClient(app):
        db = SessionLocal()
        group = f"grp-{uuid.uuid4().hex[:8]}"
        try:
            asset = ServerAsset(hostname=f"ar-{group}", ip="10.96.0.1", group_name=group, cpu_usage=95.0, status="online")
            rule = AlertRule(name=f"rule-{group}", metric="cpu_usage", operator=">=", threshold=80.0, target_group=group)
            db.add_all([asset, rule])
            db.commit()

            evaluate_alert_rules(db)
            ev = db.query(AlertEvent).filter(AlertEvent.rule_id == rule.id).one()
            assert ev.status == "firing"

            asset.cpu_usage = 10.0
            db.commit()
            evaluate_alert_rules(db)
            db.refresh(ev)
            assert ev.status == "resolved" and ev.resolved_at is not None
        finally:
            db.query(AlertEvent).filter(AlertEvent.hostname == f"ar-{group}").delete()
            db.query(AlertRule).filter(AlertRule.target_group == group).delete()
            db.query(ServerAsset).filter(ServerAsset.group_name == group).delete()
            db.commit()
            db.close()


def test_retention_caps_metrics_and_purges_old_audit(monkeypatch):
    from backend.core.config import settings

    with TestClient(app):
        db = SessionLocal()
        group = f"ret-{uuid.uuid4().hex[:8]}"
        try:
            asset = ServerAsset(hostname=group, ip="10.95.0.1", group_name=group)
            db.add(asset)
            db.commit()
            db.add_all([MetricSnapshot(asset_id=asset.id, hostname=group) for _ in range(30)])
            old = AuditLog(username=group, action="OLD", created_at=datetime.utcnow() - timedelta(days=9999))
            db.add(old)
            db.commit()

            monkeypatch.setattr(settings, "MAX_METRIC_POINTS_PER_HOST", 10)
            res = purge_old_data(db)
            assert db.query(MetricSnapshot).filter(MetricSnapshot.asset_id == asset.id).count() == 10
            assert res["audit_logs"] >= 1
            assert db.query(AuditLog).filter(AuditLog.username == group).count() == 0
        finally:
            db.query(MetricSnapshot).filter(MetricSnapshot.asset_id == asset.id).delete()
            db.query(ServerAsset).filter(ServerAsset.id == asset.id).delete()
            db.commit()
            db.close()


def test_user_management_and_lockout_protection():
    with TestClient(app) as client:
        h = _admin(client)
        name = f"u{uuid.uuid4().hex[:8]}"

        # weak password rejected, strong accepted
        weak = client.post("/api/v1/users", headers=h, json={"username": name, "password": "12345678", "role": "viewer"})
        assert weak.status_code == 400
        ok = client.post("/api/v1/users", headers=h, json={"username": name, "password": "Str0ng-pass1", "role": "viewer"})
        assert ok.status_code == 200, ok.text
        uid = ok.json()["id"]
        assert client.post("/api/v1/users", headers=h, json={"username": name, "password": "Str0ng-pass1"}).status_code == 409
        assert client.put(f"/api/v1/users/{uid}", headers=h, json={"role": "root"}).status_code == 400

        # new user: read-only, cannot manage users, can change own password
        r = client.post("/api/v1/auth/login", json={"username": name, "password": "Str0ng-pass1"})
        uh = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert client.get("/api/v1/users", headers=uh).status_code == 403
        bad = client.post("/api/v1/users/me/change-password", headers=uh, json={"old_password": "nope", "new_password": "An0ther-pass2"})
        assert bad.status_code == 400
        good = client.post("/api/v1/users/me/change-password", headers=uh, json={"old_password": "Str0ng-pass1", "new_password": "An0ther-pass2"})
        assert good.status_code == 200
        assert client.post("/api/v1/auth/login", json={"username": name, "password": "An0ther-pass2"}).status_code == 200

        # disabling a user takes effect immediately (role/active read from DB)
        assert client.put(f"/api/v1/users/{uid}", headers=h, json={"is_active": False}).status_code == 200
        assert client.get("/api/v1/auth/me", headers=uh).status_code == 401

        # admin cannot demote/disable themself
        me = client.get("/api/v1/auth/me", headers=h).json()
        assert client.put(f"/api/v1/users/{me['id']}", headers=h, json={"role": "viewer"}).status_code == 400
        assert client.put(f"/api/v1/users/{me['id']}", headers=h, json={"is_active": False}).status_code == 400
