"""D-24 regression: pluggable crypto, directory sync deprovisioning, tiers and escalation."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.core.time_utils import utc_now
from backend.main import app
from backend.models.models import AlertEvent, AuditLog, User
from backend.models.obs_collab import ObsOncallShift


def _login(client: TestClient, username: str = "admin", password: str = "admin123") -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_pluggable_fernet_custom_and_gm_crypto_contracts(monkeypatch):
    from backend.core import crypto

    fernet = crypto.get_cipher_backend("fernet")
    assert fernet.name == "fernet" and fernet.available is True
    ciphertext = fernet.encrypt("银行敏感字段#123")
    assert ciphertext.startswith(crypto.PREFIX) and "银行敏感字段" not in ciphertext
    assert fernet.decrypt(ciphertext) == "银行敏感字段#123"

    class ReverseCipher(crypto.CipherBackend):
        name = "reverse-test"
        algorithm = "reverse-only-test"
        available = True

        def encrypt(self, plaintext: str) -> str:
            return "rev:" + plaintext[::-1]

        def decrypt(self, ciphertext: str) -> str:
            if not ciphertext.startswith("rev:"):
                raise crypto.CredentialDecryptionError("bad test envelope")
            return ciphertext[4:][::-1]

    custom = ReverseCipher()
    crypto.register_cipher_backend(custom, replace=True)
    try:
        assert crypto.get_cipher_backend("reverse-test") is custom
        assert crypto.get_cipher_backend("reverse-test").decrypt(custom.encrypt("abc")) == "abc"
        assert "reverse-test" in crypto.list_cipher_backends()
    finally:
        crypto.unregister_cipher_backend("reverse-test")

    gm = crypto.get_cipher_backend("sm4")
    assert gm.available is False
    with pytest.raises(crypto.CryptoBackendUnavailable) as excinfo:
        gm.encrypt("国密数据")
    assert "未启用" in str(excinfo.value) or "not enabled" in str(excinfo.value).lower()

    status = crypto.crypto_backend_status()
    assert status["fernet"]["available"] is True and status["sm4"]["available"] is False
    assert status["sm3"]["available"] is False

    monkeypatch.setenv("OPS_TEST_SECRET_ALIAS", "unit-secret-value")
    env_provider = crypto.get_secret_provider("env")
    assert env_provider.get_secret("OPS_TEST_SECRET_ALIAS") == "unit-secret-value"
    assert env_provider.get_secret("OPS_TEST_MISSING_ALIAS") is None
    vault = crypto.get_secret_provider("vault")
    assert vault.configured is False
    assert crypto.secret_provider_status()["vault"]["status"] == "unconfigured"
    with pytest.raises(crypto.SecretProviderUnavailable):
        vault.get_secret("bank/data-key")


def test_directory_sync_disables_leaver_bumps_token_and_audits_without_swallowing_errors():
    from backend.services.directory_sync import DirectorySyncService, DirectoryUser

    suffix = uuid.uuid4().hex[:6]
    leaver_name, mover_name = f"ldap_leaver_{suffix}", f"ldap_mover_{suffix}"
    db = SessionLocal()
    try:
        leaver = User(
            username=leaver_name,
            password_hash=hash_password("DirPass-123!"),
            full_name="离职前姓名",
            role="operator",
            email=f"{leaver_name}@bank.test",
            is_active=True,
            token_version=3,
        )
        mover = User(
            username=mover_name,
            password_hash=hash_password("DirPass-123!"),
            full_name="旧姓名",
            role="viewer",
            email=f"{mover_name}@bank.test",
            is_active=True,
            token_version=2,
        )
        db.add_all([leaver, mover])
        db.commit()
        leaver_id, mover_id = leaver.id, mover.id
    finally:
        db.close()

    class FakeDirectory:
        name = "fake-ldap"

        def fetch_users(self):
            return [
                DirectoryUser(username=leaver_name, active=False, email=f"{leaver_name}@bank.test"),
                DirectoryUser(
                    username=mover_name,
                    active=True,
                    full_name="新姓名",
                    email=f"{mover_name}@bank.test",
                    department="零售部",
                ),
            ]

    service = DirectorySyncService(provider=FakeDirectory())
    report = service.sync()
    assert report["status"] == "completed"
    assert report["disabled"] == 1 and report["updated"] >= 1
    db = SessionLocal()
    try:
        leaver = db.get(User, leaver_id)
        mover = db.get(User, mover_id)
        assert leaver.is_active is False and leaver.token_version == 4
        assert mover.is_active is True and mover.full_name == "新姓名" and mover.token_version == 2
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "DIRECTORY_USER_DISABLED", AuditLog.target == leaver_name)
            .first()
        )
        assert audit is not None and "token_version" in audit.detail and audit.module == "DIRECTORY"
    finally:
        db.close()

    class BrokenDirectory:
        name = "broken-ldap"

        def fetch_users(self):
            raise RuntimeError("directory socket timeout")

    with pytest.raises(RuntimeError, match="directory socket timeout"):
        DirectorySyncService(provider=BrokenDirectory()).sync()


def test_application_accepts_abc_tiers_while_retaining_legacy_compatibility():
    with TestClient(app) as client:
        admin = _login(client)
        created = {}
        for tier in ("A", "B", "C", "tier1", "tier2", "tier3"):
            code = f"tier-{tier.lower()}-{uuid.uuid4().hex[:6]}"
            resp = client.post(
                "/api/v1/apps", headers=admin, json={"code": code, "name": f"等级应用{code}", "tier": tier}
            )
            assert resp.status_code == 201, (tier, resp.text)
            assert resp.json()["tier"] == tier
            created[tier] = resp.json()
        from backend.qa_gate.gate import application_class

        assert application_class("A") == "core" and application_class("tier1") == "core"
        assert application_class("B") == "important" and application_class("tier2") == "important"
        assert application_class("C") == "general" and application_class("tier3") == "general"


def test_obs_escalation_policy_notifies_secondary_and_manager_after_unacked_timeout():
    from backend.obs_collab.escalation import evaluate_alert_escalations

    suffix = uuid.uuid4().hex[:6]
    shift_date = utc_now().strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        shift = db.query(ObsOncallShift).filter(ObsOncallShift.shift_date == shift_date).first()
        if shift is None:
            shift = ObsOncallShift(shift_date=shift_date, day_label="当日", primary_name="主值班员")
            db.add(shift)
        shift.primary_name = "主值班员"
        shift.secondary_name = "备值班员"
        shift.manager_name = "值班经理"
        alert = AlertEvent(
            rule_name=f"escalation-{suffix}",
            severity="critical",
            metric="cpu_usage",
            current_value=99,
            threshold=85,
            message="核心节点告警未确认",
            status="firing",
            fired_at=utc_now() - timedelta(seconds=900),
        )
        db.add(alert)
        db.commit()
        alert_id = alert.id
    finally:
        db.close()

    with TestClient(app) as client:
        admin = _login(client)
        policy_resp = client.post(
            "/api/v1/obs/escalation-policies",
            headers=admin,
            json={
                "name": f"P1超时升级-{suffix}",
                "severity": "critical",
                "ack_timeout_seconds": 300,
                "notify_secondary": True,
                "notify_manager": True,
            },
        )
        assert policy_resp.status_code == 201, policy_resp.text
        policy_id = policy_resp.json()["item"]["id"]
        # API trigger evaluates and returns newly emitted escalation notices.
        triggered = client.post("/api/v1/obs/escalations/evaluate", headers=admin)
        assert triggered.status_code == 200, triggered.text
        notices = [e for e in triggered.json()["items"] if e["source_type"] == "alert" and e["source_id"] == alert_id]
        assert {(e["stage"], e["notified_to"]) for e in notices} >= {("secondary", "备值班员"), ("manager", "值班经理")}

        # Acknowledge the alert; repeated evaluation must not keep escalating it.
        db = SessionLocal()
        try:
            row = db.get(AlertEvent, alert_id)
            row.status = "acknowledged"
            row.acknowledged_by = "admin"
            db.commit()
        finally:
            db.close()
        with SessionLocal() as probe:
            again = evaluate_alert_escalations(db=probe)
        assert alert_id not in {e["source_id"] for e in again["items"] if e["source_type"] == "alert"}
        # Disable the policy via API and verify deletion.
        assert (
            client.put(
                f"/api/v1/obs/escalation-policies/{policy_id}", headers=admin, json={"enabled": False}
            ).status_code
            == 200
        )
        assert client.delete(f"/api/v1/obs/escalation-policies/{policy_id}", headers=admin).status_code == 200
