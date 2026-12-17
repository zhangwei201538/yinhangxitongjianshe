"""D4 engineering contract tests (static config; no network or services)."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _yaml(rel: str):
    return yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))


def test_pyproject_declares_gate_contract():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == "3.0.0"
    assert data["tool"]["ruff"]["line-length"] == 120
    lint = data["tool"]["ruff"]["lint"]
    assert {"E", "F", "I", "B", "UP"} <= set(lint["select"])
    assert data["tool"]["mypy"]["ignore_missing_imports"] is True
    assert isinstance(data["tool"]["mypy"]["files"], list)
    assert data["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]


def test_ci_workflow_is_valid_yaml_with_backend_matrix_postgres_and_frontend():
    ci = _yaml(".github/workflows/ci.yml")
    jobs = ci["jobs"]
    text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "3.11" in text and "3.12" in text
    assert "pg_isready" in text
    assert "tests/test_migrations.py" in text
    assert "OPS_DATABASE_URL" in text
    assert "npm run type-check" in text
    assert "npm test" in text
    assert "npm run build" in text
    assert "pytest tests -q" in text
    assert any("postgres" in str(job.get("services", "")) for job in jobs.values())


def test_compose_healthchecks_worker_scheduler_and_batch_passthrough():
    services = _yaml("docker-compose.yml")["services"]
    worker = services["celery-worker"]
    assert worker["healthcheck"]["test"]
    assert "celery" in " ".join(worker["healthcheck"]["test"])
    assert "inspect" in " ".join(worker["healthcheck"]["test"])
    assert "ping" in " ".join(worker["healthcheck"]["test"])
    scheduler = services["scheduler"]
    hc = " ".join(scheduler["healthcheck"]["test"])
    assert "schedule_healthcheck" in hc or "scheduler" in hc
    for key, default in (
        ("OPS_BATCH_MAX_CONCURRENT_JOBS", "4"),
        ("OPS_BATCH_MAX_CONCURRENT_HOSTS", "16"),
        ("OPS_BATCH_MAX_QUEUED_JOBS", "100"),
    ):
        assert worker["environment"][key] == f"${{{key}:-{default}}}"
        assert scheduler["environment"][key] == f"${{{key}:-{default}}}"
    assert scheduler["environment"]["OPS_ALLOW_LOCAL_EXEC"] == "${OPS_ALLOW_LOCAL_EXEC:-false}"
    assert scheduler["volumes"] and worker["volumes"]
    assert services["prometheus"]["volumes"][-1].endswith(":/prometheus")


def test_env_template_covers_all_ops_variables():
    config = (ROOT / "backend/core/config.py").read_text(encoding="utf-8")
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    config_names = set(re.findall(r"OPS_[A-Z0-9_]+", config))
    config_names.discard("OPS_REGISTRY_")
    example_names = set(re.findall(r"^\s*(OPS_[A-Z0-9_]+)\s*=", example, re.M))
    excluded = {"OPS_DATABASE_URL", "OPS_FORWARDED_ALLOW_IPS"}
    missing = (config_names - excluded) - example_names
    assert not missing, f"missing OPS_* in .env.example: {sorted(missing)}"


def test_version_is_3_0_0():
    from backend.core.config import settings

    assert settings.APP_VERSION == "3.0.0"


def test_python_runtime_stays_3_11_and_requirements_are_bounded():
    dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.11-slim" in dockerfile
    assert "FROM python:3.12" not in dockerfile
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert "<" in line, f"unbounded requirement: {line}"
