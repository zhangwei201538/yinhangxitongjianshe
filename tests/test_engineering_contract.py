"""D4 engineering contract tests (static config; no network or services)."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_VERSION = "3.1.0"


def _yaml(rel: str):
    return yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))


def test_pyproject_declares_gate_contract():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == EXPECTED_VERSION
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
    # Deprecated env vars are referenced only for startup warnings (D-65) and must not
    # reappear in the authoritative .env.example template.
    excluded = {
        "OPS_DATABASE_URL",
        "OPS_FORWARDED_ALLOW_IPS",
        "OPS_DEMO_MODE",
        "OPS_SSH_HOST_KEY_POLICY",
        "OPS_KNOWN_HOSTS_FILE",
    }
    missing = (config_names - excluded) - example_names
    assert not missing, f"missing OPS_* in .env.example: {sorted(missing)}"


def test_version_is_consistent_at_3_1_0():
    import ast

    from backend.core.config import settings

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    config_tree = ast.parse((ROOT / "backend/core/config.py").read_text(encoding="utf-8"))
    app_version = None
    for node in config_tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and getattr(stmt.target, "id", "") == "APP_VERSION":
                    app_version = ast.literal_eval(stmt.value)
    changelog_heading = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()[2]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert data["project"]["version"] == app_version == settings.APP_VERSION == EXPECTED_VERSION
    assert changelog_heading.startswith(f"## {EXPECTED_VERSION} ")
    assert f"当前版本 **{EXPECTED_VERSION}**" in readme


def test_python_runtime_stays_3_11_and_requirements_are_bounded():
    dockerfile = (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.11-slim" in dockerfile
    assert "FROM python:3.12" not in dockerfile
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert "<" in line, f"unbounded requirement: {line}"


def test_readme_reports_measured_compose_ci_and_mypy_inventory():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    services = _yaml("docker-compose.yml")["services"]
    ci_jobs = _yaml(".github/workflows/ci.yml")["jobs"]
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    mypy_modules = pyproject["tool"]["mypy"]["files"]
    assert f"共 **{len(services)} 个服务**" in readme
    assert f"定义 **{len(ci_jobs)} 个作业**" in readme
    assert f"**{len(mypy_modules)} 个模块**" in readme
    # D-88 adds relying-party token verification to the typed gate (36 -> 37).
    assert len(mypy_modules) == 37


def test_readme_api_inventory_and_frontend_tree_match_repository():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    api_modules = sorted(
        path.stem for path in (ROOT / "backend/api").glob("*.py") if path.stem != "__init__"
    )
    marker = f"API 路由模块（{len(api_modules)} 个）："
    assert marker in readme
    segment = readme.split(marker, 1)[1].splitlines()[0]
    listed = set(re.findall(r"`([a-z_]+)`", segment))
    assert listed == set(api_modules)
    apps = sorted(path.name for path in (ROOT / "frontend/apps").iterdir() if path.is_dir())
    # D-89 frontend app `itsm` is delivered by the parallel anti-gravity line.
    # On the dsh branch only the five existing app sources are present; in the
    # merged tree the sixth app is mandatory. Either state must provide main.ts.
    expected_apps = {"aam", "dev-release", "infra", "obs", "release-audit"}
    assert expected_apps <= set(apps) <= expected_apps | {"itsm"}
    for app in apps:
        assert f"frontend/apps/{app}/main.ts" in readme
    assert "frontend/index.html" not in readme
    assert "frontend/src/main.ts" not in readme
    assert "frontend/src/router/" not in readme


def test_readme_env_section_points_to_authoritative_template_and_new_round5_groups():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    env_text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "`.env.example` 是全部环境变量的**完整清单**" in readme
    assignments = set(re.findall(r"^([A-Z][A-Z0-9_]*)\s*=", env_text, re.M))
    ops_count = sum(name.startswith("OPS_") for name in assignments)
    assert f"当前模板共 {len(assignments)} 个赋值项，其中 `OPS_*` {ops_count} 个" in readme
    for key in (
        "OPS_SMS_PROVIDER",
        "OPS_SMS_API_KEY",
        "OPS_PLATFORM_SELFCHECK_INTERVAL_SECONDS",
        "OPS_PLATFORM_DISK_WARN_PERCENT",
        "OPS_INBOX_RECEIPT_RETENTION_DAYS",
        "OPS_PAM_GRANT_RETENTION_DAYS",
        "OPS_SECRET_EXPIRY_SCAN_INTERVAL_SECONDS",
    ):
        assert f"{key}=" in env_text
        assert key in readme
    assert "feishu" in readme and "sms" in readme


def test_security_policy_and_generated_data_model_exist_and_stay_synced():
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    for required in ("支持范围", "报告方式", "响应时限", "[SECURITY_CONTACT]", "[PGP_FINGERPRINT]"):
        assert required in security
    from backend.scripts.generate_data_model import DOC_PATH, render_document

    assert DOC_PATH.exists()
    assert DOC_PATH.read_text(encoding="utf-8") == render_document()
