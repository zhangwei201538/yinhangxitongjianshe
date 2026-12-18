"""变更文档比对与流水线 AI 预审的诚实性。

审查发现（行号基于 56efbf2）：
- `ai_doc_audit` 只做变量比对，没有接入发布审核模块的红线 01–06；结论为 BLOCK 时步骤照样"成功"，
  拦截要等到测试签核。
- 文档用掩码占位符代替敏感值时被判为不一致（BLOCK）：文档解析器把 `***MASKED***` 当作 Markdown
  粗斜体吃掉了星号，`release_bundle_service.py:158` 的放行分支实际不可达。结果是测试人员只能把
  真实口令写进变更文档才能通过比对。
- `missing_in_platform[]` 的 `doc_value` 不脱敏；解析器跳过的文本（围栏块等）原样存进冻结包的
  变更文档（`release_bundle_service.py:141-147,387-392`）。
"""
import json
import time
import uuid

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.bank_platform import AppPermission
from backend.models.models import User
from backend.release_audit.db import ReleaseAuditDatabase

PASSWORD = "Pass1234!"
DIFF_PATH = "/api/v1/registries/qa/secondary-diff"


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


def _three_roles(app_id: int, suffix: str) -> tuple[str, str, str]:
    names = (f"rl_dev_{suffix}", f"rl_qa_{suffix}", f"rl_ops_{suffix}")
    for name, role, envs in zip(names, ("dev", "qa", "ops"), ("dev,preprod", "preprod", "preprod,prod"), strict=False):
        _grant(app_id, _create_user(name), role, envs)
    return names


def _create_app(client: TestClient, suffix: str) -> tuple[int, str]:
    code = f"rl-{suffix}"
    resp = client.post(
        "/api/v1/apps",
        headers=_admin(client),
        json={
            "code": code,
            "name": f"预审测试应用 {suffix}",
            "tier": "tier1",
            "dev_registry": f"sim://dev-harbor.bank.local/{code}",
            "preprod_registry": f"sim://preprod-harbor.bank.local/{code}",
            "prod_registry": f"sim://prod-harbor.bank.local/{code}",
            "servers": [],
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], code


def _seed_variable(
    client: TestClient,
    app_id: int,
    key: str,
    value: str,
    *,
    is_secret: bool = False,
    scope_type: str = "env",
    scope_ref: str = "preprod",
) -> None:
    resp = client.post(
        "/api/v1/variables",
        headers=_admin(client),
        json={
            "app_id": app_id,
            "var_type": "paas",
            "level": "common",
            "scope_type": scope_type,
            "scope_ref": scope_ref,
            "key": key,
            "value": value,
            "is_secret": is_secret,
        },
    )
    assert resp.status_code == 201, resp.text


def _qa_diff(client: TestClient, headers: dict, app_id: int, doc: str, version: str = "v3.0.0"):
    return client.post(
        DIFF_PATH,
        headers=headers,
        json={"app_id": app_id, "version_ref": version, "target_env": "preprod", "change_doc": doc},
    )


def _create_pipeline(client: TestClient, headers: dict, app_id: int, name: str) -> int:
    resp = client.post(
        "/api/v1/pipelines",
        headers=headers,
        json={"app_id": app_id, "name": name, "template_key": "bank_paas_standard", "execution_mode": "simulation"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _trigger(client: TestClient, headers: dict, pipeline_id: int, version: str, doc: str):
    return client.post(
        f"/api/v1/pipelines/{pipeline_id}/runs",
        headers=headers,
        json={"version_ref": version, "change_summary": "预审测试", "change_doc": doc},
    )


def _steps(client: TestClient, headers: dict, pipeline_id: int) -> list[dict]:
    runs = client.get(f"/api/v1/pipelines/runs?pipeline_id={pipeline_id}", headers=headers).json()
    assert len(runs) == 1, runs
    return client.get(f"/api/v1/pipelines/runs/{runs[0]['id']}/steps", headers=headers).json()


def _audit_step(steps: list[dict]) -> dict:
    step = next(s for s in steps if s["step_type"] == "ai_doc_audit")
    return {"status": step["status"], "output": step["output"], "logs": step["logs"]}


# ---- 二次比对与冻结包里的敏感值 ------------------------------------------------------------------


def test_masked_placeholder_is_unverifiable_not_a_match():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _ = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        _seed_variable(
            client, app_id, "DB_PASSWORD", "S3cretForTest#1", is_secret=True, scope_type="version", scope_ref="v3.0.0"
        )
        _three_roles(app_id, suffix)
        qa_headers = _login(client, f"rl_qa_{suffix}")

        masked = _qa_diff(client, qa_headers, app_id, "JVM_XMX=2g\nDB_PASSWORD=***MASKED***")
        assert masked.status_code == 200, masked.text
        report = masked.json()
        # A placeholder says nothing about the real value: it cannot be reported as "matched".
        assert report["verdict"] == "WARN"
        assert [item["key"] for item in report["diffs"]["matched"]] == ["JVM_XMX"]
        unverifiable = report["diffs"]["unverifiable"]
        assert [item["key"] for item in unverifiable] == ["DB_PASSWORD"]
        assert unverifiable[0]["doc_value"] == "***MASKED***"
        assert unverifiable[0]["actual_value"] == "***MASKED***"
        assert report["summary"]["unverifiable_count"] == 1
        assert "S3cretForTest#1" not in masked.text

        # The placeholder cannot hide a real value of a non-secret variable.
        hiding = _qa_diff(client, qa_headers, app_id, "JVM_XMX=***MASKED***\nDB_PASSWORD=***MASKED***")
        assert hiding.json()["verdict"] == "BLOCK"
        assert hiding.json()["diffs"]["mismatched"][0]["key"] == "JVM_XMX"


def test_secret_like_doc_values_never_appear_in_the_report():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, _ = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        _three_roles(app_id, suffix)
        qa_headers = _login(client, f"rl_qa_{suffix}")

        resp = _qa_diff(
            client,
            qa_headers,
            app_id,
            "JVM_XMX=2g\nREDIS_PASSWORD=NeverLeak#1\nAPI_TOKEN=TokenValueXY7\nAPI_TOKEN=TokenValueXY8",
        )
        assert resp.status_code == 200, resp.text
        report = resp.json()
        assert report["verdict"] == "BLOCK"

        missing = {item["key"]: item for item in report["diffs"]["missing_in_platform"]}
        assert set(missing) == {"REDIS_PASSWORD", "API_TOKEN"}
        for entry in missing.values():
            assert entry["doc_value"] == "***MASKED***"
            assert entry["doc_value_is_secret_like"] is True

        conflicts = report["diffs"]["doc_conflicts"]
        assert [item["key"] for item in conflicts] == ["API_TOKEN"]
        assert conflicts[0]["first"] == "***MASKED***"
        assert conflicts[0]["second"] == "***MASKED***"

        for secret in ("NeverLeak#1", "TokenValueXY7", "TokenValueXY8"):
            assert secret not in resp.text

        # A value the platform does not know about is still reported as such; only its text is hidden.
        plain = _qa_diff(client, qa_headers, app_id, "JVM_XMX=2g\nMAX_THREADS=16")
        plain_missing = plain.json()["diffs"]["missing_in_platform"]
        assert plain_missing[0]["doc_value"] == "16"
        assert plain_missing[0]["doc_value_is_secret_like"] is False


def test_frozen_bundle_and_run_detail_do_not_expose_secret_like_values():
    suffix = uuid.uuid4().hex[:6]
    digest = "sha256:" + ("ab" * 32)
    with TestClient(app) as client:
        app_id, _ = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        dev_name, qa_name, _ = _three_roles(app_id, suffix)
        dev_headers = _login(client, dev_name)
        qa_headers = _login(client, qa_name)

        dev_image = client.post(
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
        assert dev_image.status_code == 201, dev_image.text
        promoted = client.post(
            "/api/v1/registries/promote",
            headers=dev_headers,
            json={"app_id": app_id, "source_image_id": dev_image.json()["id"], "target_env": "preprod"},
        )
        assert promoted.status_code == 201, promoted.text

        # The fenced block is not compared, but it is still part of the frozen document.
        doc = "JVM_XMX=2g\n```\nDB_PASSWORD=TopSecret#42\n```"
        freeze = client.post(
            "/api/v1/registries/bundles/freeze",
            headers=qa_headers,
            json={
                "app_id": app_id,
                "version_ref": "v3.0.0",
                "image_record_id": promoted.json()["target_image_id"],
                "change_summary": "围栏块里的敏感值",
                "change_doc": doc,
            },
        )
        assert freeze.status_code == 201, freeze.text
        frozen = freeze.json()
        assert frozen["change_content"]["change_doc"] == "JVM_XMX=2g\n```\nDB_PASSWORD=***MASKED***\n```"
        assert frozen["integrity_valid"] is True
        assert "TopSecret#42" not in freeze.text
        detail = client.get(f"/api/v1/registries/bundles/{frozen['id']}", headers=qa_headers)
        assert "TopSecret#42" not in detail.text

        # The run keeps the document for the QA comparison, but the API never returns the value.
        pipeline_id = _create_pipeline(client, dev_headers, app_id, "敏感值不外显")
        run = _trigger(client, dev_headers, pipeline_id, "v3.0.1", "JVM_XMX=2g\n```\nAPI_TOKEN=FencedTokenLeak9\n```")
        assert run.status_code == 201, run.text
        assert run.json()["change_doc"] == "JVM_XMX=2g\n```\nAPI_TOKEN=***MASKED***\n```"
        fetched = client.get(f"/api/v1/pipelines/runs/{run.json()['id']}", headers=dev_headers)
        assert "FencedTokenLeak9" not in fetched.text


def _latest_steps(client: TestClient, headers: dict, pipeline_id: int) -> list[dict]:
    runs = client.get(f"/api/v1/pipelines/runs?pipeline_id={pipeline_id}", headers=headers).json()
    assert runs, runs
    return client.get(f"/api/v1/pipelines/runs/{runs[0]['id']}/steps", headers=headers).json()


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


def _ready_pipeline(client: TestClient, suffix: str, name: str) -> tuple[int, dict, str]:
    """Application with one variable, the three roles, and a standard pipeline."""
    app_id, app_code = _create_app(client, suffix)
    _seed_variable(client, app_id, "JVM_XMX", "2g")
    dev_name, _, _ = _three_roles(app_id, suffix)
    dev_headers = _login(client, dev_name)
    pipeline_id = _create_pipeline(client, dev_headers, app_id, name)
    return pipeline_id, dev_headers, app_code


# ---- 流水线 AI 预审：红线策略与强阻断 ------------------------------------------------------------


def test_ai_audit_step_blocks_on_a_registered_asset_that_violates_a_redline():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        pipeline_id, dev_headers, app_code = _ready_pipeline(client, suffix, "红线阻断")

        ReleaseAuditDatabase(actor="test").upsert_asset("cmc_etcd", app_code, "log.level", "DEBUG")
        trigger = _trigger(client, dev_headers, pipeline_id, "v9.0.0", "JVM_XMX=2g")
        assert trigger.status_code == 201, trigger.text
        assert _settled(client, dev_headers, trigger.json()["id"])["status"] == "failed"

        steps = _steps(client, dev_headers, pipeline_id)
        audit = _audit_step(steps)
        assert audit["status"] == "failed"
        assert "综合结论=BLOCK" in audit["logs"]
        report = audit["output"]["audit"]
        assert report["verdict"] == "BLOCK"
        # The variables themselves are consistent: the stop comes from the red-line policy.
        assert report["variable_diff"]["verdict"] == "PASS"
        assert report["redlines"]["verdict"] == "BLOCK"
        assert [item["redline"] for item in report["redlines"]["findings"]] == ["红线-01"]
        assert report["redlines"]["findings"][0]["severity"] == "HIGH"
        assert report["redlines"]["evaluated"] == ["红线-01"]
        assert report["evidence"]["asset_count"] == 1
        # Nothing after the audit step ran.
        assert all(step["status"] == "pending" for step in steps[3:])
        assert "红线-01" in audit["logs"]


def test_ai_audit_step_blocks_on_a_redline_declared_in_the_document():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        app_id, app_code = _create_app(client, suffix)
        _seed_variable(client, app_id, "JVM_XMX", "2g")
        _seed_variable(client, app_id, "log.level", "DEBUG")
        dev_name, _, _ = _three_roles(app_id, suffix)
        dev_headers = _login(client, dev_name)
        pipeline_id = _create_pipeline(client, dev_headers, app_id, "文档声明红线")

        # The document and the platform agree on DEBUG, and DEBUG is still a red line.
        trigger = _trigger(client, dev_headers, pipeline_id, "v9.0.1", "JVM_XMX=2g\nlog.level=DEBUG")
        assert trigger.status_code == 201, trigger.text
        assert _settled(client, dev_headers, trigger.json()["id"])["status"] == "failed"
        report = _audit_step(_latest_steps(client, dev_headers, pipeline_id))["output"]["audit"]
        assert report["verdict"] == "BLOCK"
        assert report["variable_diff"]["verdict"] == "PASS"
        assert [item["redline"] for item in report["redlines"]["findings"]] == ["红线-01"]
        assert report["evidence"]["asset_count"] == 0
        assert app_code  # the service has no registered assets: the finding comes from the document


def test_ai_audit_step_reports_which_redlines_could_not_be_checked():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        pipeline_id, dev_headers, app_code = _ready_pipeline(client, suffix, "核验范围")

        # No registered assets: nothing beyond the document can be verified, and the step says so
        # instead of reporting a clean pass.
        run = _trigger(client, dev_headers, pipeline_id, "v9.1.0", "JVM_XMX=2g")
        assert run.status_code == 201, run.text
        settled = _settled(client, dev_headers, run.json()["id"])
        assert settled["status"] == "waiting_qa"
        audit = _audit_step(settled["steps"])
        assert audit["status"] == "succeeded"
        report = audit["output"]["audit"]
        assert report["verdict"] == "WARN"
        assert report["variable_diff"]["verdict"] == "PASS"
        assert report["redlines"]["findings"] == []
        assert report["redlines"]["evaluated"] == []
        assert [item["redline"] for item in report["redlines"]["not_evaluated"]] == [
            "红线-01",
            "红线-02",
            "红线-03",
            "红线-04",
            "红线-05",
            "红线-06",
        ]
        assert all(item["reason"] for item in report["redlines"]["not_evaluated"])
        assert report["evidence"]["asset_count"] == 0
        assert "未核验 6 项" in audit["logs"]

        # Registering compliant assets turns the matching red lines into checked ones.
        store = ReleaseAuditDatabase(actor="test")
        store.upsert_asset("kafka", app_code, "order-events", "replication=3,partitions=12")
        store.upsert_asset("zk", app_code, "zk.nodes", "node-1,node-2,node-3")
        second = _trigger(client, dev_headers, pipeline_id, "v9.1.1", "JVM_XMX=2g")
        assert second.status_code == 201, second.text
        report = _audit_step(_settled(client, dev_headers, second.json()["id"])["steps"])["output"]["audit"]
        assert report["redlines"]["evaluated"] == ["红线-03", "红线-06"]
        assert report["redlines"]["findings"] == []
        assert report["evidence"]["asset_count"] == 2
        # The remaining red lines are still unverified, so this is not a pass either.
        assert report["verdict"] == "WARN"
        assert len(report["redlines"]["not_evaluated"]) == 4


def test_ai_audit_step_stops_the_run_on_a_variable_mismatch():
    suffix = uuid.uuid4().hex[:6]
    with TestClient(app) as client:
        pipeline_id, dev_headers, _ = _ready_pipeline(client, suffix, "变量不一致")

        trigger = _trigger(client, dev_headers, pipeline_id, "v9.3.0", "JVM_XMX=4g")
        assert trigger.status_code == 201, trigger.text
        assert _settled(client, dev_headers, trigger.json()["id"])["status"] == "failed"
        steps = _steps(client, dev_headers, pipeline_id)
        report = _audit_step(steps)["output"]["audit"]
        assert report["verdict"] == "BLOCK"
        assert report["variable_diff"]["verdict"] == "BLOCK"
        assert report["redlines"]["findings"] == []
        assert all(step["status"] == "pending" for step in steps[3:])


class _ScriptedLLM:
    """Stands in for the OpenAI-compatible client with canned replies; records every prompt."""

    replies: list = []
    prompts: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def chat(self, messages, tools):
        type(self).prompts.append(json.dumps(messages, ensure_ascii=False))
        reply = type(self).replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _tool_call():
    return {
        "content": "先核对测试环境配置",
        "tool_calls": [{"id": "call-1", "function": {"name": "query_cmc_etcd", "arguments": '{"service_name": "x"}'}}],
    }


def _final(verdict: str):
    return {"content": f"[VERDICT:{verdict}]\n补充研判说明"}


def test_llm_assist_only_raises_and_fails_safe(monkeypatch):
    from backend.release_audit.auditor import LLMClientError

    monkeypatch.setattr("backend.release_audit.auditor.OpenAICompatibleClient", _ScriptedLLM)
    _ScriptedLLM.replies = []
    _ScriptedLLM.prompts = []
    store = ReleaseAuditDatabase(actor="test")
    store.update_settings({"llm_mode": "openai_compatible", "llm_api_key": "sk-test-not-real"})
    try:
        suffix = uuid.uuid4().hex[:6]
        with TestClient(app) as client:
            pipeline_id, dev_headers, _ = _ready_pipeline(client, suffix, "大模型补充研判")
            doc = "JVM_XMX=2g\n```\nDB_PASSWORD=PromptLeak#5\n```"

            def audited(version: str, change_doc: str) -> dict:
                triggered = _trigger(client, dev_headers, pipeline_id, version, change_doc)
                assert triggered.status_code == 201, triggered.text
                settled = _settled(client, dev_headers, triggered.json()["id"])
                return _audit_step(settled["steps"])

            # 1. The model escalates: the step fails on the higher verdict.
            _ScriptedLLM.replies = [_tool_call(), _final("BLOCK")]
            step = audited("v9.2.0", doc)
            assert step["status"] == "failed"
            report = step["output"]["audit"]
            assert report["verdict"] == "BLOCK"
            assert report["variable_diff"]["verdict"] == "PASS"
            assert report["redlines"]["verdict"] == "WARN"
            assert report["llm"]["mode"] == "remote"
            assert report["llm"]["verdict"] == "BLOCK"

            # 2. The model passes: it cannot lower the deterministic result.
            _ScriptedLLM.replies = [_tool_call(), _final("PASS")]
            step = audited("v9.2.1", doc)
            assert step["status"] == "succeeded"
            report = step["output"]["audit"]
            assert report["verdict"] == "WARN"
            assert report["llm"]["verdict"] == "PASS"

            # 3. The model is unreachable: the deterministic verdict stands.
            _ScriptedLLM.replies = [LLMClientError("连接超时")]
            step = audited("v9.2.2", doc)
            assert step["status"] == "succeeded"
            report = step["output"]["audit"]
            assert report["verdict"] == "WARN"
            assert report["llm"]["mode"] == "fallback"
            assert "连接超时" in report["llm"]["note"]

            # 4. A block found deterministically does not spend a model call.
            prompts_so_far = len(_ScriptedLLM.prompts)
            step = audited("v9.2.3", "JVM_XMX=4g")
            assert step["status"] == "failed"
            report = step["output"]["audit"]
            assert report["verdict"] == "BLOCK"
            assert report["llm"]["mode"] == "skipped"
            assert len(_ScriptedLLM.prompts) == prompts_so_far

            # The model is never shown secret-looking values from the document.
            joined = "\n".join(_ScriptedLLM.prompts)
            assert "PromptLeak#5" not in joined
            assert "DB_PASSWORD=***MASKED***" in joined
    finally:
        store.update_settings({"llm_mode": "mock", "clear_llm_api_key": True})

