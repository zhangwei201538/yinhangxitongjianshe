import logging

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.config import settings
from backend.core.database import Base
from backend.core.security import hash_password
from backend.models.models import (
    AlertEvent,
    AlertRule,
    AuditLog,
    MetricSnapshot,
    NotificationChannel,
    ServerAsset,
    SystemLog,
    User,
)
import backend.models.models  # noqa: F401 - populate metadata
from backend.services.seed_service import seed_initial_data


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _counts(db):
    return {
        "users": db.query(User).count(),
        "assets": db.query(ServerAsset).count(),
        "snapshots": db.query(MetricSnapshot).count(),
        "channels": db.query(NotificationChannel).count(),
        "rules": db.query(AlertRule).count(),
        "events": db.query(AlertEvent).count(),
        "logs": db.query(SystemLog).count(),
        "audits": db.query(AuditLog).count(),
    }


def test_non_demo_fresh_database_is_empty_except_admin(monkeypatch, db):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")

    seed_initial_data(db)

    counts = _counts(db)
    assert counts == {
        "users": 1,
        "assets": 0,
        "snapshots": 0,
        "channels": 0,
        "rules": 0,
        "events": 0,
        "logs": 0,
        "audits": 0,
    }
    admin = db.query(User).one()
    assert admin.username == settings.DEFAULT_ADMIN_USER
    assert admin.role == "admin"


def test_demo_mode_keeps_full_legacy_dataset(monkeypatch, db):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")

    seed_initial_data(db)

    counts = _counts(db)
    assert counts == {
        "users": 1,
        "assets": 10,
        "snapshots": 240,
        "channels": 4,
        "rules": 5,
        "events": 3,
        "logs": 8,
        "audits": 4,
    }
    assert db.query(NotificationChannel).filter(NotificationChannel.enabled == True).count() == 4  # noqa: E712


def _secure_accounts(db):
    admin = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).one()
    admin.password_hash = hash_password("Manual-Admin-Pass1")
    db.commit()
    return admin


def test_non_demo_never_reseeds_empty_tables_or_mutates_existing_data(monkeypatch, db, caplog):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")
    seed_initial_data(db)

    # Simulate an operator deleting every demo notification channel.
    db.query(NotificationChannel).delete()
    db.commit()
    admin = _secure_accounts(db)
    admin_hash, admin_active = admin.password_hash, admin.is_active
    before = _counts(db)
    assert before["channels"] == 0
    assert before["assets"] == 10
    assert before["rules"] == 5

    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "")
    caplog.set_level(logging.WARNING)

    seed_initial_data(db)
    first = _counts(db)
    seed_initial_data(db)
    second = _counts(db)

    assert first == before
    assert second == before
    assert first["channels"] == 0  # deleting the table does not re-seed it
    assert admin.password_hash == admin_hash and admin.is_active == admin_active

    db.refresh(admin)
    assert admin.password_hash == admin_hash and admin.is_active == admin_active

    warnings = "\n".join(record.getMessage() for record in caplog.records)
    assert "[DEMO-DATA]" in warnings
    assert "资产 10/10" in warnings
    assert "通知渠道 0/4" in warnings
    assert "告警规则 5/5" in warnings
    assert "不会自动删除或修改" in warnings


def test_non_demo_zero_data_warning_absent(monkeypatch, db, caplog):
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", "Adm1n-Strong-Pass")
    caplog.set_level(logging.WARNING)
    seed_initial_data(db)
    assert "[DEMO-DATA]" not in "\n".join(record.getMessage() for record in caplog.records)


def test_synthetic_log_stream_follows_demo_mode(monkeypatch):
    from backend.services.monitor_service import should_emit_demo_log_stream

    monkeypatch.setattr(settings, "SEED_DEMO", False)
    assert should_emit_demo_log_stream() is False
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    assert should_emit_demo_log_stream() is True
