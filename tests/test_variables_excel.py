from io import BytesIO
import uuid

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from backend.core.crypto import decrypt_text
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import AuditLog, ServerAsset, User


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _create_user(username: str, password: str = "Pass1234!", role: str = "viewer") -> int:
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


def _create_server(hostname: str, ip: str) -> int:
    db = SessionLocal()
    try:
        srv = db.query(ServerAsset).filter(ServerAsset.hostname == hostname).first()
        if srv is None:
            srv = ServerAsset(
                hostname=hostname,
                ip=ip,
                port=22,
                auth_type="simulated",
                group_name="核心业务集群",
                status="online",
            )
            db.add(srv)
            db.commit()
            db.refresh(srv)
        return srv.id
    finally:
        db.close()


def _create_app(client: TestClient, admin_headers: dict, suffix: str, server_ids: list[int] | None = None) -> int:
    servers = [{"server_id": sid, "env": "prod", "role_label": "app"} for sid in (server_ids or [])]
    resp = client.post(
        "/api/v1/apps",
        headers=admin_headers,
        json={
            "code": f"var-app-{suffix}",
            "name": f"变量测试应用-{suffix}",
            "department": "核心银行部",
            "tier": "tier1",
            "servers": servers,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _build_xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "variables"
    ws.append(["key", "value", "var_type", "level", "target_node_id", "paas_group", "is_secret", "description"])
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_variable_hierarchy_and_override_priority():
    from backend.services.variable_service import (
        build_variable_change_manual,
        resolve_effective_variables,
    )

    suffix = uuid.uuid4().hex[:6]
    node1_id = _create_server(f"var-node-{suffix}-1", "10.90.1.11")
    node2_id = _create_server(f"var-node-{suffix}-2", "10.90.1.12")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix, [node1_id, node2_id])

        # 1. 环境-公共级 (lowest priority)
        r1 = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "JAVA_OPTS",
                "value": "-Xmx2g",
                "paas_group": "jvm",
                "change_reason": "初始化基线",
            },
        )
        assert r1.status_code == 201, r1.text

        # Dynamic variable at env-common
        r_dyn = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "dynamic",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "RELEASE_TAG",
                "value": "rel-{{DEPLOY_DATE}}-{{BUILD_ID}}-{{GIT_COMMIT}}",
                "change_reason": "初始化动态标签",
            },
        )
        assert r_dyn.status_code == 201, r_dyn.text

        # Secret variable at env-common
        r_sec = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "non_paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "DB_PASSWORD",
                "value": "OldSecret#1",
                "is_secret": True,
                "change_reason": "初始化密钥",
            },
        )
        assert r_sec.status_code == 201, r_sec.text

        # 2. 环境-节点级 (overrides env-common for node1)
        r2 = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "node",
                "target_node_id": node1_id,
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "JAVA_OPTS",
                "value": "-Xmx4g",
                "paas_group": "jvm",
                "change_reason": "大内存节点调优",
            },
        )
        assert r2.status_code == 201, r2.text

        # Check effective without version_ref: node1 -> env_node (-Xmx4g), node2 -> env_common (-Xmx2g)
        eff_n1 = client.get(
            "/api/v1/variables/effective",
            headers=admin_headers,
            params={"app_id": app_id, "env": "prod", "node_id": node1_id},
        )
        assert eff_n1.status_code == 200, eff_n1.text
        n1_map = {item["key"]: item for item in eff_n1.json()}
        assert n1_map["JAVA_OPTS"]["value"] == "-Xmx4g"
        assert n1_map["JAVA_OPTS"]["source_layer"] == "env_node"
        assert n1_map["JAVA_OPTS"]["overridden"] is True

        eff_n2 = client.get(
            "/api/v1/variables/effective",
            headers=admin_headers,
            params={"app_id": app_id, "env": "prod", "node_id": node2_id},
        )
        assert eff_n2.status_code == 200, eff_n2.text
        n2_map = {item["key"]: item for item in eff_n2.json()}
        assert n2_map["JAVA_OPTS"]["value"] == "-Xmx2g"
        assert n2_map["JAVA_OPTS"]["source_layer"] == "env_common"
        assert n2_map["JAVA_OPTS"]["overridden"] is False

        # 3. 版本-公共级 (overrides env-node AND env-common!)
        r3 = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v2.1.0",
                "key": "JAVA_OPTS",
                "value": "-Xmx6g",
                "paas_group": "jvm",
            },
        )
        assert r3.status_code == 201, r3.text

        # Also update secret at version-common & add a new version variable for manual test
        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "non_paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v2.1.0",
                "key": "DB_PASSWORD",
                "value": "NewSecret#2",
                "is_secret": True,
            },
        ).status_code == 201

        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v2.1.0",
                "key": "FEATURE_FLAG_X",
                "value": "enabled",
                "paas_group": "feature",
            },
        ).status_code == 201

        # Verify version-common > env-node on node1
        eff_v_n1 = client.get(
            "/api/v1/variables/effective",
            headers=admin_headers,
            params={
                "app_id": app_id,
                "env": "prod",
                "version_ref": "v2.1.0",
                "node_id": node1_id,
                "build_id": "B2026",
                "git_commit": "abc1234",
                "deploy_date": "20261215",
            },
        )
        assert eff_v_n1.status_code == 200, eff_v_n1.text
        vn1_map = {item["key"]: item for item in eff_v_n1.json()}
        assert vn1_map["JAVA_OPTS"]["value"] == "-Xmx6g"
        assert vn1_map["JAVA_OPTS"]["source_layer"] == "version_common"
        assert vn1_map["RELEASE_TAG"]["value"] == "rel-20261215-B2026-abc1234"
        assert vn1_map["DB_PASSWORD"]["value"] == "***MASKED***"

        # 4. 版本-节点级 (highest priority: overrides version-common)
        r4 = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "node",
                "target_node_id": node1_id,
                "scope_type": "version",
                "scope_ref": "v2.1.0",
                "key": "JAVA_OPTS",
                "value": "-Xmx8g",
                "paas_group": "jvm",
            },
        )
        assert r4.status_code == 201, r4.text

        # Direct service call verification (consumed by Task 4/5)
        db = SessionLocal()
        try:
            resolved = resolve_effective_variables(
                db,
                app_id=app_id,
                env="prod",
                version_ref="v2.1.0",
                node_id=node1_id,
                context={"DEPLOY_DATE": "20261215", "BUILD_ID": "B99", "IMAGE_DIGEST": "sha256:deadbeef", "GIT_COMMIT": "f00ba7"},
            )
            rmap = {item["key"]: item for item in resolved}
            assert rmap["JAVA_OPTS"]["value"] == "-Xmx8g"
            assert rmap["JAVA_OPTS"]["source_layer"] == "version_node"
            assert rmap["JAVA_OPTS"]["overridden"] is True
            assert rmap["RELEASE_TAG"]["value"] == "rel-20261215-B99-f00ba7"

            manual = build_variable_change_manual(db, app_id=app_id, env="prod", version_ref="v2.1.0")
            assert manual["summary"]["added"] >= 1
            assert manual["summary"]["modified"] >= 2
            # Secret values in change manual MUST be masked
            db_pwd_entries = [
                item for item in manual["changes"]["modified"] if item["key"] == "DB_PASSWORD"
            ]
            assert len(db_pwd_entries) == 1
            assert db_pwd_entries[0]["old_value"] == "***MASKED***"
            assert db_pwd_entries[0]["new_value"] == "***MASKED***"
            assert "paas" in manual["by_var_type"]
            assert "non_paas" in manual["by_var_type"]
            assert "common" in manual["by_level"]
            assert "node" in manual["by_level"]
        finally:
            db.close()


def test_excel_export_masks_secrets_and_reimport_preserves_secret():
    from backend.models.bank_platform import AppVariable, VariableImportLog

    suffix = uuid.uuid4().hex[:6]
    real_secret = f"BankProdSecret#{suffix}!"

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        # Download template works
        tpl_resp = client.get("/api/v1/variables/excel/template", headers=admin_headers)
        assert tpl_resp.status_code == 200, tpl_resp.text
        tpl_wb = load_workbook(BytesIO(tpl_resp.content))
        assert "variables" in tpl_wb.sheetnames

        # Create 1 secret + 1 normal variable in dev
        r_sec = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "non_paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "dev",
                "key": "CORE_API_SECRET",
                "value": real_secret,
                "is_secret": True,
                "description": "核心接口密钥",
            },
        )
        assert r_sec.status_code == 201, r_sec.text
        sec_id = r_sec.json()["id"]
        assert r_sec.json()["value"] == "***MASKED***"

        r_norm = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "dev",
                "key": "APP_PORT",
                "value": "8080",
                "is_secret": False,
                "paas_group": "service",
            },
        )
        assert r_norm.status_code == 201, r_norm.text

        # Export to Excel
        exp_resp = client.get(
            "/api/v1/variables/excel/export",
            headers=admin_headers,
            params={"app_id": app_id, "scope_type": "env", "scope_ref": "dev"},
        )
        assert exp_resp.status_code == 200, exp_resp.text
        wb = load_workbook(BytesIO(exp_resp.content))
        ws = wb.active
        exported_rows = list(ws.iter_rows(min_row=2, values_only=True))
        row_by_key = {row[0]: row for row in exported_rows if row and row[0]}
        assert row_by_key["CORE_API_SECRET"][1] == "***MASKED***"
        assert row_by_key["APP_PORT"][1] == "8080"

        # Re-import the exact exported Excel without modifying ***MASKED***
        prev_resp = client.post(
            "/api/v1/variables/excel/import/preview",
            headers=admin_headers,
            data={"app_id": str(app_id), "scope_type": "env", "scope_ref": "dev"},
            files={
                "file": (
                    "export.xlsx",
                    exp_resp.content,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert prev_resp.status_code == 200, prev_resp.text
        preview = prev_resp.json()
        assert preview["preview_token"]
        rows_map = {row["key"]: row for row in preview["rows"]}
        assert rows_map["CORE_API_SECRET"]["action"] == "skip"
        assert rows_map["APP_PORT"]["action"] == "skip"

        # Commit preview
        commit_resp = client.post(
            "/api/v1/variables/excel/import/commit",
            headers=admin_headers,
            json={"preview_token": preview["preview_token"], "change_reason": "重新导入核验"},
        )
        assert commit_resp.status_code == 200, commit_resp.text

        # Verify in DB that the encrypted real secret was NEVER overwritten by "***MASKED***"
        db = SessionLocal()
        try:
            var_row = db.query(AppVariable).filter(AppVariable.id == sec_id).first()
            assert var_row is not None
            assert var_row.value_enc != "***MASKED***"
            assert var_row.value_enc != real_secret  # stored encrypted at rest
            assert decrypt_text(var_row.value_enc) == real_secret

            log_row = (
                db.query(VariableImportLog)
                .filter(VariableImportLog.app_id == app_id)
                .order_by(VariableImportLog.id.desc())
                .first()
            )
            assert log_row is not None
            assert log_row.skipped_count == 2
        finally:
            db.close()


def test_excel_import_preview_reports_invalid_rows_and_diffs():
    suffix = uuid.uuid4().hex[:6]

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        # Seed two existing vars in dev
        for key, val in [("EXISTING_UPDATE", "old_val"), ("EXISTING_SKIP", "same_val")]:
            resp = client.post(
                "/api/v1/variables",
                headers=admin_headers,
                json={
                    "app_id": app_id,
                    "var_type": "paas",
                    "level": "common",
                    "scope_type": "env",
                    "scope_ref": "dev",
                    "key": key,
                    "value": val,
                },
            )
            assert resp.status_code == 201, resp.text

        # Build Excel with add + update + skip + invalid error row
        xlsx_bytes = _build_xlsx(
            [
                ["NEW_KEY", "new_val", "paas", "common", None, "cfg", False, "新增配置"],
                ["EXISTING_UPDATE", "new_val_2", "paas", "common", None, "", False, "修改配置"],
                ["EXISTING_SKIP", "same_val", "paas", "common", None, "", False, ""],
                ["BAD_VAR", "oops", "unknown_type", "common", None, "", False, "非法类型"],
            ]
        )

        prev_resp = client.post(
            "/api/v1/variables/excel/import/preview",
            headers=admin_headers,
            data={"app_id": str(app_id), "scope_type": "env", "scope_ref": "dev"},
            files={
                "file": (
                    "mixed.xlsx",
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert prev_resp.status_code == 200, prev_resp.text
        data = prev_resp.json()
        assert data["summary"]["add"] == 1
        assert data["summary"]["update"] == 1
        assert data["summary"]["skip"] == 1
        assert data["summary"]["error"] == 1

        by_key = {row["key"]: row for row in data["rows"]}
        assert by_key["NEW_KEY"]["action"] == "add"
        assert by_key["NEW_KEY"]["row_num"] == 2
        assert by_key["NEW_KEY"]["new_value"] == "new_val"

        assert by_key["EXISTING_UPDATE"]["action"] == "update"
        assert by_key["EXISTING_UPDATE"]["old_value"] == "old_val"
        assert by_key["EXISTING_UPDATE"]["new_value"] == "new_val_2"

        assert by_key["EXISTING_SKIP"]["action"] == "skip"

        assert by_key["BAD_VAR"]["action"] == "error"
        assert by_key["BAD_VAR"]["error"]

        # Committing preview with errors fails by default
        bad_commit = client.post(
            "/api/v1/variables/excel/import/commit",
            headers=admin_headers,
            json={"preview_token": data["preview_token"]},
        )
        assert bad_commit.status_code == 400, bad_commit.text

        # Now upload a clean Excel and commit successfully
        clean_xlsx = _build_xlsx(
            [
                ["NEW_KEY", "new_val", "paas", "common", None, "cfg", False, "新增配置"],
                ["EXISTING_UPDATE", "new_val_2", "paas", "common", None, "", False, "修改配置"],
            ]
        )
        clean_prev = client.post(
            "/api/v1/variables/excel/import/preview",
            headers=admin_headers,
            data={"app_id": str(app_id), "scope_type": "env", "scope_ref": "dev"},
            files={
                "file": (
                    "clean.xlsx",
                    clean_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert clean_prev.status_code == 200, clean_prev.text
        token = clean_prev.json()["preview_token"]

        ok_commit = client.post(
            "/api/v1/variables/excel/import/commit",
            headers=admin_headers,
            json={"preview_token": token},
        )
        assert ok_commit.status_code == 200, ok_commit.text
        assert ok_commit.json()["added_count"] == 1
        assert ok_commit.json()["updated_count"] == 1

        # Verify variables updated via GET /api/v1/variables
        list_resp = client.get(
            "/api/v1/variables",
            headers=admin_headers,
            params={"app_id": app_id, "scope_type": "env", "scope_ref": "dev"},
        )
        assert list_resp.status_code == 200, list_resp.text
        vmap = {item["key"]: item["value"] for item in list_resp.json()}
        assert vmap["NEW_KEY"] == "new_val"
        assert vmap["EXISTING_UPDATE"] == "new_val_2"


def test_dev_cannot_directly_edit_prod_env_variable():
    suffix = uuid.uuid4().hex[:6]
    dev_username = f"dev_var_{suffix}"
    ops_username = f"ops_var_{suffix}"
    dev_uid = _create_user(dev_username, "Pass1234!", role="operator")
    ops_uid = _create_user(ops_username, "Pass1234!", role="operator")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)

        # Grant dev role across all envs, and ops role on prod
        _grant_app_perm(app_id, dev_uid, role="dev", envs="dev,preprod,prod")
        _grant_app_perm(app_id, ops_uid, role="ops", envs="prod")

        dev_headers = _login(client, dev_username, "Pass1234!")
        ops_headers = _login(client, ops_username, "Pass1234!")

        # Dev CAN write env=dev and scope_type=version
        ok_dev = client.post(
            "/api/v1/variables",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "dev",
                "key": "DEV_ONLY_KEY",
                "value": "ok",
            },
        )
        assert ok_dev.status_code == 201, ok_dev.text

        ok_ver = client.post(
            "/api/v1/variables",
            headers=dev_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v3.0.0",
                "key": "VER_KEY",
                "value": "v3",
            },
        )
        assert ok_ver.status_code == 201, ok_ver.text

        # Dev CANNOT directly create/edit env=prod or env=preprod -> 403
        for forbidden_env in ("prod", "preprod"):
            denied = client.post(
                "/api/v1/variables",
                headers=dev_headers,
                json={
                    "app_id": app_id,
                    "var_type": "paas",
                    "level": "common",
                    "scope_type": "env",
                    "scope_ref": forbidden_env,
                    "key": "FORBIDDEN_KEY",
                    "value": "nope",
                    "change_reason": "尝试越权",
                },
            )
            assert denied.status_code == 403, f"Expected 403 for dev editing {forbidden_env}, got {denied.status_code}: {denied.text}"

        # Ops editing env=prod WITHOUT change_reason -> 400
        ops_no_reason = client.post(
            "/api/v1/variables",
            headers=ops_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "PROD_TIMEOUT",
                "value": "30s",
            },
        )
        assert ops_no_reason.status_code == 400, ops_no_reason.text

        # Ops editing env=prod WITH change_reason -> 201 + AuditLog recorded
        ops_ok = client.post(
            "/api/v1/variables",
            headers=ops_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "PROD_TIMEOUT",
                "value": "30s",
                "change_reason": "生产超时阈值应急调优 CHG-2026-001",
            },
        )
        assert ops_ok.status_code == 201, ops_ok.text
        prod_var_id = ops_ok.json()["id"]

        # Dev also cannot PUT or DELETE that prod variable -> 403
        assert client.put(
            f"/api/v1/variables/{prod_var_id}",
            headers=dev_headers,
            json={"value": "99s", "change_reason": "越权修改"},
        ).status_code == 403
        assert client.delete(
            f"/api/v1/variables/{prod_var_id}",
            headers=dev_headers,
            params={"change_reason": "越权删除"},
        ).status_code == 403

        # Verify AuditLog recorded ops prod change
        db = SessionLocal()
        try:
            audit_row = (
                db.query(AuditLog)
                .filter(
                    AuditLog.module == "VARIABLE",
                    AuditLog.username == ops_username,
                )
                .order_by(AuditLog.id.desc())
                .first()
            )
            assert audit_row is not None
            assert "CHG-2026-001" in (audit_row.detail or "")
        finally:
            db.close()


def test_dev_only_user_cannot_read_prod_variables_via_list_or_uppercase_scope():
    suffix = uuid.uuid4().hex[:6]
    dev_username = f"dev_only_{suffix}"
    dev_uid = _create_user(dev_username, "Pass1234!", role="operator")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix)
        _grant_app_perm(app_id, dev_uid, role="dev", envs="dev")

        # Seed dev, prod, and version variables as admin
        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "dev",
                "key": "DEV_VISIBLE_KEY",
                "value": "dev-val",
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "prod",
                "key": "PROD_CONFIDENTIAL_KEY",
                "value": "prod-val",
                "change_reason": "init prod",
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v1.0.0",
                "key": "VER_VISIBLE_KEY",
                "value": "ver-val",
            },
        ).status_code == 201

        dev_headers = _login(client, dev_username, "Pass1234!")

        # Uppercase scope_type=ENV with scope_ref=prod MUST be denied (403)
        upper_resp = client.get(
            "/api/v1/variables",
            headers=dev_headers,
            params={"app_id": app_id, "scope_type": "ENV", "scope_ref": "prod"},
        )
        assert upper_resp.status_code == 403, upper_resp.text

        # Omitting scope_type/scope_ref MUST filter out unauthorized prod env rows
        all_resp = client.get(
            "/api/v1/variables",
            headers=dev_headers,
            params={"app_id": app_id},
        )
        assert all_resp.status_code == 200, all_resp.text
        keys = {item["key"] for item in all_resp.json()}
        assert "DEV_VISIBLE_KEY" in keys
        assert "VER_VISIBLE_KEY" in keys
        assert "PROD_CONFIDENTIAL_KEY" not in keys

        # scope_type=env without scope_ref MUST also filter out prod
        env_only_resp = client.get(
            "/api/v1/variables",
            headers=dev_headers,
            params={"app_id": app_id, "scope_type": "env"},
        )
        assert env_only_resp.status_code == 200, env_only_resp.text
        env_keys = {item["key"] for item in env_only_resp.json()}
        assert "DEV_VISIBLE_KEY" in env_keys
        assert "PROD_CONFIDENTIAL_KEY" not in env_keys


def test_cannot_exfiltrate_secret_by_flipping_is_secret_false():
    from backend.services.variable_service import resolve_effective_variables

    suffix = uuid.uuid4().hex[:6]
    real_secret = f"TopSecretBankKey#{suffix}"
    node_id = _create_server(f"float-node-{suffix}", "10.90.2.11")

    with TestClient(app) as client:
        admin_headers = _login(client, "admin", "admin123")
        app_id = _create_app(client, admin_headers, suffix, [node_id])

        # Create a secret variable
        r_sec = client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "non_paas",
                "level": "common",
                "scope_type": "env",
                "scope_ref": "dev",
                "key": "VAULT_SECRET",
                "value": real_secret,
                "is_secret": True,
            },
        )
        assert r_sec.status_code == 201, r_sec.text
        var_id = r_sec.json()["id"]

        # 1. PUT flipping is_secret=False with value=None -> 400
        bad_put_none = client.put(
            f"/api/v1/variables/{var_id}",
            headers=admin_headers,
            json={"is_secret": False},
        )
        assert bad_put_none.status_code == 400, bad_put_none.text

        # 2. PUT flipping is_secret=False with value="***MASKED***" -> 400
        bad_put_masked = client.put(
            f"/api/v1/variables/{var_id}",
            headers=admin_headers,
            json={"is_secret": False, "value": "***MASKED***"},
        )
        assert bad_put_masked.status_code == 400, bad_put_masked.text

        # 3. Excel preview flipping is_secret=False with "***MASKED***" -> action == "error"
        xlsx_bytes = _build_xlsx(
            [
                ["VAULT_SECRET", "***MASKED***", "non_paas", "common", None, "", False, "尝试降级"],
                ["FLOAT_NODE_VAR", "val", "paas", "node", float(node_id), "", False, "浮点节点ID"],
            ]
        )
        prev_resp = client.post(
            "/api/v1/variables/excel/import/preview",
            headers=admin_headers,
            data={"app_id": str(app_id), "scope_type": "env", "scope_ref": "dev"},
            files={
                "file": (
                    "downgrade.xlsx",
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert prev_resp.status_code == 200, prev_resp.text
        rows_map = {row["key"]: row for row in prev_resp.json()["rows"]}
        assert rows_map["VAULT_SECRET"]["action"] == "error"
        assert rows_map["VAULT_SECRET"]["error"]
        # Float-valued integer cell (e.g. 12.0) parses cleanly as node_id
        assert rows_map["FLOAT_NODE_VAR"]["action"] == "add"
        assert rows_map["FLOAT_NODE_VAR"]["target_node_id"] == node_id

        # 4. PUT flipping is_secret=False WITH explicit new plaintext value succeeds
        ok_put = client.put(
            f"/api/v1/variables/{var_id}",
            headers=admin_headers,
            json={"is_secret": False, "value": "public-replacement"},
        )
        assert ok_put.status_code == 200, ok_put.text
        assert ok_put.json()["is_secret"] is False
        assert ok_put.json()["value"] == "public-replacement"

        # 5. DELETE_SENTINEL in version scope omits key from resolve_effective_variables
        assert client.post(
            "/api/v1/variables",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "var_type": "non_paas",
                "level": "common",
                "scope_type": "version",
                "scope_ref": "v-del",
                "key": "VAULT_SECRET",
                "value": "__DELETE__",
            },
        ).status_code == 201
        db = SessionLocal()
        try:
            eff = resolve_effective_variables(db, app_id=app_id, env="dev", version_ref="v-del")
            assert all(item["key"] != "VAULT_SECRET" for item in eff)
        finally:
            db.close()
