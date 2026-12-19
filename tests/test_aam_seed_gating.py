"""Regression tests for AAM seed gating, removal of hardcoded secrets, and v23 backfill (A-4)."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from backend.aam_portal.main import app as aam_app
from backend.aam_portal.models import (
    AamAuditLog,
    AamAuthCode,
    AamMfaCredential,
    AamOidcClient,
    AamPolicyConfig,
    AamRbacMatrix,
    AamSession,
    AamSigningKey,
)
from backend.core import migrations
from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import verify_password


def _reset_aam_tables() -> None:
    db = SessionLocal()
    try:
        for model in (
            AamAuthCode,
            AamMfaCredential,
            AamSession,
            AamAuditLog,
            AamOidcClient,
            AamPolicyConfig,
            AamRbacMatrix,
            AamSigningKey,
        ):
            db.query(model).delete()
        db.commit()
    finally:
        db.close()


def test_production_mode_never_seeds_demo_clients_sessions_or_audits(monkeypatch):
    from backend.models.models import User

    _reset_aam_tables()
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        orig_hash = admin.password_hash if admin is not None else None
    finally:
        db.close()

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "SECRET_KEY", "S" * 48)
    monkeypatch.setattr(settings, "DATA_KEY", "D" * 48)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Str0ng!Prod#Pass2026")
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["https://aam.example.com"])
    monkeypatch.setattr(settings, "AAM_REQUIRED", False)

    try:
        with TestClient(aam_app) as client:
            disc = client.get("/.well-known/openid-configuration")
            assert disc.status_code == 200
    finally:
        if orig_hash is not None:
            db = SessionLocal()
            try:
                admin = db.query(User).filter(User.username == "admin").first()
                if admin is not None:
                    admin.password_hash = orig_hash
                    db.commit()
            finally:
                db.close()

    db = SessionLocal()
    try:
        assert db.query(AamPolicyConfig).count() >= 1
        assert db.query(AamSigningKey).count() >= 1
        assert db.query(AamRbacMatrix).count() >= 1
        assert db.query(AamOidcClient).count() == 0
        assert db.query(AamSession).count() == 0
        assert db.query(AamAuditLog).count() == 0
    finally:
        db.close()


def test_development_with_seed_demo_marks_rows_and_uses_random_secrets(monkeypatch):
    _reset_aam_tables()
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "SEED_DEMO", True)

    with TestClient(aam_app) as client:
        assert client.get("/health").status_code == 200

    db = SessionLocal()
    try:
        clients = db.query(AamOidcClient).all()
        assert len(clients) == 4
        for c in clients:
            assert not verify_password("dev-hub-secret-2026", c.client_secret_hash)
            assert not verify_password("release-audit-secret-2026", c.client_secret_hash)

        sessions = db.query(AamSession).all()
        assert len(sessions) == 3
        assert all(s.seeded_demo is True for s in sessions)

        audits = db.query(AamAuditLog).all()
        assert len(audits) == 2
        assert all(a.seeded_demo is True for a in audits)
    finally:
        db.close()


def test_v23_migration_backfills_only_exact_legacy_demo_rows():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    with eng.begin() as c:
        c.execute(
            text(
                "CREATE TABLE aam_auth_codes (id INTEGER PRIMARY KEY, code VARCHAR(128))"
            )
        )
        c.execute(
            text(
                "CREATE TABLE aam_sessions ("
                "id INTEGER PRIMARY KEY, session_id VARCHAR(64), username VARCHAR(64), "
                "client_id VARCHAR(96), status VARCHAR(24))"
            )
        )
        c.execute(
            text(
                "CREATE TABLE aam_audit_logs ("
                "id INTEGER PRIMARY KEY, event_type VARCHAR(48), detail TEXT)"
            )
        )
        # Seeded legacy rows
        c.execute(text("INSERT INTO aam_sessions VALUES (1, 's1', 'zhanggong', 'bank-aam-portal', 'active')"))
        c.execute(text("INSERT INTO aam_sessions VALUES (2, 's2', 'chenyu.cs', 'bank-dev-release-hub', 'active')"))
        # Real user session should NOT be marked
        c.execute(text("INSERT INTO aam_sessions VALUES (3, 's3', 'admin', 'bank-dev-release-hub', 'active')"))

        # Exact demo audit rows
        c.execute(
            text(
                "INSERT INTO aam_audit_logs VALUES (1, 'AAM_BOOTSTRAP', "
                "'初始化 AAM OIDC Discovery、RS256 签名密钥与 SoD 角色矩阵')"
            )
        )
        c.execute(
            text(
                "INSERT INTO aam_audit_logs VALUES (2, 'OIDC_TOKEN_ISSUED', "
                "'PKCE S256 授权码换取 RS256 ID Token 成功')"
            )
        )
        # Real OIDC_TOKEN_ISSUED row with different detail should NOT be marked
        c.execute(
            text(
                "INSERT INTO aam_audit_logs VALUES (3, 'OIDC_TOKEN_ISSUED', "
                "'签发 RS256 Access/ID Token (sid=sess-real)')"
            )
        )

        migrations._m023_aam_mfa_session_policies_and_demo_marker(c)

        marked_sessions = {
            r[0] for r in c.execute(text("SELECT id FROM aam_sessions WHERE seeded_demo = TRUE"))
        }
        assert marked_sessions == {1, 2}

        marked_audits = {
            r[0] for r in c.execute(text("SELECT id FROM aam_audit_logs WHERE seeded_demo = TRUE"))
        }
        assert marked_audits == {1, 2}
