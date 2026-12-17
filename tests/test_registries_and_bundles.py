import time
import uuid

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import ServerAsset, User
from backend.services.registry_service import promote_image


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
                group_name="准生产核心集群",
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
            "code": f"reg-app-{suffix}",
            "name": f"镜像发布测试应用-{suffix}",
            "department": "金融科技部",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/reg-{suffix}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/reg-{suffix}",
            "prod_registry": f"sim://prod-harbor.bank.local/reg-{suffix}",
            "servers": servers or [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_direct_push_to_prod_registry_is_blocked():
    """Review Focus #3: 严禁直接向 prod/preprod 注册镜像，严禁跳过 preprod 或无冻结包晋级 prod。"""
    suffix = uuid.uuid4().hex[:6]
    digest = "sha256:" + ("a1" * 32)

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        dev_uid = _create_user(f"reg_dev_{suffix}")
        ops_uid = _create_user(f"reg_ops_{suffix}")
        _grant_app_perm(app_id, dev_uid, "dev", "dev,preprod")
        _grant_app_perm(app_id, ops_uid, "ops", "dev,preprod,prod")
        dev_headers = _login(client, f"reg_dev_{suffix}", "Pass1234!")
        ops_headers = _login(client, f"reg_ops_{suffix}", "Pass1234!")

        # 1. Direct push to prod must be rejected with 403 (even for admin or ops)
        for headers in (admin_headers, ops_headers, dev_headers):
            resp_prod = client.post(
                "/api/v1/registries/images",
                headers=headers,
                json={
                    "app_id": app_id,
                    "env": "prod",
                    "image_name": "core-ledger",
                    "image_tag": "v1.0.0",
                    "image_digest": digest,
                    "git_commit": "abc1234",
                },
            )
            assert resp_prod.status_code == 403, resp_prod.text

        # 2. Direct push to preprod must also be rejected with 403
        resp_pre = client.post(
            "/api/v1/registries/images",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "env": "preprod",
                "image_name": "core-ledger",
                "image_tag": "v1.0.0",
                "image_digest": digest,
            },
        )
        assert resp_pre.status_code == 403, resp_pre.text

        # 3. Registering dev image succeeds
        resp_dev = client.post(
            "/api/v1/registries/images",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "env": "dev",
                "image_name": "core-ledger",
                "image_tag": "v1.0.0",
                "image_digest": digest,
                "git_commit": "abc1234",
            },
        )
        assert resp_dev.status_code == 201, resp_dev.text
        dev_image = resp_dev.json()
        assert dev_image["env"] == "dev"
        assert dev_image["image_digest"] == digest

        # 4. Promoting dev -> prod directly (bypassing preprod) must be rejected with 403
        resp_skip = client.post(
            "/api/v1/registries/promote",
            headers=ops_headers,
            json={
                "app_id": app_id,
                "source_image_id": dev_image["id"],
                "target_env": "prod",
            },
        )
        assert resp_skip.status_code == 403, resp_skip.text

        # 5. Promote dev -> preprod succeeds
        resp_to_pre = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "source_image_id": dev_image["id"],
                "target_env": "preprod",
            },
        )
        assert resp_to_pre.status_code == 201, resp_to_pre.text
        preprod_image_id = resp_to_pre.json()["target_image_id"]

        # 6. Promoting preprod -> prod without a QA-signed frozen bundle must be rejected with 403
        resp_no_bundle = client.post(
            "/api/v1/registries/promote",
            headers=ops_headers,
            json={
                "app_id": app_id,
                "source_image_id": preprod_image_id,
                "target_env": "prod",
            },
        )
        assert resp_no_bundle.status_code == 403, resp_no_bundle.text


def test_promote_preserves_digest_and_rejects_mismatch():
    """Review Focus #3: 晋级必须保持原 SHA256 Digest 不变，Digest 不一致时拒绝晋级。"""
    suffix = uuid.uuid4().hex[:6]
    digest_v1 = "sha256:" + ("b2" * 32)
    digest_v2 = "sha256:" + ("c3" * 32)
    wrong_digest = "sha256:" + ("ff" * 32)

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        dev_uid = _create_user(f"prom_dev_{suffix}")
        qa_uid = _create_user(f"prom_qa_{suffix}")
        ops_uid = _create_user(f"prom_ops_{suffix}")
        _grant_app_perm(app_id, dev_uid, "dev", "dev,preprod")
        _grant_app_perm(app_id, qa_uid, "qa", "preprod")
        _grant_app_perm(app_id, ops_uid, "ops", "preprod,prod")

        dev_headers = _login(client, f"prom_dev_{suffix}", "Pass1234!")
        qa_headers = _login(client, f"prom_qa_{suffix}", "Pass1234!")
        ops_headers = _login(client, f"prom_ops_{suffix}", "Pass1234!")

        # Register v1 in dev
        r_dev1 = client.post(
            "/api/v1/registries/images",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "env": "dev",
                "image_name": "payment-gw",
                "image_tag": "v2.1.0",
                "image_digest": digest_v1,
                "git_commit": "111aaaa",
            },
        )
        assert r_dev1.status_code == 201, r_dev1.text
        dev_img1_id = r_dev1.json()["id"]

        # Expected digest mismatch during dev -> preprod must fail with 400
        r_bad_exp = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "source_image_id": dev_img1_id,
                "target_env": "preprod",
                "expected_digest": wrong_digest,
            },
        )
        assert r_bad_exp.status_code == 400, r_bad_exp.text

        # Promote v1 dev -> preprod
        r_pre1 = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "source_image_id": dev_img1_id,
                "target_env": "preprod",
                "expected_digest": digest_v1,
            },
        )
        assert r_pre1.status_code == 201, r_pre1.text
        prom1 = r_pre1.json()
        assert prom1["image_digest"] == digest_v1
        assert prom1["source_env"] == "dev"
        assert prom1["target_env"] == "preprod"
        pre_img1_id = prom1["target_image_id"]

        # QA freezes bundle for v1 (preprod)
        r_bundle = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v2.1.0",
                "image_record_id": pre_img1_id,
                "change_summary": "支付网关连接池优化",
                "change_doc": "无额外参数变更",
            },
        )
        assert r_bundle.status_code == 201, r_bundle.text
        bundle_id = r_bundle.json()["id"]
        assert r_bundle.json()["image_digest"] == digest_v1

        # Register and promote a second image v2 with DIFFERENT digest
        r_dev2 = client.post(
            "/api/v1/registries/images",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "env": "dev",
                "image_name": "payment-gw",
                "image_tag": "v2.1.1",
                "image_digest": digest_v2,
                "git_commit": "222bbbb",
            },
        )
        assert r_dev2.status_code == 201, r_dev2.text
        r_pre2 = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "source_image_id": r_dev2.json()["id"],
                "target_env": "preprod",
            },
        )
        assert r_pre2.status_code == 201, r_pre2.text
        pre_img2_id = r_pre2.json()["target_image_id"]

        # The standalone endpoint must never reach prod: there is no ops-approval record behind it.
        r_direct_prod = client.post(
            "/api/v1/registries/promote",
            headers=ops_headers,
            json={
                "app_id": app_id,
                "source_image_id": pre_img2_id,
                "target_env": "prod",
                "bundle_id": bundle_id,
            },
        )
        assert r_direct_prod.status_code == 403, r_direct_prod.text

        # Prod promotion only happens inside an approved pipeline run. Build one and stop it
        # right after ops approval so the prod promotion step is the next thing to run.
        r_pipe = client.post(
            "/api/v1/pipelines",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "name": f"digest-mismatch-{suffix}",
                "template_key": "bank_paas_standard",
            },
        )
        assert r_pipe.status_code == 201, r_pipe.text
        pipeline_id = r_pipe.json()["id"]

        r_run = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev_headers,
            json={"version_ref": "v2.1.1", "change_summary": "v2 晋级", "change_doc": "无额外参数变更"},
        )
        assert r_run.status_code == 201, r_run.text
        run_id = r_run.json()["id"]
        # The run promoted v2 to preprod itself; point the run's preprod image at v1's bundle target
        # is not possible, so a mismatch arises naturally: the bundle was frozen for v1's digest.
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"
        r_qa = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff",
            headers=qa_headers,
            json={"comment": "签核 v2"},
        )
        assert r_qa.status_code == 200, r_qa.text
        v2_bundle_id = r_qa.json()["bundle_id"]

        # The service-level digest check still guards promotions that do not go through the
        # standalone endpoint: v1's image paired with v2's bundle must be rejected.
        db = SessionLocal()
        try:
            ops_user = db.query(User).filter(User.username == f"prom_ops_{suffix}").first()
            try:
                promote_image(
                    db,
                    app_id=app_id,
                    source_image_id=pre_img1_id,
                    target_env="prod",
                    actor=ops_user,
                    bundle_id=v2_bundle_id,
                )
                raise AssertionError("digest mismatch must be rejected")
            except HTTPException as exc:
                assert exc.status_code == 400
        finally:
            db.close()

        # Matching digest + its own frozen bundle promotes and preserves the digest
        db = SessionLocal()
        try:
            ops_user = db.query(User).filter(User.username == f"prom_ops_{suffix}").first()
            prom_ok = promote_image(
                db,
                app_id=app_id,
                source_image_id=pre_img1_id,
                target_env="prod",
                actor=ops_user,
                bundle_id=bundle_id,
                expected_digest=digest_v1,
            )
            assert prom_ok.image_digest == digest_v1
            assert prom_ok.bundle_id == bundle_id
            assert prom_ok.target_env == "prod"
        finally:
            db.close()

        # Verify prod image list contains the promoted image with identical digest
        r_list = client.get(
            f"/api/v1/registries/images?app_id={app_id}&env=prod",
            headers=ops_headers,
        )
        assert r_list.status_code == 200, r_list.text
        prod_images = r_list.json()
        assert len(prod_images) == 1
        assert prod_images[0]["image_digest"] == digest_v1
        assert prod_images[0]["source_image_id"] == pre_img1_id

        # Verify promotion audit trail: dev->preprod (v1), dev->preprod (v2), run's dev->preprod, preprod->prod
        r_proms = client.get(
            f"/api/v1/registries/promotions?app_id={app_id}",
            headers=ops_headers,
        )
        assert r_proms.status_code == 200, r_proms.text
        assert len(r_proms.json()) == 4


def test_qa_secondary_diff_and_frozen_bundle_contains_three_mandatory_sections():
    """测试文档二次比对直连平台变量+CMDB资产，签核冻结包必须包含三大强制件且敏感值脱敏。"""
    suffix = uuid.uuid4().hex[:6]
    digest = "sha256:" + ("d4" * 32)
    server_id = _create_server(f"preprod-app-{suffix}-01", "10.88.20.11", status="online")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(
            client,
            admin_headers,
            suffix,
            servers=[{"server_id": server_id, "env": "preprod", "role_label": "app"}],
        )

        dev_uid = _create_user(f"qa_diff_dev_{suffix}")
        qa_uid = _create_user(f"qa_diff_qa_{suffix}")
        _grant_app_perm(app_id, dev_uid, "dev", "dev,preprod")
        _grant_app_perm(app_id, qa_uid, "qa", "preprod")

        dev_headers = _login(client, f"qa_diff_dev_{suffix}", "Pass1234!")
        qa_headers = _login(client, f"qa_diff_qa_{suffix}", "Pass1234!")

        # Seed preprod env variables + version v3.0.0 override (including a secret)
        for body in [
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "preprod",
                "key": "DB_MAX_POOL",
                "value": "50",
                "is_secret": False,
                "description": "连接池基线",
            },
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v3.0.0",
                "key": "DB_MAX_POOL",
                "value": "120",
                "is_secret": False,
                "description": "v3.0.0 扩容连接池",
            },
            {
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v3.0.0",
                "key": "DB_PASSWORD",
                "value": "SuperSecretBankPwd#99",
                "is_secret": True,
                "description": "数据库密码",
            },
        ]:
            rv = client.post("/api/v1/variables", headers=admin_headers, json=body)
            assert rv.status_code == 201, rv.text

        # Register dev image and promote to preprod
        r_dev = client.post(
            "/api/v1/registries/images",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "env": "dev",
                "image_name": "acct-core",
                "image_tag": "v3.0.0",
                "image_digest": digest,
                "git_commit": "999ffff",
            },
        )
        assert r_dev.status_code == 201, r_dev.text
        r_pre = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "source_image_id": r_dev.json()["id"],
                "target_env": "preprod",
            },
        )
        assert r_pre.status_code == 201, r_pre.text
        pre_img_id = r_pre.json()["target_image_id"]

        # 1. QA secondary diff with mismatched value -> BLOCK & CMDB asset attached
        bad_doc = """
        | 参数名 | 目标值 |
        | --- | --- |
        | DB_MAX_POOL | 80 |
        | DB_PASSWORD | SuperSecretBankPwd#99 |
        """
        r_diff_bad = client.post(
            "/api/v1/registries/qa/secondary-diff",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v3.0.0",
                "target_env": "preprod",
                "change_doc": bad_doc,
            },
        )
        assert r_diff_bad.status_code == 200, r_diff_bad.text
        bad_report = r_diff_bad.json()
        assert bad_report["verdict"] == "BLOCK"
        assert bad_report["summary"]["mismatched_count"] == 1
        assert bad_report["diffs"]["mismatched"][0]["key"] == "DB_MAX_POOL"
        assert bad_report["cmdb_assets"]["bound_server_count"] == 1
        assert bad_report["cmdb_assets"]["servers"][0]["hostname"] == f"preprod-app-{suffix}-01"
        assert "SuperSecretBankPwd#99" not in r_diff_bad.text

        # 2. QA secondary diff with matching values -> PASS
        good_doc = """
        | 参数名 | 目标值 |
        | --- | --- |
        | DB_MAX_POOL | 120 |
        | DB_PASSWORD | SuperSecretBankPwd#99 |
        """
        r_diff_good = client.post(
            "/api/v1/registries/qa/secondary-diff",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v3.0.0",
                "target_env": "preprod",
                "change_doc": good_doc,
            },
        )
        assert r_diff_good.status_code == 200, r_diff_good.text
        assert r_diff_good.json()["verdict"] == "PASS"
        assert "SuperSecretBankPwd#99" not in r_diff_good.text

        # 3. Dev role must NOT be allowed to freeze/sign a release bundle (403)
        r_dev_freeze = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "version_ref": "v3.0.0",
                "image_record_id": pre_img_id,
                "change_summary": "尝试越权冻结",
                "change_doc": good_doc,
            },
        )
        assert r_dev_freeze.status_code == 403, r_dev_freeze.text

        # 4. QA freezes release bundle with optional non-PaaS package media
        r_freeze = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v3.0.0",
                "image_record_id": pre_img_id,
                "change_summary": "账务核心 v3.0.0 连接池扩容与安全加固",
                "change_doc": good_doc,
                "package_media": [
                    {
                        "name": "acct-batch-upgrade-v3.0.0.tar.gz",
                        "media_type": "non_paas_package",
                        "sha256": "e5" * 32,
                        "url": "https://artifacts.bank.local/acct/v3.0.0/acct-batch-upgrade-v3.0.0.tar.gz",
                    }
                ],
            },
        )
        assert r_freeze.status_code == 201, r_freeze.text
        frozen = r_freeze.json()
        bundle_id = frozen["id"]

        # 5. Export / inspect bundle via GET /bundles and GET /bundles/{bundle_id}
        r_list = client.get(f"/api/v1/registries/bundles?app_id={app_id}", headers=qa_headers)
        assert r_list.status_code == 200, r_list.text
        assert len(r_list.json()) == 1

        r_detail = client.get(f"/api/v1/registries/bundles/{bundle_id}", headers=qa_headers)
        assert r_detail.status_code == 200, r_detail.text
        detail = r_detail.json()

        assert detail["is_frozen"] is True
        assert detail["qa_signed_by"] == f"qa_diff_qa_{suffix}"
        assert len(detail["bundle_sha256"]) == 64
        assert detail["integrity_valid"] is True

        # Three mandatory sections:
        # (1) variable_manual (with masked secrets)
        vm = detail["variable_manual"]
        assert vm["summary"]["modified"] == 1
        assert vm["summary"]["added"] == 1
        assert "SuperSecretBankPwd#99" not in r_detail.text
        added_pwd = [c for c in vm["changes"]["added"] if c["key"] == "DB_PASSWORD"]
        assert len(added_pwd) == 1
        assert added_pwd[0]["new_value"] == "***MASKED***"

        # (2) change_content
        cc = detail["change_content"]
        assert cc["version_ref"] == "v3.0.0"
        assert "账务核心 v3.0.0" in cc["change_summary"]
        assert cc["qa_diff_verdict"] == "PASS"
        assert cc["qa_signed_by"] == f"qa_diff_qa_{suffix}"

        # (3) artifact_media
        am = detail["artifact_media"]
        assert am["container_image"]["image_digest"] == digest
        assert am["container_image"]["image_tag"] == "v3.0.0"
        assert len(am["package_media"]) == 1
        assert am["package_media"][0]["name"] == "acct-batch-upgrade-v3.0.0.tar.gz"
        assert am["package_media"][0]["sha256"] == "e5" * 32
