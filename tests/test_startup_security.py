import pytest
from fastapi.testclient import TestClient

import backend.scheduler as scheduler
from backend.core.config import settings
from backend.main import app

DEFAULT_SECRET_KEY = "aether-ops-cyberpunk-secret-key-2026-change-in-prod"
STRONG_KEY = "K9x!mV7@qN2#pL5$rT8&wY3*zQ6%A4eH9uJ2sD7f"
STRONG_ADMIN = "Adm1n-Str0ng-Pass1"


def test_secret_key_is_default_helper(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    assert settings.secret_key_is_default() is True

    monkeypatch.setattr(settings, "SECRET_KEY", "a-strong-random-secret-for-pytest")
    assert settings.secret_key_is_default() is False


def test_default_secret_key_aborts_non_demo_startup(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATA_KEY", STRONG_KEY + "-data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", STRONG_ADMIN)
    monkeypatch.setattr(settings, "SEED_DEMO", False)

    message = settings.fatal_security_error()
    assert message is not None
    assert "OPS_SECRET_KEY" in message
    assert "拒绝" in message

    with pytest.raises(RuntimeError, match="OPS_SECRET_KEY"):
        with TestClient(app):
            pass


def test_default_secret_key_is_allowed_only_outside_production(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "SEED_DEMO", True)

    assert settings.fatal_security_error() is None
    assert any("OPS_SECRET_KEY" in warning for warning in settings.insecure_defaults())

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATA_KEY", STRONG_KEY + "-data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", STRONG_ADMIN)
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    assert "OPS_SECRET_KEY" in (settings.fatal_security_error() or "")


def test_non_demo_strong_secret_key_is_accepted(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SECRET_KEY", STRONG_KEY)
    monkeypatch.setattr(settings, "DATA_KEY", STRONG_KEY + "-data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", STRONG_ADMIN)
    monkeypatch.setattr(settings, "SEED_DEMO", False)

    assert settings.fatal_security_error() is None


def test_scheduler_refuses_default_secret_key(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATA_KEY", STRONG_KEY + "-data")
    monkeypatch.setattr(settings, "DEFAULT_ADMIN_PASS", STRONG_ADMIN)
    monkeypatch.setattr(settings, "SEED_DEMO", False)
    monkeypatch.setattr(settings, "RUN_COLLECTOR", False)

    with pytest.raises(SystemExit) as exc:
        scheduler.main()
    assert exc.value.code == 1
