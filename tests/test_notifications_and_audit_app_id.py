"""站内通知（权限申请与流水线事件）与审计行的应用归属。"""
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import Application, AppPermission
from backend.models.models import User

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


def _create_app(client: TestClient, suffix: str) -> tuple[int, str]:
    code = f"ntf-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"通知测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], code


def _set_owner(app_id: int, user_id: int, username: str) -> None:
    db = SessionLocal()
    try:
        db.query(Application).filter(Application.id == app_id).update(
            {"owner_user_id": user_id, "owner_username": username}
        )
        db.commit()
    finally:
        db.close()


def _notifications(client: TestClient, headers: dict, category: str | None = None) -> list[dict]:
    url = "/api/v1/notifications" + (f"?category={category}" if category else "")
    resp = client.get(url, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


# ---- 权限申请通知 --------------------------------------------------------------------------------


def test_permission_request_notifies_reviewers_and_then_the_applicant():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, code = _create_app(client, suffix)
        owner_name = f"ntf_owner_{suffix}"
        owner_id = _create_user(owner_name)
        _set_owner(app_id, owner_id, owner_name)
        applicant_name = f"ntf_applicant_{suffix}"
        _create_user(applicant_name)

        applicant_headers = _login(client, applicant_name)
        submitted = client.post(
            "/api/v1/permissions/requests",
            headers=applicant_headers,
            json={"app_id": app_id, "role": "dev", "envs": ["dev"], "reason": "参与版本开发"},
        )
        assert submitted.status_code in (200, 201), submitted.text
        request_id = submitted.json()["id"]

        # The app owner (a reviewer) is told there is something to review...
        owner_notes = _notifications(client, _login(client, owner_name), "permission")
        assert len(owner_notes) == 1
        assert applicant_name in owner_notes[0]["title"]
        assert code in owner_notes[0]["title"]
        assert owner_notes[0]["link_path"] == "/governance?tab=approve"
        assert owner_notes[0]["is_read"] is False
        # ...and so is a global admin; the applicant is not notified of their own request.
        assert len(_notifications(client, _admin(client), "permission") or []) >= 1
        assert _notifications(client, applicant_headers, "permission") == []

        approved = client.post(
            f"/api/v1/permissions/requests/{request_id}/review",
            headers=_login(client, owner_name),
            json={"action": "approve", "comment": "同意"},
        )
        assert approved.status_code == 200, approved.text
        applicant_notes = _notifications(client, applicant_headers, "permission")
        assert len(applicant_notes) == 1
        assert "已通过" in applicant_notes[0]["title"]
        assert code in applicant_notes[0]["title"]
        assert applicant_notes[0]["link_path"] == "/dashboard?panel=permission-requests"

        # A rejection notifies the applicant too, with the reviewer's comment.
        second_name = f"ntf_applicant2_{suffix}"
        _create_user(second_name)
        second_headers = _login(client, second_name)
        second = client.post(
            "/api/v1/permissions/requests",
            headers=second_headers,
            json={"app_id": app_id, "role": "ops", "envs": ["prod"], "reason": "临时运维"},
        )
        rejected = client.post(
            f"/api/v1/permissions/requests/{second.json()['id']}/review",
            headers=_login(client, owner_name),
            json={"action": "reject", "comment": "生产权限需走变更单"},
        )
        assert rejected.status_code == 200, rejected.text
        rejected_notes = _notifications(client, second_headers, "permission")
        assert len(rejected_notes) == 1
        assert "已驳回" in rejected_notes[0]["title"]
        assert "生产权限需走变更单" in rejected_notes[0]["content"]


# ---- 流水线通知 ----------------------------------------------------------------------------------


def _wait_settled(client: TestClient, headers: dict, run_id: int) -> dict:
    deadline = time.monotonic() + 15
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(RUN_PATH.format(run_id), headers=headers).json()
        if detail.get("status") != "running":
            return detail
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not settle: {detail.get('status')}")


def test_pipeline_events_notify_the_right_people():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _code = _create_app(client, suffix)
        names = {"dev": f"ntf_dev_{suffix}", "qa": f"ntf_qa_{suffix}", "ops": f"ntf_ops_{suffix}"}
        for key, role, envs in (("dev", "dev", "dev,preprod"), ("qa", "qa", "preprod"), ("ops", "ops", "preprod,prod")):
            _grant(app_id, _create_user(names[key]), role, envs)
        resp = client.post(
            "/api/v1/variables",
            headers=_admin(client),
            json={"app_id": app_id, "var_type": "paas", "level": "common", "scope_type": "env", "scope_ref": "preprod", "key": "JVM_XMX", "value": "2g"},
        )
        assert resp.status_code == 201, resp.text
        pipeline_id = client.post(
            "/api/v1/pipelines",
            headers=_login(client, names["dev"]),
            json={"app_id": app_id, "name": f"通知-{suffix}", "template_key": "bank_paas_standard"},
        ).json()["id"]

        dev = _login(client, names["dev"])
        qa = _login(client, names["qa"])
        ops = _login(client, names["ops"])
        run_id = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev,
            json={"version_ref": "v2.0.0", "change_summary": "通知测试", "change_doc": "JVM_XMX=2g"},
        ).json()["id"]
        link = f"/dev-release?tab=pipeline&run={run_id}"

        assert _wait_settled(client, dev, run_id)["status"] == "waiting_qa"
        qa_notes = _notifications(client, qa, "pipeline")
        assert len(qa_notes) == 1
        assert qa_notes[0]["link_path"] == link
        assert "签核" in qa_notes[0]["title"]
        assert _notifications(client, ops, "pipeline") == []
        assert _notifications(client, dev, "pipeline") == []

        signed = client.post(f"{RUN_PATH.format(run_id)}/qa-signoff", headers=qa, json={"comment": "通过"})
        assert signed.status_code == 200, signed.text
        assert _wait_settled(client, dev, run_id)["status"] == "waiting_approval"
        ops_notes = _notifications(client, ops, "pipeline")
        assert len(ops_notes) == 1
        assert "审批" in ops_notes[0]["title"]
        assert ops_notes[0]["link_path"] == link
        # The qa signer is not a valid approver, so is not asked to approve.
        assert len(_notifications(client, qa, "pipeline")) == 1

        approved = client.post(f"{RUN_PATH.format(run_id)}/ops-approve", headers=ops, json={"comment": "通过"})
        assert approved.status_code == 200, approved.text
        assert _wait_settled(client, dev, run_id)["status"] == "succeeded"
        dev_notes = _notifications(client, dev, "pipeline")
        assert len(dev_notes) == 1
        assert "完成" in dev_notes[0]["title"]
        assert dev_notes[0]["link_path"] == link

        # A run that fails (audit BLOCK here) tells the submitter.
        failed_run = client.post(
            f"/api/v1/pipelines/{pipeline_id}/runs",
            headers=dev,
            json={"version_ref": "v2.0.1", "change_summary": "失败测试", "change_doc": "JVM_XMX=4g"},
        ).json()["id"]
        assert _wait_settled(client, dev, failed_run)["status"] == "failed"
        dev_notes = _notifications(client, dev, "pipeline")
        assert len(dev_notes) == 2
        failure = next(note for note in dev_notes if failed_run.__str__() in note["link_path"])
        assert "失败" in failure["title"]


# ---- 审计行的应用归属 ----------------------------------------------------------------------------


def test_audit_rows_carry_app_id_and_audit_logs_can_filter_by_it():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, code = _create_app(client, suffix)
        other_app_id, other_code = _create_app(client, suffix + "z")
        admin = _admin(client)

        for app_id_x, code_x, tag in ((app_id, code, "first"), (other_app_id, other_code, "second")):
            resp = client.post(
                "/api/v1/registries/images",
                headers=admin,
                json={
                    "app_id": app_id_x,
                    "env": "dev",
                    "image_name": f"{code_x}-{tag}",
                    "image_tag": "v1.0.0",
                    "image_digest": "sha256:" + ("ef" * 32),
                },
            )
            assert resp.status_code == 201, resp.text

        for app_id_x, _code_x in ((app_id, code), (other_app_id, other_code)):
            filtered = client.get(f"/api/v1/audit/logs?app_id={app_id_x}&module=REGISTRY", headers=admin)
            assert filtered.status_code == 200, filtered.text
            rows = filtered.json()
            assert rows, rows
            assert {row["app_id"] for row in rows} == {app_id_x}
            assert any(row["action"] == "register_dev_image" for row in rows)

        unfiltered = client.get("/api/v1/audit/logs?module=REGISTRY", headers=admin).json()
        assert all("app_id" in row for row in unfiltered)
        scoped = {row["app_id"] for row in unfiltered}
        assert {app_id, other_app_id}.issubset(scoped)
