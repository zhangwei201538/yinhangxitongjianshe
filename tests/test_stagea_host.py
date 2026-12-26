"""Stage A (D-88/D-89) sixth host and ownership integration contracts."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.itsm_hub.main import create_itsm_app
from backend.models.models import User


def _paths(app) -> dict:
    return app.openapi()["paths"]


def test_itsm_host_owns_new_stagea_and_legacy_write_surfaces(tmp_path):
    app = create_itsm_app(frontend_dist=tmp_path / "missing-itsm-dist")
    paths = _paths(app)
    for prefix in ("/api/v1/workflow", "/api/v1/domain-events", "/api/v1/notifications", "/api/v1/master-data"):
        assert any(path.startswith(prefix) for path in paths), prefix
    # Legacy ITSM writes moved from release-audit to the sixth host.
    assert "post" in paths["/api/v1/itsm/changes"]
    assert "post" in paths["/api/v1/itsm/incidents"]
    assert "post" in paths["/api/v1/itsm/changes/{change_id}/approve"]
    for path in (
        "/api/v1/itsm/problems",
        "/api/v1/itsm/known-errors",
        "/api/v1/itsm/knowledge",
        "/api/v1/itsm/improvement-actions",
        "/api/v1/itsm/sla/policies",
        "/api/v1/itsm/sla/calendars",
        "/api/v1/itsm/sla/trackers",
    ):
        assert path in paths, path


def test_release_audit_only_loses_itsm_authoritative_writes(tmp_path):
    from backend.aam_portal.main import app as aam_app
    from backend.dev_release_hub.main import app as dev_app
    from backend.infra_ops.main import create_infra_app
    from backend.obs_collab.main import create_obs_collab_app
    from backend.release_audit_hub.main import app as release_app

    release_paths = _paths(release_app)
    # Release audit keeps GET deep links and the personal inbox receipt.
    assert "get" in release_paths["/api/v1/itsm/changes"]
    assert "get" in release_paths["/api/v1/itsm/inbox"]
    assert "post" in release_paths["/api/v1/itsm/inbox/{item_id}/read"]
    for legacy_write in (
        ("/api/v1/itsm/changes", "post"),
        ("/api/v1/itsm/incidents", "post"),
        ("/api/v1/itsm/changes/{change_id}/approve", "post"),
        ("/api/v1/itsm/changes/{change_id}/execute", "post"),
        ("/api/v1/itsm/emergency-exemptions", "post"),
    ):
        assert legacy_write[1] not in release_paths.get(legacy_write[0], {}), legacy_write
    # Release audit's own compliance area remains present.
    assert "post" in release_paths["/api/v1/release-audit/approvals"]
    # New Stage A APIs are mounted only on the ITSM host.
    for foreign in (
        aam_app,
        dev_app,
        create_infra_app(frontend_dist=tmp_path / "infra-missing"),
        create_obs_collab_app(frontend_dist=tmp_path / "obs-missing"),
        release_app,
    ):
        foreign_paths = _paths(foreign)
        # ``/api/v1/notifications`` itself predates Stage A as the personal
        # in-app message list on infra/obs; the new notification-center routes
        # are the distinctive subscriptions/preferences/on-call/deliveries/digests.
        for prefix in (
            "/api/v1/workflow",
            "/api/v1/domain-events",
            "/api/v1/master-data",
            "/api/v1/notifications/subscriptions",
            "/api/v1/notifications/preferences",
            "/api/v1/notifications/on-call",
            "/api/v1/notifications/deliveries",
            "/api/v1/notifications/digests",
        ):
            assert not any(path.startswith(prefix) for path in foreign_paths), (foreign, prefix)


def test_itsm_host_imports_no_production_command_or_privileged_execution_routers(tmp_path):
    app = create_itsm_app(frontend_dist=tmp_path / "missing-itsm-dist")
    paths = _paths(app)
    forbidden_prefixes = (
        "/api/v1/ssh",
        "/api/v1/batch",
        "/api/v1/pipelines",
        "/api/v1/pam",
        "/api/v1/dr-bcm",
        "/api/v1/infra",
        "/api/v1/portal",
        "/api/v1/finops",
        "/api/v1/release-audit",
    )
    for path in paths:
        assert not path.startswith(forbidden_prefixes), path
    # Writes exposed by ITSM are state/record APIs; the legacy execute endpoint
    # only transitions an approved change record and never invokes a command.
    mutating = [
        f"{method.upper()} {path}"
        for path, item in paths.items()
        if path.startswith("/api/v1/itsm")
        for method in item
        if method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
    ]
    assert mutating
    assert not any("shell" in entry.lower() or "command" in entry.lower() for entry in mutating)


def test_missing_itsm_dist_is_explicit_503_and_api_stays_up(tmp_path):
    app = create_itsm_app(frontend_dist=tmp_path / "not-built")
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 503
        assert "itsm" in root.text
        static = client.get("/static/assets/missing.js")
        assert static.status_code == 503
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["service"] == "bank-itsm-service-hub"
        ready = client.get("/health/ready")
        assert ready.status_code == 200, ready.text
        # API prefix is never swallowed by the SPA fallback.
        assert client.get("/api/v1/itsm/problems").status_code == 401
        assert client.get("/api/v1/workflow/instances").status_code == 401
        assert client.get("/api/v1/domain-events/outbox").status_code == 401
        assert client.get("/api/v1/master-data/organizations").status_code == 401


def test_anonymous_401_and_viewer_403_on_new_write_surfaces(tmp_path):
    app = create_itsm_app(frontend_dist=tmp_path / "not-built")
    db = SessionLocal()
    try:
        if not db.query(User).filter(User.username == "stagea_viewer").first():
            db.add(
                User(
                    username="stagea_viewer",
                    password_hash=hash_password("StageA-Viewer-Pass1!"),
                    role="viewer",
                    is_active=True,
                    full_name="Stage A Viewer",
                )
            )
            db.commit()
    finally:
        db.close()
    with TestClient(app) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "stagea_viewer", "password": "StageA-Viewer-Pass1!"},
        )
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        # viewer can read shared master data but cannot write it or any workflow/ITSM record.
        assert client.get("/api/v1/master-data/organizations", headers=headers).status_code == 200
        assert client.post(
            "/api/v1/master-data/organizations", headers=headers, json={"code": "OPS", "name": "运维部"}
        ).status_code == 403
        assert client.post(
            "/api/v1/workflow/definitions",
            headers=headers,
            json={"key": "no-write", "version": 1, "name": "x", "stages": []},
        ).status_code == 403
        assert client.post(
            "/api/v1/itsm/problems", headers=headers, json={"title": "viewer cannot create", "description": "x"}
        ).status_code == 403
        assert client.post("/api/v1/domain-events/dead-letters/1/redrive", headers=headers).status_code == 403
        assert client.post("/api/v1/notifications/digests/run", headers=headers).status_code == 403
