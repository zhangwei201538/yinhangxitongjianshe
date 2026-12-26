"""D-47 regression tests: offline Compose verification and live checks with a fake transport."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from backend.scripts import verify_compose_stack as verify

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "s3cr3t-metrics-token-for-tests"


def _load(relative: str | Path) -> dict[str, Any]:
    return yaml.safe_load((ROOT / relative).read_text(encoding="utf-8"))


def _write_fixture(
    root: Path,
    base: dict[str, Any] | None = None,
    ha: dict[str, Any] | None = None,
    dockerfile: str | None = None,
) -> None:
    base_data = base if base is not None else _load("docker-compose.yml")
    ha_data = ha if ha is not None else _load("deploy/prod/docker-compose.ha.yml")
    dockerfile_text = dockerfile if dockerfile is not None else (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
    (root / "deploy" / "prod").mkdir(parents=True, exist_ok=True)
    (root / "docker-compose.yml").write_text(
        yaml.safe_dump(base_data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (root / "deploy" / "prod" / "docker-compose.ha.yml").write_text(
        yaml.safe_dump(ha_data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (root / "deploy" / "Dockerfile").write_text(dockerfile_text, encoding="utf-8")


def _by_name(results: Sequence[verify.CheckResult]) -> dict[str, verify.CheckResult]:
    return {result.name: result for result in results}


# ---------------------------------------------------------------------------
# Static / CLI dry-run
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["standalone", "ha"])
def test_static_passes_for_current_standalone_and_ha(mode: str) -> None:
    results = verify.run_static(mode, ROOT)
    statuses = {result.status for result in results}
    assert verify.CheckStatus.FAIL not in statuses
    assert verify.CheckStatus.UNCONFIGURED not in statuses
    assert verify.exit_code(results) == 0
    names = set(_by_name(results))
    assert f"health.probes.{mode}" in names
    assert "env.base.roles" in names
    assert "env.ha.roles" in names
    assert "env.cross_mode" in names
    assert "env.sensitive_defaults" in names
    assert "logging.rotation" in names
    # The base file relies on the Dockerfile probe for aether-api; prometheus/traefik
    # remain an honest non-fatal coverage warning.
    if mode == "standalone":
        warnings = [result for result in results if result.status == verify.CheckStatus.WARN]
        assert warnings and all(result.name.startswith("health.optional-coverage") for result in warnings)


def test_static_detects_base_env_drift_and_missing_ha_passthrough(tmp_path: Path) -> None:
    base = copy.deepcopy(_load("docker-compose.yml"))
    ha = copy.deepcopy(_load("deploy/prod/docker-compose.ha.yml"))
    base["services"]["aether-api"]["environment"]["OPS_PIPELINE_LEASE_TTL_SECONDS"] = (
        "${OPS_PIPELINE_LEASE_TTL_SECONDS:-99}"
    )
    del ha["services"]["scheduler-1"]["environment"]["OPS_MAX_METRIC_POINTS"]
    _write_fixture(tmp_path, base, ha)

    standalone = _by_name(verify.run_static("standalone", tmp_path))
    assert standalone["env.base.roles"].status == verify.CheckStatus.FAIL
    assert "OPS_PIPELINE_LEASE_TTL_SECONDS" in standalone["env.base.roles"].detail
    assert standalone["env.cross_mode"].status == verify.CheckStatus.FAIL
    assert "OPS_PIPELINE_LEASE_TTL_SECONDS" in standalone["env.cross_mode"].detail

    ha_results = _by_name(verify.run_static("ha", tmp_path))
    assert ha_results["env.ha.roles"].status == verify.CheckStatus.FAIL
    assert "scheduler-1 缺少 OPS_MAX_METRIC_POINTS" in ha_results["env.ha.roles"].detail
    assert verify.exit_code(verify.run_static("standalone", tmp_path)) == 1


def test_static_detects_sensitive_literal_and_weak_default(tmp_path: Path) -> None:
    base = copy.deepcopy(_load("docker-compose.yml"))
    base["services"]["aether-api"]["environment"]["OPS_SECRET_KEY"] = "${OPS_SECRET_KEY:-admin123}"
    base["services"]["db"]["environment"]["POSTGRES_PASSWORD"] = "admin123"
    _write_fixture(tmp_path, base=base)

    result = _by_name(verify.run_static("standalone", tmp_path))["env.sensitive_defaults"]
    assert result.status == verify.CheckStatus.FAIL
    assert "aether-api.OPS_SECRET_KEY" in result.detail
    assert "db.POSTGRES_PASSWORD" in result.detail
    assert "admin123" not in result.detail  # report names the offending key, never its value
    # Even a HA run must refuse to bless a base file with a weak default.
    assert verify.exit_code(verify.run_static("ha", tmp_path)) == 1


def test_static_detects_broken_health_probe_and_log_rotation(tmp_path: Path) -> None:
    base = copy.deepcopy(_load("docker-compose.yml"))
    del base["services"]["celery-worker"]["healthcheck"]
    del base["services"]["aether-api"]["logging"]
    _write_fixture(tmp_path, base=base)

    results = _by_name(verify.run_static("standalone", tmp_path))
    assert results["health.probes.standalone"].status == verify.CheckStatus.FAIL
    assert "celery-worker 缺少健康探针" in results["health.probes.standalone"].detail
    assert results["logging.rotation"].status == verify.CheckStatus.FAIL
    assert "aether-api 缺少日志轮转" in results["logging.rotation"].detail
    assert verify.exit_code(list(results.values())) == 1


def test_static_detects_dockerfile_probe_loss_and_ha_probe_or_rotation_loss(tmp_path: Path) -> None:
    base = copy.deepcopy(_load("docker-compose.yml"))
    ha = copy.deepcopy(_load("deploy/prod/docker-compose.ha.yml"))
    dockerfile = (
        (ROOT / "deploy/Dockerfile")
        .read_text(encoding="utf-8")
        .replace("HEALTHCHECK --interval", "# removed HEALTHCHECK --interval")
    )
    del ha["services"]["scheduler-2"]["healthcheck"]
    ha["services"]["redis-router"]["logging"]["options"]["max-file"] = "1"
    _write_fixture(tmp_path, base, ha, dockerfile)

    standalone = _by_name(verify.run_static("standalone", tmp_path))
    assert standalone["health.probes.standalone"].status == verify.CheckStatus.FAIL
    assert "aether-api" in standalone["health.probes.standalone"].detail
    ha_results = _by_name(verify.run_static("ha", tmp_path))
    assert ha_results["health.probes.ha"].status == verify.CheckStatus.FAIL
    assert "scheduler-2 缺少健康探针" in ha_results["health.probes.ha"].detail
    assert ha_results["logging.rotation"].status == verify.CheckStatus.FAIL
    assert "redis-router max-file 必须 >= 2" in ha_results["logging.rotation"].detail


@pytest.mark.parametrize("mode", ["standalone", "ha"])
def test_cli_dry_run_is_offline_and_respects_exit_codes(
    mode: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("dry-run must not touch network/docker/processes")

    monkeypatch.setattr(verify.subprocess, "run", _forbidden)
    monkeypatch.setattr(verify.shutil, "which", _forbidden)
    monkeypatch.setattr(verify, "HttpTransport", _forbidden)
    monkeypatch.setattr(verify, "DockerCliTransport", _forbidden)
    monkeypatch.setattr(verify, "RuntimeTransport", _forbidden)

    code = verify.main(["--mode", mode, "--dry-run"])
    output = capsys.readouterr().out
    assert code == 0
    assert f"mode={mode}" in output
    assert "dry-run" in output
    assert "离线" in output
    assert "[PASS]" in output
    assert "[FAIL]" not in output
    assert "exit=0" in output


def test_cli_dry_run_returns_nonzero_for_broken_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = verify.main(["--mode", "ha", "--root", str(tmp_path), "--dry-run"])
    output = capsys.readouterr().out
    assert code == 1
    assert "[FAIL]" in output
    assert "compose.load" in output
    assert "exit=1" in output


# ---------------------------------------------------------------------------
# Live checks with a deterministic fake transport (no socket, no docker)
# ---------------------------------------------------------------------------
class FakeTransport:
    def __init__(self, token: str = TOKEN, now: float = 1000.0) -> None:
        self.token = token
        self.now = now
        self.routes: dict[tuple[str, str], Any] = {}
        self.redis_handler: Callable[[int, tuple[str, ...]], verify.CommandResult] | None = None
        self.celery_handler: Callable[[str], verify.CommandResult] | None = None
        self.http_unavailable = False
        self.redis_unavailable = False
        self.celery_unavailable = False
        self.order: list[str] = []
        self.http_calls: list[tuple[str, str, str | None]] = []
        self.redis_calls: list[tuple[int, tuple[str, ...]]] = []
        self.celery_calls: list[str] = []
        self.lease_record: dict[str, Any] | None = {
            "name": "leader",
            "owner": "scheduler-1:7:abc123",
            "token": "fencing-token-not-reported",
            "acquired_at": now - 2,
            "heartbeat_at": now - 1,
            "expires_at": now + 9,
            "backend": "redis",
        }
        self.ttl_output = "9000"
        self._install_good_routes()

    def _install_good_routes(self) -> None:
        for key in verify.SUBSYSTEM_KEYS:
            _, _, service_name, host, _ = verify.SUBSYSTEM_BY_KEY[key]
            self.routes[(host, "/health")] = verify.HttpResult(
                200,
                json.dumps({"status": "ok" if key == "aam" else "healthy", "service": service_name}),
                {"Content-Type": "application/json"},
            )
            self.routes[(host, "/health/ready")] = verify.HttpResult(
                200,
                json.dumps({"status": "ready", "service": service_name, "database": "ok", "redis": "ok"}),
                {"Content-Type": "application/json"},
            )
            self.routes[(host, "/metrics")] = self._metrics_response
        self.routes[("aam.localhost", "/.well-known/openid-configuration")] = verify.HttpResult(
            200, json.dumps(_oidc_payload()), {"Content-Type": "application/json"}
        )

    def _metrics_response(self, headers: Mapping[str, str]) -> verify.HttpResult:
        if headers.get("Authorization") == f"Bearer {self.token}":
            return verify.HttpResult(
                200, "aether_verify_test 1\n", {"Content-Type": "text/plain; version=0.0.4; charset=utf-8"}
            )
        return verify.HttpResult(401, '{"detail":"unauthorized"}', {"Content-Type": "application/json"})

    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> verify.HttpResult:
        _ = timeout
        from urllib.parse import urlsplit

        host = headers.get("Host") or urlsplit(url).netloc
        path = urlsplit(url).path
        auth = headers.get("Authorization")
        self.order.append(f"http:{host}{path}")
        self.http_calls.append((host, path, auth))
        if self.http_unavailable:
            raise verify.ProbeUnavailable("HTTP transport disabled in fake")
        handler = self.routes.get((host, path))
        if handler is None:
            return verify.HttpResult(404, '{"detail":"not found"}', {})
        if callable(handler):
            return handler(headers)
        return handler

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> verify.CommandResult:
        _ = timeout
        command = tuple(args)
        self.order.append(f"redis:{db}:{command[0]}")
        self.redis_calls.append((db, command))
        if self.redis_unavailable:
            raise verify.ProbeUnavailable("docker CLI 不存在（fake）")
        if self.redis_handler is not None:
            return self.redis_handler(db, command)
        if db == 0 and command == ("PING",):
            return verify.CommandResult(0, "PONG\n")
        if db == 2 and command[0] == "GET" and self.lease_record is not None:
            return verify.CommandResult(0, json.dumps(self.lease_record) + "\n")
        if db == 2 and command[0] == "PTTL" and self.lease_record is not None:
            return verify.CommandResult(0, self.ttl_output + "\n")
        return verify.CommandResult(0, "(nil)\n")

    def celery_ping(self, worker: str, timeout: float) -> verify.CommandResult:
        _ = timeout
        self.order.append(f"celery:{worker}")
        self.celery_calls.append(worker)
        if self.celery_unavailable:
            raise verify.ProbeUnavailable("docker CLI 不存在（fake）")
        if self.celery_handler is not None:
            return self.celery_handler(worker)
        return verify.CommandResult(0, f"->  celery@{worker}: OK\n        pong\n")


def _oidc_payload(issuer: str = "http://aam.localhost") -> dict[str, Any]:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize",
        "token_endpoint": f"{issuer}/oauth/token",
        "userinfo_endpoint": f"{issuer}/oauth/userinfo",
        "end_session_endpoint": f"{issuer}/oauth/logout",
        "jwks_uri": f"{issuer}/.well-known/jwks.json",
        "response_types_supported": ["code"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": ["openid", "profile", "email", "roles"],
    }


def _config(**overrides: Any) -> verify.LiveConfig:
    targets = verify.build_targets("standalone", "http://gateway.invalid")
    config = verify.LiveConfig(
        mode="standalone",
        targets=targets,
        metrics_token=TOKEN,
        expected_issuer="http://aam.localhost",
        leader_name="leader",
        timeout=2.0,
        celery_workers=("celery-worker",),
    )
    return replace(config, **overrides) if overrides else config


def test_live_good_stack_passes_in_documented_sequence_and_never_leaks_token() -> None:
    fake = FakeTransport()
    results = verify.verify_live(_config(), fake, clock=lambda: 1000.0)
    assert verify.exit_code(results) == 0
    assert all(result.status == verify.CheckStatus.PASS for result in results)

    names = [result.name for result in results]
    assert len(verify.SUBSYSTEM_KEYS) == 6
    assert names[:12] == [f"{probe}.{key}" for key in verify.SUBSYSTEM_KEYS for probe in ("health", "ready")]
    assert names[12] == "oidc.discovery"
    assert names[13:19] == [f"metrics.{key}" for key in verify.SUBSYSTEM_KEYS]
    assert names[19:] == ["scheduler.leader", "celery.broker", "celery.worker.celery-worker"]

    # Health probes happen before OIDC, then metrics gate checks, leader lease and Celery.
    assert fake.order[:12] == [
        f"http:{verify.SUBSYSTEM_BY_KEY[key][3]}{path}"
        for key in verify.SUBSYSTEM_KEYS
        for path in ("/health", "/health/ready")
    ]
    assert fake.order[12] == "http:aam.localhost/.well-known/openid-configuration"
    assert fake.order[13] == "http:aam.localhost/metrics"
    assert fake.redis_calls[:3] == [
        (2, ("GET", "aether:scheduler:leader")),
        (2, ("PTTL", "aether:scheduler:leader")),
        (0, ("PING",)),
    ]
    assert fake.celery_calls == ["celery-worker"]

    # Every subsystem received anonymous, wrong-token and valid-token requests.
    metric_calls = [auth for host, path, auth in fake.http_calls if path == "/metrics"]
    assert len(metric_calls) == 18
    assert metric_calls[:3] == [None, "Bearer aether-invalid-verification-token", f"Bearer {TOKEN}"]

    report = verify.format_report(results, mode="standalone", dry_run=False)
    assert TOKEN not in report
    assert "fencing-token-not-reported" not in report
    for result in results:
        assert TOKEN not in result.detail


def test_live_health_failure_is_fail_not_pass() -> None:
    fake = FakeTransport()
    host = verify.SUBSYSTEM_BY_KEY["dev"][3]
    fake.routes[(host, "/health/ready")] = verify.HttpResult(
        200,
        json.dumps({"status": "ready", "service": "bank-dev-release-hub", "database": "ok", "redis": "unavailable"}),
        {"Content-Type": "application/json"},
    )
    results = _by_name(verify.verify_live(_config(), fake, clock=lambda: 1000.0))
    assert results["ready.dev"].status == verify.CheckStatus.FAIL
    assert "redis='unavailable'" in results["ready.dev"].detail
    assert results["health.dev"].status == verify.CheckStatus.PASS
    assert verify.exit_code(list(results.values())) == 1


def test_live_oidc_discovery_rejects_wrong_issuer_and_missing_pkce() -> None:
    fake = FakeTransport()
    payload = _oidc_payload("https://evil.example.invalid")
    payload["code_challenge_methods_supported"] = ["plain"]
    fake.routes[("aam.localhost", "/.well-known/openid-configuration")] = verify.HttpResult(
        200, json.dumps(payload), {}
    )
    results = _by_name(verify.verify_live(_config(), fake, clock=lambda: 1000.0))
    assert results["oidc.discovery"].status == verify.CheckStatus.FAIL
    assert "issuer" in results["oidc.discovery"].detail
    assert "S256" in results["oidc.discovery"].detail
    assert verify.exit_code(list(results.values())) == 1


def test_live_metrics_gate_fails_open_or_accepts_wrong_token() -> None:
    fake = FakeTransport()
    host = verify.SUBSYSTEM_BY_KEY["audit"][3]
    fake.routes[(host, "/metrics")] = verify.HttpResult(200, "public metrics", {"Content-Type": "text/plain"})
    results = _by_name(verify.verify_live(_config(), fake, clock=lambda: 1000.0))
    assert results["metrics.audit"].status == verify.CheckStatus.FAIL
    assert "匿名" in results["metrics.audit"].detail
    audit_calls = [auth for call_host, path, auth in fake.http_calls if call_host == host and path == "/metrics"]
    assert audit_calls == [None]  # stop immediately after public exposure; never send the real token

    fake2 = FakeTransport()
    fake2.routes[(host, "/metrics")] = lambda headers: verify.HttpResult(
        200 if headers.get("Authorization") else 401, "metrics", {"Content-Type": "text/plain"}
    )
    results2 = _by_name(verify.verify_live(_config(), fake2, clock=lambda: 1000.0))
    assert results2["metrics.audit"].status == verify.CheckStatus.FAIL
    assert "错误 Bearer" in results2["metrics.audit"].detail
    valid_calls = [
        auth for call_host, path, auth in fake2.http_calls if call_host == host and auth == f"Bearer {TOKEN}"
    ]
    assert valid_calls == []


def test_live_missing_metrics_token_is_unconfigured_not_pass_and_exit_2() -> None:
    fake = FakeTransport()
    results = verify.verify_live(_config(metrics_token=""), fake, clock=lambda: 1000.0)
    by_name = _by_name(results)
    for key in verify.SUBSYSTEM_KEYS:
        assert by_name[f"metrics.{key}"].status == verify.CheckStatus.UNCONFIGURED
    assert all(auth is None for host, path, auth in fake.http_calls if path == "/metrics")
    assert verify.exit_code(results) == 2


def test_live_scheduler_requires_fresh_redis_backed_lease() -> None:
    fake = FakeTransport()
    fake.lease_record = None
    results = _by_name(verify.verify_live(_config(), fake, clock=lambda: 1000.0))
    assert results["scheduler.leader"].status == verify.CheckStatus.FAIL
    assert "未找到活跃租约" in results["scheduler.leader"].detail

    fake2 = FakeTransport()
    assert fake2.lease_record is not None
    fake2.lease_record = {**fake2.lease_record, "backend": "memory", "expires_at": 900}
    results2 = _by_name(verify.verify_live(_config(), fake2, clock=lambda: 1000.0))
    assert results2["scheduler.leader"].status == verify.CheckStatus.FAIL
    detail = results2["scheduler.leader"].detail
    assert "非 Redis 分布式租约" in detail and "已过期" in detail

    fake3 = FakeTransport()
    fake3.ttl_output = "0"
    results3 = _by_name(verify.verify_live(_config(), fake3, clock=lambda: 1000.0))
    assert results3["scheduler.leader"].status == verify.CheckStatus.FAIL
    assert "PTTL=0" in results3["scheduler.leader"].detail


def test_live_celery_requires_broker_pong_and_worker_pong() -> None:
    fake = FakeTransport()
    fake.redis_handler = lambda db, args: verify.CommandResult(
        0, "PONG\n" if db == 0 else json.dumps(fake.lease_record) + "\n" if args[0] == "GET" else "9000\n"
    )
    fake.celery_handler = lambda worker: verify.CommandResult(
        0, "Error: No nodes replied within time constraint.\n", ""
    )
    by_name = _by_name(verify.verify_live(_config(), fake, clock=lambda: 1000.0))
    assert by_name["celery.broker"].status == verify.CheckStatus.PASS
    assert by_name["celery.worker.celery-worker"].status == verify.CheckStatus.FAIL
    assert "未返回 pong" in by_name["celery.worker.celery-worker"].detail

    fake2 = FakeTransport()
    fake2.redis_handler = lambda db, args: verify.CommandResult(
        0, "PONG\n" if db == 2 else "NOAUTH Authentication required.\n"
    )
    fake2.celery_handler = lambda worker: verify.CommandResult(1, "", "broker connection refused")
    by_name2 = _by_name(verify.verify_live(_config(), fake2, clock=lambda: 1000.0))
    assert by_name2["celery.broker"].status == verify.CheckStatus.FAIL
    assert by_name2["celery.worker.celery-worker"].status == verify.CheckStatus.FAIL
    assert "broker connection refused" in by_name2["celery.worker.celery-worker"].detail


def test_live_ha_without_subsystem_targets_is_unconfigured_no_fake_pass() -> None:
    fake = FakeTransport()
    config = verify.LiveConfig(
        mode="ha",
        targets=verify.build_targets("ha", None),
        metrics_token=TOKEN,
        expected_issuer=None,
        leader_name="leader",
        timeout=2.0,
        celery_workers=("celery-worker-1", "celery-worker-2"),
    )
    results = verify.verify_live(config, fake, clock=lambda: 1000.0)
    statuses = {result.name: result.status for result in results}
    assert fake.http_calls == []
    for key in verify.SUBSYSTEM_KEYS:
        assert statuses[f"health.{key}"] == verify.CheckStatus.UNCONFIGURED
        assert statuses[f"ready.{key}"] == verify.CheckStatus.UNCONFIGURED
        assert statuses[f"metrics.{key}"] == verify.CheckStatus.UNCONFIGURED
    assert statuses["oidc.discovery"] == verify.CheckStatus.UNCONFIGURED
    assert statuses["scheduler.leader"] == verify.CheckStatus.PASS
    assert statuses["celery.broker"] == verify.CheckStatus.PASS
    assert fake.celery_calls == ["celery-worker-1", "celery-worker-2"]
    assert verify.exit_code(results) == 2
    report = verify.format_report(results, mode="ha", dry_run=False)
    assert "UNCONFIGURED" in report and "exit=2" in report


def test_live_missing_docker_cli_is_unconfigured_for_redis_and_celery() -> None:
    fake = FakeTransport()
    fake.redis_unavailable = True
    fake.celery_unavailable = True
    results = verify.verify_live(_config(), fake, clock=lambda: 1000.0)
    by_name = _by_name(results)
    for name in ("scheduler.leader", "celery.broker", "celery.worker.celery-worker"):
        assert by_name[name].status == verify.CheckStatus.UNCONFIGURED
    assert verify.exit_code(results) == 2


def test_live_cli_wires_injected_transport_without_real_network_or_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeTransport()

    def _forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("real transport must not be constructed when injected")

    monkeypatch.setattr(verify, "RuntimeTransport", lambda **_kwargs: fake)
    monkeypatch.setattr(verify.subprocess, "run", _forbidden)
    monkeypatch.setattr(verify.urllib.request, "build_opener", _forbidden)
    monkeypatch.setattr(verify.time, "time", lambda: 1000.0)
    code = verify.main(
        [
            "--mode",
            "standalone",
            "--gateway",
            "http://gateway.invalid",
            "--metrics-token",
            TOKEN,
            "--aam-issuer",
            "http://aam.localhost",
            "--leader-name",
            "leader",
        ]
    )
    assert code == 0
    assert fake.http_calls and fake.redis_calls and fake.celery_calls
