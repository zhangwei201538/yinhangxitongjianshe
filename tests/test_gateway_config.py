"""独立六子系统 + AAM SSO：Compose / Traefik / Dockerfile / 本地运行器 / 冒烟脚本离线契约测试。"""

import importlib.util
from pathlib import Path

import httpx
import pytest
import yaml

from backend.scripts import sync_aam_clients

ROOT = Path(__file__).resolve().parent.parent

SUBSYSTEMS = {
    "aam": {
        "host": "aam.localhost",
        "port": 8181,
        "service": "bank-aam-portal",
        "compose": "aam-portal",
        "dist": "aam",
        "module": "backend.aam_portal.main:app",
    },
    "dev": {
        "host": "dev.localhost",
        "port": 8182,
        "service": "bank-dev-release-hub",
        "compose": "dev-release-hub",
        "dist": "dev-release",
        "module": "backend.dev_release_hub.main:app",
    },
    "audit": {
        "host": "audit.localhost",
        "port": 8183,
        "service": "bank-release-audit",
        "compose": "release-audit",
        "dist": "release-audit",
        "module": "backend.release_audit_hub.main:app",
    },
    "infra": {
        "host": "infra.localhost",
        "port": 8184,
        "service": "bank-infra-ops",
        "compose": "infra-ops",
        "dist": "infra",
        "module": "backend.infra_ops.main:app",
    },
    "obs": {
        "host": "obs.localhost",
        "port": 8185,
        "service": "bank-observability-collab",
        "compose": "obs-collab",
        "dist": "obs",
        "module": "backend.obs_collab.main:app",
    },
    "itsm": {
        "host": "itsm.localhost",
        "port": 8186,
        "service": "bank-itsm-service-hub",
        "compose": "itsm-hub",
        "dist": "itsm",
        "module": "backend.itsm_hub.main:app",
    },
}
BUSINESS = ("dev", "audit", "infra", "obs", "itsm")
VITE_ARGS = {
    "VITE_AAM_URL": "aam",
    "VITE_DEV_RELEASE_URL": "dev",
    "VITE_AUDIT_URL": "audit",
    "VITE_INFRA_URL": "infra",
    "VITE_OBS_URL": "obs",
    "VITE_ITSM_URL": "itsm",
}


def _compose():
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _dynamic():
    return yaml.safe_load((ROOT / "deploy" / "traefik" / "dynamic.yml").read_text(encoding="utf-8"))


def _load_script(rel: str):
    spec = importlib.util.spec_from_file_location(Path(rel).stem, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_compose_defines_six_independent_subsystems_and_traefik():
    compose = _compose()
    services = compose["services"]
    for name in (
        "db",
        "redis",
        "aether-api",
        "celery-worker",
        "scheduler",
        "prometheus",
        "traefik",
        "aam-clients-sync",
    ):
        assert name in services, name
    for info in SUBSYSTEMS.values():
        assert info["compose"] in services
        assert info["module"] in " ".join(str(x) for x in services[info["compose"]]["command"])
    traefik = services["traefik"]
    assert any(":80" in str(port) for port in traefik["ports"])
    assert any(
        str(port).startswith("127.0.0.1:") and "GATEWAY_DASHBOARD_PORT" in str(port) and str(port).endswith(":8080")
        for port in traefik["ports"]
    )
    volumes = " ".join(str(v) for v in traefik["volumes"])
    assert "/etc/traefik/traefik.yml:ro" in volumes and "/etc/traefik/dynamic.yml:ro" in volumes
    for info in SUBSYSTEMS.values():
        assert traefik["depends_on"][info["compose"]]["condition"] == "service_healthy"
    assert compose["networks"]["default"]["ipam"]["config"][0]["subnet"].endswith("172.30.0.0/16}")
    sync = services["aam-clients-sync"]
    assert sync["restart"] == "no" and sync["depends_on"]["aam-portal"]["condition"] == "service_healthy"
    assert "backend.scripts.sync_aam_clients" in " ".join(str(x) for x in sync["command"])


def test_subsystems_have_independent_aam_clients_frontend_dists_and_build_args():
    services = _compose()["services"]
    expected_clients = {
        "dev-release-hub": ("bank-dev-release-hub", "dev.localhost", "DEV_AAM_CLIENT_SECRET"),
        "release-audit": ("bank-release-audit", "audit.localhost", "AUDIT_AAM_CLIENT_SECRET"),
        "infra-ops": ("bank-infra-ops", "infra.localhost", "INFRA_AAM_CLIENT_SECRET"),
        "obs-collab": ("bank-observability-collab", "obs.localhost", "OBS_AAM_CLIENT_SECRET"),
        "itsm-hub": ("bank-itsm-service-hub", "itsm.localhost", "ITSM_AAM_CLIENT_SECRET"),
    }
    for service, (client_id, host, secret_env) in expected_clients.items():
        env = services[service]["environment"]
        assert env["OPS_ENV"] == "${OPS_ENV:-production}"
        assert env["OPS_AAM_ENABLED"] == "true"
        assert env["OPS_AAM_REQUIRED"] == "true"
        assert env["OPS_AAM_AUTHORIZATION_URL"] == "http://aam.localhost/oauth/authorize"
        assert env["OPS_AAM_TOKEN_URL"] == "http://aam-portal:8000/oauth/token"
        assert env["OPS_AAM_USERINFO_URL"] == "http://aam-portal:8000/oauth/userinfo"
        assert env["OPS_AAM_CLIENT_ID"] == client_id
        assert secret_env in env["OPS_AAM_CLIENT_SECRET"]
        assert env["OPS_AAM_REDIRECT_URI"] == f"http://{host}/api/v1/auth/aam/callback"
        assert env["OPS_AAM_ROLE_CLAIM"] == "role"
        assert '"admin":"admin"' in env["OPS_AAM_ROLE_MAP"] and '"operator":"operator"' in env["OPS_AAM_ROLE_MAP"]
        assert env["OPS_AAM_DEFAULT_ROLE"] == "viewer"
        assert env["OPS_AAM_PKCE"] == "true"
        assert env["OPS_FORWARDED_ALLOW_IPS"] == "${OPS_GATEWAY_FORWARDED_ALLOW_IPS:-172.30.0.1}"
    for _key, info in SUBSYSTEMS.items():
        service = services[info["compose"]]
        env = service["environment"]
        assert env["OPS_FRONTEND_DIST"] == f"/app/frontend/{info['dist']}"
        args = service["build"]["args"]
        for arg, target in VITE_ARGS.items():
            assert args[arg] == f"http://{SUBSYSTEMS[target]['host']}"
    aam_env = services["aam-portal"]["environment"]
    assert aam_env["OPS_AAM_ENABLED"] == "false" and aam_env["OPS_AAM_REQUIRED"] == "false"
    assert "OPS_AAM_CLIENT_ID" not in aam_env and "OPS_AAM_CLIENT_SECRET" not in aam_env
    assert aam_env["OPS_FRONTEND_DIST"] == "/app/frontend/aam"
    assert aam_env["OPS_AAM_DEV_AUTO_APPROVE"] == "${OPS_AAM_DEV_AUTO_APPROVE:-false}"
    post_logout = aam_env["OPS_AAM_POST_LOGOUT_REDIRECTS"]
    for host in (
        "aam.localhost",
        "dev.localhost",
        "audit.localhost",
        "infra.localhost",
        "obs.localhost",
        "itsm.localhost",
    ):
        assert f"http://{host}," in post_logout or post_logout.endswith(f"http://{host}}}")
    for port in (8181, 8182, 8183, 8184, 8185, 8186):
        assert f":{port}," in post_logout or f":{port}}}" in post_logout
    # Sync task client credentials match the 5 business service envs.
    sync_env = services["aam-clients-sync"]["environment"]
    for service, (_client_id, _host, secret_env) in expected_clients.items():
        assert sync_env[secret_env] == services[service]["environment"]["OPS_AAM_CLIENT_SECRET"]
        redirect_env = secret_env.replace("_CLIENT_SECRET", "_REDIRECT_URI")
        assert sync_env[redirect_env] == services[service]["environment"]["OPS_AAM_REDIRECT_URI"]


def test_traefik_routes_each_host_to_its_own_subsystem_without_shared_frontend():
    static = yaml.safe_load((ROOT / "deploy" / "traefik" / "traefik.yml").read_text(encoding="utf-8"))
    assert static["entryPoints"]["web"]["address"] == ":80"
    assert static["providers"]["file"]["filename"] == "/etc/traefik/dynamic.yml"
    assert static["api"]["dashboard"] is True
    assert static["api"]["insecure"] is False
    dynamic = _dynamic()["http"]
    routers, services = dynamic["routers"], dynamic["services"]
    assert "frontend" not in services
    assert not dynamic.get("middlewares")
    assert len(routers) == 6
    for key, info in SUBSYSTEMS.items():
        router = routers[key]
        assert router["rule"] == f"Host(`{info['host']}`)"
        assert router["entryPoints"] == ["web"]
        assert router["service"] == info["compose"]
        assert "middlewares" not in router
        assert services[info["compose"]]["loadBalancer"]["servers"][0]["url"] == f"http://{info['compose']}:8000"
    raw = (ROOT / "deploy" / "traefik" / "dynamic.yml").read_text(encoding="utf-8")
    assert "/subsystems/" not in raw and "aether-api:8000" not in raw and "redirectRegex" not in raw


def test_dockerfile_builds_six_frontends_with_vite_args_and_copies_per_app_dists():
    text = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    assert text.count("FROM ") >= 3
    for arg in (*VITE_ARGS,):
        assert f"ARG {arg}=" in text
    assert "RUN npm ci --no-audit --no-fund" in text and "RUN npm run build" in text
    assert "COPY --from=frontend-build --chown=aether:aether /frontend/dist ./frontend" in text
    assert "COPY --from=frontend-build --chown=aether:aether /frontend/dist ./frontend/dist" not in text
    assert "USER aether" in text and "HEALTHCHECK" in text


def test_env_example_documents_new_sso_gateway_and_removes_shared_spa_wording():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for key in (
        "OPS_AAM_DEV_AUTO_APPROVE=false",
        "OPS_AAM_POST_LOGOUT_REDIRECTS=http://aam.localhost,http://dev.localhost,",
        "GATEWAY_HTTP_PORT=80",
        "GATEWAY_DASHBOARD_PORT=8080",
        "OPS_COMPOSE_SUBNET=172.30.0.0/16",
        "VITE_AAM_URL=http://aam.localhost",
        "VITE_DEV_RELEASE_URL=http://dev.localhost",
        "VITE_AUDIT_URL=http://audit.localhost",
        "VITE_INFRA_URL=http://infra.localhost",
        "VITE_OBS_URL=http://obs.localhost",
        "VITE_ITSM_URL=http://itsm.localhost",
        "DEV_AAM_CLIENT_SECRET=",
        "AUDIT_AAM_CLIENT_SECRET=",
        "INFRA_AAM_CLIENT_SECRET=",
        "OBS_AAM_CLIENT_SECRET=",
        "ITSM_AAM_CLIENT_SECRET=",
        "http://infra.localhost:8184",
        "http://obs.localhost:8185",
        "http://itsm.localhost:8186",
    ):
        assert key in text, key
    assert "OPS_SUBSYSTEM_AAM_REQUIRED" not in text
    assert "VITE_AAM_URL=http://aam.localhost:8181" not in text


def test_sync_aam_clients_builds_specs_and_reconciles_through_management_api():
    base_env = {
        "DEV_AAM_CLIENT_SECRET": "dev-secret-test",
        "AUDIT_AAM_CLIENT_SECRET": "audit-secret-test",
        "INFRA_AAM_CLIENT_SECRET": "infra-secret-test",
        "OBS_AAM_CLIENT_SECRET": "obs-secret-test",
        "ITSM_AAM_CLIENT_SECRET": "itsm-secret-test",
    }
    with pytest.raises(RuntimeError):
        sync_aam_clients.build_client_specs({})
    specs = sync_aam_clients.build_client_specs(base_env)
    assert [s["client_id"] for s in specs] == [
        "bank-dev-release-hub",
        "bank-release-audit",
        "bank-infra-ops",
        "bank-observability-collab",
        "bank-itsm-service-hub",
    ]
    assert [s["redirect_uri"] for s in specs] == [
        "http://dev.localhost/api/v1/auth/aam/callback",
        "http://audit.localhost/api/v1/auth/aam/callback",
        "http://infra.localhost/api/v1/auth/aam/callback",
        "http://obs.localhost/api/v1/auth/aam/callback",
        "http://itsm.localhost/api/v1/auth/aam/callback",
    ]
    custom = sync_aam_clients.build_client_specs(
        {
            **base_env,
            "INFRA_AAM_CLIENT_SECRET": "rotated-secret",
            "OBS_AAM_REDIRECT_URI": "http://obs.localhost/custom/callback",
        }
    )
    by_id = {s["client_id"]: s for s in custom}
    assert by_id["bank-infra-ops"]["client_secret"] == "rotated-secret"
    assert by_id["bank-observability-collab"]["redirect_uri"] == "http://obs.localhost/custom/callback"
    assert by_id["bank-dev-release-hub"]["require_pkce"] is True

    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/v1/auth/login":
            assert b"admin" in request.read()
            return httpx.Response(200, json={"access_token": "admin-token", "user": {"username": "admin"}})
        assert request.headers.get("authorization") == "Bearer admin-token"
        if request.method == "GET" and request.url.path == "/api/v1/aam/clients":
            return httpx.Response(200, json={"items": [{"client_id": "bank-infra-ops"}, {"client_id": "unrelated"}]})
        if request.method == "DELETE" and request.url.path == "/api/v1/aam/clients/bank-infra-ops":
            return httpx.Response(200, json={"ok": True})
        if request.method == "POST" and request.url.path == "/api/v1/aam/clients":
            import json

            body = json.loads(request.content)
            assert body["require_pkce"] is True
            assert body["redirect_uris"] == [
                next(s["redirect_uri"] for s in specs if s["client_id"] == body["client_id"])
            ]
            assert body["client_secret"] == next(
                s["client_secret"] for s in specs if s["client_id"] == body["client_id"]
            )
            return httpx.Response(201, json={"id": 1, **body})
        return httpx.Response(404, json={"detail": "unexpected"})

    messages = sync_aam_clients.sync_clients(
        "http://aam-portal:8000", "admin", "secret-pass", specs, transport=httpx.MockTransport(handler)
    )
    assert len(messages) == 5
    assert ("DELETE", "/api/v1/aam/clients/bank-infra-ops") in seen
    assert ("DELETE", "/api/v1/aam/clients/unrelated") not in seen
    assert sum(1 for method, path in seen if method == "POST" and path == "/api/v1/aam/clients") == 5


def test_local_runner_launch_plan_matches_contract(tmp_path):
    local = _load_script("deploy/local_subsystems.py")
    secrets = {app["client_id"]: f"secret-{i}-" + "x" * 16 for i, app in enumerate(local.APPS) if app["client_id"]}
    dummy_env = {
        "PATH": "/usr/bin",
        "OPS_DATABASE_URL": "postgresql://must-not-leak",
        "OPS_ENV": "production",
        "FOO": "bar",
    }
    db_url = f"sqlite:///{(tmp_path / 'ops_center.db').as_posix()}"
    plan = local.build_launch_plan(
        port_base=8181,
        admin_pass="LocalDemo!2026",
        seed_demo=True,
        run_collector=True,
        database_url=db_url,
        secret_key="S" * 48,
        data_key="D" * 48,
        client_secrets=secrets,
        parent_env=dummy_env,
    )
    assert [p["key"] for p in plan] == ["aam", "dev", "audit", "infra", "obs", "itsm"]
    assert [p["port"] for p in plan] == [8181, 8182, 8183, 8184, 8185, 8186]
    assert [p["origin"] for p in plan] == [
        "http://aam.localhost:8181",
        "http://dev.localhost:8182",
        "http://audit.localhost:8183",
        "http://infra.localhost:8184",
        "http://obs.localhost:8185",
        "http://itsm.localhost:8186",
    ]
    shared_secrets = set()
    for entry in plan:
        info = SUBSYSTEMS[entry["key"]]
        assert entry["module"] == info["module"]
        assert entry["dist"] == ROOT / "frontend" / "dist" / info["dist"]
        env = entry["env"]
        assert env["FOO"] == "bar" and env["PATH"] == "/usr/bin"
        assert env["OPS_DATABASE_URL"] == db_url and "data/ops_center.db" not in env["OPS_DATABASE_URL"]
        assert env["OPS_ENV"] == "development"
        assert env["OPS_ADMIN_PASS"] == "LocalDemo!2026"
        assert env["OPS_SEED_DEMO"] == "true" and env["OPS_RUN_COLLECTOR"] == "false"
        assert env["OPS_REMOTE_METRICS_ENABLED"] == "false"
        assert env["OPS_REGISTRY_MODE"] == "simulation"
        assert env["OPS_FRONTEND_DIST"] == str(ROOT / "frontend" / "dist" / info["dist"])
        assert env["OPS_SECRET_KEY"] == "S" * 48 and env["OPS_DATA_KEY"] == "D" * 48
        shared_secrets.add((env["OPS_SECRET_KEY"], env["OPS_DATA_KEY"]))
        if entry["key"] == "aam":
            assert env["OPS_AAM_ENABLED"] == "false" and env["OPS_AAM_DEV_AUTO_APPROVE"] == "false"
            for origin in (p["origin"] for p in plan):
                assert origin in env["OPS_AAM_POST_LOGOUT_REDIRECTS"]
            assert "OPS_AAM_CLIENT_ID" not in env
        else:
            assert env["OPS_AAM_ENABLED"] == "true" and env["OPS_AAM_REQUIRED"] == "true"
            assert env["OPS_AAM_AUTHORIZATION_URL"] == "http://aam.localhost:8181/oauth/authorize"
            assert env["OPS_AAM_TOKEN_URL"] == "http://127.0.0.1:8181/oauth/token"
            assert env["OPS_AAM_USERINFO_URL"] == "http://127.0.0.1:8181/oauth/userinfo"
            assert env["OPS_AAM_JWKS_URL"] == "http://127.0.0.1:8181/.well-known/jwks.json"
            assert env["OPS_AAM_CLIENT_ID"] == info["service"]
            assert env["OPS_AAM_CLIENT_SECRET"] == secrets[info["service"]]
            assert env["OPS_AAM_REDIRECT_URI"] == f"{entry['origin']}/api/v1/auth/aam/callback"
            assert env["OPS_AAM_ROLE_CLAIM"] == "role" and '"admin":"admin"' in env["OPS_AAM_ROLE_MAP"]
            assert env["OPS_AAM_DEFAULT_ROLE"] == "viewer"
    assert len(shared_secrets) == 1
    specs = local.local_client_specs(8181, secrets)
    assert len(specs) == 5
    assert [s["redirect_uri"] for s in specs] == [
        "http://dev.localhost:8182/api/v1/auth/aam/callback",
        "http://audit.localhost:8183/api/v1/auth/aam/callback",
        "http://infra.localhost:8184/api/v1/auth/aam/callback",
        "http://obs.localhost:8185/api/v1/auth/aam/callback",
        "http://itsm.localhost:8186/api/v1/auth/aam/callback",
    ]
    # --no-seed / --no-collector toggle the corresponding env flags.
    no_seed = local.build_launch_plan(port_base=8281, seed_demo=False, run_collector=False, client_secrets=secrets)
    assert all(p["env"]["OPS_SEED_DEMO"] == "false" and p["env"]["OPS_RUN_COLLECTOR"] == "false" for p in no_seed)
    assert [p["port"] for p in no_seed] == [8281, 8282, 8283, 8284, 8285, 8286]


def test_smoke_script_defines_new_topology_and_cookie_helpers():
    smoke = _load_script("deploy/smoke_subsystems.py")
    by_key = {app["key"]: app for app in smoke.APP_DEFS}
    assert set(by_key) == set(SUBSYSTEMS)
    for key, info in SUBSYSTEMS.items():
        assert by_key[key]["host"] == info["host"]
        assert by_key[key]["port"] == info["port"]
        assert by_key[key]["compose"] == info["compose"]
        assert by_key[key]["service"] == info["service"]
    assert smoke.BUSINESS_KEYS == ("dev", "audit", "infra", "obs", "itsm")
    jar = smoke.OriginCookieJar()
    jar.update(
        httpx.Response(
            302,
            headers=[
                ("set-cookie", "aam_sso=sso-123; Path=/; HttpOnly; SameSite=Lax"),
                ("set-cookie", "aether_ops_aam_state=state-123; Path=/api/v1/auth/aam; HttpOnly; SameSite=lax"),
            ],
        )
    )
    assert "aam_sso=sso-123" in jar.header() and "aether_ops_aam_state=state-123" in jar.header()
    jar.update(httpx.Response(200, headers=[("set-cookie", "aam_sso=; Max-Age=0; Path=/")]))
    assert "aam_sso" not in jar.header() and "aether_ops_aam_state=state-123" in jar.header()
    client = smoke.SubsystemClient(None, True, 8181)
    try:
        assert client.origin(by_key["infra"]) == "http://infra.localhost:8184"
        assert client.origin(by_key["itsm"]) == "http://itsm.localhost:8186"
        assert (
            client.absolute("http://dev.localhost:8182", "/api/v1/auth/aam/callback?code=x")
            == "http://dev.localhost:8182/api/v1/auth/aam/callback?code=x"
        )
    finally:
        client.close()
    gateway_client = smoke.SubsystemClient("http://127.0.0.1", False, 8181)
    try:
        assert gateway_client.origin(by_key["obs"]) == "http://obs.localhost"
    finally:
        gateway_client.close()
    source = (ROOT / "deploy" / "smoke_subsystems.py").read_text(encoding="utf-8")
    assert "/subsystems/" not in source
    for token in ("--local", "--gateway", "--admin-pass", "/oauth/logout", "aam_sso", "aam_error="):
        assert token in source, token


def test_monolith_exposes_subsystem_apis_for_local_spa_demo():
    from fastapi.testclient import TestClient

    from backend.main import app as main_app

    client = TestClient(main_app)
    login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    infra = client.get("/api/v1/infra/overview", headers=headers)
    assert infra.status_code == 200 and "hosts_total" in infra.json()
    obs = client.get("/api/v1/obs/overview", headers=headers)
    assert obs.status_code == 200 and "rule_health_rate" in obs.json()
