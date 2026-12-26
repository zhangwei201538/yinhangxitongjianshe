"""D-75 federated logs and D-81 resolved ITSM host/auth contracts."""
from __future__ import annotations

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import main as monolith_main
from backend.aam_portal import main as aam_main
from backend.api import observability
from backend.core.config import settings
from backend.core.database import Base, get_db
from backend.core.security import hash_password
from backend.dev_release_hub import main as dev_main
from backend.infra_ops.main import create_infra_app
from backend.itsm_hub import main as itsm_main
from backend.itsm_hub.models import ChangeRequest, MajorIncidentReport
from backend.models.models import SystemLog, User
from backend.models.obs_collab import ObsLogEntry
from backend.obs_collab.main import create_obs_collab_app
from backend.obs_collab.router import router as obs_router
from backend.release_audit_hub import main as release_main

API = settings.API_PREFIX
PASSWORD = "Round7-Test-Pass!"
FIXED_TS = datetime(2026, 12, 24, 4, 5, 6)

SHARED_RECEIPT_CONTRACT = {
    ("POST", f"{API}/itsm/inbox/{{item_id}}/read"),
}
READ_CONTRACT = {
    ("GET", f"{API}/itsm/calendar"),
    ("GET", f"{API}/itsm/changes"),
    ("GET", f"{API}/itsm/changes/metrics"),
    ("GET", f"{API}/itsm/changes/{{change_id}}"),
    ("GET", f"{API}/itsm/incidents"),
    ("GET", f"{API}/itsm/incidents/{{incident_id}}"),
    ("GET", f"{API}/itsm/inbox"),
    ("GET", f"{API}/itsm/inbox/unread-count"),
}
WRITE_CONTRACT = {
    ("POST", f"{API}/itsm/changes"),
    ("PUT", f"{API}/itsm/changes/{{change_id}}"),
    ("DELETE", f"{API}/itsm/changes/{{change_id}}"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/submit"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/approve"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/reject"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/execute"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/start-pvt"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/pvt"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/rollback"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/approvals"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/approvals/{{stage}}/decide"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/executions"),
    ("POST", f"{API}/itsm/changes/{{change_id}}/post-review"),
    ("POST", f"{API}/itsm/emergency-exemptions"),
    ("POST", f"{API}/itsm/inbox/{{item_id}}/read"),
    ("POST", f"{API}/itsm/incidents"),
    ("PUT", f"{API}/itsm/incidents/{{incident_id}}"),
    ("POST", f"{API}/itsm/incidents/{{incident_id}}/close"),
    ("POST", f"{API}/itsm/incidents/{{incident_id}}/actions/{{action_index}}/close"),
}


def _host_app(name: str, tmp_path) -> FastAPI:
    if name == "aam":
        return aam_main.app
    if name == "dev":
        return dev_main.app
    if name == "release":
        return release_main.app
    if name == "itsm":
        return itsm_main.create_itsm_app(frontend_dist=tmp_path)
    if name == "infra":
        return create_infra_app(frontend_dist=tmp_path)
    if name == "obs":
        return create_obs_collab_app(frontend_dist=tmp_path)
    if name == "monolith":
        return monolith_main.app
    raise AssertionError(name)


def _resolved_itsm(app: FastAPI) -> set[tuple[str, str]]:
    paths = app.openapi()["paths"]
    return {
        (method.upper(), path)
        for path, path_item in paths.items()
        if path.startswith(f"{API}/itsm/")
        for method in path_item
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}
    }


def _create_user(session_local, role: str) -> None:
    with session_local() as db:
        db.add(
            User(
                username=f"round7_{role}",
                password_hash=hash_password(PASSWORD),
                full_name=f"Round7 {role}",
                role=role,
                email=f"round7_{role}@bank.test",
                is_active=True,
            )
        )
        db.commit()


def _login(client: TestClient, role: str) -> dict[str, str]:
    response = client.post(
        f"{API}/auth/login", json={"username": f"round7_{role}", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_federated_log_views_match_without_copying_history(isolated_api_factory):
    app, session_local = isolated_api_factory(observability.router, obs_router)
    _create_user(session_local, "viewer")
    _create_user(session_local, "operator")
    with session_local() as db:
        db.add(
            SystemLog(
                hostname="node-d75",
                service="payments",
                level="INFO",
                message="D75 syslog record",
                source="syslog/udp",
                created_at=FIXED_TS,
            )
        )
        db.commit()

    client = TestClient(app)
    try:
        viewer = _login(client, "viewer")
        operator = _login(client, "operator")
        assert client.get(f"{API}/obs/logs").status_code == 401
        assert client.get(f"{API}/observability/logs").status_code == 401
        forbidden = client.post(
            f"{API}/obs/logs",
            headers=viewer,
            json={"service": "payments", "level": "INFO", "message": "viewer write"},
        )
        assert forbidden.status_code == 403
        created = client.post(
            f"{API}/obs/logs",
            headers=operator,
            json={
                "service": "payments",
                "level": "INFO",
                "message": "D75 collab API record",
                "host": "node-d75",
                "trace_id": "trace-d75",
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["source"] == "collab"
        assert created.json()["record_key"] == f"collab:{created.json()['id']}"

        obs_response = client.get(
            f"{API}/obs/logs", headers=viewer, params={"keyword": "D75", "limit": 10}
        )
        system_response = client.get(
            f"{API}/observability/logs",
            headers=viewer,
            params={"keyword": "D75", "limit": 10},
        )
        assert obs_response.status_code == 200, obs_response.text
        assert system_response.status_code == 200, system_response.text
        assert obs_response.json() == system_response.json()
        rows = obs_response.json()
        assert len(rows) == 2
        by_key = {row["record_key"]: row for row in rows}
        assert set(by_key) == {"syslog:1", f"collab:{created.json()['id']}"}
        for row in rows:
            assert row["host"] == row["hostname"] == "node-d75"
            assert row["service"] == "payments"
            assert row["timestamp"] == row["ts"] == row["created_at"]
        assert by_key["syslog:1"]["source"] == "syslog"
        assert by_key["syslog:1"]["source_detail"] == "syslog/udp"
        assert by_key["syslog:1"]["timestamp"] == "2026-12-24T04:05:06Z"
        collab = by_key[f"collab:{created.json()['id']}"]
        assert collab["source"] == "collab"
        assert collab["source_detail"] == "obs_collab"
        assert collab["trace_id"] == "trace-d75"

        for path in (f"{API}/obs/logs", f"{API}/observability/logs"):
            collab_only = client.get(path, headers=viewer, params={"source": "collab", "limit": 10})
            assert collab_only.status_code == 200
            assert [row["record_key"] for row in collab_only.json()] == [collab["record_key"]]
            traced = client.get(path, headers=viewer, params={"trace_id": "trace-d75", "limit": 10})
            assert traced.status_code == 200
            assert [row["record_key"] for row in traced.json()] == [collab["record_key"]]
            assert client.get(path, headers=viewer, params={"source": "bad"}).status_code == 400
    finally:
        client.close()

    # Federation is read-only: neither view mirrors rows into the other owner.
    with session_local() as db:
        assert db.query(SystemLog).count() == 1
        assert db.query(ObsLogEntry).count() == 1


@pytest.mark.parametrize("host", ["aam", "dev", "release", "infra", "obs", "itsm", "monolith"])
def test_resolved_itsm_openapi_has_one_write_host(host, tmp_path):
    app = _host_app(host, tmp_path)
    resolved = _resolved_itsm(app)
    # Stage A adds new ITSM-domain routes; this regression compares the legacy
    # change/incident/inbox surface only. New routes are covered by stage A tests.
    legacy = resolved & (READ_CONTRACT | WRITE_CONTRACT | SHARED_RECEIPT_CONTRACT)
    reads = {item for item in legacy if item[0] == "GET"}
    writes = legacy - reads
    assert reads == READ_CONTRACT
    assert writes == (WRITE_CONTRACT if host == "itsm" else SHARED_RECEIPT_CONTRACT)
    operation_ids = [
        operation["operationId"]
        for path, path_item in app.openapi()["paths"].items()
        if path.startswith(f"{API}/itsm/")
        for method, operation in path_item.items()
        if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"} and "operationId" in operation
    ]
    assert len(operation_ids) == len(set(operation_ids))


@pytest.mark.parametrize("host", ["aam", "dev", "release", "infra", "obs", "itsm", "monolith"])
def test_itsm_deep_links_and_auth_matrix(host, tmp_path):
    app = _host_app(host, tmp_path)
    engine = create_engine(
        f"sqlite:///{(tmp_path / f'{host}_round7.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        with session_local() as db:
            yield db

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    try:
        _create_user(session_local, "viewer")
        _create_user(session_local, "operator")
        with session_local() as db:
            db.add(
                ChangeRequest(
                    change_no=f"CR-D81-{host}",
                    title="D81 deep link",
                    applicant="round7_operator",
                )
            )
            db.add(MajorIncidentReport(incident_no=f"MIR-D81-{host}", title="D81 deep link"))
            db.commit()
            change_id = db.query(ChangeRequest.id).scalar()
            incident_id = db.query(MajorIncidentReport.id).scalar()

        client = TestClient(app)
        try:
            viewer = _login(client, "viewer")
            operator = _login(client, "operator")
            roles = {"anonymous": {}, "viewer": viewer, "operator": operator}
            write_status = {"anonymous": 401, "viewer": 403, "operator": 201}
            for role, headers in roles.items():
                assert client.get(f"{API}/itsm/changes/{change_id}", headers=headers).status_code == (
                    401 if role == "anonymous" else 200
                )
                assert client.get(f"{API}/itsm/incidents/{incident_id}", headers=headers).status_code == (
                    401 if role == "anonymous" else 200
                )
                expected_inbox = {"anonymous": 401, "viewer": 403, "operator": 200}[role]
                assert client.get(f"{API}/itsm/inbox", headers=headers).status_code == expected_inbox
                receipt = client.post(f"{API}/itsm/inbox/alert:77/read", headers=headers, json={})
                assert receipt.status_code == expected_inbox, (host, role, receipt.text)
                if role == "operator":
                    assert receipt.json()["read"] is True

                expected_write = write_status[role] if host == "itsm" else 405
                change = client.post(
                    f"{API}/itsm/changes", headers=headers, json={"title": f"D81 {role} write"}
                )
                assert change.status_code == expected_write, (host, role, change.text)
                incident = client.post(
                    f"{API}/itsm/incidents", headers=headers, json={"title": f"D81 {role} write"}
                )
                assert incident.status_code == expected_write, (host, role, incident.text)
        finally:
            client.close()

        with session_local() as db:
            expected_rows = 2 if host == "itsm" else 1
            assert db.query(ChangeRequest).count() == expected_rows
            assert db.query(MajorIncidentReport).count() == expected_rows
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous_override
        engine.dispose()
