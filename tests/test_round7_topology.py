"""Round-7 rendered topology, persistence and deployment safety contracts."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SUBSYSTEMS = ("aam-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub")
WRITERS = (*SUBSYSTEMS, "celery-worker", "scheduler")
VOLUMES = {
    "uploads": "/app/data/uploads",
    "ssh_recordings": "/app/data/recordings/ssh",
    "compliance_archives": "/app/data/compliance_archives",
}


def compose() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def render_module():
    path = ROOT / "deploy" / "prod" / "render_standalone_prod.py"
    spec = importlib.util.spec_from_file_location("round7_render", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rendered_writers_share_all_persistent_paths_and_redis_data():
    services = compose()["services"]
    for name in WRITERS:
        mounts = {item.split(":", 1)[0]: item.split(":", 1)[1] for item in services[name]["volumes"]}
        assert mounts == VOLUMES, name
        env = services[name]["environment"]
        assert env["OPS_UPLOAD_DIR"].endswith("/app/data/uploads}")
        assert env["OPS_SSH_RECORDING_DIR"].endswith("/app/data/recordings/ssh}")
        assert env["OPS_COMPLIANCE_ARCHIVE_DIR"].endswith("/app/data/compliance_archives}")
        assert services[name]["stop_grace_period"] == "45s"
    assert services["redis"]["volumes"] == ["redis_data:/data"]
    assert services["data-init"]["user"] == "root"
    for name in WRITERS:
        assert services[name]["depends_on"]["data-init"]["condition"] == "service_completed_successfully"
    rendered = render_module().render_compose_dict(compose(), "ci.example.invalid")
    assert "aether-api" not in rendered["services"]
    for service in rendered["services"].values():
        if isinstance(service, dict) and isinstance(service.get("build"), dict):
            assert service["build"]["context"] == "../.."
        for mount in service.get("volumes", []):
            assert not mount.startswith("./deploy/")
    for name in WRITERS:
        service = rendered["services"][name]
        mounts = {item.split(":", 1)[0]: item.split(":", 1)[1] for item in service["volumes"]}
        assert mounts == VOLUMES, name
        if name in SUBSYSTEMS:
            assert service["healthcheck"]["test"][-1].endswith("/health/ready")
            assert "172.30.0.0/16" not in service["command"][-1]


def test_all_actual_consumers_receive_execution_auth_qa_ldap_and_pool_env():
    services = compose()["services"]
    required = {
        "OPS_USE_CELERY",
        "CELERY_BROKER_URL",
        "CELERY_RESULT_BACKEND",
        "OPS_PIPELINE_LIVE_ENABLED",
        "OPS_PIPELINE_LEASE_TTL_SECONDS",
        "OPS_PIPELINE_MAX_QUEUED_RUNS",
        "OPS_PIPELINE_MAX_CONCURRENT_RUNS",
        "OPS_REGISTRY_MODE",
        "OPS_REGISTRY_DEV_USER",
        "OPS_REGISTRY_PREPROD_USER",
        "OPS_REGISTRY_PROD_USER",
        "OPS_BATCH_MAX_CONCURRENT_JOBS",
        "OPS_BATCH_MAX_CONCURRENT_HOSTS",
        "OPS_BATCH_MAX_QUEUED_JOBS",
        "OPS_LOGIN_MAX_FAILURES",
        "OPS_LOGIN_LOCK_SECONDS",
        "OPS_QA_GATE_MODE",
        "OPS_LDAP_ENABLED",
        "OPS_LDAP_SERVER_URL",
        "OPS_DB_POOL_SIZE",
        "OPS_DB_MAX_OVERFLOW",
    }
    for name in WRITERS:
        env = services[name]["environment"]
        assert required <= set(env), (name, sorted(required - set(env)))
        assert env["OPS_USE_CELERY"] == "${OPS_USE_CELERY:-true}"
        assert env["OPS_PIPELINE_LIVE_ENABLED"] == "${OPS_PIPELINE_LIVE_ENABLED:-false}"
        assert env["OPS_REGISTRY_MODE"] == "${OPS_REGISTRY_MODE:-simulation}"
        assert env["OPS_DB_POOL_SIZE"] == "${OPS_DB_POOL_SIZE:-4}"
        assert env["OPS_DB_MAX_OVERFLOW"] == "${OPS_DB_MAX_OVERFLOW:-4}"
    assert services["db"]["command"][-1] == "max_connections=${POSTGRES_MAX_CONNECTIONS:-120}"


def test_timers_and_deploy_scripts_fail_closed():
    for name in ("aether-backup.timer", "aether-restore-drill.timer"):
        text = (ROOT / "deploy" / "prod" / "backup" / name).read_text(encoding="utf-8")
        assert "Requires=" not in text
        assert "Unit=" in text
    text = (ROOT / "deploy" / "prod" / "deploy_standalone.py").read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    assert "pg_restore" in text and "--list" in text
    assert "persistent-files.tgz" in text and "redis-data.tgz" in text
    assert "curl -fsS" in text and "readiness failures=" in text
    assert "for p in 8181 8182 8183 8184 8185 8186" in text
    assert "for p in 8000" not in text
    assert "caddy validate --config {QSTAGE}/Caddyfile.new" in text
    assert "Caddyfile.aether-rollback" in text
    assert "verify_standalone_https.py" in text
    assert "echo FAIL" not in text


def test_ha_legacy_topology_also_persists_evidence_volumes():
    document = yaml.safe_load((ROOT / "deploy" / "prod" / "docker-compose.ha.yml").read_text(encoding="utf-8"))
    for name in ("aether-api-1", "aether-api-2", "celery-worker-1", "celery-worker-2", "scheduler-1", "scheduler-2"):
        service = document["services"][name]
        mounts = {item.split(":", 1)[0]: item.split(":", 1)[1] for item in service["volumes"]}
        assert mounts == {
            "ha_uploads": "/app/data/uploads",
            "ha_ssh_recordings": "/app/data/recordings/ssh",
            "ha_compliance_archives": "/app/data/compliance_archives",
        }
        assert service["stop_grace_period"] == "45s"


def test_env_merge_preserves_existing_domains_and_secrets(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "OPS_AAM_ALLOWED_EMAIL_DOMAINS=bank.internal\nDEV_AAM_CLIENT_SECRET=keep-me\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "AETHER_ENV_PATH": str(env_path),
        "AETHER_DOMAIN": "bank.test",
    }
    command = [sys.executable, str(ROOT / "deploy" / "prod" / "update_env_standalone.py")]
    for _ in range(2):
        result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stderr
    lines = env_path.read_text(encoding="utf-8").splitlines()
    assert lines.count("OPS_AAM_ALLOWED_EMAIL_DOMAINS=bank.internal") == 1
    assert lines.count("DEV_AAM_CLIENT_SECRET=keep-me") == 1
    assert lines.count("ITSM_AAM_CLIENT_SECRET=" + next(
        line.split("=", 1)[1] for line in lines if line.startswith("ITSM_AAM_CLIENT_SECRET=")
    )) == 1
    merged = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    assert merged["OPS_CORS_ORIGINS"].split(",")[-1] == "https://itsm.bank.test"
    assert merged["OPS_AAM_POST_LOGOUT_REDIRECTS"].split(",")[-1] == "https://itsm.bank.test"


def test_env_merge_rejects_placeholder_domains_before_writing(tmp_path):
    env_path = tmp_path / ".env"
    original = "OPS_AAM_ALLOWED_EMAIL_DOMAINS=aether-ops.io,bank.internal,bank.local\n"
    env_path.write_text(original, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "deploy" / "prod" / "update_env_standalone.py")],
        env={**os.environ, "AETHER_ENV_PATH": str(env_path), "AETHER_DOMAIN": "bank.test"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert env_path.read_text(encoding="utf-8") == original
