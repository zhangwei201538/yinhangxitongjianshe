"""D-9: production deployment manifest is versioned and secret-free."""

import importlib.util
import py_compile
from pathlib import Path

import yaml


def _load_script(rel: str):
    spec = importlib.util.spec_from_file_location(Path(rel).stem, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parent.parent
PROD = ROOT / "deploy" / "prod"


def test_prod_manifest_files_are_complete_and_generated_artifacts_absent(tmp_path):
    required = {
        "render_standalone_prod.py",
        "Caddyfile.template",
        "deploy_standalone.py",
        "update_env_standalone.py",
        "verify_standalone_https.py",
        "demo_topup.py",
        "run_demo_topup.py",
        "verify_demo_data_https.py",
        "README.md",
    }
    assert required <= {p.name for p in PROD.iterdir() if p.is_file()}
    assert not list(PROD.glob("docker-compose.prod.*.yml"))
    assert not list(PROD.glob("*.tar.gz"))
    template = (PROD / "Caddyfile.template").read_text(encoding="utf-8")
    assert "{{SUBDOMAIN}}" in template
    assert template.count("reverse_proxy 127.0.0.1:818") == 6
    assert "redir https://aam.{{SUBDOMAIN}}{uri} permanent" in template
    for script in required:
        if script.endswith(".py"):
            py_compile.compile(
                str(PROD / script),
                cfile=str(tmp_path / f"{script}.pyc"),
                doraise=True,
            )
            text = (PROD / script).read_text(encoding="utf-8")
            for forbidden in ("154.217.234.188", "xiaolizi.zgywz.top"):
                assert forbidden not in text, (script, forbidden)
            for secret in ("dev-hub-secret-2026", "infra-ops-secret-2026", "obs-collab-secret-2026"):
                assert secret not in text


def test_cd_scripts_are_parameterized_and_refuse_placeholder_hosts():
    for name in (
        "deploy_standalone.py",
        "update_env_standalone.py",
        "verify_standalone_https.py",
        "verify_demo_data_https.py",
    ):
        text = (PROD / name).read_text(encoding="utf-8")
        assert "AETHER_DOMAIN" in text, name
        assert 'DOMAIN = "example.invalid"' not in text, name
        assert 'HOST = "example.invalid"' not in text, name
    deploy = (PROD / "deploy_standalone.py").read_text(encoding="utf-8")
    assert "AETHER_HOST" in deploy and "AETHER_HOST_FP" in deploy and "AETHER_SHA" in deploy
    assert "AutoAddPolicy" not in deploy
    assert "aether-main-9608334.tar.gz" not in deploy
    update_env = (PROD / "update_env_standalone.py").read_text(encoding="utf-8")
    assert "AETHER_ENV_PATH" in update_env
    assert "example.invalid is refused" in update_env


def test_render_prod_adds_jwks_loopback_ports_secret_placeholders_and_caddy(tmp_path):
    mod = _load_script("deploy/prod/render_standalone_prod.py")
    result = mod.render(ROOT / "docker-compose.yml", tmp_path, "example.invalid", "TEST", write=True)
    assert (tmp_path / "docker-compose.prod.TEST.yml").is_file()
    caddy = (tmp_path / "Caddyfile.new").read_text(encoding="utf-8")
    assert "{{SUBDOMAIN}}" not in caddy
    assert "aam.example.invalid" in caddy and "redir https://aam.example.invalid{uri} permanent" in caddy
    services = result["services"]
    assert "traefik" not in services
    assert "aether-api" not in services
    assert "aether-api" not in result["compose_text"]
    assert services["scheduler"]["depends_on"] == {
        "data-init": {"condition": "service_completed_successfully"},
    }
    for name, service in services.items():
        depends = service.get("depends_on") or {}
        assert "aether-api" not in depends, name
    for name, port in (
        ("aam-portal", 8181),
        ("dev-release-hub", 8182),
        ("release-audit", 8183),
        ("infra-ops", 8184),
        ("obs-collab", 8185),
        ("itsm-hub", 8186),
    ):
        assert services[name]["ports"] == [f"127.0.0.1:{port}:8000"]
        assert services[name]["environment"]["OPS_ENV"] == "production"
        assert services[name]["environment"]["OPS_SEED_DEMO"] == "false"
    for name in ("dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = services[name]["environment"]
        assert env["OPS_AAM_JWKS_URL"] == "http://aam-portal:8000/.well-known/jwks.json"
        assert ":?set " in env["OPS_AAM_CLIENT_SECRET"]
        assert env["OPS_AAM_AUTHORIZATION_URL"] == "https://aam.example.invalid/oauth/authorize"
    itsm = services["itsm-hub"]
    assert itsm["environment"]["OPS_FRONTEND_DIST"] == "/app/frontend/itsm"
    assert itsm["environment"]["OPS_AAM_CLIENT_ID"] == "bank-itsm-service-hub"
    assert itsm["environment"]["OPS_AAM_CLIENT_SECRET"] == (
        "${ITSM_AAM_CLIENT_SECRET:?set ITSM_AAM_CLIENT_SECRET in .env}"
    )
    assert itsm["environment"]["OPS_AAM_REDIRECT_URI"] == "https://itsm.example.invalid/api/v1/auth/aam/callback"
    assert itsm["build"]["args"]["VITE_ITSM_URL"] == "https://itsm.example.invalid"
    sync_env = services["aam-clients-sync"]["environment"]
    assert sync_env["ITSM_AAM_CLIENT_SECRET"] == "${ITSM_AAM_CLIENT_SECRET:?set ITSM_AAM_CLIENT_SECRET in .env}"
    assert sync_env["ITSM_AAM_REDIRECT_URI"] == "https://itsm.example.invalid/api/v1/auth/aam/callback"
    for old in ("dev-hub-secret-2026", "release-audit-secret-2026", "infra-ops-secret-2026", "obs-collab-secret-2026"):
        assert old not in result["compose_text"]
    assert services["aam-portal"]["environment"]["OPS_AAM_DEV_AUTO_APPROVE"] == "${OPS_AAM_DEV_AUTO_APPROVE:-false}"


def test_render_prod_retires_monolith_by_default_and_keeps_explicit_escape(tmp_path):
    mod = _load_script("deploy/prod/render_standalone_prod.py")
    source = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))

    default_doc = mod.render_compose_dict(source, "example.invalid")
    assert "aether-api" not in default_doc["services"]
    for name in ("scheduler", "prometheus", "dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        assert "aether-api" not in (default_doc["services"][name].get("depends_on") or {}), name
    # The renderer must not mutate its input document or the checked-in base compose.
    assert "aether-api" in source["services"]
    assert "aether-api" in source["services"]["scheduler"]["depends_on"]
    assert "aether-api" in yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]

    escaped = mod.render_compose_dict(source, "example.invalid", include_monolith=True)
    api = escaped["services"]["aether-api"]
    assert api["ports"] == ["127.0.0.1:8000:8000"]
    assert api["environment"]["OPS_ENV"] == "production"
    assert api["environment"]["OPS_SEED_DEMO"] == "false"
    assert api["environment"]["OPS_CORS_ORIGINS"] == (
        "https://aam.example.invalid,https://dev.example.invalid,https://audit.example.invalid,"
        "https://infra.example.invalid,https://obs.example.invalid,https://itsm.example.invalid"
    )
    assert api["environment"]["OPS_FORWARDED_ALLOW_IPS"] == "127.0.0.1,172.30.0.1"
    assert escaped["services"]["scheduler"]["depends_on"] == {
        "aether-api": {"condition": "service_healthy"},
        "data-init": {"condition": "service_completed_successfully"},
    }

    default_out = tmp_path / "cli-default"
    assert mod.main(["--domain", "example.invalid", "--sha", "CLI", "--out", str(default_out)]) == 0
    cli_default = yaml.safe_load(
        (default_out / "docker-compose.prod.CLI.yml").read_text(encoding="utf-8")
    )
    assert "aether-api" not in cli_default["services"]
    assert "aether-api" not in (default_out / "docker-compose.prod.CLI.yml").read_text(encoding="utf-8")

    escape_out = tmp_path / "cli-escape"
    assert (
        mod.main(
            [
                "--domain",
                "example.invalid",
                "--sha",
                "ESCAPE",
                "--out",
                str(escape_out),
                "--include-monolith",
            ]
        )
        == 0
    )
    cli_escape = yaml.safe_load(
        (escape_out / "docker-compose.prod.ESCAPE.yml").read_text(encoding="utf-8")
    )
    assert "aether-api" in cli_escape["services"]


def test_render_prod_dependency_graph_strips_monolith_edges_in_dict_and_list_forms():
    mod = _load_script("deploy/prod/render_standalone_prod.py")
    doc = {
        "services": {
            "aether-api": {"environment": {}, "ports": ["8000:8000"]},
            "scheduler": {"depends_on": {"aether-api": {"condition": "service_healthy"}}},
            "worker-list": {"depends_on": ["aether-api"]},
            "worker-mixed": {"depends_on": ["db", "aether-api"]},
            "db": {"image": "postgres:16-alpine"},
            "redis": {"image": "redis:7-alpine"},
        }
    }
    mod._retire_monolith(doc["services"])
    assert "aether-api" not in doc["services"]
    assert doc["services"]["scheduler"]["depends_on"] == {
        "db": {"condition": "service_healthy"},
        "redis": {"condition": "service_healthy"},
        "data-init": {"condition": "service_completed_successfully"},
    }
    assert "depends_on" not in doc["services"]["worker-list"]
    assert doc["services"]["worker-mixed"]["depends_on"] == ["db"]


def test_render_prod_injects_shared_redis_and_https_issuer_for_all_subsystems(tmp_path):
    mod = _load_script("deploy/prod/render_standalone_prod.py")
    result = mod.render(ROOT / "docker-compose.yml", tmp_path, "bank.example.invalid", "ISSUER", write=False)
    services = result["services"]
    for name in ("aam-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab", "itsm-hub"):
        env = services[name]["environment"]
        assert env["OPS_REDIS_URL"] == (
            "redis://:${REDIS_PASSWORD:?set REDIS_PASSWORD in .env}@redis:6379/2"
        )
        assert env["OPS_AAM_ISSUER"] == "https://aam.bank.example.invalid"
        assert services[name]["depends_on"]["redis"]["condition"] == "service_healthy"
