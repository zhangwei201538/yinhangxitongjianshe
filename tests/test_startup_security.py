import pytest
from fastapi.testclient import TestClient

import backend.scheduler as scheduler
from backend.core.config import settings
from backend.main import app

DEFAULT_SECRET_KEY = "aether-ops-cyberpunk-secret-key-2026-change-in-prod"


def test_secret_key_is_default_helper(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    assert settings.secret_key_is_default() is True

    monkeypatch.setattr(settings, "SECRET_KEY", "a-strong-random-secret-for-pytest")
    assert settings.secret_key_is_default() is False


def test_default_secret_key_aborts_non_demo_startup(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "DEMO_MODE", False)

    message = settings.fatal_security_error()
    assert message is not None
    assert "OPS_SECRET_KEY" in message
    assert "OPS_DEMO_MODE" in message
    assert "拒绝" in message

    with pytest.raises(RuntimeError, match="OPS_SECRET_KEY"):
        with TestClient(app):
            pass


def test_demo_mode_keeps_default_secret_key_warning_only(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "DEMO_MODE", True)

    assert settings.fatal_security_error() is None
    assert any("OPS_SECRET_KEY" in warning for warning in settings.insecure_defaults())


def test_non_demo_strong_secret_key_is_accepted(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", "a-strong-random-secret-for-pytest")
    monkeypatch.setattr(settings, "DEMO_MODE", False)

    assert settings.fatal_security_error() is None


def test_scheduler_refuses_default_secret_key(monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", DEFAULT_SECRET_KEY)
    monkeypatch.setattr(settings, "DEMO_MODE", False)
    monkeypatch.setattr(settings, "RUN_COLLECTOR", False)

    with pytest.raises(SystemExit) as exc:
        scheduler.main()
    assert exc.value.code == 1
