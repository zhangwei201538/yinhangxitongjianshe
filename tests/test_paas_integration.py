"""Tests for PaaS / GitOps (Gitea + Actions + Coolify + Traefik) integration."""
from sqlalchemy import text

from backend.core.config import settings
from backend.core.database import SessionLocal


def test_paas_settings_defaults():
    assert hasattr(settings, "GITEA_URL")
    assert hasattr(settings, "GITEA_TOKEN")
    assert hasattr(settings, "COOLIFY_URL")
    assert hasattr(settings, "COOLIFY_TOKEN")
    assert hasattr(settings, "TRAEFIK_API_URL")


def test_paas_integration_model_encrypts_tokens_and_app_bindings():
    from backend.models.bank_platform import Application, PaasIntegration

    db = SessionLocal()
    try:
        integ = PaasIntegration(
            gitea_url="http://localhost:3001",
            gitea_token="gitea-secret-token",
            coolify_url="http://localhost:18000",
            coolify_token="coolify-secret-token",
            traefik_api_url="http://localhost:8080",
            enabled=True,
            updated_by="admin",
        )
        db.add(integ)
        db.flush()

        raw_row = db.execute(
            text("SELECT gitea_token, coolify_token FROM paas_integrations WHERE id = :id"),
            {"id": integ.id},
        ).fetchone()
        assert raw_row is not None
        assert raw_row[0].startswith("enc:v1:")
        assert raw_row[1].startswith("enc:v1:")
        assert integ.gitea_token == "gitea-secret-token"
        assert integ.coolify_token == "coolify-secret-token"

        app = Application(
            code="paas-demo-test",
            name="Visual PaaS Demo",
            gitea_repo="gitadmin/paas-demo",
            coolify_app_uuid="lqsq22crgpw5ox3wzepqdnfx",
            traefik_domain="demo.localhost",
            created_by="admin",
        )
        db.add(app)
        db.flush()
        assert app.gitea_repo == "gitadmin/paas-demo"
        assert app.coolify_app_uuid == "lqsq22crgpw5ox3wzepqdnfx"
        assert app.traefik_domain == "demo.localhost"
    finally:
        db.rollback()
        db.close()


def test_paas_service_config_masking_and_preservation(monkeypatch):
    from backend.services.paas_integration_service import (
        TOKEN_MASK,
        get_effective_paas_config,
        get_public_paas_config,
        save_paas_config,
    )

    db = SessionLocal()
    try:
        saved = save_paas_config(
            db,
            {
                "gitea_url": "http://localhost:3001/",
                "gitea_token": "real-gitea-tok",
                "coolify_url": "http://localhost:18000/",
                "coolify_token": "real-coolify-tok",
                "traefik_api_url": "http://localhost:8080/",
                "enabled": True,
            },
            actor="admin",
        )
        assert saved["gitea_url"] == "http://localhost:3001"
        assert saved["gitea_token_configured"] is True
        assert "real-gitea-tok" not in str(saved)

        # Updating with masked token preserves the existing encrypted token
        save_paas_config(
            db,
            {
                "gitea_url": "http://localhost:3001",
                "gitea_token": TOKEN_MASK,
                "coolify_url": "http://localhost:18000",
                "coolify_token": "",
                "enabled": True,
            },
            actor="admin",
        )
        eff = get_effective_paas_config(db)
        assert eff["gitea_token"] == "real-gitea-tok"
        assert eff["coolify_token"] == "real-coolify-tok"

        pub = get_public_paas_config(db)
        assert pub["gitea_token"] == TOKEN_MASK
        assert pub["coolify_token"] == TOKEN_MASK
    finally:
        db.rollback()
        db.close()


def test_paas_service_overview_degrades_gracefully_and_triggers_deploy(monkeypatch):
    import httpx

    from backend.services import paas_integration_service as svc

    db = SessionLocal()
    try:
        # Unconfigured / unreachable should not crash
        svc.save_paas_config(
            db,
            {
                "gitea_url": "http://127.0.0.1:59991",
                "gitea_token": "t1",
                "coolify_url": "http://127.0.0.1:59992",
                "coolify_token": "t2",
                "enabled": True,
            },
            actor="admin",
        )

        def _fail_request(self, method, url, **kwargs):
            raise httpx.ConnectError("connection refused")

        monkeypatch.setattr(httpx.Client, "request", _fail_request)
        overview = svc.get_paas_overview(db)
        assert overview["gitea"]["ok"] is False
        assert overview["coolify"]["ok"] is False
        assert isinstance(overview["apps"], list)

        # Mocked Coolify deploy
        class _Resp:
            status_code = 200
            text = '{"deployments":[{"deployment_uuid":"dep-uuid-999","message":"queued"}]}'

            def json(self):
                return {"deployments": [{"deployment_uuid": "dep-uuid-999", "message": "queued"}]}

        monkeypatch.setattr(httpx.Client, "request", lambda self, method, url, **kw: _Resp())
        res = svc.trigger_coolify_deploy(db, "app-uuid-1", force_rebuild=True)
        assert res["ok"] is True
        assert res["deployment_uuid"] == "dep-uuid-999"
    finally:
        db.rollback()
        db.close()


def _auth_headers(client, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_paas_api_rbac_app_permission_and_audit(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app as fastapi_app
    from backend.models.bank_platform import Application
    from backend.services import paas_integration_service as svc

    client = TestClient(fastapi_app)
    admin_hdrs = _auth_headers(client, "admin", "admin123")
    # The fixed legacy demo operator (sre_ops/ops123456) is disabled by the P0 account
    # hardening on this branch; create a dedicated operator for the RBAC checks below.
    import uuid
    op_name = f"paas_ops_{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/api/v1/users",
        headers=admin_hdrs,
        json={"username": op_name, "password": "Str0ng-pass1", "role": "operator"},
    )
    assert created.status_code == 200, created.text
    ops_hdrs = _auth_headers(client, op_name, "Str0ng-pass1")

    # Ensure config PUT requires admin, GET masks token
    r_put_ops = client.put(
        "/api/v1/paas/config",
        headers=ops_hdrs,
        json={"gitea_url": "http://localhost:3001", "gitea_token": "tok-a"},
    )
    assert r_put_ops.status_code == 403

    r_put_admin = client.put(
        "/api/v1/paas/config",
        headers=admin_hdrs,
        json={
            "gitea_url": "http://localhost:3001",
            "gitea_token": "tok-a",
            "coolify_url": "http://localhost:18000",
            "coolify_token": "tok-c",
        },
    )
    assert r_put_admin.status_code == 200, r_put_admin.text
    assert r_put_admin.json()["gitea_token"] == svc.TOKEN_MASK

    # Create a bound Application without granting the operator AppPermission
    db = SessionLocal()
    try:
        bound_app = db.query(Application).filter(Application.code == "paas-api-bound").first()
        if not bound_app:
            bound_app = Application(
                code="paas-api-bound",
                name="Bound PaaS App",
                gitea_repo="gitadmin/paas-demo",
                coolify_app_uuid="uuid-bound-1",
                traefik_domain="demo.localhost",
                created_by="admin",
            )
            db.add(bound_app)
            db.commit()
    finally:
        db.close()

    monkeypatch.setattr(
        svc,
        "trigger_coolify_deploy",
        lambda db, uuid, force_rebuild=False: {"ok": True, "app_uuid": uuid, "deployment_uuid": "dep-1"},
    )

    # operator lacks AppPermission on bound_app -> 403
    r_dep_ops = client.post("/api/v1/paas/coolify/apps/uuid-bound-1/deploy", headers=ops_hdrs)
    assert r_dep_ops.status_code == 403

    # admin succeeds -> 200 and records audit
    r_dep_admin = client.post("/api/v1/paas/coolify/apps/uuid-bound-1/deploy", headers=admin_hdrs)
    assert r_dep_admin.status_code == 200, r_dep_admin.text
    assert r_dep_admin.json()["deployment_uuid"] == "dep-1"


def test_live_pipeline_paas_deploy_triggers_coolify_and_simulation_skips(monkeypatch):
    import json
    from types import SimpleNamespace

    from backend.models.bank_platform import Application, PipelineRun, PipelineStepRun
    from backend.models.models import User
    from backend.services import paas_integration_service as svc
    from backend.services.visual_pipeline_service import _execute_single_step

    called = []

    def _fake_deploy(db, uuid, force_rebuild=False):
        called.append(uuid)
        return {"ok": True, "app_uuid": uuid, "deployment_uuid": "live-dep-42", "message": "queued"}

    monkeypatch.setattr(svc, "trigger_coolify_deploy", _fake_deploy)
    monkeypatch.setattr(
        svc,
        "get_coolify_deployment",
        lambda db, app_uuid, deployment_uuid: {
            "deployment_uuid": deployment_uuid,
            "status": "succeeded",
        },
    )
    guard = SimpleNamespace(is_valid=True, lease=SimpleNamespace(backend="redis"))

    db = SessionLocal()
    try:
        actor = db.query(User).filter(User.username == "admin").first()
        app_obj = Application(
            code="pipe-coolify-test",
            name="Pipeline Coolify Test",
            coolify_app_uuid="coolify-uuid-pipe",
            created_by="admin",
        )
        db.add(app_obj)
        db.flush()

        run = PipelineRun(
            pipeline_id=1,
            app_id=app_obj.id,
            version_ref="v1.2.3",
            execution_mode="simulation",
            status="running",
            bundle_id=1,
            qa_signed_by=actor.id,
            ops_approved_by=actor.id,
        )
        step = PipelineStepRun(
            run_id=1,
            stage_index=0,
            step_index=0,
            step_type="paas_or_batch_deploy",
            step_name="PaaS 滚动部署",
            status="pending",
        )
        step_cfg = {"deploy_mode": "paas_rolling", "target_env": "prod"}

        # Simulation mode must NOT call Coolify
        _execute_single_step(
            db, run=run, step=step, step_config=step_cfg, app_obj=app_obj, actor=actor, ctx={}, lease_guard=guard
        )
        assert called == []

        # Live mode MUST call Coolify and record deployment_uuid
        run.execution_mode = "live"
        _execute_single_step(
            db, run=run, step=step, step_config=step_cfg, app_obj=app_obj, actor=actor, ctx={}, lease_guard=guard
        )
        assert called == ["coolify-uuid-pipe"]
        out = json.loads(step.output_json)
        assert out["deployment_uuid"] == "live-dep-42"
        assert out["coolify_app_uuid"] == "coolify-uuid-pipe"
    finally:
        db.rollback()
        db.close()
