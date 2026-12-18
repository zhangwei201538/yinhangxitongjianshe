"""流水线后台异步执行与重启恢复。

审查发现（行号基于 56efbf2）：运行在 HTTP 请求内同步执行（`visual_pipeline_service.py` 的
`_advance_pipeline_steps`），步骤日志只能等整次运行结束才看得到、也无法取消；服务重启后
`running` 的运行会永远挂着。
"""
import threading
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission, PipelineRun, PipelineStepRun
from backend.models.models import AuditLog, User
from backend.services import visual_pipeline_service as pipeline_service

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


def _create_app(client: TestClient, suffix: str) -> int:
    code = f"async-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"异步执行测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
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


def _ready_pipeline(client: TestClient, suffix: str) -> tuple[int, int, str, str, str]:
    """Application with one variable, the three roles, and a standard pipeline."""
    app_id = _create_app(client, suffix)
    _seed_variable(client, app_id, "JVM_XMX", "2g")
    names = (f"async_dev_{suffix}", f"async_qa_{suffix}", f"async_ops_{suffix}")
    for name, role, envs in zip(names, ("dev", "qa", "ops"), ("dev,preprod", "preprod", "preprod,prod"), strict=False):
        _grant(app_id, _create_user(name), role, envs)
    resp = client.post(
        "/api/v1/pipelines",
        headers=_login(client, names[0]),
        json={
            "app_id": app_id,
            "name": f"异步-{suffix}",
            "template_key": "bank_paas_standard",
            "execution_mode": "simulation",
        },
    )
    assert resp.status_code == 201, resp.text
    return app_id, resp.json()["id"], *names


def _trigger(client: TestClient, headers: dict, pipeline_id: int, doc: str = "JVM_XMX=2g", version: str = "v1.0.0"):
    return client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=headers,
        json={"version_ref": version, "change_summary": "异步测试", "change_doc": doc},
    )


def _wait_settled(client: TestClient, headers: dict, run_id: int, timeout: float = 15.0) -> dict:
    """Poll until the background executor leaves the run alone (not `running`)."""
    deadline = time.monotonic() + timeout
    detail: dict = {}
    while time.monotonic() < deadline:
        detail = client.get(RUN_PATH.format(run_id), headers=headers).json()
        if detail.get("status") != "running":
            return detail
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not settle: {detail.get('status')}")


def _wait_idle(timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while pipeline_service.get_inflight_run_count() and time.monotonic() < deadline:
        time.sleep(0.05)


def _steps(client: TestClient, headers: dict, run_id: int) -> list[dict]:
    return client.get(f"{RUN_PATH.format(run_id)}/steps", headers=headers).json()


def _status_names(steps: list[dict]) -> list[str]:
    return [step["status"] for step in steps]


def _slow_first_promotion(monkeypatch) -> tuple[threading.Event, threading.Event]:
    """Make the first image promotion block until released; returns (entered, release)."""
    entered = threading.Event()
    release = threading.Event()
    real_get_executor = pipeline_service.get_executor
    state = {"armed": True}

    def get_executor(step_type: str, mode: str):
        real = real_get_executor(step_type, mode)
        if step_type != "promote_image" or not state["armed"]:
            return real
        state["armed"] = False

        def slow(db, **kwargs):
            entered.set()
            assert release.wait(10), "test did not release the slow step"
            return real(db, **kwargs)

        return slow

    monkeypatch.setattr(pipeline_service, "get_executor", get_executor)
    return entered, release


# ---- 后台执行 ----------------------------------------------------------------------------------


def test_trigger_returns_at_once_and_the_run_settles_in_the_background():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)

        run = _trigger(client, dev_headers, pipeline_id)
        assert run.status_code == 201, run.text
        body = run.json()
        # The request only creates the run; nothing has been waited for.
        assert body["status"] == "running"
        assert body["allowed_actions"] == ["cancel"]

        settled = _wait_settled(client, dev_headers, body["id"])
        assert settled["status"] == "waiting_qa"
        assert settled["allowed_actions"] == []
        assert _status_names(_steps(client, dev_headers, body["id"])) == [
            "succeeded",
            "succeeded",
            "succeeded",
            "succeeded",
            "waiting",
            "pending",
            "pending",
            "pending",
            "pending",
        ]


def test_gate_actions_hand_the_rest_of_the_run_to_the_background():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, qa_name, ops_name = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        qa_headers = _login(client, qa_name)
        ops_headers = _login(client, ops_name)
        run_id = _trigger(client, dev_headers, pipeline_id).json()["id"]
        assert _wait_settled(client, dev_headers, run_id)["status"] == "waiting_qa"

        signed = client.post(f"{RUN_PATH.format(run_id)}/qa-signoff", headers=qa_headers, json={"comment": "通过"})
        assert signed.status_code == 200, signed.text
        assert signed.json()["status"] == "running"
        after_sign = _wait_settled(client, dev_headers, run_id)
        assert after_sign["status"] == "waiting_approval"
        assert after_sign["bundle_id"] is not None
        assert after_sign["qa_signed_by_username"] == qa_name

        approved = client.post(
            f"{RUN_PATH.format(run_id)}/ops-approve", headers=ops_headers, json={"comment": "通过"}
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "running"
        final = _wait_settled(client, dev_headers, run_id)
        assert final["status"] == "succeeded"
        assert final["prod_image_id"] is not None
        assert final["announcement_id"] is not None
        assert set(_status_names(_steps(client, dev_headers, run_id))) == {"succeeded"}


def test_step_progress_is_visible_while_the_run_executes(monkeypatch):
    suffix = uuid.uuid4().hex[:6]
    entered, release = _slow_first_promotion(monkeypatch)
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        run_id = _trigger(client, dev_headers, pipeline_id).json()["id"]
        assert entered.wait(10)

        # Work already done is on record, the step in flight is marked as such, the rest has not run.
        assert _status_names(_steps(client, dev_headers, run_id)) == [
            "succeeded",
            "succeeded",
            "succeeded",
            "running",
            "pending",
            "pending",
            "pending",
            "pending",
            "pending",
        ]
        detail = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert detail["status"] == "running"
        assert detail["allowed_actions"] == ["cancel"]

        release.set()
        assert _wait_settled(client, dev_headers, run_id)["status"] == "waiting_qa"


def test_cancel_stops_the_run_after_the_step_in_flight(monkeypatch):
    suffix = uuid.uuid4().hex[:6]
    entered, release = _slow_first_promotion(monkeypatch)
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        run_id = _trigger(client, dev_headers, pipeline_id).json()["id"]
        assert entered.wait(10)

        cancelled = client.post(
            f"{RUN_PATH.format(run_id)}/cancel", headers=dev_headers, json={"reason": "配置有误"}
        )
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["allowed_actions"] == []

        release.set()
        _wait_idle()
        final = client.get(RUN_PATH.format(run_id), headers=dev_headers).json()
        assert final["status"] == "cancelled"
        assert final["finished_at"] is not None
        steps = _steps(client, dev_headers, run_id)
        # The step in flight really ran to its end; nothing after it was executed.
        assert _status_names(steps) == [
            "succeeded",
            "succeeded",
            "succeeded",
            "succeeded",
            "skipped",
            "skipped",
            "skipped",
            "skipped",
            "skipped",
        ]
        assert "取消运行" in steps[-1]["logs"]


# ---- 重启恢复、失败留痕与队列上限 --------------------------------------------------------------

def test_restart_marks_a_run_left_running_as_interrupted():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, ops_name = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        run_id = _trigger(client, dev_headers, pipeline_id).json()["id"]
        assert _wait_settled(client, dev_headers, run_id)["status"] == "waiting_qa"

        # Model a process that died in the middle of a step.
        db = SessionLocal()
        try:
            run = db.query(PipelineRun).filter(PipelineRun.id == run_id).first()
            run.status = "running"
            first_step = (
                db.query(PipelineStepRun)
                .filter(PipelineStepRun.run_id == run_id)
                .order_by(PipelineStepRun.id.asc())
                .first()
            )
            first_step.status = "running"
            db.commit()
        finally:
            db.close()

    with TestClient(app) as client:  # the application starts again
        admin_headers = _admin(client)
        detail = client.get(RUN_PATH.format(run_id), headers=admin_headers).json()
        assert detail["status"] == "failed"
        assert detail["interrupted"] is True
        steps = detail["steps"]
        assert steps[0]["status"] == "failed"
        assert steps[0]["output"]["interrupted"] is True
        assert "[INTERRUPTED]" in steps[0]["logs"]
        assert _status_names(steps)[1:] == [
            "succeeded",
            "succeeded",
            "succeeded",
            "skipped",
            "skipped",
            "skipped",
            "skipped",
            "skipped",
        ]
        ops_headers = _login(client, ops_name)
        assert client.get(RUN_PATH.format(run_id), headers=ops_headers).json()["allowed_actions"] == ["rollback"]

        # The list view carries the same flag.
        listed = client.get(f"/api/v1/pipelines/runs?pipeline_id={pipeline_id}", headers=admin_headers).json()
        assert [item["interrupted"] for item in listed] == [True]


def test_a_failure_in_the_background_leaves_an_audit_trail():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)
        run = _trigger(client, dev_headers, pipeline_id, doc="JVM_XMX=4g")
        assert run.status_code == 201, run.text
        run_id = run.json()["id"]
        assert _wait_settled(client, dev_headers, run_id)["status"] == "failed"

        db = SessionLocal()
        try:
            rows = (
                db.query(AuditLog)
                .filter(
                    AuditLog.module == "PIPELINE",
                    AuditLog.action == "pipeline_run_failed",
                    AuditLog.target == f"app:{app_id}/run:{run_id}",
                )
                .all()
            )
        finally:
            db.close()
        assert len(rows) == 1
        assert rows[0].status == "failed"
        assert rows[0].username == dev_name
        assert "AI 变更文档参数预审" in rows[0].detail


def test_trigger_is_refused_while_the_run_queue_is_full():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        _, pipeline_id, dev_name, _, _ = _ready_pipeline(client, suffix)
        dev_headers = _login(client, dev_name)

        saved_limit = pipeline_service.run_queue_limit
        pipeline_service.run_queue_limit = lambda: 1
        try:
            assert pipeline_service.reserve_run_slot()
            refused = _trigger(client, dev_headers, pipeline_id)
            assert refused.status_code == 503, refused.text
            assert "队列已满" in refused.json()["detail"]
        finally:
            pipeline_service.release_run_slot()
            pipeline_service.run_queue_limit = saved_limit

        assert _trigger(client, dev_headers, pipeline_id).status_code == 201
        _wait_idle()
