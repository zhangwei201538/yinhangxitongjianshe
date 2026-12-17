import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import ServerAsset, User


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _settled(client: TestClient, headers: dict, run_id: int) -> dict:
    """Poll the run until the background executor leaves it alone (status is no longer `running`)."""
    deadline = time.monotonic() + 15
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/pipelines/runs/{run_id}", headers=headers).json()
        if detail.get("status") != "running":
            return detail
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not settle: {detail.get('status')}")


def _create_user(username: str, password: str = "Pass1234!", role: str = "operator") -> int:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            user = User(
                username=username,
                password_hash=hash_password(password),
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


def _grant_app_perm(app_id: int, user_id: int, role: str, envs: str) -> None:
    db = SessionLocal()
    try:
        perm = AppPermission(
            app_id=app_id,
            user_id=user_id,
            role=role,
            envs=envs,
            granted_by="admin",
            is_active=True,
        )
        db.add(perm)
        db.commit()
    finally:
        db.close()


def _create_server(hostname: str, ip: str, status: str = "online") -> int:
    db = SessionLocal()
    try:
        srv = db.query(ServerAsset).filter(ServerAsset.hostname == hostname).first()
        if srv is None:
            srv = ServerAsset(
                hostname=hostname,
                ip=ip,
                port=22,
                auth_type="simulated",
                group_name="核心发布集群",
                status=status,
            )
            db.add(srv)
            db.commit()
            db.refresh(srv)
        return srv.id
    finally:
        db.close()


def _create_app(
    client: TestClient,
    admin_headers: dict,
    suffix: str,
    servers: list[dict] | None = None,
) -> int:
    resp = client.post(
        "/api/v1/apps",
        headers=admin_headers,
        json={
            "code": f"pipe-app-{suffix}",
            "name": f"可视化流水线测试应用-{suffix}",
            "department": "金融科技部",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/pipe-{suffix}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/pipe-{suffix}",
            "prod_registry": f"sim://prod-harbor.bank.local/pipe-{suffix}",
            "servers": servers or [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_create_pipeline_from_bank_template_and_run_simulation_end_to_end():
    """从 bank_paas_standard 模板创建流水线，由 Dev/QA/Ops 三名不同角色用户跑通本地模拟演练全链路。"""
    suffix = uuid.uuid4().hex[:6]
    pre_srv_id = _create_server(f"pipe-pre-{suffix}-01", "10.90.10.11", status="online")
    prod_srv_id = _create_server(f"pipe-prod-{suffix}-01", "10.90.20.11", status="online")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(
            client,
            admin_headers,
            suffix,
            servers=[
                {"server_id": pre_srv_id, "env": "preprod", "role_label": "app"},
                {"server_id": prod_srv_id, "env": "prod", "role_label": "app"},
            ],
        )

        # Create 3 distinct users: Dev, QA, Ops
        dev_uid = _create_user(f"pipe_dev_{suffix}")
        qa_uid = _create_user(f"pipe_qa_{suffix}")
        ops_uid = _create_user(f"pipe_ops_{suffix}")
        _grant_app_perm(app_id, dev_uid, "dev", "dev,preprod")
        _grant_app_perm(app_id, qa_uid, "qa", "preprod")
        _grant_app_perm(app_id, ops_uid, "ops", "preprod,prod")

        dev_headers = _login(client, f"pipe_dev_{suffix}", "Pass1234!")
        qa_headers = _login(client, f"pipe_qa_{suffix}", "Pass1234!")
        ops_headers = _login(client, f"pipe_ops_{suffix}", "Pass1234!")

        # Seed environment + version variables (including a secret) so bundle manual is populated
        for var_body in [
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "preprod",
                "key": "JVM_XMX",
                "value": "2g",
                "is_secret": False,
                "description": "JVM 最大堆基线",
            },
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v4.0.0",
                "key": "JVM_XMX",
                "value": "4g",
                "is_secret": False,
                "description": "v4.0.0 扩容堆内存",
            },
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v4.0.0",
                "key": "CORE_API_TOKEN",
                "value": "BankCoreSecretToken#400",
                "is_secret": True,
                "description": "核心接口密钥",
            },
        ]:
            rv = client.post("/api/v1/variables", headers=admin_headers, json=var_body)
            assert rv.status_code == 201, rv.text

        # 1. Inspect built-in bank templates and building-block step catalog
        r_tpl = client.get("/api/v1/pipelines/templates", headers=dev_headers)
        assert r_tpl.status_code == 200, r_tpl.text
        tpl_payload = r_tpl.json()
        template_keys = {t["template_key"] for t in tpl_payload["templates"]}
        assert {
            "bank_paas_standard",
            "bank_vm_middleware_upgrade",
            "bank_hotfix_fasttrack",
        }.issubset(template_keys)
        assert len(tpl_payload["step_catalog"]) >= 8

        # 2. Dev creates pipeline from bank_paas_standard template (no YAML required)
        r_create = client.post(
            "/api/v1/pipelines",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "name": f"核心支付标准发布流水线-{suffix}",
                "description": "一键套用银行标准容器发布模板",
                "template_key": "bank_paas_standard",
                "execution_mode": "simulation",
            },
        )
        assert r_create.status_code == 201, r_create.text
        pipeline = r_create.json()
        pipeline_id = pipeline["id"]
        assert pipeline["template_key"] == "bank_paas_standard"
        assert pipeline["execution_mode"] == "simulation"
        assert len(pipeline["stages"]) >= 3

        # 3. Dev triggers simulation run -> executes build, push dev, AI doc audit, promote dev->preprod, pauses at waiting_qa
        change_doc = """
        | 参数名 | 目标值 |
        | --- | --- |
        | JVM_XMX | 4g |
        | CORE_API_TOKEN | BankCoreSecretToken#400 |
        """
        r_trigger = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev_headers,
            json={
                "version_ref": "v4.0.0",
                "change_summary": "核心支付 v4.0.0 堆内存扩容与接口鉴权升级",
                "change_doc": change_doc,
                "image_tag": "v4.0.0",
                "git_commit": "7788abc",
                "package_media": [
                    {
                        "name": "core-pay-sql-v4.0.0.tar.gz",
                        "media_type": "non_paas_package",
                        "sha256": "ab" * 32,
                        "url": "https://artifacts.bank.local/pay/v4.0.0/core-pay-sql-v4.0.0.tar.gz",
                    }
                ],
            },
        )
        assert r_trigger.status_code == 201, r_trigger.text
        run_id = r_trigger.json()["id"]
        run_after_dev = _settled(client, dev_headers, run_id)
        assert run_after_dev["status"] == "waiting_qa"
        assert run_after_dev["submitted_by"] == dev_uid
        assert run_after_dev["dev_image_id"] is not None
        assert run_after_dev["preprod_image_id"] is not None
        assert run_after_dev["prod_image_id"] is None
        assert run_after_dev["bundle_id"] is None

        # 4. QA signs off -> secondary diff + freeze ReleaseBundle -> waiting_approval
        r_qa = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff",
            headers=qa_headers,
            json={"comment": "准生产回归与二次比对通过，同意冻结发布包"},
        )
        assert r_qa.status_code == 200, r_qa.text
        run_after_qa = _settled(client, dev_headers, run_id)
        assert run_after_qa["status"] == "waiting_approval"
        assert run_after_qa["qa_signed_by"] == qa_uid
        assert run_after_qa["bundle_id"] is not None

        # 5. Ops approves -> promote preprod->prod + simulated deploy + auto AppAnnouncement -> succeeded
        r_ops = client.post(
            f"/api/v1/pipelines/runs/{run_id}/ops-approve",
            headers=ops_headers,
            json={"comment": "审批通过，按发布窗口执行生产部署"},
        )
        assert r_ops.status_code == 200, r_ops.text
        run_final = _settled(client, dev_headers, run_id)
        assert run_final["status"] == "succeeded"
        assert run_final["ops_approved_by"] == ops_uid
        assert run_final["prod_image_id"] is not None
        assert run_final["announcement_id"] is not None
        assert run_final["finished_at"] is not None

        # 6. Fetch full run detail and verify frozen ReleaseBundle contains all 3 mandatory sections
        r_detail = client.get(f"/api/v1/pipelines/runs/{run_id}", headers=ops_headers)
        assert r_detail.status_code == 200, r_detail.text
        detail = r_detail.json()
        assert detail["status"] == "succeeded"
        assert len(detail["steps"]) >= 8
        assert all(step["status"] == "succeeded" for step in detail["steps"])
        assert "BankCoreSecretToken#400" not in r_detail.text

        bundle = detail["release_bundle"]
        assert bundle is not None
        assert bundle["is_frozen"] is True
        assert bundle["integrity_valid"] is True
        assert "variable_manual" in bundle
        assert bundle["variable_manual"]["summary"]["modified"] == 1
        assert bundle["variable_manual"]["summary"]["added"] == 1
        assert "change_content" in bundle
        assert bundle["change_content"]["version_ref"] == "v4.0.0"
        assert "artifact_media" in bundle
        assert bundle["artifact_media"]["container_image"]["image_tag"] == "v4.0.0"
        assert len(bundle["artifact_media"]["package_media"]) == 1
        assert bundle["artifact_media"]["package_media"][0]["name"] == "core-pay-sql-v4.0.0.tar.gz"

        # 7. Verify AppAnnouncement was automatically created for the app
        r_ann = client.get(f"/api/v1/apps/{app_id}/announcements", headers=ops_headers)
        assert r_ann.status_code == 200, r_ann.text
        ann_ids = {a["id"] for a in r_ann.json()}
        assert detail["announcement_id"] in ann_ids

        # 8. Verify Ops can rollback a run
        r_rb = client.post(
            f"/api/v1/pipelines/runs/{run_id}/rollback",
            headers=ops_headers,
            json={"reason": "演练验证回滚能力"},
        )
        assert r_rb.status_code == 200, r_rb.text
        assert r_rb.json()["status"] == "rolled_back"


def test_sod_blocks_same_user_from_dev_qa_ops_same_release():
    """Review Focus #2: 同单职责分离 (SoD) 对普通多角色用户及全局 admin 均强制生效，违者必须返回 403。"""
    suffix = uuid.uuid4().hex[:6]

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        # Create a pipeline as admin
        r_pipe = client.post(
            "/api/v1/pipelines",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "name": f"SoD-校验流水线-{suffix}",
                "template_key": "bank_paas_standard",
                "execution_mode": "simulation",
            },
        )
        assert r_pipe.status_code == 201, r_pipe.text
        pipeline_id = r_pipe.json()["id"]

        # Distinct users
        qa_ops_uid = _create_user(f"sod_qa_ops_{suffix}")
        ops_only_uid = _create_user(f"sod_ops_{suffix}")
        multi_uid = _create_user(f"sod_multi_{suffix}")

        # qa_ops_uid holds BOTH qa and ops roles on the same app
        _grant_app_perm(app_id, qa_ops_uid, "qa", "preprod")
        _grant_app_perm(app_id, qa_ops_uid, "ops", "preprod,prod")
        # ops_only_uid holds ops role
        _grant_app_perm(app_id, ops_only_uid, "ops", "preprod,prod")
        # multi_uid holds ALL three roles: dev + qa + ops
        _grant_app_perm(app_id, multi_uid, "dev", "dev,preprod")
        _grant_app_perm(app_id, multi_uid, "qa", "preprod")
        _grant_app_perm(app_id, multi_uid, "ops", "preprod,prod")

        qa_ops_headers = _login(client, f"sod_qa_ops_{suffix}", "Pass1234!")
        ops_only_headers = _login(client, f"sod_ops_{suffix}", "Pass1234!")
        multi_headers = _login(client, f"sod_multi_{suffix}", "Pass1234!")

        # ---- Scenario A: Global admin submits a run ----
        r_run_admin = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=admin_headers,
            json={
                "version_ref": "v5.0.0",
                "change_summary": "admin 提交的发布单",
                "change_doc": "无参数变更",
            },
        )
        assert r_run_admin.status_code == 201, r_run_admin.text
        admin_run_id = r_run_admin.json()["id"]
        assert _settled(client, admin_headers, admin_run_id)["status"] == "waiting_qa"

        # Global admin MUST be blocked from QA signoff on their own submitted run (403)
        r_admin_qa = client.post(
            f"/api/v1/pipelines/runs/{admin_run_id}/qa-signoff",
            headers=admin_headers,
            json={"comment": "admin 试图自签测试"},
        )
        assert r_admin_qa.status_code == 403, r_admin_qa.text

        # Distinct user qa_ops_uid performs QA signoff -> waiting_approval
        r_qa_ok = client.post(
            f"/api/v1/pipelines/runs/{admin_run_id}/qa-signoff",
            headers=qa_ops_headers,
            json={"comment": "测试签核通过"},
        )
        assert r_qa_ok.status_code == 200, r_qa_ok.text
        assert _settled(client, admin_headers, admin_run_id)["status"] == "waiting_approval"

        # Global admin (submitted_by) MUST be blocked from ops-approve on the same run (403)
        r_admin_ops = client.post(
            f"/api/v1/pipelines/runs/{admin_run_id}/ops-approve",
            headers=admin_headers,
            json={"comment": "admin 试图自批生产"},
        )
        assert r_admin_ops.status_code == 403, r_admin_ops.text

        # QA signer (qa_signed_by, even with ops role!) MUST be blocked from ops-approve (403)
        r_qa_as_ops = client.post(
            f"/api/v1/pipelines/runs/{admin_run_id}/ops-approve",
            headers=qa_ops_headers,
            json={"comment": "测试签核人试图兼任运维审批"},
        )
        assert r_qa_as_ops.status_code == 403, r_qa_as_ops.text

        # Third distinct user ops_only_uid approves -> succeeds
        r_ops_ok = client.post(
            f"/api/v1/pipelines/runs/{admin_run_id}/ops-approve",
            headers=ops_only_headers,
            json={"comment": "独立运维审批通过"},
        )
        assert r_ops_ok.status_code == 200, r_ops_ok.text
        assert _settled(client, admin_headers, admin_run_id)["status"] == "succeeded"

        # ---- Scenario B: Non-admin user holding dev + qa + ops roles ----
        r_run_multi = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=multi_headers,
            json={
                "version_ref": "v5.0.1",
                "change_summary": "多角色用户提交的发布单",
                "change_doc": "无参数变更",
            },
        )
        assert r_run_multi.status_code == 201, r_run_multi.text
        multi_run_id = r_run_multi.json()["id"]
        assert _settled(client, multi_headers, multi_run_id)["status"] == "waiting_qa"

        # Same multi-role user cannot QA signoff their own submission (403)
        r_multi_qa = client.post(
            f"/api/v1/pipelines/runs/{multi_run_id}/qa-signoff",
            headers=multi_headers,
            json={},
        )
        assert r_multi_qa.status_code == 403, r_multi_qa.text

        # Distinct user qa_ops_uid signs off
        r_qa2 = client.post(
            f"/api/v1/pipelines/runs/{multi_run_id}/qa-signoff",
            headers=qa_ops_headers,
            json={},
        )
        assert r_qa2.status_code == 200, r_qa2.text

        # Multi-role submitter cannot ops-approve their own submission (403)
        r_multi_ops = client.post(
            f"/api/v1/pipelines/runs/{multi_run_id}/ops-approve",
            headers=multi_headers,
            json={},
        )
        assert r_multi_ops.status_code == 403, r_multi_ops.text

        # QA signer cannot ops-approve (403)
        r_qa2_ops = client.post(
            f"/api/v1/pipelines/runs/{multi_run_id}/ops-approve",
            headers=qa_ops_headers,
            json={},
        )
        assert r_qa2_ops.status_code == 403, r_qa2_ops.text


def test_custom_pipeline_cannot_bypass_qa_and_ops_gates_for_prod():
    """自定义 stages 省略测试签核与运维审批门禁时，严禁直接执行生产部署或发布生产公告（必须返回 403 且记录失败日志）。"""
    suffix = uuid.uuid4().hex[:6]

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        # 1. Custom pipeline attempting direct prod deploy without QA/Ops gates
        r_pipe_deploy = client.post(
            "/api/v1/pipelines",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "name": f"绕过门禁生产部署-{suffix}",
                "execution_mode": "simulation",
                "stages": [
                    {
                        "name": "直接生产部署",
                        "steps": [
                            {"step_type": "git_build", "step_name": "构建"},
                            {
                                "step_type": "paas_or_batch_deploy",
                                "step_name": "直推生产部署",
                                "config": {"target_env": "prod", "deploy_mode": "paas_rolling"},
                            },
                        ],
                    }
                ],
            },
        )
        assert r_pipe_deploy.status_code == 201, r_pipe_deploy.text
        deploy_pipe_id = r_pipe_deploy.json()["id"]

        r_run_deploy = client.post(
            f"/api/v1/pipelines/{deploy_pipe_id}/runs",
            headers=admin_headers,
            json={
                "version_ref": "v9.0.0",
                "change_summary": "尝试绕过门禁直推生产",
                "change_doc": "无",
            },
        )
        assert r_run_deploy.status_code == 201, r_run_deploy.text
        # The run is created; the deployment step then refuses to run without the gates.
        assert _settled(client, admin_headers, r_run_deploy.json()["id"])["status"] == "failed"

        # Verify failed step recorded the HTTPException detail in step.logs
        r_runs = client.get(
            f"/api/v1/pipelines/runs?pipeline_id={deploy_pipe_id}",
            headers=admin_headers,
        )
        assert r_runs.status_code == 200, r_runs.text
        assert len(r_runs.json()) == 1
        failed_run_id = r_runs.json()[0]["id"]
        r_detail = client.get(f"/api/v1/pipelines/runs/{failed_run_id}", headers=admin_headers)
        assert r_detail.status_code == 200, r_detail.text
        detail = r_detail.json()
        assert detail["status"] == "failed"
        failed_steps = [s for s in detail["steps"] if s["status"] == "failed"]
        assert len(failed_steps) == 1
        assert failed_steps[0]["step_type"] == "paas_or_batch_deploy"
        assert "ERROR" in failed_steps[0]["logs"]
        assert "SoD" in failed_steps[0]["logs"] or "审批" in failed_steps[0]["logs"]

        # 2. Custom pipeline attempting direct prod announcement without QA/Ops gates
        r_pipe_ann = client.post(
            "/api/v1/pipelines",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "name": f"绕过门禁生产公告-{suffix}",
                "execution_mode": "simulation",
                "stages": [
                    {
                        "name": "直接发生产公告",
                        "steps": [
                            {"step_type": "git_build", "step_name": "构建"},
                            {
                                "step_type": "publish_announcement",
                                "step_name": "直发生产公告",
                                "config": {"env": "prod", "severity": "info"},
                            },
                        ],
                    }
                ],
            },
        )
        assert r_pipe_ann.status_code == 201, r_pipe_ann.text
        ann_pipe_id = r_pipe_ann.json()["id"]

        r_run_ann = client.post(
            f"/api/v1/pipelines/{ann_pipe_id}/runs",
            headers=admin_headers,
            json={
                "version_ref": "v9.0.1",
                "change_summary": "尝试绕过门禁发生产公告",
                "change_doc": "无",
            },
        )
        assert r_run_ann.status_code == 201, r_run_ann.text
        assert _settled(client, admin_headers, r_run_ann.json()["id"])["status"] == "failed"
