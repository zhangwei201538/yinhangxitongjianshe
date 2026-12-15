import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import paramiko
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.core.config import Settings, settings
from backend.core.database import SessionLocal
from backend.main import app
from backend.models.models import AuditLog, ServerAsset
from backend.services import batch_service, ssh_service
from backend.services.ssh_hostkeys import (
    TrustOnFirstUsePolicy,
    append_known_host,
    create_ssh_client,
    fingerprint,
    known_hosts_key,
)
from backend.services.terminal_audit import (
    BashHistoryReader,
    TerminalCommandAssembler,
    TerminalCommandEvent,
    build_pty_env,
    parse_bash_history,
)

ROOT = Path(__file__).resolve().parents[1]


# ---------- B: PTY environment ----------
def test_build_pty_env_strips_secrets_but_keeps_tooling_vars():
    base = {
        "OPS_SECRET_KEY": "secret",
        "OPS_DATA_KEY": "data-key",
        "POSTGRES_PASSWORD": "pg",
        "CELERY_BROKER_URL": "redis://x",
        "REDIS_URL": "redis://:pw@x",
        "AWS_SECRET_ACCESS_KEY": "aws",
        "DATABASE_URL": "postgres://svc:S3cret-PG@10.0.0.5/ops",
        "HTTPS_PROXY": "http://proxyuser:S3cret-Proxy@10.0.0.9:3128",
        "MYSQL_PWD": "S3cret-My",
        "PATH": "/usr/bin:/bin",
        "HOME": "/root",
        "LANG": "C.UTF-8",
    }
    env = build_pty_env(base)
    for dropped in (
        "OPS_SECRET_KEY",
        "OPS_DATA_KEY",
        "POSTGRES_PASSWORD",
        "CELERY_BROKER_URL",
        "REDIS_URL",
        "AWS_SECRET_ACCESS_KEY",
        "DATABASE_URL",
        "HTTPS_PROXY",
        "MYSQL_PWD",
    ):
        assert dropped not in env
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["HOME"] == "/root"
    assert env["LANG"] == "C.UTF-8"
    assert env["TERM"] == "xterm-256color"
    assert env["PS1"].startswith("\\u@")
    assert "\\w# " in env["PS1"]


# ---------- C: key stream -> command events ----------
@pytest.mark.parametrize(
    "frames,expected",
    [
        (["ls\r"], [("ls", ())]),
        (["echo 世界\r"], [("echo 世界", ())]),
        (["ls\r\n"], [("ls", ())]),
        (["abc\x7f\r"], [("ab", ())]),
        (["aaa\x15bbb\r"], [("bbb", ())]),
        (["echo hi\x17\r"], [("echo", ("edit",))]),
        (["abc\x01\x02\x05\x06\r"], [("abc", ())]),
        (["abc\x1b[H\r"], [("abc", ())]),
        (["abc\x1b[3~\r"], [("abc", ())]),
        (["ls \x1b[A\r"], [("ls ", ("history",))]),
        (["\x1bOA\r"], [("", ("history",))]),
        (["ls \x1b[", "A\r"], [("ls ", ("history",))]),
        (["\x1bO", "A\r"], [("", ("history",))]),
        (["gi\t", "t\r"], [("gi<TAB>t", ("completion",))]),
        (["\x1b[200~echo hi\x1b[201~\r"], [("echo hi", ("paste",))]),
        (["\x1b[200~echo a\necho b\x1b[201~\r"], [("echo a", ("paste",)), ("echo b", ("paste",))]),
        (["a\x1bXb\r"], [("ab", ("untracked",))]),
        # Cursor tracking / modelled editing
        (["ls\x01sudo \r"], [("sudo ls", ())]),
        (["abcd\x01\x1b[C\x7f\r"], [("bcd", ())]),
        (["abc\x01\x1b[3~\r"], [("bc", ())]),
        # Left moves onto "c", so Ctrl-K deletes it; Right at EOL is a no-op
        # and Ctrl-K then has nothing to delete.
        (["abc\x1b[D\x0b\r"], [("ab", ())]),
        (["abc\x1b[C\x0b\r"], [("abc", ())]),
        (["ab\x1b[DCD\r"], [("aCDb", ())]),
        (["abc\x01\x15\r"], [("abc", ())]),
        (["ls \x1b[A\x01\x15pwd\r"], [("pwdls ", ("history",))]),
        (["echo hi\x12rm\r"], [("echo hirm", ("history",))]),
        (["!!\r"], [("!!", ("history",))]),
        (["echo a !!\r"], [("echo a !!", ("history",))]),
        (["echo a!b\r"], [("echo a!b", ())]),
        (["echo a b\x1b\x7f\r"], [("echo a ", ("edit",))]),
        # End-of-line Ctrl-U clears the line (no event); Ctrl-Y then yanks the
        # killed text into the next line.
        (
            ["echo foo bar\x15\recho secret\x19\r"],
            [("echo secretecho foo bar", ("edit",))],
        ),
        # Ctrl-A leaves the cursor at column 0: Ctrl-U deletes nothing, so the
        # first line is an exact event and Ctrl-Y has no kill text to yank.
        (
            ["echo foo bar\x01\x15\recho secret\x19\r"],
            [("echo foo bar", ()), ("echo secret", ("edit",))],
        ),
        (["abc\x1b[1;5D\x1b[3~X\r"], [("abcX", ("untracked",))]),
        (["abc\x0c\r"], [("abc", ())]),
        (["abc\x13\r"], [("abc", ("history",))]),
        (["a\x1b]0;title\x07b\r"], [("ab", ("untracked",))]),
        (["echo a\x1bOMb\r"], [("echo a", ()), ("b", ())]),
        (["rm -rf /\x03ls\r"], [("ls", ())]),
    ],
)
def test_terminal_assembler_table(frames, expected):
    assembler = TerminalCommandAssembler()
    events = []
    for frame in frames:
        events.extend(assembler.feed(frame))
    assert [(event.text, event.markers) for event in events] == expected


def test_terminal_assembler_ctrl_c_discards_without_event_and_ctrl_d_eof():
    assembler = TerminalCommandAssembler()
    assert assembler.feed("rm -rf /\x03") == []
    assert [event.text for event in assembler.feed("echo ok\r")] == ["echo ok"]
    eof_events = assembler.feed("\x04")
    assert len(eof_events) == 1 and eof_events[0].eof and eof_events[0].exact
    assert [event.text for event in assembler.feed("x\x04\r")] == ["x"]


def test_terminal_event_exact_flag():
    assembler = TerminalCommandAssembler()
    exact = assembler.feed("pwd\r")[0]
    assert exact.exact is True and exact.markers == ()
    marked = TerminalCommandAssembler().feed("\t\r")[0]
    assert marked.exact is False and "completion" in marked.markers


# ---------- C: bash history parsing / withholding ----------
@pytest.mark.parametrize(
    "content,expected",
    [
        ("#100\nls -la\n", ["ls -la"]),
        ("#100\nls -la\n#101\necho multi\nline\n", ["ls -la", "echo multi\nline"]),
        ("#100\nls -la\n#101\necho par", ["ls -la"]),
        ("#1\na\n#2\nb\n#3\nc\n", ["a", "b", "c"]),
        ("pwd\nls\n", ["pwd", "ls"]),
        ("", []),
        ("#100\n", []),
    ],
)
def test_parse_bash_history(content, expected):
    assert parse_bash_history(content) == expected


def test_bash_history_reader_withholds_open_entry_until_next_timestamp(tmp_path):
    path = tmp_path / "history"
    reader = BashHistoryReader(str(path))
    path.write_text("#1700000000\nfor f in a b; do\n", encoding="utf-8")
    assert reader.read_new() == []
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("  echo $f\ndone\n")
    assert reader.read_new() == []
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("#1700000001\nnext\n")
    assert reader.read_new() == ["for f in a b; do\n  echo $f\ndone"]
    assert reader.read_new(final=True) == ["next"]


def test_bash_history_reader_plain_file_withholds_last_line(tmp_path):
    path = tmp_path / "history"
    reader = BashHistoryReader(str(path))
    path.write_text("pwd\n", encoding="utf-8")
    assert reader.read_new() == []
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("ls\n")
    assert reader.read_new() == ["pwd"]
    assert reader.read_new(final=True) == ["ls"]


# ---------- C: auditing off-loop, ordered ----------
def test_ssh_audit_runs_off_event_loop_thread_in_order(monkeypatch):
    calls = []
    main_thread = threading.get_ident()

    def fake_audit(username, hostname, cmd, client_ip, source="keys", markers=()):
        calls.append((threading.get_ident(), cmd, source))

    monkeypatch.setattr(ssh_service, "_audit_ssh_cmd", fake_audit)
    events = [TerminalCommandEvent("one"), TerminalCommandEvent("two"), TerminalCommandEvent("three")]

    async def run():
        for event in events:
            await ssh_service._audit_terminal_event_async("operator", "node-1", event, "127.0.0.1")

    asyncio.run(run())
    assert [call[1] for call in calls] == ["one", "two", "three"]
    assert all(call[0] != main_thread for call in calls)


def test_ssh_audit_detail_marks_unreliable_and_history_sources():
    hostname = f"audit-host-{uuid.uuid4().hex[:8]}"
    ssh_service._audit_ssh_cmd("operator", hostname, "ls -la", "127.0.0.1")
    ssh_service._audit_ssh_cmd(
        "operator", hostname, "ls ", "127.0.0.1", markers=("history", "completion")
    )
    ssh_service._audit_ssh_cmd("operator", hostname, "", "127.0.0.1", markers=("history",))
    ssh_service._audit_ssh_cmd(
        "operator", hostname, "echo multi\nline", "127.0.0.1", source="bash_history"
    )
    db = SessionLocal()
    try:
        details = [
            row[0]
            for row in db.query(AuditLog.detail)
            .filter(AuditLog.action == "SSH_COMMAND", AuditLog.target == hostname)
            .order_by(AuditLog.id.asc())
            .all()
        ]
    finally:
        db.close()
    assert details[0] == "执行终端指令: ls -la"
    assert details[1].startswith("执行终端指令（按键还原，可能不完整；标记: history, completion）: ls")
    assert details[2].endswith(": (空)")
    assert details[3].startswith("执行终端指令（来源: bash history）: echo multi")


# ---------- A7: connect flags / credential isolation ----------
def test_paramiko_connect_disables_agent_and_key_discovery(monkeypatch):
    captured = {}

    class _FakeClient:
        def connect(self, **kwargs):
            captured.update(kwargs)
            raise RuntimeError("stop before network")

        def close(self):
            pass

    monkeypatch.setattr(batch_service, "create_ssh_client", lambda *args, **kwargs: _FakeClient())
    code, _out, _err = batch_service._execute_paramiko_ssh(_loopback_asset(22), "echo ok")
    assert code == 255
    assert captured["allow_agent"] is False
    assert captured["look_for_keys"] is False


def test_websocket_handler_connect_disables_agent_and_key_discovery(monkeypatch):
    captured = {}

    class _FakeClient:
        def connect(self, **kwargs):
            captured.update(kwargs)
            raise RuntimeError("stop before network")

        def close(self):
            pass

    class _FakeWebSocket:
        def __init__(self):
            self.sent = []

        async def send_text(self, text):
            self.sent.append(text)

        async def close(self):
            pass

    monkeypatch.setattr(ssh_service, "create_ssh_client", lambda *args, **kwargs: _FakeClient())
    ws = _FakeWebSocket()
    asyncio.run(ssh_service.handle_paramiko_ssh_session(ws, _loopback_asset(22), "operator", "127.0.0.1"))
    assert captured["allow_agent"] is False
    assert captured["look_for_keys"] is False
    assert any("SSH CONNECTION ERROR" in text for text in ws.sent)


# ---------- A: host key policy ----------
def test_factory_uses_configured_policy(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(tmp_path / "known_hosts"))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "strict")
    strict_client = create_ssh_client("node-1", 22)
    assert isinstance(strict_client._policy, paramiko.RejectPolicy)

    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "tofu")
    tofu_client = create_ssh_client("node-1", 22)
    assert isinstance(tofu_client._policy, TrustOnFirstUsePolicy)


def test_tofu_policy_appends_once_and_reloads(tmp_path):
    key = paramiko.RSAKey.generate(2048)
    path = tmp_path / "nested" / "known_hosts"
    host_key = "[127.0.0.1]:2222"
    learned = []

    class _FakeClient:
        def __init__(self):
            self.keys = paramiko.HostKeys()

        def get_host_keys(self):
            return self.keys

    policy = TrustOnFirstUsePolicy(path, host_key, on_learned=learned.append)
    fake_client = _FakeClient()
    policy.missing_host_key(fake_client, host_key, key)
    policy.missing_host_key(fake_client, host_key, key)

    assert path.exists()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"{host_key} {key.get_name()} ")
    assert len(learned) == 2  # callback is fired; file append is deduplicated

    reloaded = paramiko.HostKeys(str(path))
    assert reloaded.lookup(host_key)[key.get_name()].get_base64() == key.get_base64()


def test_tofu_policy_continues_when_known_hosts_write_fails(tmp_path, monkeypatch):
    key = paramiko.RSAKey.generate(1024)
    learned = []

    class _FakeClient:
        def __init__(self):
            self.keys = paramiko.HostKeys()

        def get_host_keys(self):
            return self.keys

    def exploding_append(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("backend.services.ssh_hostkeys.append_known_host", exploding_append)
    policy = TrustOnFirstUsePolicy(tmp_path / "known_hosts", "127.0.0.1", on_learned=learned.append)
    fake_client = _FakeClient()
    policy.missing_host_key(fake_client, "127.0.0.1", key)

    assert learned and fake_client.keys.lookup("127.0.0.1")[key.get_name()].get_base64() == key.get_base64()


def test_invalid_host_key_policy_falls_back_and_warns():
    env = dict(os.environ)
    env["OPS_SSH_HOST_KEY_POLICY"] = "bogus"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from backend.core.config import Settings;"
                "s=Settings();"
                "print(s.SSH_HOST_KEY_POLICY);"
                "print(any('SSH_HOST_KEY_POLICY' in w for w in s.insecure_defaults()))"
            ),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines() == ["tofu", "True"]


# ---------- A: end-to-end host key verification (batch path) ----------
class _ServerInterface(paramiko.ServerInterface):
    def __init__(self):
        self.exec_requested = threading.Event()

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_exec_request(self, channel, command):
        self.exec_requested.set()
        return True


class _LoopbackSSHServer:
    """Minimal loopback SSH server accepting one connection per supplied host key."""

    def __init__(self, host_keys):
        self.host_keys = list(host_keys)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(8)
        self.port = self.sock.getsockname()[1]
        self.errors = []
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        for host_key in self.host_keys:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                transport = paramiko.Transport(conn)
                transport.add_server_key(host_key)
                interface = _ServerInterface()
                transport.start_server(server=interface)
                channel = transport.accept(3)
                if channel is not None:
                    interface.exec_requested.wait(3)
                    channel.send(b"ok\n")
                    channel.send_exit_status(0)
                    channel.close()
                transport.close()
            except Exception as exc:  # noqa: BLE001 - rejected connections are expected
                self.errors.append(repr(exc))
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        self.thread.join(timeout=5)


def _loopback_asset(port: int) -> ServerAsset:
    return ServerAsset(
        hostname="127.0.0.1",
        ip="127.0.0.1",
        port=port,
        ssh_user="tester",
        auth_type="password",
        ssh_password="pw",
        status="online",
    )


def _latest_audit(action: str):
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog.status, AuditLog.detail, AuditLog.target, AuditLog.username)
            .filter(AuditLog.action == action)
            .order_by(AuditLog.id.desc())
            .first()
        )
    finally:
        db.close()


def test_tofu_learns_then_rejects_changed_host_key_end_to_end(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "tofu")
    key_a = paramiko.RSAKey.generate(2048)
    key_b = paramiko.RSAKey.generate(2048)
    server = _LoopbackSSHServer([key_a, key_b])
    asset = _loopback_asset(server.port)
    try:
        code, out, err = batch_service._execute_paramiko_ssh(asset, "echo ok", operator="alice")
        assert code == 0 and "ok" in out and err == ""

        lines = known_hosts.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        assert lines[0].startswith(f"[127.0.0.1]:{server.port} {key_a.get_name()} ")

        learned = _latest_audit("SSH_HOST_KEY_LEARNED")
        assert learned is not None and learned[0] == "success"
        assert str(server.port) in learned[1] and fingerprint(key_a) in learned[1]
        assert learned[3] == "alice"

        code2, out2, err2 = batch_service._execute_paramiko_ssh(asset, "echo ok", operator="alice")
        assert code2 == 255
        assert "主机密钥不匹配" in err2
        assert len(known_hosts.read_text(encoding="utf-8").splitlines()) == 1

        mismatch = _latest_audit("SSH_HOST_KEY_MISMATCH")
        assert mismatch is not None and mismatch[0] == "failed"
        assert fingerprint(key_a) in mismatch[1] and fingerprint(key_b) in mismatch[1]
        assert mismatch[3] == "alice"
    finally:
        server.close()


def test_batch_job_host_key_audit_uses_job_operator(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "tofu")
    server = _LoopbackSSHServer([paramiko.RSAKey.generate(2048)])
    hostname = f"batch-operator-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}
        asset_resp = client.post(
            "/api/v1/cmdb/assets",
            headers=headers,
            json={
                "hostname": hostname,
                "ip": "127.0.0.1",
                "port": server.port,
                "ssh_user": "tester",
                "auth_type": "password",
                "ssh_password": "pw",
            },
        )
        assert asset_resp.status_code == 200, asset_resp.text
        asset_id = asset_resp.json()["id"]
        job_id = None
        try:
            job_resp = client.post(
                "/api/v1/batch/jobs",
                headers=headers,
                json={
                    "name": f"{hostname}-job",
                    "execution_type": "command",
                    "command": "echo ok",
                    "target_asset_ids": [asset_id],
                },
            )
            assert job_resp.status_code == 200, job_resp.text
            job_id = job_resp.json()["id"]
            deadline = time.monotonic() + 15
            status = "pending"
            while time.monotonic() < deadline:
                detail = client.get(f"/api/v1/batch/jobs/{job_id}", headers=headers).json()
                status = detail["status"]
                if status in ("completed", "partial_failed", "failed"):
                    break
                time.sleep(0.1)
            assert status == "completed"

            learned = _latest_audit("SSH_HOST_KEY_LEARNED")
            assert learned is not None and learned[3] == "admin"
        finally:
            db = SessionLocal()
            try:
                if job_id is not None:
                    from backend.models.models import BatchJob, BatchJobResult

                    db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).delete(synchronize_session=False)
                    db.query(BatchJob).filter(BatchJob.id == job_id).delete(synchronize_session=False)
                db.query(ServerAsset).filter(ServerAsset.id == asset_id).delete(synchronize_session=False)
                db.commit()
            finally:
                db.close()
            server.close()


def test_strict_rejects_unknown_host_end_to_end(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "strict")
    server = _LoopbackSSHServer([paramiko.RSAKey.generate(2048)])
    asset = _loopback_asset(server.port)
    try:
        code, out, err = batch_service._execute_paramiko_ssh(asset, "echo ok")
        assert code == 255
        assert "未知主机（strict 模式）" in err
        assert not known_hosts.exists()
    finally:
        server.close()


# ---------- A5: WebSocket interactive-session end-to-end ----------
class _ShellServerInterface(paramiko.ServerInterface):
    def __init__(self):
        self.shell_requested = threading.Event()

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        return True

    def check_channel_shell_request(self, channel):
        self.shell_requested.set()
        return True

    def check_channel_window_change_request(self, channel, width, height, pixelwidth, pixelheight):
        return True


class _LoopbackShellServer:
    """Loopback SSH server exposing a shell and echoing received bytes."""

    def __init__(self, host_key):
        self.host_key = host_key
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.sock.settimeout(8)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        try:
            transport = paramiko.Transport(conn)
            transport.add_server_key(self.host_key)
            interface = _ShellServerInterface()
            transport.start_server(server=interface)
            channel = transport.accept(5)
            if channel is not None:
                interface.shell_requested.wait(3)
                while not channel.closed:
                    if channel.recv_ready():
                        data = channel.recv(4096)
                        if not data:
                            break
                        channel.send(data)
                    else:
                        time.sleep(0.02)
            transport.close()
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        self.thread.join(timeout=5)


def _create_ws_asset(client: TestClient, headers: dict, port: int, hostname: str) -> int:
    resp = client.post(
        "/api/v1/cmdb/assets",
        headers=headers,
        json={
            "hostname": hostname,
            "ip": "127.0.0.1",
            "port": port,
            "ssh_user": "tester",
            "auth_type": "password",
            "ssh_password": "pw",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _delete_ws_asset(client: TestClient, headers: dict, asset_id: int) -> None:
    client.delete(f"/api/v1/cmdb/assets/{asset_id}", headers=headers)


def _ws_ticket(client: TestClient, headers: dict) -> str:
    resp = client.post("/api/v1/auth/ws-ticket", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["ticket"]


def _ssh_command_rows(hostname: str):
    db = SessionLocal()
    try:
        return [
            row[0]
            for row in db.query(AuditLog.detail)
            .filter(AuditLog.action == "SSH_COMMAND", AuditLog.target == hostname)
            .order_by(AuditLog.id.asc())
            .all()
        ]
    finally:
        db.close()


def _wait_for_ssh_commands(hostname: str, expected: int, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    details = []
    while time.monotonic() < deadline:
        details = _ssh_command_rows(hostname)
        if len(details) >= expected:
            return details
        time.sleep(0.05)
    raise AssertionError(f"expected {expected} SSH_COMMAND rows, got {details}")


def _host_key_audit_count(action: str, target: str) -> int:
    db = SessionLocal()
    try:
        return (
            db.query(AuditLog)
            .filter(AuditLog.action == action, AuditLog.target == target)
            .count()
        )
    finally:
        db.close()


def test_websocket_tofu_learn_and_cross_frame_audit(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "tofu")
    server = _LoopbackShellServer(paramiko.RSAKey.generate(2048))
    hostname = f"ws-tofu-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}
        asset_id = _create_ws_asset(client, headers, server.port, hostname)
        try:
            ticket = _ws_ticket(client, headers)
            with client.websocket_connect(f"/ws/ssh/{asset_id}?ticket={ticket}") as ws:
                ws.send_text("echo 世界")
                ws.send_text("\r")
                ws.send_text("\x1b[")
                ws.send_text("A\r")
                ws.send_text(json.dumps({"type": "resize", "cols": 132, "rows": 43}))
                # A further command proves the resize frame did not break the session.
                ws.send_text("pwd\r")
                details = _wait_for_ssh_commands(hostname, 3)
            assert details[0] == "执行终端指令: echo 世界"
            assert details[1] == "执行终端指令（按键还原，可能不完整；标记: history）: (空)"
            assert details[2] == "执行终端指令: pwd"

            learned = _latest_audit("SSH_HOST_KEY_LEARNED")
            assert learned is not None and learned[3] == "admin"
            lines = known_hosts.read_text(encoding="utf-8").splitlines()
            assert len(lines) == 1
            assert lines[0].startswith(f"[127.0.0.1]:{server.port} ")
        finally:
            _delete_ws_asset(client, headers, asset_id)
            server.close()


def test_websocket_rejects_changed_host_key(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "tofu")
    key_a = paramiko.RSAKey.generate(2048)
    key_b = paramiko.RSAKey.generate(2048)
    server = _LoopbackShellServer(key_b)
    append_known_host(known_hosts, known_hosts_key("127.0.0.1", server.port), key_a)
    hostname = f"ws-mismatch-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}
        asset_id = _create_ws_asset(client, headers, server.port, hostname)
        try:
            ticket = _ws_ticket(client, headers)
            with client.websocket_connect(f"/ws/ssh/{asset_id}?ticket={ticket}") as ws:
                message = ws.receive_text()
                assert "主机密钥不匹配" in message
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_text()

            mismatch = _latest_audit("SSH_HOST_KEY_MISMATCH")
            assert mismatch is not None and mismatch[0] == "failed"
            assert fingerprint(key_a) in mismatch[1] and fingerprint(key_b) in mismatch[1]
            assert len(known_hosts.read_text(encoding="utf-8").splitlines()) == 1
        finally:
            _delete_ws_asset(client, headers, asset_id)
            server.close()


def test_websocket_strict_rejects_unknown_host(tmp_path, monkeypatch):
    known_hosts = tmp_path / "known_hosts"
    monkeypatch.setattr(settings, "KNOWN_HOSTS_FILE", str(known_hosts))
    monkeypatch.setattr(settings, "SSH_HOST_KEY_POLICY", "strict")
    server = _LoopbackShellServer(paramiko.RSAKey.generate(2048))
    hostname = f"ws-strict-{uuid.uuid4().hex[:8]}"
    target = f"127.0.0.1:{server.port}"
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/v1/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}
        asset_id = _create_ws_asset(client, headers, server.port, hostname)
        try:
            ticket = _ws_ticket(client, headers)
            with client.websocket_connect(f"/ws/ssh/{asset_id}?ticket={ticket}") as ws:
                message = ws.receive_text()
                assert "未知主机（strict 模式）" in message
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_text()

            assert _host_key_audit_count("SSH_HOST_KEY_LEARNED", target) == 0
            assert not known_hosts.exists()
        finally:
            _delete_ws_asset(client, headers, asset_id)
            server.close()
