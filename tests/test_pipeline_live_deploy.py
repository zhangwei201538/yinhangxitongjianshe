"""真实的批量部署步骤（live 模式 + batch_ssh），接到现有批量引擎。

live 模式此前没有任何真实执行。现在分批部署真的在主机上执行，因此边界必须明确：
- 部署命令只有全局管理员能配置（应用级 dev / ops 不得引入或修改）；
- 只对已接入真实 SSH 的主机执行，演练主机一律拒绝；
- 批次之间做真实的健康探测，没有配置探测端口就如实写"未探测"；
- 任意主机失败或探测不通过即停止，并报告部署到了哪一台。
"""
import time
import uuid
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission, ImageRecord
from backend.models.models import AuditLog, BatchJob, ServerAsset, User
from backend.services import batch_service
from backend.services.executors import batch_deploy
from backend.services.pipeline import runtime


@pytest.fixture(autouse=True)
def _redis_pipeline_lease_guard(monkeypatch):
    """Live tests model a valid shared lease, never the process-local fallback."""
    class FakeLease:
        backend = "redis"

    class FakeGuard:
        def __init__(self, run_id: int, lease=None):
            self.run_id = run_id
            self.lease = lease or FakeLease()
            self.acquired = True
            self.is_valid = True

        def start(self):
            return None

        def stop(self):
            self.is_valid = False

    monkeypatch.setattr(runtime, "PipelineLeaseGuard", FakeGuard)

PASSWORD = "Pass1234!"
RUN_PATH = "/api/v1/pipelines/runs/{}"
DEPLOY_COMMAND = "sh /opt/upgrade.sh --version {version}"
UPGRADE_STAGES = [
    {
        "name": "预审与门禁",
        "steps": [
            {"step_type": "ai_doc_audit", "step_name": "变更文档预审"},
            {"step_type": "qa_verify_and_freeze", "step_name": "测试签核"},
            {"step_type": "ops_approval", "step_name": "运维审批"},
        ],
    },
]


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _login(client, "admin", "admin123")


def _create_user(username: str, role: str = "operator") -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role=role,
                email=f"{username}@bank.local",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        return user.id
    finally:
        db.close()


def _grant(app_id: int, user_id: int, role: str, envs: str) -> None:
    db = SessionLocal()
    try:
        db.add(
            AppPermission(
                app_id=app_id, user_id=user_id, role=role, envs=envs, granted_by="admin", is_active=True
            )
        )
        db.commit()
    finally:
        db.close()


def _three_roles(app_id: int, suffix: str) -> tuple[str, str, str]:
    names = (f"bd_dev_{suffix}", f"bd_qa_{suffix}", f"bd_ops_{suffix}")
    for name, role, envs in zip(names, ("dev", "qa", "ops"), ("dev,preprod", "preprod", "preprod,prod"), strict=False):
        _grant(app_id, _create_user(name), role, envs)
    return names


def _create_server(hostname: str, ip: str, auth_type: str = "password") -> int:
    db = SessionLocal()
    try:
        srv = ServerAsset(hostname=hostname, ip=ip, port=22, auth_type=auth_type, status="online", group_name="升级集群")
        db.add(srv)
        db.commit()
        db.refresh(srv)
        return srv.id
    finally:
        db.close()


def _create_servers(suffix: str, count: int, auth_types: Optional[list[str]] = None) -> list[tuple[int, str]]:
    """`count` servers bound as prod targets later; returns (server_id, ip) pairs."""
    created = []
    for idx in range(count):
        ip = f"10.77.{int(suffix[:2], 16)}.{idx + 1}"
        auth_type = auth_types[idx] if auth_types else "password"
        created.append((_create_server(f"bd-{suffix}-{idx}", ip, auth_type), ip))
    return created


def _create_app(client: TestClient, suffix: str, servers: list[tuple[int, str]], registry: str = "https") -> tuple[int, str]:
    code = f"bd-{suffix}"
    scheme = "https://harbor.bank.local" if registry == "https" else "sim://preprod-harbor.bank.local"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"批量部署测试应用 {suffix}",
            "tier": "tier2",
            "dev_registry": f"{scheme}/{code}",
            "preprod_registry": f"{scheme}/{code}",
            "prod_registry": f"{scheme}/{code}",
            "servers": [{"server_id": server_id, "env": env, "role_label": "app"} for server_id, env in servers],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], code


def _seed_variable(client: TestClient, app_id: int, key: str, value: str) -> None:
    resp = client.post(
        "/api/v1/variables",
        headers=_admin(client),
        json={
            "app_id": app_id,
            "var_type": "paas",
            "level": "common",
            "scope_type": "env",
            "scope_ref": "preprod",
            "key": key,
            "value": value,
        },
    )
    assert resp.status_code == 201, resp.text


def _create_preprod_image(app_id: int, code: str, version: str, registry_url: str) -> int:
    db = SessionLocal()
    try:
        image = ImageRecord(
            app_id=app_id,
            env="preprod",
            registry_url=registry_url,
            image_name=code,
            image_tag=version,
            image_digest="sha256:" + ("cd" * 32),
            git_commit="abc111",
            pushed_by="ci",
        )
        db.add(image)
        db.commit()
        db.refresh(image)
        return image.id
    finally:
        db.close()


def _deploy_stages(deploy_config: dict) -> list[dict]:
    return UPGRADE_STAGES + [
        {
            "name": "分批升级",
            "steps": [
                {
                    "step_type": "paas_or_batch_deploy",
                    "step_name": "批量升级",
                    "config": {"deploy_mode": "batch_ssh", "target_env": "prod", **deploy_config},
                }
            ],
        }
    ]


def _create_live_pipeline(client: TestClient, headers: dict, app_id: int, name: str, deploy_config: dict, mode: str = "live"):
    return client.post(
        "/api/v1/pipelines",
        headers=headers,
        json={"app_id": app_id, "name": name, "stages": _deploy_stages(deploy_config), "execution_mode": mode},
    )


def _wait_status(client: TestClient, run_id: int, headers: dict, wanted: set[str], *, allow_running: bool = True) -> dict:
    """Poll until the run is in `wanted` (passing through `running` when allowed)."""
    for _ in range(400):
        current = client.get(RUN_PATH.format(run_id), headers=headers).json()
        if current["status"] in wanted:
            return current
        assert allow_running and current["status"] == "running", current
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never reached {wanted}")


def _approve_to_deploy(client: TestClient, run_id: int, headers: dict, qa_name: str, ops_headers: dict) -> dict:
    """Sign off and approve; return the run (read as the approver) once the deployment is over."""
    _wait_status(client, run_id, headers, {"waiting_qa"})
    signed = client.post(
        f"{RUN_PATH.format(run_id)}/qa-signoff", headers=_login(client, qa_name), json={"comment": "通过"}
    )
    assert signed.status_code == 200, signed.text
    _wait_status(client, run_id, headers, {"waiting_approval"})
    approved = client.post(f"{RUN_PATH.format(run_id)}/ops-approve", headers=ops_headers, json={"comment": "通过"})
    assert approved.status_code == 200, approved.text
    # Read the outcome as the approver: only a caller with prod access sees which hosts were touched.
    return _wait_status(client, run_id, ops_headers, {"succeeded", "failed", "cancelled"})


def _deploy_step(detail: dict) -> dict:
    return next(step for step in detail["steps"] if step["step_type"] == "paas_or_batch_deploy")


class _HostRecorder:
    """Stands in for the per-host runner and the TCP probe, recording what would have run."""

    def __init__(self, failing: set[str], unreachable: set[str]):
        self.calls: list[dict] = []
        self.probes: list[tuple[str, int]] = []
        self.failing = failing
        self.unreachable = unreachable

    def run(self, asset_snapshot, command, operator="system"):
        self.calls.append(
            {
                "hostname": asset_snapshot["hostname"],
                "auth_type": asset_snapshot["auth_type"],
                "command": command,
                "operator": operator,
            }
        )
        failed = asset_snapshot["hostname"] in self.failing
        return {
            "asset_id": asset_snapshot["id"],
            "hostname": asset_snapshot["hostname"],
            "ip": asset_snapshot["ip"],
            "status": "failed" if failed else "success",
            "exit_code": 2 if failed else 0,
            "stdout": "" if failed else "upgraded",
            "stderr": "upgrade script failed" if failed else "",
            "duration_ms": 3,
        }

    def probe(self, ip, port, timeout=3.0):
        self.probes.append((ip, port))
        if ip in self.unreachable:
            return False, "连接被拒绝"
        return True, "连接成功"


def _stub_host_side(monkeypatch, failing: set[str] = frozenset(), unreachable: set[str] = frozenset()) -> _HostRecorder:
    recorder = _HostRecorder(set(failing), set(unreachable))
    monkeypatch.setattr(batch_service, "_run_on_single_asset", recorder.run)
    monkeypatch.setattr(batch_deploy, "tcp_probe", recorder.probe)
    return recorder


def _ready(client: TestClient, suffix: str, deploy_config: dict, *, host_count: int = 4, **create_app_kwargs) -> dict:
    """Application bound to prod hosts, the three roles, and an admin-configured live pipeline.

    Returns the ids and headers a deployment test needs, plus `ips` of the bound hosts.
    """
    auth_types = create_app_kwargs.pop("auth_types", None)
    servers = _create_servers(suffix, host_count, auth_types)
    app_id, code = _create_app(client, suffix, [(server_id, "prod") for server_id, _ip in servers], **create_app_kwargs)
    _seed_variable(client, app_id, "JVM_XMX", "2g")
    dev_name, qa_name, ops_name = _three_roles(app_id, suffix)
    created = _create_live_pipeline(client, _admin(client), app_id, f"批量升级 {suffix}", deploy_config)
    assert created.status_code == 201, created.text
    return {
        "app_id": app_id,
        "code": code,
        "pipeline_id": created.json()["id"],
        "dev": _login(client, dev_name),
        "qa_name": qa_name,
        "ops_name": ops_name,
        "ips": [ip for _server_id, ip in servers],
    }


def _trigger(client: TestClient, headers: dict, pipeline_id: int, preprod_image_id: int):
    return client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=headers,
        json={
            "version_ref": "v3.0.0",
            "change_summary": "中间件升级",
            "change_doc": "JVM_XMX=2g",
            "preprod_image_id": preprod_image_id,
        },
    )


def _batch_jobs(run_id: int) -> list[BatchJob]:
    db = SessionLocal()
    try:
        return (
            db.query(BatchJob)
            .filter(BatchJob.name.like(f"流水线运行#{run_id}|%"))
            .order_by(BatchJob.id.asc())
            .all()
        )
    finally:
        db.close()


def _audits(action: str) -> list[AuditLog]:
    db = SessionLocal()
    try:
        return db.query(AuditLog).filter(AuditLog.module == "PIPELINE", AuditLog.action == action).all()
    finally:
        db.close()


HEALTHY = {"deploy_command": DEPLOY_COMMAND, "batch_ratio": 50, "health_check_port": 8080}


def test_live_batch_deploy_runs_in_batches_and_checks_health_for_real(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    recorder = _stub_host_side(monkeypatch)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix, HEALTHY)
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        ops_headers = _login(client, env["ops_name"])
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], ops_headers)

        assert final["status"] == "succeeded", final
        step = _deploy_step(final)
        assert step["status"] == "succeeded"
        assert step["executor"] == "live"
        assert step["simulated"] is False
        output = step["output"]
        assert output["command"] == "sh /opt/upgrade.sh --version v3.0.0"
        assert [batch["targets"] for batch in output["batches"]] == [2, 2]
        assert all(batch["success"] == 2 and batch["failed"] == 0 for batch in output["batches"])
        assert all(batch["health_check"]["performed"] and batch["health_check"]["passed"] for batch in output["batches"])
        assert output["summary"] == {"targets": 4, "deployed": 4, "failed": 0, "not_run": 0}

        # It really ran on every host, in two batch jobs, on behalf of the ops approver.
        assert [call["command"] for call in recorder.calls] == ["sh /opt/upgrade.sh --version v3.0.0"] * 4
        assert {call["operator"] for call in recorder.calls} == {env["ops_name"]}
        assert {call["auth_type"] for call in recorder.calls} == {"password"}
        assert len(recorder.probes) == 4
        assert all(port == 8080 for _ip, port in recorder.probes)

        jobs = _batch_jobs(run_id)
        assert [(job.status, job.success_count, job.operator) for job in jobs] == [
            ("completed", 2, env["ops_name"]),
            ("completed", 2, env["ops_name"]),
        ]


def test_live_batch_deploy_stops_after_a_failing_host(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    _stub_host_side(monkeypatch, failing={f"bd-{suffix}-2"})  # first host of the second batch
    with TestClient(app) as client:
        env = _ready(client, suffix, HEALTHY)
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))

        assert final["status"] == "failed"
        step = _deploy_step(final)
        assert step["status"] == "failed"
        output = step["output"]
        assert output["summary"] == {"targets": 4, "deployed": 3, "failed": 1, "not_run": 0}
        assert [(batch["success"], batch["failed"]) for batch in output["batches"]] == [(2, 0), (1, 1)]
        assert [host["status"] for host in output["batches"][-1]["hosts"]] == ["failed", "success"]
        assert "停止" in step["logs"]
        # The failed batch's health check is pointless and is not reported as a pass.
        assert output["batches"][-1]["health_check"] == {"performed": False, "reason": "本批有主机执行失败"}
        assert [job.status for job in _batch_jobs(run_id)] == ["completed", "partial_failed"]


def test_live_batch_deploy_stops_when_a_host_fails_its_health_check(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    sick_ip = f"10.77.{int(suffix[:2], 16)}.2"  # second host, first batch
    recorder = _stub_host_side(monkeypatch, unreachable={sick_ip})
    with TestClient(app) as client:
        env = _ready(client, suffix, HEALTHY)
        assert sick_ip in env["ips"]
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))

        assert final["status"] == "failed"
        step = _deploy_step(final)
        output = step["output"]
        # The first batch was deployed but is not healthy; the second batch was not touched.
        assert output["summary"] == {"targets": 4, "deployed": 2, "failed": 0, "not_run": 2}
        assert len(output["batches"]) == 1
        assert output["batches"][0]["health_check"]["passed"] is False
        assert output["batches"][0]["health_check"]["failed_hosts"] == [sick_ip]
        assert "健康探测未通过" in step["logs"]
        assert len(recorder.calls) == 2


def test_live_batch_deploy_reports_when_no_health_check_is_configured(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    recorder = _stub_host_side(monkeypatch)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix, {"deploy_command": DEPLOY_COMMAND})
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))

        assert final["status"] == "succeeded", final
        step = _deploy_step(final)
        # Default: every host in one batch.
        assert [batch["targets"] for batch in step["output"]["batches"]] == [4]
        assert step["output"]["batches"][0]["health_check"] == {"performed": False, "reason": "未配置 health_check_port"}
        assert "未执行健康探测" in step["logs"]
        assert recorder.probes == []


def test_live_batch_deploy_refuses_hosts_that_are_not_really_connected(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    recorder = _stub_host_side(monkeypatch)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _ready(client, suffix, HEALTHY, host_count=2, auth_types=["password", "simulated"])
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))

        # Nothing is deployed when one target cannot be reached for real: no partial surprise.
        assert final["status"] == "failed"
        step = _deploy_step(final)
        assert f"bd-{suffix}-1" in step["logs"]
        assert "未接入真实 SSH" in step["logs"]
        assert step["output"]["summary"] == {"targets": 2, "deployed": 0, "failed": 0, "not_run": 2}
        assert recorder.calls == []
        assert _batch_jobs(run_id) == []


def test_control_plane_targets_need_the_switch_and_an_admin_approver(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    recorder = _stub_host_side(monkeypatch)
    with TestClient(app) as client:
        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", False)
        suffix = uuid.uuid4().hex[:6]
        env = _ready(client, suffix, HEALTHY, host_count=1, auth_types=["local"])
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _admin(client))
        assert final["status"] == "failed"
        assert "本机执行已被全局禁用" in _deploy_step(final)["logs"]
        assert recorder.calls == []

        monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True)

        # Switch on and a global admin approves: the control plane itself is a valid target.
        suffix = uuid.uuid4().hex[:6]
        env = _ready(client, suffix, HEALTHY, host_count=1, auth_types=["local"])
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _admin(client))
        assert final["status"] == "succeeded", final
        assert [call["auth_type"] for call in recorder.calls] == ["local"]

        # Switch on but an application-level operator approves: refused.
        recorder.calls.clear()
        suffix = uuid.uuid4().hex[:6]
        env = _ready(client, suffix, HEALTHY, host_count=1, auth_types=["local"])
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))
        assert final["status"] == "failed"
        assert "全局管理员" in _deploy_step(final)["logs"]
        assert recorder.calls == []


def test_live_deploy_needs_a_command_and_a_real_bundle(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    recorder = _stub_host_side(monkeypatch)
    with TestClient(app) as client:
        # No command configured: nothing can run, and nothing pretends to.
        suffix = uuid.uuid4().hex[:6]
        env = _ready(client, suffix, {"batch_ratio": 50}, host_count=1)
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"https://harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))
        step = _deploy_step(final)
        assert final["status"] == "failed"
        assert step["executor"] == "not_configured"
        assert "未配置部署命令" in step["logs"]
        assert recorder.calls == []

        # A bundle that points at the drill registry is not something to put on real hosts.
        suffix = uuid.uuid4().hex[:6]
        env = _ready(client, suffix, HEALTHY, host_count=1, registry="sim")
        image_id = _create_preprod_image(env["app_id"], env["code"], "v3.0.0", f"sim://preprod-harbor.bank.local/{env['code']}")
        run_id = _trigger(client, env["dev"], env["pipeline_id"], image_id).json()["id"]
        final = _approve_to_deploy(client, run_id, env["dev"], env["qa_name"], _login(client, env["ops_name"]))
        step = _deploy_step(final)
        assert final["status"] == "failed"
        assert step["executor"] == "live"
        assert "演练镜像库" in step["logs"]
        assert recorder.calls == []


def test_deploy_command_is_admin_only_and_must_not_need_confirmation(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _ = _create_app(client, suffix, [])
        ops_name = f"bd_cmd_ops_{suffix}"
        _grant(app_id, _create_user(ops_name), "ops", "dev,preprod,prod")
        ops_headers = _login(client, ops_name)

        # An application-level operator cannot introduce a deploy command, not even on a drill
        # pipeline that an administrator could later switch to real execution...
        denied = _create_live_pipeline(client, ops_headers, app_id, "ops 想配命令", HEALTHY, mode="simulation")
        assert denied.status_code == 403, denied.text
        recorded = [row for row in _audits("deploy_command_denied") if row.username == ops_name]
        assert len(recorded) == 1

        # ...nor change one on a pipeline an admin configured...
        created = _create_live_pipeline(client, _admin(client), app_id, "admin 配命令", HEALTHY)
        assert created.status_code == 201, created.text
        pipeline_id = created.json()["id"]
        changed = client.put(
            f"/api/v1/pipelines/{pipeline_id}",
            headers=ops_headers,
            json={"stages": _deploy_stages({**HEALTHY, "deploy_command": "rm -rf /opt/app"})},
        )
        assert changed.status_code == 403, changed.text

        # ...but keeping it while editing elsewhere is fine.
        assert client.put(f"/api/v1/pipelines/{pipeline_id}", headers=ops_headers, json={"name": "ops 改名"}).status_code == 200
        same = client.put(
            f"/api/v1/pipelines/{pipeline_id}", headers=ops_headers, json={"stages": _deploy_stages(HEALTHY)}
        )
        assert same.status_code == 200, same.text

        # A deploy command is run unattended: it can never be one that needs a confirmation,
        # and the catastrophic ones are refused outright.
        for index, bad in enumerate(("reboot", "systemctl stop nginx", "mkfs.ext4 /dev/sda")):
            resp = _create_live_pipeline(client, _admin(client), app_id, f"危险命令 {index}", {**HEALTHY, "deploy_command": bad})
            assert resp.status_code == 400, f"{bad} must be refused"


def test_trigger_may_attach_an_existing_preprod_image_only_where_it_makes_sense(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, code = _create_app(client, suffix, [])
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, _, _ = _three_roles(app_id, suffix)
        dev_headers = _login(client, dev_name)
        image_id = _create_preprod_image(app_id, code, "v3.0.0", f"https://harbor.bank.local/{code}")
        other_app_id, other_code = _create_app(client, suffix + "ff", [])
        foreign_image_id = _create_preprod_image(other_app_id, other_code, "v3.0.0", f"https://harbor.bank.local/{other_code}")

        # A pipeline that builds and promotes images itself derives them; attaching one is ambiguous.
        standard = client.post(
            "/api/v1/pipelines",
            headers=_admin(client),
            json={"app_id": app_id, "name": "标准", "template_key": "bank_paas_standard", "execution_mode": "simulation"},
        ).json()["id"]
        assert _trigger(client, dev_headers, standard, image_id).status_code == 400

        upgrade = _create_live_pipeline(client, _admin(client), app_id, "升级", HEALTHY).json()["id"]

        # An image of another application cannot be attached.
        assert _trigger(client, dev_headers, upgrade, foreign_image_id).status_code == 400

        # A pipeline with nothing that produces an image must be given one.
        missing = client.post(
            f"/api/v1/pipelines/{upgrade}/runs",
            headers=dev_headers,
            json={"version_ref": "v3.0.0", "change_doc": "JVM_XMX=2g"},
        )
        assert missing.status_code == 400
        assert "preprod_image_id" in missing.json()["detail"]

        attached = _trigger(client, dev_headers, upgrade, image_id)
        assert attached.status_code == 201, attached.text
        for _ in range(400):
            detail = client.get(RUN_PATH.format(attached.json()["id"]), headers=dev_headers).json()
            if detail["status"] != "running":
                break
            time.sleep(0.05)
        assert detail["status"] == "waiting_qa"
        assert detail["preprod_image_id"] == image_id
        assert detail["dev_image_id"] is None
