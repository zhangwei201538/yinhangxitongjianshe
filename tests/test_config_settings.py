"""Shared ``Settings`` contract for uploads, live pipelines and the registry."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PROBE = (
    "import json; from backend.core.config import settings as s; "
    "print(json.dumps({"
    "'upload_dir': str(s.UPLOAD_DIR), 'upload_is_path': isinstance(s.UPLOAD_DIR, type(__import__('pathlib').Path())), "
    "'live': s.PIPELINE_LIVE_ENABLED, 'live_is_bool': isinstance(s.PIPELINE_LIVE_ENABLED, bool), "
    "'mode': s.REGISTRY_MODE, 'mode_raw': s.REGISTRY_MODE_RAW, "
    "'hosts': s.REGISTRY_ALLOWED_HOSTS, 'hosts_is_list': isinstance(s.REGISTRY_ALLOWED_HOSTS, list), "
    "'ca': s.REGISTRY_CA_FILE, 'ca_is_str': isinstance(s.REGISTRY_CA_FILE, str), "
    "'creds': {k: list(v) for k, v in s.REGISTRY_CREDENTIALS.items()}"
    "}))"
)


def _clean_env() -> dict[str, str]:
    prefixes = (
        "OPS_UPLOAD_DIR",
        "OPS_PIPELINE_LIVE_ENABLED",
        "OPS_REGISTRY_MODE",
        "OPS_REGISTRY_ALLOWED_HOSTS",
        "OPS_REGISTRY_CA_FILE",
        "OPS_REGISTRY_DEV_",
        "OPS_REGISTRY_PREPROD_",
        "OPS_REGISTRY_PROD_",
        "OPS_HARBOR_",
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith(prefixes)}
    env.pop("OPS_UPLOAD_DIR", None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _probe(**overrides: str) -> dict:
    env = _clean_env()
    env.update(overrides)
    proc = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_defaults_and_types():
    from backend.core.config import DATA_DIR

    data = _probe()
    assert Path(data["upload_dir"]) == DATA_DIR / "uploads"
    assert data["upload_is_path"] is True
    assert data["live"] is False and data["live_is_bool"] is True
    assert data["mode"] == "simulation"
    assert data["hosts"] == [] and data["hosts_is_list"] is True
    assert data["ca"] == "" and data["ca_is_str"] is True
    assert data["creds"] == {"dev": ["", ""], "preprod": ["", ""], "prod": ["", ""]}


def test_upload_dir_import_does_not_create_directory(tmp_path):
    target = tmp_path / "not-created-yet" / "uploads"
    data = _probe(OPS_UPLOAD_DIR=str(target))
    assert Path(data["upload_dir"]) == target
    assert not target.exists()


def test_environment_overrides_and_comma_list_parsing(tmp_path):
    upload_root = tmp_path / "volume" / "uploads"
    data = _probe(
        OPS_UPLOAD_DIR=str(upload_root),
        OPS_PIPELINE_LIVE_ENABLED="TrUe",
        OPS_REGISTRY_MODE="  Harbor  ",
        OPS_REGISTRY_ALLOWED_HOSTS=(
            " harbor-dev.example.test, ,harbor-preprod.example.test:8443, harbor-prod.example.test "
        ),
        OPS_REGISTRY_CA_FILE=" /etc/aether/registry-ca.pem ",
        OPS_REGISTRY_DEV_USER="dev-robot",
        OPS_REGISTRY_DEV_PASSWORD="dev-secret",
        OPS_REGISTRY_PREPROD_USER="preprod-robot",
        OPS_REGISTRY_PREPROD_PASSWORD="preprod-secret",
        OPS_REGISTRY_PROD_USER="prod-robot",
        OPS_REGISTRY_PROD_PASSWORD="prod-secret",
        # Removed legacy variables must be ignored.
        OPS_HARBOR_DEV_USER="legacy-user",
        OPS_HARBOR_DEV_PASSWORD="legacy-password",
    )
    assert Path(data["upload_dir"]) == upload_root
    assert data["live"] is True
    assert data["mode"] == "harbor"
    assert data["hosts"] == [
        "harbor-dev.example.test",
        "harbor-preprod.example.test:8443",
        "harbor-prod.example.test",
    ]
    assert data["ca"] == "/etc/aether/registry-ca.pem"
    assert data["creds"] == {
        "dev": ["dev-robot", "dev-secret"],
        "preprod": ["preprod-robot", "preprod-secret"],
        "prod": ["prod-robot", "prod-secret"],
    }


def test_invalid_registry_mode_falls_back_and_warns():
    script = (
        "from backend.core.config import settings as s; "
        "print(s.REGISTRY_MODE, s.REGISTRY_MODE_RAW, '||'.join(s.insecure_defaults()))"
    )
    env = _clean_env()
    env["OPS_REGISTRY_MODE"] = "warehouse"
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    mode, raw, warnings = proc.stdout.strip().splitlines()[-1].split(" ", 2)
    assert mode == "simulation"
    assert raw == "warehouse"
    assert "非法" in warnings and "simulation" in warnings


def test_insecure_defaults_warn_for_empty_allowlist_and_missing_credentials(tmp_path):
    script = (
        "from backend.core.config import settings as s; "
        "print('||'.join(s.insecure_defaults()))"
    )
    env = _clean_env()
    env.update(
        {
            "OPS_REGISTRY_MODE": "harbor",
            "OPS_REGISTRY_ALLOWED_HOSTS": "",
            "OPS_REGISTRY_DEV_USER": "dev-user",
            "OPS_REGISTRY_DEV_PASSWORD": "dev-pass",
            "OPS_REGISTRY_PREPROD_USER": "preprod-user",
            # preprod password missing
            "OPS_REGISTRY_PROD_USER": "",
            "OPS_REGISTRY_PROD_PASSWORD": "",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    warnings = proc.stdout
    assert "OPS_REGISTRY_ALLOWED_HOSTS" in warnings
    assert "PREPROD" in warnings and "PROD" in warnings
    assert "DEV_USER" not in warnings


def test_env_example_and_operations_document_registry_contract():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "OPS_UPLOAD_DIR=",
        "OPS_PIPELINE_LIVE_ENABLED=false",
        "OPS_REGISTRY_MODE=simulation",
        "OPS_REGISTRY_DEV_USER=",
        "OPS_REGISTRY_DEV_PASSWORD=",
        "OPS_REGISTRY_PREPROD_USER=",
        "OPS_REGISTRY_PREPROD_PASSWORD=",
        "OPS_REGISTRY_PROD_USER=",
        "OPS_REGISTRY_PROD_PASSWORD=",
        "OPS_REGISTRY_ALLOWED_HOSTS=",
        "OPS_REGISTRY_CA_FILE=",
    ):
        assert key in example, key
    assert "OPS_HARBOR_" not in example

    operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    for key in (
        "OPS_UPLOAD_DIR",
        "OPS_PIPELINE_LIVE_ENABLED",
        "OPS_REGISTRY_MODE",
        "OPS_REGISTRY_ALLOWED_HOSTS",
        "OPS_REGISTRY_CA_FILE",
        "REGISTRY_CREDENTIALS",
    ):
        assert key in operations, key


def test_compose_forwards_shared_settings_to_api():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    api_env = compose["services"]["aether-api"]["environment"]
    expected = {
        "OPS_UPLOAD_DIR": "${OPS_UPLOAD_DIR:-/app/data/uploads}",
        "OPS_PIPELINE_LIVE_ENABLED": "${OPS_PIPELINE_LIVE_ENABLED:-false}",
        "OPS_REGISTRY_MODE": "${OPS_REGISTRY_MODE:-simulation}",
        "OPS_REGISTRY_ALLOWED_HOSTS": "${OPS_REGISTRY_ALLOWED_HOSTS:-}",
        "OPS_REGISTRY_CA_FILE": "${OPS_REGISTRY_CA_FILE:-}",
    }
    for env_name in ("DEV", "PREPROD", "PROD"):
        for suffix in ("USER", "PASSWORD"):
            key = f"OPS_REGISTRY_{env_name}_{suffix}"
            expected[key] = f"${{{key}:-}}"
    for key, value in expected.items():
        assert api_env[key] == value, key
    assert not any(key.startswith("OPS_HARBOR_") for key in api_env)


def test_deprecated_env_vars_warn_once_without_leaking_values(monkeypatch):
    from backend.core.config import settings

    for name in ("OPS_DEMO_MODE", "OPS_SSH_HOST_KEY_POLICY", "OPS_KNOWN_HOSTS_FILE"):
        monkeypatch.delenv(name, raising=False)
    baseline = settings.deprecated_env_warnings()
    assert baseline == []
    assert not any("OPS_DEMO_MODE" in warning for warning in settings.insecure_defaults())

    monkeypatch.setenv("OPS_DEMO_MODE", "true-secret-value-123")
    monkeypatch.setenv("OPS_SSH_HOST_KEY_POLICY", "tofu-secret-value-456")
    monkeypatch.setenv("OPS_KNOWN_HOSTS_FILE", "/secret/known_hosts")
    warnings = settings.deprecated_env_warnings()
    assert len(warnings) == 3
    demo = [w for w in warnings if w.startswith("OPS_DEMO_MODE ")]
    assert len(demo) == 1
    assert "OPS_SEED_DEMO" in demo[0]
    assert "已废弃" in demo[0] and "已忽略" in demo[0]
    for name in ("OPS_SSH_HOST_KEY_POLICY", "OPS_KNOWN_HOSTS_FILE"):
        matched = [w for w in warnings if w.startswith(f"{name} ")]
        assert len(matched) == 1
        assert "已移除" in matched[0] and "已忽略" in matched[0]
    joined = "\n".join(warnings)
    for value in ("true-secret-value-123", "tofu-secret-value-456", "/secret/known_hosts"):
        assert value not in joined

    # The same warnings surface through the standard startup channel and never block.
    assert settings.fatal_security_error() is None
    insecure = settings.insecure_defaults()
    assert [w for w in warnings if w in insecure] == warnings


def test_deprecated_env_vars_do_not_change_insecure_defaults_when_absent(monkeypatch):
    from backend.core.config import settings

    for name in ("OPS_DEMO_MODE", "OPS_SSH_HOST_KEY_POLICY", "OPS_KNOWN_HOSTS_FILE"):
        monkeypatch.delenv(name, raising=False)
    before = list(settings.insecure_defaults())
    deprecated_names = ("OPS_DEMO_MODE", "OPS_SSH_HOST_KEY_POLICY", "OPS_KNOWN_HOSTS_FILE")
    assert not any(name in item for item in before for name in deprecated_names)
    assert settings.deprecated_env_warnings() == []
