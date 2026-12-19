"""D-4/D-8: CI pipeline and compose default-safety static contracts."""

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_ci_contract_jobs_steps_and_removed_env_name():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    jobs = workflow["jobs"]
    for name in ("backend", "postgresql", "docker-build", "frontend", "redis", "dependency-audit", "smoke"):
        assert name in jobs, name
    assert "OPS_DEMO_MODE" not in text
    assert 'OPS_SEED_DEMO: "false"' in text
    assert "--cov=backend --cov-branch --cov-fail-under=75" in text
    assert "pytest-cov" in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    backend_runs = "\n".join(str(step.get("run", "")) for step in jobs["backend"]["steps"])
    assert "ruff check" in backend_runs and "mypy" in backend_runs and "--cov-fail-under=75" in backend_runs
    frontend_runs = "\n".join(str(step.get("run", "")) for step in jobs["frontend"]["steps"])
    for cmd in (
        "npm run type-check",
        "npm test",
        "npm run lint",
        "npm run lint:css",
        "npm run format:check",
        "npm run build",
        "npm ci",
    ):
        assert cmd in frontend_runs, cmd
    assert "等待 A-3" not in text
    pg_steps = "\n".join(str(step.get("run", "")) for step in jobs["postgresql"]["steps"])
    assert "tests/test_migrations.py tests/test_pg_auth.py" in pg_steps
    redis_steps = "\n".join(str(step.get("run", "")) for step in jobs["redis"]["steps"])
    assert "tests/test_state_store_redis.py tests/test_celery_config.py" in redis_steps
    assert "redis" in jobs["redis"]["services"] and "OPS_REDIS_URL" in jobs["redis"]["env"]
    audit_runs = "\n".join(str(step.get("run", "")) for step in jobs["dependency-audit"]["steps"])
    assert "pip-audit -r requirements.txt" in audit_runs and "npm audit --omit=dev --audit-level=high" in audit_runs
    smoke_runs = "\n".join(str(step.get("run", "")) for step in jobs["smoke"]["steps"])
    assert "deploy/local_subsystems.py" in smoke_runs and "deploy/smoke_subsystems.py --local" in smoke_runs
    assert "/etc/hosts" in smoke_runs and "actions/upload-artifact" in text
    assert "continue-on-error" not in text
    assert "--no-save" not in text
    assert "@playwright/test@" not in text
    e2e_runs = "\n".join(str(step.get("run", "")) for step in jobs["e2e-smoke"]["steps"])
    assert "npm ci" in e2e_runs
    assert "npx playwright install --with-deps chromium" in e2e_runs
    assert "npm run test:e2e" in e2e_runs
    frontend_pkg = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert "@playwright/test" in frontend_pkg.get("devDependencies", {})
    docker_runs = "\n".join(str(step.get("run", "")) for step in jobs["docker-build"]["steps"])
    assert "docker build --file deploy/Dockerfile" in docker_runs
    assert "docker image inspect aether-ops:ci" in docker_runs
    assert "docker push" not in docker_runs and "--push" not in docker_runs


def test_compose_loopback_port_and_rotating_logs_for_all_long_running_services():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert "127.0.0.1:8000:8000" in services["aether-api"]["ports"]
    assert "8000:8000" not in services["aether-api"]["ports"]
    for name, svc in services.items():
        if name == "aam-clients-sync":
            continue
        assert svc.get("logging"), f"{name} missing logging"
        assert svc["logging"]["driver"] == "json-file"
        assert svc["logging"]["options"]["max-size"] == "10m"
        assert svc["logging"]["options"]["max-file"] == "3"
        assert "deploy" not in svc or "resources" not in svc.get("deploy", {})
    # D-1: all four relying parties carry the internal JWKS URL.
    for name in ("dev-release-hub", "release-audit", "infra-ops", "obs-collab"):
        assert services[name]["environment"]["OPS_AAM_JWKS_URL"] == "http://aam-portal:8000/.well-known/jwks.json"
    # D-3: no literal AAM client secret defaults remain in compose.
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for old in ("dev-hub-secret-2026", "release-audit-secret-2026", "infra-ops-secret-2026", "obs-collab-secret-2026"):
        assert old not in text
    for var in ("DEV_AAM_CLIENT_SECRET", "AUDIT_AAM_CLIENT_SECRET", "INFRA_AAM_CLIENT_SECRET", "OBS_AAM_CLIENT_SECRET"):
        assert f"{var}:?set {var} in .env" in text
