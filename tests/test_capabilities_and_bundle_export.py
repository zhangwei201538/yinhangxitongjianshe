"""平台能力查询、冻结包导出与按环境范围读取。

前端不得再用写死的假值判断"平台能做到什么"（`GET /system/capabilities`）；
冻结包与流水线运行里的发布包、生产主机清单按调用者的环境权限裁剪。
"""
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import ServerAsset, User

PASSWORD = "Pass1234!"
RUN_PATH = "/api/v1/pipelines/runs/{}"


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
        srv = ServerAsset(hostname=hostname, ip=ip, port=22, auth_type="simulated", group_name="env", status="online")
        db.add(srv)
        db.commit()
        db.refresh(srv)
        return srv.id
    finally:
        db.close()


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


def _wait_settled(client: TestClient, headers: dict, run_id: int) -> dict:
    deadline = time.monotonic() + 15
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(RUN_PATH.format(run_id), headers=headers).json()
        if detail.get("status") != "running":
            return detail
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not settle: {detail.get('status')}")


def _succeeded_run(client: TestClient, suffix: str) -> dict:
    """An application with servers in both envs, the three roles, and one finished simulation run."""
    code = f"cap-{suffix}"
    servers = [
        {"server_id": _create_server(f"cap-pre-{suffix}", "10.50.1.1"), "env": "preprod", "role_label": "app"},
        {"server_id": _create_server(f"cap-prod-a-{suffix}", "10.50.2.1"), "env": "prod", "role_label": "app"},
        {"server_id": _create_server(f"cap-prod-b-{suffix}", "10.50.2.2"), "env": "prod", "role_label": "app"},
    ]
    created = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"能力测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": servers,
        },
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    _seed_variable(client, app_id, "JVM_XMX", "2g")

    names = {
        "dev": f"cap_dev_{suffix}",
        "qa": f"cap_qa_{suffix}",
        "ops": f"cap_ops_{suffix}",
        "dev_only": f"cap_viewer_{suffix}",
    }
    for name, role, envs in (
        (names["dev"], "dev", "dev,preprod"),
        (names["qa"], "qa", "preprod"),
        (names["ops"], "ops", "preprod,prod"),
        (names["dev_only"], "viewer", "dev"),
    ):
        _grant(app_id, _create_user(name), role, envs)

    pipeline = client.post(
        "/api/v1/pipelines",
        headers=_login(client, names["dev"]),
        json={"app_id": app_id, "name": f"能力-{suffix}", "template_key": "bank_paas_standard"},
    )
    assert pipeline.status_code == 201, pipeline.text
    pipeline_id = pipeline.json()["id"]
    run = client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=_login(client, names["dev"]),
        json={"version_ref": "v1.2.0", "change_summary": "能力测试", "change_doc": "JVM_XMX=2g"},
    )
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    assert _wait_settled(client, _login(client, names["dev"]), run_id)["status"] == "waiting_qa"
    signed = client.post(
        f"{RUN_PATH.format(run_id)}/qa-signoff", headers=_login(client, names["qa"]), json={"comment": "通过"}
    )
    assert signed.status_code == 200, signed.text
    assert _wait_settled(client, _login(client, names["dev"]), run_id)["status"] == "waiting_approval"
    approved = client.post(
        f"{RUN_PATH.format(run_id)}/ops-approve", headers=_login(client, names["ops"]), json={"comment": "通过"}
    )
    assert approved.status_code == 200, approved.text
    detail = _wait_settled(client, _login(client, names["dev"]), run_id)
    assert detail["status"] == "succeeded"
    return {"app_id": app_id, "code": code, "run_id": run_id, "detail": detail, "names": names}


# ---- 平台能力 ----------------------------------------------------------------------------------


def test_capabilities_report_what_the_platform_can_really_do(monkeypatch):
    monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", False, raising=False)
    monkeypatch.setattr(settings, "REGISTRY_MODE", "simulation", raising=False)
    with TestClient(app) as client:
        unauthorized = client.get("/api/v1/system/capabilities")
        assert unauthorized.status_code == 401

        suffix = uuid.uuid4().hex[:6]
        _create_user(f"cap_viewer_{suffix}")
        headers = _login(client, f"cap_viewer_{suffix}")
        resp = client.get("/api/v1/system/capabilities", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["app_version"] == settings.APP_VERSION
        assert body["registry_mode"] == "simulation"
        assert body["pipeline_live_enabled"] is False
        assert body["ai_audit"]["llm_mode"] == "mock"
        assert body["ai_audit"]["block_on_fail"] is True
        executors = body["executors"]
        assert executors["git_build"] == "not_configured"
        assert executors["push_dev_image"] == "not_configured"
        assert executors["ai_doc_audit"] == "live"
        assert executors["promote_image"] == "simulation"
        assert executors["qa_verify_and_freeze"] == "manual"
        assert executors["ops_approval"] == "manual"
        assert executors["paas_or_batch_deploy"] == {"paas_rolling": "not_configured", "batch_ssh": "live"}
        assert executors["publish_announcement"] == "live"

        monkeypatch.setattr(settings, "PIPELINE_LIVE_ENABLED", True, raising=False)
        monkeypatch.setattr(settings, "REGISTRY_MODE", "harbor", raising=False)
        changed = client.get("/api/v1/system/capabilities", headers=headers).json()
        assert changed["pipeline_live_enabled"] is True
        assert changed["registry_mode"] == "harbor"
        assert changed["executors"]["promote_image"] == "live"


# ---- 冻结包导出 ---------------------------------------------------------------------------------


def test_bundle_export_is_a_json_attachment():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _succeeded_run(client, suffix)
        bundle_id = env["detail"]["bundle_id"]
        assert bundle_id is not None
        qa_headers = _login(client, env["names"]["qa"])

        detail = client.get(f"/api/v1/registries/bundles/{bundle_id}", headers=qa_headers)
        assert detail.status_code == 200, detail.text
        bundle = detail.json()

        exported = client.get(f"/api/v1/registries/bundles/{bundle_id}/export", headers=qa_headers)
        assert exported.status_code == 200, exported.text
        assert exported.headers["content-type"].startswith("application/json")
        disposition = exported.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        expected_name = f"bundle_{env['code']}_v1.2.0_{bundle['bundle_sha256'][:8]}.json"
        assert expected_name in disposition
        payload = exported.json()
        assert payload["exported_at"].endswith("Z")
        assert payload["app"] == {"id": env["app_id"], "code": env["code"], "name": f"能力测试应用 {suffix}"}
        assert payload["integrity_valid"] is True
        assert payload["bundle"] == bundle

        # Only callers with preprod access may take the bundle out of the platform.
        dev_only = client.get(f"/api/v1/registries/bundles/{bundle_id}/export", headers=_login(client, env["names"]["dev_only"]))
        assert dev_only.status_code == 403

        missing = client.get("/api/v1/registries/bundles/999999/export", headers=qa_headers)
        assert missing.status_code == 404


# ---- 按环境范围读取 ------------------------------------------------------------------------------


def test_bundle_content_is_restricted_without_preprod_permission():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _succeeded_run(client, suffix)
        bundle_id = env["detail"]["bundle_id"]
        dev_only = _login(client, env["names"]["dev_only"])

        detail = client.get(f"/api/v1/registries/bundles/{bundle_id}", headers=dev_only)
        assert detail.status_code == 200, detail.text
        restricted = detail.json()
        assert restricted["bundle_restricted"] is True
        assert restricted["id"] == bundle_id
        assert restricted["bundle_sha256"] == env["detail"]["release_bundle"]["bundle_sha256"]
        for content_key in ("variable_manual", "change_content", "artifact_media", "qa_diff_report"):
            assert content_key not in restricted

        listed = client.get(f"/api/v1/registries/bundles?app_id={env['app_id']}", headers=dev_only).json()
        assert [item["bundle_restricted"] for item in listed] == [True]
        assert "variable_manual" not in listed[0]

        full = client.get(f"/api/v1/registries/bundles/{bundle_id}", headers=_login(client, env["names"]["qa"])).json()
        assert full.get("bundle_restricted") is False
        assert "variable_manual" in full


def test_run_bundle_and_prod_targets_follow_the_callers_env_permission():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        env = _succeeded_run(client, suffix)
        run_id = env["run_id"]

        dev_only = client.get(RUN_PATH.format(run_id), headers=_login(client, env["names"]["dev_only"])).json()
        assert dev_only["release_bundle"] is None
        assert dev_only["bundle_restricted"] is True

        # A dev with preprod access sees the bundle, but not which hosts production deployment touches.
        dev = client.get(RUN_PATH.format(run_id), headers=_login(client, env["names"]["dev"])).json()
        assert dev["release_bundle"] is not None
        assert dev["bundle_restricted"] is False
        deploy_step = next(step for step in dev["steps"] if step["step_type"] == "paas_or_batch_deploy")
        assert deploy_step["output"]["target_servers"] == []
        assert deploy_step["output"]["target_servers_restricted"] is True

        ops = client.get(RUN_PATH.format(run_id), headers=_login(client, env["names"]["ops"])).json()
        deploy_step = next(step for step in ops["steps"] if step["step_type"] == "paas_or_batch_deploy")
        hosts = [server["hostname"] for server in deploy_step["output"]["target_servers"]]
        assert hosts == [f"cap-prod-a-{suffix}", f"cap-prod-b-{suffix}"]
        assert "target_servers_restricted" not in deploy_step["output"]

        # The list view carries the same restriction flag.
        listed = client.get(f"/api/v1/pipelines/runs?pipeline_id={ops['pipeline_id']}", headers=_login(client, env["names"]["dev_only"])).json()
        assert [item["bundle_restricted"] for item in listed] == [True]
