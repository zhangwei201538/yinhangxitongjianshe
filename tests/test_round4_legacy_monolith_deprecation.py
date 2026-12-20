"""D-47: retiring monolith startup warning and explicit compatibility switch."""

from __future__ import annotations

import logging

from backend import main as main_module


def test_legacy_monolith_logs_deprecation_unless_explicitly_opted_in(monkeypatch, caplog):
    monkeypatch.delenv("OPS_LEGACY_MONOLITH", raising=False)
    assert main_module.legacy_monolith_explicitly_enabled() is False
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        main_module.log_legacy_monolith_deprecation()
    assert any("[DEPRECATION]" in record.getMessage() for record in caplog.records)
    message = next(record.getMessage() for record in caplog.records if "[DEPRECATION]" in record.getMessage())
    for subsystem in ("aether-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab"):
        assert subsystem in message

    caplog.clear()
    monkeypatch.setenv("OPS_LEGACY_MONOLITH", "true")
    assert main_module.legacy_monolith_explicitly_enabled() is True
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        main_module.log_legacy_monolith_deprecation()
    assert not any("[DEPRECATION]" in record.getMessage() for record in caplog.records)
