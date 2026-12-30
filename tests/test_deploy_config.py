import importlib.util
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent


def _compose():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _compose_config_text() -> str:
    try:
        proc = subprocess.run(
            ["docker", "compose", "-f", "docker-compose.yml", "config"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
            env={
                **os.environ,
                "POSTGRES_PASSWORD": "test-postgres-password",
                "REDIS_PASSWORD": "test-redis-password",
                "OPS_SECRET_KEY": "test-secret-key-at-least-32-characters",
                "OPS_DATA_KEY": "test-data-key-at-least-32-characters",
                "OPS_ADMIN_PASS": "TestAdminPass123!",
                "OPS_METRICS_TOKEN": "test-metrics-token",
                "DEV_AAM_CLIENT_SECRET": "test-dev-aam-secret",
                "AUDIT_AAM_CLIENT_SECRET": "test-audit-aam-secret",
                "INFRA_AAM_CLIENT_SECRET": "test-infra-aam-secret",
                "OBS_AAM_CLIENT_SECRET": "test-obs-aam-secret",
                "ITSM_AAM_CLIENT_SECRET": "test-itsm-aam-secret",
            },
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"docker compose config unavailable: {exc}")
    if proc.returncode != 0:
        pytest.skip(f"docker compose config unavailable: {proc.stderr.strip()}")
    return proc.stdout


def test_compose_uses_postgres_and_shared_secrets():
    compose = _compose()
    services = compose["services"]
    for name in ("db", "redis", "aether-api", "celery-worker", "scheduler", "prometheus"):
        assert name in services

    api_env = services["aether-api"]["environment"]
    worker_env = services["celery-worker"]["environment"]
    assert api_env["OPS_DATABASE_URL"].startswith("postgresql+psycopg://")
    assert worker_env["OPS_DATABASE_URL"] == api_env["OPS_DATABASE_URL"]
    assert worker_env["OPS_SECRET_KEY"] == api_env["OPS_SECRET_KEY"]
    # The worker decrypts credentials before opening SSH sessions.
    assert worker_env["OPS_DATA_KEY"] == api_env["OPS_DATA_KEY"]
    assert services["scheduler"]["environment"]["OPS_RUN_COLLECTOR"] == "true"
    assert api_env["OPS_RUN_COLLECTOR"] == "false"
    assert api_env["OPS_REDIS_URL"].startswith("redis://")
    assert api_env["OPS_METRICS_TOKEN"].startswith("${")

    # Redis must not be published to the host.
    assert "ports" not in services["redis"]
    # No literal secrets in the compose file.
    serialized = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "change-this-production-secret-key" not in serialized
    assert "admin123" not in serialized


def test_dockerfile_is_multistage_nonroot_and_healthy():
    text = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    assert text.count("FROM ") >= 3
    assert "AS frontend-build" in text
    assert "COPY --from=frontend-build" in text
    assert "USER aether" in text
    assert "HEALTHCHECK" in text and "/health/ready" in text
    assert "USER root" not in text


def test_forwarded_headers_only_trust_configured_proxies():
    dockerfile = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    # The wildcard must be gone; the default must be loopback only.
    assert '--forwarded-allow-ips "*"' not in dockerfile
    assert '"--forwarded-allow-ips", "*"' not in dockerfile
    assert "${OPS_FORWARDED_ALLOW_IPS:-127.0.0.1}" in dockerfile

    compose = _compose()
    api_env = compose["services"]["aether-api"]["environment"]
    assert api_env["OPS_FORWARDED_ALLOW_IPS"] == "${OPS_FORWARDED_ALLOW_IPS:-127.0.0.1}"

    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "OPS_FORWARDED_ALLOW_IPS=127.0.0.1" in env_example
    assert "OPS_FORWARDED_ALLOW_IPS=*" not in env_example

    operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    assert "OPS_FORWARDED_ALLOW_IPS" in operations
    assert "不要改为 `*`" in operations


def test_scheduler_receives_collector_and_retention_tuning():
    env = _compose()["services"]["scheduler"]["environment"]
    expected = {
        "OPS_MAX_METRIC_POINTS": "300",
        "OPS_MAX_LOG_ENTRIES": "2000",
        "OPS_AUDIT_RETENTION_DAYS": "180",
        "OPS_RETENTION_EVERY_TICKS": "60",
        "OPS_SEED_DEMO": "false",
    }
    for key, default in expected.items():
        assert env[key] == f"${{{key}:-{default}}}"


def test_celery_worker_receives_seed_demo_like_api_and_scheduler():
    services = _compose()["services"]
    for name in ("aether-api", "celery-worker", "scheduler"):
        assert services[name]["environment"]["OPS_SEED_DEMO"] == "${OPS_SEED_DEMO:-false}"


def test_api_and_worker_share_production_environment():
    services = _compose()["services"]
    expected = "${OPS_ENV:-production}"
    assert services["aether-api"]["environment"]["OPS_ENV"] == expected
    assert services["celery-worker"]["environment"]["OPS_ENV"] == expected
    assert services["scheduler"]["environment"]["OPS_ENV"] == expected
    for name in ("aether-api", "celery-worker", "scheduler"):
        assert "OPS_SSH_HOST_KEY_POLICY" not in services[name]["environment"]


def test_env_example_documents_retention_and_security_defaults():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "OPS_RETENTION_EVERY_TICKS=60" in text
    assert "OPS_ENV=production" in text
    assert "OPS_SEED_DEMO=false" in text
    assert "OPS_SSH_HOST_KEY_POLICY" not in text
    assert "OPS_WEBHOOK_ALLOWED_HOSTS=" in text
    assert "OPS_SMTP_ALLOWED_HOSTS=" in text
    # The collector tuning comment must reflect that compose forwards the values.
    assert "docker-compose passes these to the scheduler service" in text


def test_compose_documents_asset_scoped_host_key_storage():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "fingerprint" in text.lower() and "database" in text.lower()
    assert "/app/data/known_hosts" not in text


def test_dockerignore_excludes_secrets_and_build_inputs():
    text = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for entry in (".venv", "data", ".env", "frontend/node_modules", "frontend/dist"):
        assert entry in text


def test_prometheus_scrape_uses_bearer_token_file():
    config = yaml.safe_load((ROOT / "deploy" / "prometheus.yml").read_text(encoding="utf-8"))
    scrape = config["scrape_configs"][0]
    assert scrape["authorization"]["type"] == "Bearer"
    assert scrape["authorization"]["credentials_file"] == "/tmp/metrics_token"
    assert "credentials" not in scrape["authorization"]

    entrypoint = (ROOT / "deploy" / "prometheus-entrypoint.sh").read_text(encoding="utf-8")
    assert "OPS_METRICS_TOKEN" in entrypoint
    assert "/tmp/metrics_token" in entrypoint


def test_start_script_documents_modes_without_preemptive_exit():
    text = (ROOT / "start.sh").read_text(encoding="utf-8")
    assert "OPS_ADMIN_PASS" in text
    assert "OPS_SEED_DEMO" in text
    assert "OPS_DEMO_MODE" not in text
    # The compatibility launcher is development-only and loopback by default.
    assert '"${OPS_ENV:-development}" = "production"' in text
    assert "exit 1" in text
    assert 'AETHER_DEV_HOST:-127.0.0.1' in text
    assert "--host 0.0.0.0" not in text
    assert 'AETHER_DEV_RELOAD:-0' in text
    assert "if [ -z \"${OPS_ADMIN_PASS" not in text
    assert "admin123" not in text
    assert "ops123456" not in text


def test_env_example_has_no_real_secrets():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for marker in ("admin123", "ops123456", "change-this-production-secret-key", "demo_token"):
        assert marker not in text
    for required in ("OPS_SECRET_KEY=", "OPS_DATA_KEY=", "POSTGRES_PASSWORD=", "REDIS_PASSWORD=", "OPS_METRICS_TOKEN="):
        assert required in text


def test_all_six_subsystems_share_redis_and_default_aam_issuer():
    compose = _compose()
    services = compose["services"]
    redis_url = "redis://:${REDIS_PASSWORD:?set REDIS_PASSWORD in .env}@redis:6379/2"
    issuer = "${OPS_AAM_ISSUER:-http://aam.localhost}"
    for name in ("aam-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = services[name]["environment"]
        assert env["OPS_REDIS_URL"] == redis_url, name
        assert env["OPS_AAM_ISSUER"] == issuer, name
        assert services[name]["depends_on"]["redis"]["condition"] == "service_healthy", name
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "all six standalone subsystems" in env_example
    assert "http://aam.localhost" in env_example


def test_relying_parties_forward_dual_control_and_round3_security_env():
    services = _compose()["services"]
    expected = {
        "OPS_DUAL_CONTROL_REQUIRED": "${OPS_DUAL_CONTROL_REQUIRED:-false}",
        "OPS_AAM_DUAL_CONTROL_VERIFY_URL": (
            "${OPS_AAM_DUAL_CONTROL_VERIFY_URL:-http://aam-portal:8000/api/v1/aam/dual-control/verify}"
        ),
    }
    for name in ("dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = services[name]["environment"]
        for key, value in expected.items():
            assert env[key] == value, (name, key)
        assert "aam.localhost" not in env["OPS_AAM_DUAL_CONTROL_VERIFY_URL"]
        assert "aam-portal:8000" in env["OPS_AAM_DUAL_CONTROL_VERIFY_URL"]


def test_shared_runtime_forwards_bundle_password_discovery_and_sftp_env():
    compose = _compose()
    shared = compose["x-subsystem-env"]
    relying = compose["x-relying-party-env"]
    expected = {
        "OPS_DOWNLOAD_TICKET_SECONDS": "${OPS_DOWNLOAD_TICKET_SECONDS:-60}",
        "OPS_MAX_BUNDLE_BYTES": "${OPS_MAX_BUNDLE_BYTES:-536870912}",
        "OPS_PASSWORD_HASH_ITERATIONS": "${OPS_PASSWORD_HASH_ITERATIONS:-600000}",
        "OPS_PASSWORD_HASH_LEGACY_ITERATIONS": "${OPS_PASSWORD_HASH_LEGACY_ITERATIONS:-100000}",
        "OPS_COMPLIANCE_ARCHIVE_DIR": "${OPS_COMPLIANCE_ARCHIVE_DIR:-/app/data/compliance_archives}",
        "OPS_SSH_RECORDING_DIR": "${OPS_SSH_RECORDING_DIR:-/app/data/recordings/ssh}",
        "OPS_K8S_DISCOVERY_URL": "${OPS_K8S_DISCOVERY_URL:-}",
        "OPS_K8S_DISCOVERY_TOKEN": "${OPS_K8S_DISCOVERY_TOKEN:-}",
        "OPS_K8S_DISCOVERY_CA_FILE": "${OPS_K8S_DISCOVERY_CA_FILE:-}",
        "OPS_PROMETHEUS_DISCOVERY_URL": "${OPS_PROMETHEUS_DISCOVERY_URL:-}",
        "OPS_PROMETHEUS_DISCOVERY_TOKEN": "${OPS_PROMETHEUS_DISCOVERY_TOKEN:-}",
        "OPS_SFTP_MAX_BYTES": "${OPS_SFTP_MAX_BYTES:-52428800}",
    }
    for key, value in expected.items():
        assert shared[key] == value, key
        assert relying[key] == value, key
    for name in ("aam-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = services_env(compose, name)
        for key, value in expected.items():
            assert env[key] == value, (name, key)
    # API/worker/scheduler are the original owner of these runtime settings too.
    for name in ("aether-api", "celery-worker", "scheduler"):
        env = compose["services"][name]["environment"]
        for key, value in expected.items():
            assert env[key] == value, (name, key)

    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for line in (
        "OPS_DOWNLOAD_TICKET_SECONDS=60",
        "OPS_MAX_BUNDLE_BYTES=536870912",
        "OPS_PASSWORD_HASH_ITERATIONS=600000",
        "OPS_PASSWORD_HASH_LEGACY_ITERATIONS=100000",
        "OPS_COMPLIANCE_ARCHIVE_DIR=/app/data/compliance_archives",
        "OPS_SSH_RECORDING_DIR=/app/data/recordings/ssh",
        "OPS_K8S_DISCOVERY_URL=",
        "OPS_K8S_DISCOVERY_TOKEN=",
        "OPS_K8S_DISCOVERY_CA_FILE=",
        "OPS_PROMETHEUS_DISCOVERY_URL=",
        "OPS_PROMETHEUS_DISCOVERY_TOKEN=",
        "OPS_SFTP_MAX_BYTES=52428800",
        "OPS_DUAL_CONTROL_REQUIRED=false",
    ):
        assert line in example, line


def services_env(compose: dict, name: str) -> dict:
    return compose["services"][name]["environment"]


def test_settings_expose_sftp_default_and_override(monkeypatch):
    from backend.core import config as config_module

    monkeypatch.delenv("OPS_SFTP_MAX_BYTES", raising=False)
    spec = importlib.util.spec_from_file_location("d39_config", config_module.__file__)
    module = importlib.util.module_from_spec(spec)
    assert module.__spec__ is not None
    module.__spec__.loader.exec_module(module)
    assert module.Settings.SFTP_MAX_BYTES == 52428800

    monkeypatch.setenv("OPS_SFTP_MAX_BYTES", "123456")
    spec = importlib.util.spec_from_file_location("d39_config_override", config_module.__file__)
    module = importlib.util.module_from_spec(spec)
    assert module.__spec__ is not None
    module.__spec__.loader.exec_module(module)
    assert module.Settings.SFTP_MAX_BYTES == 123456


def test_prod_render_keeps_internal_dual_control_verification_url():
    spec = importlib.util.spec_from_file_location(
        "render_standalone_prod", ROOT / "deploy" / "prod" / "render_standalone_prod.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rendered = module.render_compose_dict(_compose(), "example.invalid")
    for name in ("dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = rendered["services"][name]["environment"]
        assert env["OPS_REQUIRE_CHANGE_TICKET"] == "true", name
        assert env["OPS_SUPPLY_CHAIN_GATE_ENABLED"] == "true", name
        assert env["OPS_SUPPLY_CHAIN_GATE_REQUIRED"] == "true", name
        assert env["OPS_AAM_DUAL_CONTROL_VERIFY_URL"].endswith(
            "/api/v1/aam/dual-control/verify"
        ), name
        assert "aam-portal:8000" in env["OPS_AAM_DUAL_CONTROL_VERIFY_URL"], name
        assert env["OPS_AAM_ISSUER"] == "https://aam.example.invalid", name


def test_ha_compose_forwards_runtime_and_internal_dual_control_env():
    compose = yaml.safe_load((ROOT / "deploy" / "prod" / "docker-compose.ha.yml").read_text(encoding="utf-8"))
    app_env = compose["x-ha-app-env"]
    expected = {
        "OPS_DOWNLOAD_TICKET_SECONDS": "${OPS_DOWNLOAD_TICKET_SECONDS:-60}",
        "OPS_MAX_BUNDLE_BYTES": "${OPS_MAX_BUNDLE_BYTES:-536870912}",
        "OPS_PASSWORD_HASH_ITERATIONS": "${OPS_PASSWORD_HASH_ITERATIONS:-600000}",
        "OPS_PASSWORD_HASH_LEGACY_ITERATIONS": "${OPS_PASSWORD_HASH_LEGACY_ITERATIONS:-100000}",
        "OPS_COMPLIANCE_ARCHIVE_DIR": "${OPS_COMPLIANCE_ARCHIVE_DIR:-/app/data/compliance_archives}",
        "OPS_SSH_RECORDING_DIR": "${OPS_SSH_RECORDING_DIR:-/app/data/recordings/ssh}",
        "OPS_K8S_DISCOVERY_URL": "${OPS_K8S_DISCOVERY_URL:-}",
        "OPS_K8S_DISCOVERY_TOKEN": "${OPS_K8S_DISCOVERY_TOKEN:-}",
        "OPS_K8S_DISCOVERY_CA_FILE": "${OPS_K8S_DISCOVERY_CA_FILE:-}",
        "OPS_PROMETHEUS_DISCOVERY_URL": "${OPS_PROMETHEUS_DISCOVERY_URL:-}",
        "OPS_PROMETHEUS_DISCOVERY_TOKEN": "${OPS_PROMETHEUS_DISCOVERY_TOKEN:-}",
        "OPS_SFTP_MAX_BYTES": "${OPS_SFTP_MAX_BYTES:-52428800}",
        "OPS_DUAL_CONTROL_REQUIRED": "${OPS_DUAL_CONTROL_REQUIRED:-false}",
        "OPS_AAM_DUAL_CONTROL_VERIFY_URL": (
            "${OPS_AAM_DUAL_CONTROL_VERIFY_URL:-http://aam-portal:8000/api/v1/aam/dual-control/verify}"
        ),
    }
    for key, value in expected.items():
        assert app_env[key] == value, key
    assert app_env["OPS_REQUIRE_CHANGE_TICKET"] == "true"
    assert app_env["OPS_SUPPLY_CHAIN_GATE_ENABLED"] == "true"
    assert app_env["OPS_SUPPLY_CHAIN_GATE_REQUIRED"] == "true"
    for name in ("aether-api-1", "celery-worker-1", "scheduler-1"):
        env = compose["services"][name]["environment"]
        for key, value in expected.items():
            assert env[key] == value, (name, key)


def test_compose_config_structure_validates():
    text = _compose_config_text()
    assert "services:" in text
    assert "aam-portal:" in text
    assert "infra-ops:" in text


def test_round5_backup_automation_files_and_systemd_contracts():
    backup_dir = ROOT / "deploy" / "prod" / "backup"
    expected_files = {
        "backup_lib.py",
        "nightly_backup.py",
        "nightly_backup.sh",
        "restore_drill.py",
        "weekly_restore_drill.sh",
        "install_backup_timer.sh",
        "aether-backup.service",
        "aether-backup.timer",
        "aether-restore-drill.service",
        "aether-restore-drill.timer",
        "aether-backup-failure@.service",
    }
    missing = sorted(name for name in expected_files if not (backup_dir / name).is_file())
    assert missing == []

    backup_service = (backup_dir / "aether-backup.service").read_text(encoding="utf-8")
    assert "OnFailure=aether-backup-failure@%n.service" in backup_service
    assert "EnvironmentFile=-/etc/aether/backup.env" in backup_service
    assert "ExecStart=/usr/local/lib/aether-backup/nightly_backup.sh" in backup_service
    assert "Type=oneshot" in backup_service

    backup_timer = (backup_dir / "aether-backup.timer").read_text(encoding="utf-8")
    assert "OnCalendar=daily" in backup_timer
    assert "Persistent=true" in backup_timer
    assert "Unit=aether-backup.service" in backup_timer
    assert "WantedBy=timers.target" in backup_timer

    drill_timer = (backup_dir / "aether-restore-drill.timer").read_text(encoding="utf-8")
    assert "OnCalendar=weekly" in drill_timer
    assert "Unit=aether-restore-drill.service" in drill_timer
    drill_service = (backup_dir / "aether-restore-drill.service").read_text(encoding="utf-8")
    assert "ExecStart=/usr/local/lib/aether-backup/weekly_restore_drill.sh" in drill_service
    assert "OnFailure=aether-backup-failure@%n.service" in drill_service

    failure_service = (backup_dir / "aether-backup-failure@.service").read_text(encoding="utf-8")
    assert "/usr/bin/logger" in failure_service
    assert "--priority daemon.err" in failure_service
    assert "unit %i failed" in failure_service

    for script_name in ("nightly_backup.sh", "weekly_restore_drill.sh", "install_backup_timer.sh"):
        script = (backup_dir / script_name).read_text(encoding="utf-8")
        assert script.startswith("#!/usr/bin/env bash\n")
        assert "set -Eeuo pipefail" in script
        assert 'SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"' in script
    assert 'exec "$PYTHON_BIN" "$SCRIPT_DIR/nightly_backup.py" "$@"' in (
        backup_dir / "nightly_backup.sh"
    ).read_text(encoding="utf-8")
    installer = (backup_dir / "install_backup_timer.sh").read_text(encoding="utf-8")
    assert 'systemctl enable --now aether-backup.timer aether-restore-drill.timer' in installer
