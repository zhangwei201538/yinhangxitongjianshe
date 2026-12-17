"""发布门禁与职责分离加固。

审查发现的绕过路径（行号基于 56efbf2）：
- `POST /registries/promote` 到 prod 与 `POST /registries/bundles/freeze` 没有职责分离检查，
  一个人（多角色用户或 admin）可独自签核并晋级生产。
- QA 签核时可用 `change_doc` 替换已被比对的变更文档。
- 删除流水线会级联删除运行历史。
- 回滚没有状态前置条件，理由不必填。
"""
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import AuditLog, ServerAsset, User

PASSWORD = "Pass1234!"


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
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
                app_id=app_id,
                user_id=user_id,
                role=role,
                envs=envs,
                granted_by="admin",
                is_active=True,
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
        {"server_id": _create_server(f"gate-pre-{suffix}", "10.77.10.1"), "env": "preprod", "role_label": "app"},
        {"server_id": _create_server(f"gate-prod-{suffix}", "10.77.20.1"), "env": "prod", "role_label": "app"},
    ]
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": f"gate-{suffix}",
            "name": f"门禁测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/gate-{suffix}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/gate-{suffix}",
            "prod_registry": f"sim://prod-harbor.bank.local/gate-{suffix}",
            "servers": servers,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _register_preprod_image(client: TestClient, headers: dict, app_id: int, suffix: str) -> int:
    """Register a dev image and promote it to preprod through the standalone endpoints."""
    dev = client.post(
        "/api/v1/registries/images",
        headers=headers,
        json={
            "app_id": app_id,
            "image_name": f"gate/{suffix}",
            "image_tag": "v1.0.0",
            "image_digest": "sha256:" + "a" * 64,
        },
    )
    assert dev.status_code == 201, dev.text
    pre = client.post(
        "/api/v1/registries/promote",
        headers=headers,
        json={"app_id": app_id, "source_image_id": dev.json()["id"], "target_env": "preprod"},
    )
    assert pre.status_code == 201, pre.text
    return pre.json()["target_image_id"]


def _latest_audit(action: str, module: str) -> AuditLog:
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog)
            .filter(AuditLog.module == module, AuditLog.action == action)
            .order_by(AuditLog.id.desc())
            .first()
        )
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


def _run_to_waiting_approval(client: TestClient, app_id: int, suffix: str) -> tuple[int, int, dict, dict]:
    """Create the standard pipeline, trigger it as dev and sign off as qa.

    Returns (pipeline_id, run_id, ops_headers, qa_headers).
    """
    _seed_variable(client, app_id, "JVM_XMX", "2g")
    dev_id = _create_user(f"gate_dev_{suffix}")
    qa_id = _create_user(f"gate_qa_{suffix}")
    ops_id = _create_user(f"gate_ops_{suffix}")
    _grant(app_id, dev_id, "dev", "dev,preprod")
    _grant(app_id, qa_id, "qa", "preprod")
    _grant(app_id, ops_id, "ops", "preprod,prod")

    pipeline = client.post(
        "/api/v1/pipelines",
        headers=_admin(client),
        json={"app_id": app_id, "name": f"门禁流水线 {suffix}", "template_key": "bank_paas_standard"},
    )
    assert pipeline.status_code == 201, pipeline.text
    pipeline_id = pipeline.json()["id"]

    dev_headers = _login(client, f"gate_dev_{suffix}")
    run = client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=dev_headers,
        json={"version_ref": "v1.0.0", "change_summary": "门禁测试", "change_doc": "JVM_XMX=2g"},
    )
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"

    qa_headers = _login(client, f"gate_qa_{suffix}")
    signed = client.post(
        f"/api/v1/pipelines/runs/{run_id}/qa-signoff", headers=qa_headers, json={"comment": "通过"}
    )
    assert signed.status_code == 200, signed.text
    assert _settled(client, dev_headers, run_id)["status"] == "waiting_approval"

    ops_headers = _login(client, f"gate_ops_{suffix}")
    return pipeline_id, run_id, ops_headers, qa_headers


def test_standalone_prod_promotion_is_rejected_even_for_admin():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        admin_headers = _admin(client)
        preprod_image_id = _register_preprod_image(client, admin_headers, app_id, suffix)

        resp = client.post(
            "/api/v1/registries/promote",
            headers=admin_headers,
            json={
                "app_id": app_id,
                "source_image_id": preprod_image_id,
                "target_env": "prod",
            },
        )
        assert resp.status_code == 403, resp.text
        assert "流水线" in resp.json()["detail"]

        audit_row = _latest_audit("promote_denied", module="REGISTRY")
        assert audit_row is not None
        assert audit_row.status == "failed"


def test_standalone_bundle_freeze_requires_document_and_blocks_on_diff():
    suffix = uuid.uuid4().hex[:6]
    qa_name = f"gate_qafreeze_{suffix}"
    qa_id = _create_user(qa_name)
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _grant(app_id, qa_id, "qa", "preprod")
        qa_headers = _login(client, qa_name)
        preprod_image_id = _register_preprod_image(client, _admin(client), app_id, suffix)

        no_doc = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v1.0.0",
                "image_record_id": preprod_image_id,
                "change_summary": "冻结测试",
                "change_doc": "",
            },
        )
        assert no_doc.status_code == 400, no_doc.text

        # The document declares a variable the platform does not have: BLOCK, so no freeze.
        blocked = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v9.9.9",
                "image_record_id": preprod_image_id,
                "change_doc": "NOT_IN_PLATFORM=1",
            },
        )
        assert blocked.status_code == 400, blocked.text


def test_qa_signoff_cannot_replace_an_existing_change_doc():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_id = _create_user(f"gate_dev2_{suffix}")
        qa_id = _create_user(f"gate_qa2_{suffix}")
        _grant(app_id, dev_id, "dev", "dev,preprod")
        _grant(app_id, qa_id, "qa", "preprod")

        pipeline = client.post(
            "/api/v1/pipelines",
            headers=_admin(client),
            json={"app_id": app_id, "name": f"文档覆盖测试 {suffix}", "template_key": "bank_paas_standard"},
        )
        pipeline_id = pipeline.json()["id"]
        dev_headers = _login(client, f"gate_dev2_{suffix}")
        run = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev_headers,
            json={"version_ref": "v1.0.0", "change_summary": "s", "change_doc": "JVM_XMX=2g"},
        )
        run_id = run.json()["id"]
        assert _settled(client, dev_headers, run_id)["status"] == "waiting_qa"

        # The run already carries a document, so a replacement at sign-off time is refused...
        replaced = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff",
            headers=_login(client, f"gate_qa2_{suffix}"),
            json={"comment": "尝试换文档", "change_doc": "JVM_XMX=9g"},
        )
        assert replaced.status_code == 400, replaced.text
        detail = client.get(f"/api/v1/pipelines/runs/{run_id}", headers=_admin(client)).json()
        assert detail["status"] == "waiting_qa"
        assert detail["bundle_id"] is None

        # ...while signing off without the field succeeds and freezes the original document.
        signed = client.post(
            f"/api/v1/pipelines/runs/{run_id}/qa-signoff",
            headers=_login(client, f"gate_qa2_{suffix}"),
            json={"comment": "按原文档签核"},
        )
        assert signed.status_code == 200, signed.text
        bundle = signed.json()["release_bundle"]
        assert "JVM_XMX=2g" in bundle["change_content"]["change_doc"]


def test_pipeline_with_runs_cannot_be_deleted():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        pipeline_id, run_id, ops_headers, _ = _run_to_waiting_approval(client, app_id, suffix)

        admin_headers = _admin(client)
        denied = client.delete(f"/api/v1/pipelines/{pipeline_id}", headers=admin_headers)
        assert denied.status_code == 409, denied.text

        still_there = client.get(f"/api/v1/pipelines/runs/{run_id}", headers=admin_headers)
        assert still_there.status_code == 200
        assert still_there.json()["id"] == run_id


def test_rollback_requires_finished_run_and_reason():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id = _create_app(client, suffix)
        pipeline_id, run_id, ops_headers, dev_headers = _run_to_waiting_approval(client, app_id, suffix)

        # Still waiting for approval: not a finished run, so rollback is refused.
        too_early = client.post(
            f"/api/v1/pipelines/runs/{run_id}/rollback", headers=ops_headers, json={"reason": "太早"}
        )
        assert too_early.status_code == 409, too_early.text

        approved = client.post(
            f"/api/v1/pipelines/runs/{run_id}/ops-approve", headers=ops_headers, json={"comment": "通过"}
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "running"
        assert _settled(client, dev_headers, run_id)["status"] == "succeeded"

        no_reason = client.post(f"/api/v1/pipelines/runs/{run_id}/rollback", headers=ops_headers, json={"reason": "  "})
        assert no_reason.status_code == 400, no_reason.text

        rolled = client.post(
            f"/api/v1/pipelines/runs/{run_id}/rollback", headers=ops_headers, json={"reason": "演练回滚"}
        )
        assert rolled.status_code == 200, rolled.text
        assert rolled.json()["status"] == "rolled_back"
