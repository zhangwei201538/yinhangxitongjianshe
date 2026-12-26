"""CI pipeline and compose default-safety static contracts."""

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_ci_contract_jobs_steps_and_removed_env_name():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    jobs = workflow["jobs"]
    required_jobs = (
        "backend", "postgresql", "docker-build", "rendered-compose-integration",
        "frontend", "redis", "dependency-audit", "smoke",
    )
    for name in required_jobs:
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
    assert "pip-audit -r requirements.txt" in audit_runs
    assert "npm audit --omit=dev --audit-level=moderate" in audit_runs
    smoke_runs = "\n".join(str(step.get("run", "")) for step in jobs["smoke"]["steps"])
    assert "deploy/local_subsystems.py" in smoke_runs and "deploy/smoke_subsystems.py --local" in smoke_runs
    assert "for host in aam dev audit infra obs itsm" in smoke_runs
    assert "curl -fsS http://127.0.0.1:8186/health/ready" in smoke_runs
    assert "Build all six standalone frontends" in "\n".join(
        str(step.get("name", "")) for step in jobs["smoke"]["steps"]
    )
    assert "/etc/hosts" in smoke_runs and "actions/upload-artifact" in text
    assert "continue-on-error" not in text
    assert "--no-save" not in text
    assert "@playwright/test@" not in text
    e2e_runs = "\n".join(str(step.get("run", "")) for step in jobs["e2e-smoke"]["steps"])
    assert "npm ci" in e2e_runs
    assert "npx playwright install --with-deps chromium" in e2e_runs
    assert "npm run test:e2e" in e2e_runs
    assert "for host in aam dev audit infra obs itsm" in e2e_runs
    assert "curl -fsS http://127.0.0.1:8186/health/ready" in e2e_runs
    assert jobs["e2e-smoke"]["env"]["ITSM_URL"] == "http://itsm.localhost:8186"
    assert "check_playwright_results.py" in e2e_runs
    assert "--reporter=json" in e2e_runs
    frontend_pkg = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert "@playwright/test" in frontend_pkg.get("devDependencies", {})
    docker_runs = "\n".join(str(step.get("run", "")) for step in jobs["docker-build"]["steps"])
    assert "docker build --file deploy/Dockerfile" in docker_runs
    assert "docker image inspect aether-ops:ci" in docker_runs
    assert "docker push" not in docker_runs and "--push" not in docker_runs
    rendered_runs = "\n".join(str(step.get("run", "")) for step in jobs["rendered-compose-integration"]["steps"])
    assert "ITSM_AAM_CLIENT_SECRET=ci-itsm-client-secret-0123456789" in rendered_runs


def test_bandit_scans_medium_severity_without_confidence_or_merge_filters():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    commands = [line.strip() for line in text.splitlines() if "run_bandit_gate" in line]
    assert len(commands) == 1
    command = commands[0]
    assert "-x backend/aam_portal" not in command
    assert command.endswith("python -m backend.scripts.run_bandit_gate")
    assert "-iii" not in command
    assert "A44_BANDIT_CLEANUP_MERGED" not in text
    assert "check_quality_ratchet" in text


def test_gitea_deploy_workflow_is_offline_render_acceptance_without_coolify():
    text = (ROOT / ".gitea" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    triggers = workflow.get("on") or workflow.get(True)
    assert triggers["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in triggers
    assert "pull_request" not in triggers

    jobs = workflow["jobs"]
    assert len(jobs) == 1
    job = next(iter(jobs.values()))
    steps = job["steps"]
    assert job["runs-on"] == "ubuntu-latest"
    assert "if" not in job
    uses = [str(step.get("uses", "")) for step in steps]
    assert "actions/checkout@v4" in uses
    setup_python = next(step for step in steps if step.get("uses") == "actions/setup-python@v5")
    assert str(setup_python["with"]["python-version"]) == "3.11"

    run_entries = [(str(step.get("name", "")), str(step.get("run", ""))) for step in steps if step.get("run")]
    assert len(run_entries) == 4
    for _, run in run_entries:
        assert "set -euo pipefail" in run
    combined = "\n".join(run for _, run in run_entries)
    install_at = combined.index("python -m pip install")
    verify_at = combined.index("python -m backend.scripts.verify_compose_stack --mode standalone --dry-run")
    render_at = combined.index("python deploy/prod/render_standalone_prod.py")
    readiness_at = combined.index("python -m backend.scripts.prod_readiness_check")
    assert install_at < verify_at < render_at < readiness_at
    assert "PyYAML" in combined
    assert "deploy/prod/docker-compose.prod.${RENDER_SHA}.yml" in combined
    assert "test -s" in combined
    readiness_step = next(run for name, run in run_entries if "prod_readiness_check" in run)
    assert "--compose" in readiness_step
    assert "--format markdown" in readiness_step
    assert "| tee rendered-compose-readiness.md" in readiness_step
    render_step = next(run for name, run in run_entries if "render_standalone_prod.py" in run)
    assert "--include-monolith" not in render_step

    forbidden = (
        "coolify",
        "trigger deployment",
        "exit 0",
        "continue-on-error",
        "|| true",
        "|| exit 0",
        "secrets.",
        "if:",
        "workflow_call",
    )
    lowered = text.lower()
    for token in forbidden:
        assert token not in lowered, token
    for step in steps:
        assert "uses" in step or "run" in step
        assert "if" not in step and "continue-on-error" not in step


def test_github_release_gate_workflow_mirrors_gitea_contract():
    text = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    triggers = workflow.get("on") or workflow.get(True)
    assert triggers["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in triggers
    assert "pull_request" not in triggers
    jobs = workflow["jobs"]
    assert len(jobs) == 1
    job = next(iter(jobs.values()))
    assert job["runs-on"] == "ubuntu-latest"
    assert "if" not in job
    steps = job["steps"]
    run_entries = [(str(step.get("name", "")), str(step.get("run", ""))) for step in steps if step.get("run")]
    assert len(run_entries) == 4
    combined = "\n".join(run for _, run in run_entries)
    install_at = combined.index("python -m pip install")
    verify_at = combined.index("python -m backend.scripts.verify_compose_stack --mode standalone --dry-run")
    render_at = combined.index("python deploy/prod/render_standalone_prod.py")
    readiness_at = combined.index("python -m backend.scripts.prod_readiness_check")
    assert install_at < verify_at < render_at < readiness_at
    for _, run in run_entries:
        assert "set -euo pipefail" in run
    lowered = text.lower()
    forbidden = (
        "coolify",
        "trigger deployment",
        "continue-on-error",
        "|| true",
        "|| exit 0",
        "secrets.",
        "if:",
        "workflow_call",
    )
    for token in forbidden:
        assert token not in lowered, token
    for step in steps:
        assert "uses" in step or "run" in step
        assert "if" not in step and "continue-on-error" not in step


def test_ci_workflow_supports_manual_dispatch_and_per_ref_concurrency():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    triggers = workflow.get("on") or workflow.get(True)
    assert "workflow_dispatch" in triggers
    concurrency = workflow["concurrency"]
    assert concurrency["group"] == "ci-${{ github.ref }}"
    assert concurrency["cancel-in-progress"] is True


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
    # D-1/D-89: all five relying parties carry the internal JWKS URL.
    for name in ("dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        assert services[name]["environment"]["OPS_AAM_JWKS_URL"] == "http://aam-portal:8000/.well-known/jwks.json"
    # D-3: no literal AAM client secret defaults remain in compose.
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for old in ("dev-hub-secret-2026", "release-audit-secret-2026", "infra-ops-secret-2026", "obs-collab-secret-2026"):
        assert old not in text
    for var in (
        "DEV_AAM_CLIENT_SECRET",
        "AUDIT_AAM_CLIENT_SECRET",
        "INFRA_AAM_CLIENT_SECRET",
        "OBS_AAM_CLIENT_SECRET",
        "ITSM_AAM_CLIENT_SECRET",
    ):
        assert f"{var}:?set {var} in .env" in text
