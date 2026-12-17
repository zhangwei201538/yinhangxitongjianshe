import socket
import threading
import time
import uuid

import httpx
import pytest
import uvicorn
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.security import hash_password
from backend.main import app
from backend.models.models import AuditLog, ServerAsset, User


def _free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


@pytest.fixture(scope="module")
def live_server():
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        if not thread.is_alive():
            pytest.fail("uvicorn server thread exited before startup")
        time.sleep(0.05)
    assert server.started, "uvicorn server did not start"
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive(), "uvicorn server did not stop cleanly"


def _create_user(role: str) -> tuple[str, str]:
    username = f"ws-real-{role}-{uuid.uuid4().hex[:8]}"
    password = "Str0ng-pass1"
    db = SessionLocal()
    try:
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                role=role,
                full_name=username,
            )
        )
        db.commit()
    finally:
        db.close()
    return username, password


def _login_and_ticket(
    http: httpx.Client, username: str, password: str, *, purpose: str = "logs", asset_id=None
) -> str:
    login = http.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    payload = {"purpose": purpose}
    if asset_id is not None:
        payload["asset_id"] = asset_id
    ticket = http.post(
        "/api/v1/auth/ws-ticket",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        json=payload,
    )
    assert ticket.status_code == 200, ticket.text
    return ticket.json()["ticket"]


def _assets() -> tuple[int, int]:
    db = SessionLocal()
    try:
        simulated = db.query(ServerAsset).filter(ServerAsset.auth_type == "simulated").first()
        local = db.query(ServerAsset).filter(ServerAsset.auth_type == "local").first()
        assert simulated is not None and local is not None
        return simulated.id, local.id
    finally:
        db.close()


def _ws_url(base: str, path: str, ticket: str) -> str:
    return base.replace("http://", "ws://") + path + "?ticket=" + ticket


def _assert_rejected(base: str, path: str, ticket: str, expected_code: int) -> None:
    with connect(_ws_url(base, path, ticket), open_timeout=5, close_timeout=3) as ws:
        try:
            while True:
                ws.recv(timeout=5)
        except ConnectionClosed as exc:
            assert exc.code == expected_code, f"expected close {expected_code}, got {exc.code}"
            return


def _ssh_denied_audit(username: str):
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog.status, AuditLog.detail, AuditLog.target)
            .filter(AuditLog.action == "SSH_SESSION_DENIED", AuditLog.username == username)
            .order_by(AuditLog.id.desc())
            .first()
        )
    finally:
        db.close()


def test_ssh_bogus_ticket_closes_4401(live_server):
    _assert_rejected(live_server, "/ws/ssh/1", "bogus-ticket", 4401)


def test_ssh_viewer_is_denied_4403_with_audit(live_server):
    sim_id, _ = _assets()
    username, password = _create_user("viewer")
    with httpx.Client(base_url=live_server, timeout=10, trust_env=False) as http:
        login = http.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200
        denied = http.post(
            "/api/v1/auth/ws-ticket",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
            json={"purpose": "ssh", "asset_id": sim_id},
        )
        assert denied.status_code == 403
    audit = _ssh_denied_audit(username)
    assert audit is not None and audit[0] == "failed"
    assert "角色不足" in audit[1]


def test_ssh_operator_local_asset_is_denied_4403_with_audit(live_server, monkeypatch):
    _, local_id = _assets()
    monkeypatch.setattr(settings, "ALLOW_LOCAL_EXEC", True)
    username, password = _create_user("operator")
    with httpx.Client(base_url=live_server, timeout=10, trust_env=False) as http:
        login = http.post("/api/v1/auth/login", json={"username": username, "password": password})
        denied = http.post(
            "/api/v1/auth/ws-ticket",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
            json={"purpose": "ssh", "asset_id": local_id},
        )
        assert denied.status_code == 403
    audit = _ssh_denied_audit(username)
    assert audit is not None and audit[0] == "failed"
    assert "本机 PTY" in audit[1] or "admin" in audit[1]


def test_ssh_operator_simulated_asset_stays_open(live_server):
    sim_id, _ = _assets()
    username, password = _create_user("operator")
    with httpx.Client(base_url=live_server, timeout=10, trust_env=False) as http:
        ticket = _login_and_ticket(http, username, password, purpose="ssh", asset_id=sim_id)
    with connect(_ws_url(live_server, f"/ws/ssh/{sim_id}", ticket), open_timeout=5) as ws:
        banner = ws.recv(timeout=5)
        assert "AETHER-OPS WEB SSH TERMINAL" in banner
        ws.send("help\r")
        output = ""
        for _ in range(10):
            output += ws.recv(timeout=5)
            if "Available diagnostic commands" in output:
                break
        assert "Available diagnostic commands" in output
        ws.close()


def test_logs_ws_rejects_bogus_ticket_and_opens_with_valid_ticket(live_server):
    _assert_rejected(live_server, "/api/v1/observability/ws/logs", "bogus-ticket", 4401)

    username, password = _create_user("viewer")
    with httpx.Client(base_url=live_server, timeout=10, trust_env=False) as http:
        ticket = _login_and_ticket(http, username, password, purpose="logs")
    with connect(
        _ws_url(live_server, "/api/v1/observability/ws/logs", ticket),
        open_timeout=5,
    ) as ws:
        ws.send("ping")
        ws.close()
