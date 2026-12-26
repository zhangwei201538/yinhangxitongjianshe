"""流水线 live 模式诚实化与运行可观测性。

审查发现（行号基于 56efbf2）：
- `live` 模式只改日志文本：构建步骤写"已预留 CI/CD 构建器执行挂钩"，部署步骤写"已触发
  K8s/Celery-SSH 真实部署挂钩"并硬编码 `health_check: passed`，实际没有任何执行。
- 应用级 dev/ops 可把流水线改成 `live`。
- 运行在请求内同步执行，没有步骤日志接口、不能取消，响应里没有可执行动作。
"""
import json
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission, PipelineRun
from backend.models.models import ServerAsset, User
from backend.services.pipeline import runtime


@pytest.fixture(autouse=True)
def _redis_pipeline_lease_guard(monkeypatch):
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


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _admin(client: TestClient) -> dict:
    return _login(client, "admin", "admin123")


def _create_user(username: str) -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(PASSWORD),
                full_name=username,
                role="operator",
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


def _create_server(hostname: str, ip: str) -> int:
    db = SessionLocal()
    try:
        srv = ServerAsset(
            hostname=hostname, ip=ip, port=22, auth_type="simulated", group_name="发布集群", status="online"
        )
        db.add(srv)
        db.commit()
        db.refresh(srv)
        return srv.id
    finally:
        db.close()


def _create_app(client: TestClient, suffix: str) -> int:
    servers = [
        {"server_id": _create_server(f"live-pre-{suffix}", "10.66.10.1"), "env": "preprod", "role_label": "app"},
        {"server_id": _create_server(f"live-prod-{suffix}", "10.66.20.1"), "env": "prod", "role_label": "app"},
    ]
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": f"live-{suffix}",
            "name": f"live 测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/live-{suffix}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/live-{suffix}",
            "prod_registry": f"sim://prod-harbor.bank.local/live-{suffix}",
            "servers": servers,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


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


def _create_pipeline(client: TestClient, headers: dict, app_id: int, name: str, mode: str = "simulation"):
    return client.post(
        "/api/v1/pipelines",
        headers=headers,
        json={"app_id": app_id, "name": name, "template_key": "bank_paas_standard", "execution_mode": mode},
    )


def _trigger(client: TestClient, headers: dict, pipeline_id: int, version: str = "v1.0.0") -> int:
    run = client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=headers,
        json={"version_ref": version, "change_summary": "live 测试", "change_doc": "JVM_XMX=2g"},
    )
    assert run.status_code == 201, run.text
    return run.json()["id"]


def _settled(client: TestClient, headers: dict, run_id: int) -> dict:
    """Poll until the run leaves `running`; works for synchronous and background execution."""
    detail = {}
    for _ in range(100):
        detail = client.get(f"/api/v1/pipelines/runs/{run_id}", headers=headers).json()
        if detail.get("status") != "running":
            return detail
        time.sleep(0.1)
    return detail


def _three_roles(app_id: int, suffix: str) -> tuple[str, str, str]:
    names = (f"live_dev_{suffix}", f"live_qa_{suffix}", f"live_ops_{suffix}")
    for name, role, envs in zip(names, ("dev", "qa", "ops"), ("dev,preprod", "preprod", "preprod,prod"), strict=False):
        _grant(app_id, _create_user(name), role, envs)
    return names


def test_live_mode_is_rejected_while_the_platform_switch_is_off(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", False, raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _grant(app_id, _create_user(f"live_dev_{suffix}"), "dev", "dev,preprod")
        dev_headers = _login(client, f"live_dev_{suffix}")

        denied = _create_pipeline(client, dev_headers, app_id, "dev 想要 live", mode="live")
        assert denied.status_code == 400, denied.text
        admin_denied = _create_pipeline(client, _admin(client), app_id, "admin 也想要 live", mode="live")
        assert admin_denied.status_code == 400, admin_denied.text


def test_live_mode_requires_global_admin_when_enabled(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _grant(app_id, _create_user(f"live_ops_{suffix}"), "ops", "dev,preprod,prod")
        ops_headers = _login(client, f"live_ops_{suffix}")

        forbidden = _create_pipeline(client, ops_headers, app_id, "ops 想要 live", mode="live")
        assert forbidden.status_code == 403, forbidden.text

        created = _create_pipeline(client, _admin(client), app_id, "admin live", mode="live")
        assert created.status_code == 201, created.text
        assert created.json()["execution_mode"] == "live"

        simulation = _create_pipeline(client, ops_headers, app_id, "ops simulation").json()
        switched = client.put(
            f"/api/v1/pipelines/{simulation['id']}", headers=ops_headers, json={"execution_mode": "live"}
        )
        assert switched.status_code == 403, switched.text


def test_live_run_without_executors_fails_instead_of_pretending(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, _, _ = _three_roles(app_id, suffix)
        admin_headers = _admin(client)
        pipeline_id = _create_pipeline(client, admin_headers, app_id, "live 无执行器", mode="live").json()["id"]

        dev_headers = _login(client, dev_name)
        run_id = _trigger(client, dev_headers, pipeline_id)
        # The request is accepted; the run then fails at the first step, which nothing can execute.
        assert _settled(client, dev_headers, run_id)["status"] == "failed"

        steps = client.get(f"/api/v1/pipelines/runs/{run_id}/steps", headers=admin_headers).json()
        build_step = steps[0]
        assert build_step["step_type"] == "git_build"
        assert build_step["status"] == "failed"
        assert build_step["output"]["executor_status"] == "not_configured"
        assert build_step["simulated"] is False
        assert build_step["executor"] == "not_configured"
        assert "没有可用的执行器" in build_step["logs"]
        # Nothing after the first step ran.
        assert all(step["status"] == "pending" and step["executor"] == "" for step in steps[1:])

        dumped = json.dumps(steps, ensure_ascii=False)
        assert "已预留" not in dumped
        assert "已触发" not in dumped
        assert '"health_check"' not in dumped


def test_simulation_run_labels_every_step_honestly():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, qa_name, ops_name = _three_roles(app_id, suffix)
        pipeline_id = _create_pipeline(client, _login(client, dev_name), app_id, "演练标识").json()["id"]

        dev_headers = _login(client, dev_name)
        admin_headers = _admin(client)
        run_id = _trigger(client, dev_headers, pipeline_id)
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"
        signed = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff", headers=_login(client, qa_name), json={"comment": "通过"}
        )
        assert signed.status_code == 200, signed.text
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_approval"
        approved = client.post(
            f"/api/v1/pipelines/runs/{run_id}/ops-approve", headers=_login(client, ops_name), json={"comment": "通过"}
        )
        assert approved.status_code == 200, approved.text
        final = _settled(client, dev_headers, run_id)
        assert final["status"] == "succeeded"

        steps = client.get(f"/api/v1/pipelines/runs/{run_id}/steps", headers=admin_headers).json()
        assert isinstance(steps, list) and len(steps) >= 8
        done = [step for step in steps if step["status"] == "succeeded"]
        assert len(done) == len(steps)

        # Nothing external was touched: build, registry and deploy steps are drills and say so.
        by_type = {step["step_type"]: step for step in done}
        for step_type in ("git_build", "push_dev_image", "promote_image", "paas_or_batch_deploy"):
            assert by_type[step_type]["executor"] == "simulation", step_type
            assert by_type[step_type]["simulated"] is True, step_type
            assert by_type[step_type]["output"]["simulated"] is True, step_type
        deploy = by_type["paas_or_batch_deploy"]
        assert "health_check" not in deploy["output"]
        assert "未连接任何集群或主机" in deploy["logs"]

        # The document comparison is a real check, and it is labelled as one.
        assert by_type["ai_doc_audit"]["executor"] == "live"
        assert by_type["ai_doc_audit"]["simulated"] is False

        # Gates are people, not executors.
        for step_type in ("qa_verify_and_freeze", "ops_approval"):
            assert by_type[step_type]["executor"] == "manual"
            assert by_type[step_type]["simulated"] is False, step_type

        # A drill must not announce a production release as if it happened.
        announcements = client.get(f"/api/v1/apps/{app_id}/announcements", headers=_admin(client)).json()
        drill = next(a for a in announcements if a["id"] == final["announcement_id"])
        assert "演练" in drill["title"]
        assert "未发生真实部署" in drill["content"]


RUN_PATH = "/api/v1/pipelines/runs/{}"


def test_run_reports_allowed_actions_for_the_caller():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, qa_name, ops_name = _three_roles(app_id, suffix)
        dev_headers = _login(client, dev_name)
        qa_headers = _login(client, qa_name)
        ops_headers = _login(client, ops_name)
        pipeline_id = _create_pipeline(client, dev_headers, app_id, "动作").json()["id"]

        def actions(headers: dict) -> list[str]:
            return client.get(RUN_PATH.format(run_id), headers=headers).json()["allowed_actions"]

        run_id = _trigger(client, dev_headers, pipeline_id)
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"
        assert actions(dev_headers) == []
        assert actions(qa_headers) == ["qa_signoff"]
        assert actions(ops_headers) == []

        signed = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff", headers=qa_headers, json={"comment": "通过"}
        )
        assert signed.status_code == 200, signed.text
        # The rest of the run goes to the background: nothing can be signed off or approved yet.
        assert signed.json()["status"] == "running"
        assert signed.json()["allowed_actions"] == []
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_approval"
        assert actions(qa_headers) == []
        assert actions(dev_headers) == []
        assert actions(ops_headers) == ["ops_approve"]

        approved = client.post(
            f"/api/v1/pipelines/runs/{run_id}/ops-approve", headers=ops_headers, json={"comment": "通过"}
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "running"
        assert _settled(client, dev_headers, run_id)["status"] == "succeeded"
        assert actions(ops_headers) == ["rollback"]
        assert actions(dev_headers) == []


def _force_status(run_id: int, status: str) -> None:
    db = SessionLocal()
    try:
        run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
        run.status = status
        db.commit()
    finally:
        db.close()


def test_only_a_running_run_can_be_cancelled():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, qa_name, _ = _three_roles(app_id, suffix)
        dev_headers = _login(client, dev_name)
        qa_headers = _login(client, qa_name)
        pipeline_id = _create_pipeline(client, dev_headers, app_id, "取消").json()["id"]

        run_id = _trigger(client, dev_headers, pipeline_id)
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"
        not_running = client.post(f"/api/v1/pipelines/runs/{run_id}/cancel", headers=dev_headers, json={})
        assert not_running.status_code == 409, not_running.text

        # Model an in-flight run: the gate step is still waiting, the run is `running`.
        _force_status(run_id, "running")
        assert client.get(RUN_PATH.format(run_id), headers=dev_headers).json()["allowed_actions"] == ["cancel"]
        forbidden = client.post(f"/api/v1/pipelines/runs/{run_id}/cancel", headers=qa_headers, json={})
        assert forbidden.status_code == 403, forbidden.text

        cancelled = client.post(
            f"/api/v1/pipelines/runs/{run_id}/cancel", headers=dev_headers, json={"reason": "配置有误"}
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["allowed_actions"] == []
        steps = client.get(f"/api/v1/pipelines/runs/{run_id}/steps", headers=dev_headers).json()
        assert all(step["status"] in {"succeeded", "skipped"} for step in steps)

        again = client.post(f"/api/v1/pipelines/runs/{run_id}/cancel", headers=dev_headers, json={})
        assert again.status_code == 409, again.text


def test_step_config_rejects_unknown_keys_and_bad_values():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        admin_headers = _admin(client)

        def stages(config: dict) -> list[dict]:
            return [{"name": "阶段 1", "steps": [{"step_type": "git_build", "step_name": "构建", "config": config}]}]

        def create(name: str, config):
            return client.post(
                "/api/v1/pipelines", headers=admin_headers, json={"app_id": app_id, "name": name, "stages": stages(config)}
            )

        assert create("未知键", {"unexpected_key": 1}).status_code == 400
        # Keys that nothing reads yet are refused too: a knob that silently does nothing is a lie.
        assert create("未生效的键", {"timeout_seconds": 60}).status_code == 400
        assert create("配置不是对象", "docker").status_code == 400
        for bad in ({"build_tool": "magic"}, {"build_tool": None}, {"hotfix": "yes"}):
            assert create("坏值", bad).status_code == 400, f"{bad} must be rejected"

        promoted = client.post(
            "/api/v1/pipelines",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "name": "越级晋级",
                "stages": [
                    {
                        "name": "阶段 1",
                        "steps": [
                            {
                                "step_type": "promote_image",
                                "step_name": "dev 直接到 prod",
                                "config": {"source_env": "dev", "target_env": "prod"},
                            }
                        ],
                    }
                ],
            },
        )
        assert promoted.status_code == 400, promoted.text

        good = create("合法自定义", {"build_tool": "docker", "hotfix": True})
        assert good.status_code == 201, good.text
        config = good.json()["stages"][0]["steps"][0]["config"]
        assert config["build_tool"] == "docker"
        assert config["hotfix"] is True

        catalog = client.get("/api/v1/pipelines/templates", headers=admin_headers).json()["step_catalog"]
        build = next(item for item in catalog if item["step_type"] == "git_build")
        assert set(build["config_schema"]) == {"build_tool", "hotfix"}
        assert build["config_schema"]["build_tool"]["values"] == ["docker", "tarball"]
        assert build["default_config"] == {"build_tool": "docker"}
