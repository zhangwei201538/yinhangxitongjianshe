from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _compose():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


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
    assert "OPS_DEMO_MODE" in text
    # Account safety is enforced by the application with a clear Chinese error;
    # the launcher must not preemptively exit when the existing admin is already secure.
    assert "exit 1" not in text
    assert "if [ -z \"${OPS_ADMIN_PASS" not in text
    assert "admin123" not in text
    assert "ops123456" not in text


def test_env_example_has_no_real_secrets():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for marker in ("admin123", "ops123456", "change-this-production-secret-key", "demo_token"):
        assert marker not in text
    for required in ("OPS_SECRET_KEY=", "OPS_DATA_KEY=", "POSTGRES_PASSWORD=", "REDIS_PASSWORD=", "OPS_METRICS_TOKEN="):
        assert required in text


def test_all_five_subsystems_share_redis_and_default_aam_issuer():
    compose = _compose()
    services = compose["services"]
    redis_url = "redis://:${REDIS_PASSWORD:?set REDIS_PASSWORD in .env}@redis:6379/2"
    issuer = "${OPS_AAM_ISSUER:-http://aam.localhost}"
    for name in ("aam-portal", "dev-release-hub", "release-audit", "infra-ops", "obs-collab"):
        env = services[name]["environment"]
        assert env["OPS_REDIS_URL"] == redis_url, name
        assert env["OPS_AAM_ISSUER"] == issuer, name
        assert services[name]["depends_on"]["redis"]["condition"] == "service_healthy", name
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "all five standalone subsystems" in env_example
    assert "http://aam.localhost" in env_example
