import asyncio
import io
import json
import logging
import os
import select
import signal
import struct
import subprocess
import tempfile
import threading
import time
from typing import List, Optional, Sequence, Set, Tuple

from backend.core.time_utils import utc_now

try:
    import fcntl
    import pty
    import termios
except ImportError:
    fcntl = None
    pty = None
    termios = None

import paramiko
from fastapi import WebSocket, WebSocketDisconnect

from backend.core.database import SessionLocal
from backend.core.redaction import looks_like_secret_input, redact_sensitive_text
from backend.models.models import ServerAsset
from backend.services.audit_service import record_audit
from backend.services.ssh_hostkeys import (
    SSHHostKeyError,
    create_ssh_client,
    fingerprint,
    record_host_key_error,
    record_host_key_mismatch,
)
from backend.services.terminal_audit import (
    BashHistoryReader,
    TerminalCommandAssembler,
    TerminalCommandEvent,
    build_pty_env,
)
from backend.services.ws_protocol import parse_client_frame
from backend.services.ws_session import SessionGuard

logger = logging.getLogger("uvicorn.error")

# Strong references for fire-and-forget cleanup/teardown tasks. Without this the
# event loop only keeps weak references and an unreferenced task may be GC'd.
_BACKGROUND_TASKS: Set[asyncio.Task] = set()


def _spawn_background(coro) -> asyncio.Task:
    task = asyncio.ensure_future(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


def _audit_ssh_cmd(
    username: str,
    hostname: str,
    cmd: str,
    client_ip: str,
    source: str = "keys",
    markers: Sequence[str] = (),
):
    clean = cmd.strip()
    if looks_like_secret_input(clean):
        # Never record password-like input, private keys, bearer tokens or URL credentials.
        clean = "[疑似密码/密钥输入，已省略]"
        markers = tuple(markers)
    if source == "bash_history":
        if not clean:
            return
        detail = f"执行终端指令（来源: bash history）: {clean}"
    else:
        if not clean and not markers:
            return
        if markers:
            labels = ", ".join(markers)
            detail = f"执行终端指令（按键还原，可能不完整；标记: {labels}）: {clean or '(空)'}"
        else:
            detail = f"执行终端指令: {clean}"

    db = SessionLocal()
    try:
        record_audit(
            db,
            username=username,
            module="SSH",
            action="SSH_COMMAND",
            target=hostname,
            detail=detail,
            client_ip=client_ip,
            status="success",
        )
    finally:
        db.close()


def _audit_terminal_event(
    username: str,
    hostname: str,
    event: TerminalCommandEvent,
    client_ip: str,
    source: str = "keys",
):
    _audit_ssh_cmd(
        username,
        hostname,
        event.text,
        client_ip,
        source=source,
        markers=event.markers,
    )


async def _audit_terminal_event_async(
    username: str,
    hostname: str,
    event: TerminalCommandEvent,
    client_ip: str,
    source: str = "keys",
):
    # DB I/O must not run on the event loop thread.
    await asyncio.to_thread(_audit_terminal_event, username, hostname, event, client_ip, source)


def _audit_history_command(username: str, hostname: str, command: str, client_ip: str) -> None:
    """History-reader audit: keep the background thread alive across DB failures."""
    try:
        _audit_ssh_cmd(username, hostname, command, client_ip, source="bash_history")
    except Exception:
        logger.error("bash history 审计写入失败 host=%s", hostname, exc_info=True)


def _terminate_process_group(proc: subprocess.Popen, grace_seconds: float = 2.0) -> None:
    """Terminate the whole PTY process group, escalating to SIGKILL, then reap."""
    if proc.poll() is None:
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            else:
                proc.terminate()
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:
                    proc.kill()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        pass


def _finish_local_session(
    history_stop: threading.Event,
    history_thread: Optional[threading.Thread],
    proc: Optional[subprocess.Popen],
    history_reader: Optional[BashHistoryReader],
    history_path: Optional[str],
    master_fd: int,
    slave_fd: int,
    username: str,
    hostname: str,
    client_ip: str,
) -> None:
    """Blocking PTY teardown, intended to run in a worker thread.

    Interactive bash ignores SIGTERM, so the process-group escalation can take
    the full grace period. This must never run on the event loop thread. Every
    step is guarded and logged; this function never raises.
    """
    try:
        try:
            history_stop.set()
            if history_thread is not None:
                history_thread.join(timeout=2)
        except Exception:
            logger.error("PTY history 线程停止失败 host=%s", hostname, exc_info=True)
        try:
            if proc is not None:
                _terminate_process_group(proc)
        except Exception:
            logger.error("PTY 进程组终止失败 host=%s", hostname, exc_info=True)
        try:
            if slave_fd != -1:
                os.close(slave_fd)
        except Exception:
            logger.error("PTY slave fd 关闭失败 host=%s", hostname, exc_info=True)
        try:
            os.close(master_fd)
        except Exception:
            logger.error("PTY master fd 关闭失败 host=%s", hostname, exc_info=True)
        try:
            if history_reader is not None:
                for command in history_reader.read_new(final=True):
                    _audit_history_command(username, hostname, command, client_ip)
        except Exception:
            logger.error("PTY history 最终读取失败 host=%s", hostname, exc_info=True)
        try:
            if history_path:
                os.unlink(history_path)
        except Exception:
            logger.error("PTY 临时历史文件删除失败 host=%s", hostname, exc_info=True)
    except Exception:
        logger.error("PTY 会话清理失败 host=%s", hostname, exc_info=True)


async def handle_local_pty_session(
    websocket: WebSocket,
    asset: ServerAsset,
    username: str,
    client_ip: str,
    guard: Optional[SessionGuard] = None,
):
    """Real interactive PTY shell on the local host with low-latency bidirectional WebSocket relay."""
    if pty is None or fcntl is None or termios is None:
        await websocket.send_text(
            "\x1b[1;31m[PTY ERROR] 当前平台不支持本地 PTY，无法打开本机交互终端\x1b[0m\r\n"
        )
        await websocket.close(code=4400, reason="当前平台不支持本地 PTY")
        return

    master_fd, slave_fd = pty.openpty()
    history_stop = threading.Event()
    history_path: Optional[str] = None
    history_reader: Optional[BashHistoryReader] = None
    history_thread: Optional[threading.Thread] = None
    proc: Optional[subprocess.Popen] = None
    reader_task: Optional[asyncio.Task] = None
    try:
        # Never hand the service environment (secrets/tokens) to the shell.
        env = build_pty_env(os.environ, asset.hostname)

        # Bash history is the exact command source for local PTY sessions.
        hist_fd, history_path = tempfile.mkstemp(prefix="aops_ssh_hist_")
        os.close(hist_fd)
        env.update(
            {
                "HISTFILE": history_path,
                "HISTSIZE": "100000",
                "HISTFILESIZE": "100000",
                "HISTCONTROL": "",
                "HISTIGNORE": "",
                "HISTTIMEFORMAT": "%F %T ",
                "PROMPT_COMMAND": "history -a",
            }
        )
        history_reader = BashHistoryReader(history_path)

        try:
            proc = subprocess.Popen(
                ["/bin/bash", "--norc", "--noprofile"],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            await websocket.send_text(
                f"\x1b[1;31m[PTY ERROR] 无法启动本地 shell (/bin/bash): {exc}\x1b[0m\r\n"
            )
            await websocket.close()
            return
        os.close(slave_fd)
        slave_fd = -1

        def _history_worker():
            while not history_stop.is_set():
                for command in history_reader.read_new():
                    _audit_history_command(username, asset.hostname, command, client_ip)
                history_stop.wait(0.2)

        history_thread = threading.Thread(target=_history_worker, daemon=True, name="ssh-history-audit")
        history_thread.start()

        banner = (
            f"\x1b[1;32m╔══════════════════════════════════════════════════════════════════╗\r\n"
            f"║  AETHER-OPS WEB SSH TERMINAL // REAL LOCAL PTY SESSION           ║\r\n"
            f"║  Node: {asset.hostname:<24} IP: {asset.ip:<18}   ║\r\n"
            f"║  Operator: {username:<20} Audit: ENABLED (Real-time)   ║\r\n"
            f"╚══════════════════════════════════════════════════════════════════╝\x1b[0m\r\n"
        )
        await websocket.send_text(banner)

        assembler = TerminalCommandAssembler()
        pty_closed = asyncio.Event()

        async def read_pty():
            loop = asyncio.get_event_loop()
            try:
                while proc.poll() is None:
                    r, _, _ = await loop.run_in_executor(None, lambda: select.select([master_fd], [], [], 0.05))
                    if r:
                        try:
                            data = os.read(master_fd, 4096)
                            if not data:
                                break
                            await websocket.send_text(data.decode("utf-8", errors="replace"))
                        except OSError:
                            break
            except asyncio.CancelledError:
                raise
            except Exception:
                # The WebSocket is gone; just wake the receive loop so it exits.
                pass
            finally:
                # User ran `exit`/`logout` (or the PTY vanished): wake the
                # receive loop instead of leaving it blocked on receive_text.
                pty_closed.set()

        reader_task = asyncio.create_task(read_pty())
        closed_task = asyncio.create_task(pty_closed.wait())
        try:
            while True:
                receive_task = asyncio.create_task(
                    guard.receive(websocket) if guard is not None else websocket.receive_text()
                )
                try:
                    done, _pending = await asyncio.wait(
                        {receive_task, closed_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                except asyncio.CancelledError:
                    receive_task.cancel()
                    await asyncio.gather(receive_task, return_exceptions=True)
                    raise
                if closed_task in done:
                    if not receive_task.done():
                        receive_task.cancel()
                    # Always consume the receive task so a same-tick exception
                    # (client close vs shell exit) is not reported by asyncio.
                    await asyncio.gather(receive_task, return_exceptions=True)
                    break
                raw = receive_task.result()
                if raw is None:
                    return
                if guard is not None and not await guard.before_message():
                    return
                kind, msg = parse_client_frame(raw)
                if kind == "resize":
                    winsize = struct.pack("HHHH", msg["rows"], msg["cols"], 0, 0)
                    await asyncio.to_thread(
                        fcntl.ioctl, master_fd, termios.TIOCSWINSZ, winsize
                    )
                    continue
                raw = msg["data"]

                # PTY writes can block once the kernel buffer is full; keep them
                # off the event loop like every other blocking session call.
                await asyncio.to_thread(os.write, master_fd, raw.encode("utf-8"))
                for event in assembler.feed(raw):
                    if event.eof:
                        continue
                    await _audit_terminal_event_async(username, asset.hostname, event, client_ip)
            if pty_closed.is_set():
                try:
                    await websocket.send_text(
                        "\r\n\x1b[1;33m[PTY] 本地 shell 已退出，会话即将关闭。\x1b[0m\r\n"
                    )
                except Exception:
                    pass
                try:
                    await websocket.close()
                except Exception:
                    pass
        except WebSocketDisconnect:
            pass
        finally:
            for task in (reader_task, closed_task):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
    finally:
        # Do NOT await: interactive bash ignores SIGTERM, so the process-group
        # escalation can block ~2s. Running it on the event loop would freeze
        # this worker and delay the endpoint's own registry/audit cleanup.
        # The default executor is joined at interpreter shutdown, so teardown
        # still completes on normal process exit.
        _spawn_background(
            asyncio.to_thread(
                _finish_local_session,
                history_stop,
                history_thread,
                proc,
                history_reader,
                history_path,
                master_fd,
                slave_fd,
                username,
                asset.hostname,
                client_ip,
            )
        )


def load_ssh_private_key(key_text: str):
    """Load an SSH private key supporting Ed25519, ECDSA, and RSA formats."""
    if not (key_text or "").strip():
        raise ValueError("SSH 私钥为空，拒绝连接")
    last_exc = None
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(key_text))
        except paramiko.PasswordRequiredException as exc:
            # Never retry with an empty password: encrypted keys are an explicit error.
            raise ValueError(
                "SSH 私钥已加密，当前版本不支持带口令的加密私钥；请改用未加密专用密钥或密钥代理方案"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
    raise ValueError(f"无法解析 SSH 私钥 (支持 Ed25519/ECDSA/RSA): {last_exc}")


class SSHCommandTimeout(TimeoutError):
    """Non-interactive exec_command exceeded its deadline."""


def exec_command_bounded(
    client: paramiko.SSHClient,
    command: str,
    timeout: float,
    *,
    max_stdout: int = 8000,
    max_stderr: int = 4000,
) -> Tuple[int, str, str]:
    """Run one command with a monotonic deadline and bounded output buffers.

    Paramiko's `exec_command(...).read()` can deadlock when stdout/stderr fill the
    remote pipe buffer before `recv_exit_status()`. We poll both channels while the
    command runs, keep at most `max_stdout`/`max_stderr` bytes (continuing to drain
    so the remote process cannot block), and force-close the channel at the deadline.
    """
    transport = client.get_transport()
    if transport is None or not transport.is_active():
        raise paramiko.SSHException("SSH 连接未建立或已断开")
    channel = transport.open_session(timeout=min(timeout, 8.0))
    try:
        channel.exec_command(command)
        channel.settimeout(0)
        deadline = time.monotonic() + timeout
        stdout_parts: List[bytes] = []
        stderr_parts: List[bytes] = []
        stdout_size = 0
        stderr_size = 0

        while True:
            while channel.recv_ready():
                chunk = channel.recv(4096)
                if stdout_size < max_stdout:
                    take = min(len(chunk), max_stdout - stdout_size)
                    stdout_parts.append(chunk[:take])
                    stdout_size += take
            while channel.recv_stderr_ready():
                chunk = channel.recv_stderr(4096)
                if stderr_size < max_stderr:
                    take = min(len(chunk), max_stderr - stderr_size)
                    stderr_parts.append(chunk[:take])
                    stderr_size += take
            if channel.exit_status_ready():
                break
            if channel.closed:
                break
            if time.monotonic() >= deadline:
                raise SSHCommandTimeout(f"命令执行超时 (>{timeout:g}s)")
            time.sleep(0.02)

        # Drain whatever is still buffered after the exit status is ready.
        while channel.recv_ready():
            chunk = channel.recv(4096)
            if stdout_size < max_stdout:
                take = min(len(chunk), max_stdout - stdout_size)
                stdout_parts.append(chunk[:take])
                stdout_size += take
        while channel.recv_stderr_ready():
            chunk = channel.recv_stderr(4096)
            if stderr_size < max_stderr:
                take = min(len(chunk), max_stderr - stderr_size)
                stderr_parts.append(chunk[:take])
                stderr_size += take

        exit_code = channel.recv_exit_status()
        return (
            exit_code,
            b"".join(stdout_parts).decode("utf-8", errors="replace"),
            b"".join(stderr_parts).decode("utf-8", errors="replace"),
        )
    finally:
        try:
            channel.close()
        except Exception:
            pass


def _open_paramiko_shell(asset: ServerAsset, username: str):
    """Blocking connect/invoke_shell; always runs via asyncio.to_thread()."""
    client = create_ssh_client(
        asset.ip,
        asset.port,
        expected_fingerprint=getattr(asset, "ssh_host_key_fingerprint", ""),
    )
    try:
        kwargs = {
            "hostname": asset.ip,
            "port": asset.port,
            "username": asset.ssh_user or "root",
            "timeout": 8,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if asset.auth_type == "key":
            if not asset.ssh_key:
                raise ValueError("SSH key 资产未配置私钥，拒绝连接")
            kwargs["pkey"] = load_ssh_private_key(asset.ssh_key)
        elif asset.auth_type == "password":
            if not asset.ssh_password:
                raise ValueError("SSH password 资产未配置密码，拒绝连接")
            kwargs["password"] = asset.ssh_password
        else:
            raise ValueError(f"不支持的远程认证类型: {asset.auth_type}")
        client.connect(**kwargs)
        chan = client.invoke_shell(term="xterm-256color", width=120, height=32)
        chan.setblocking(False)
        return client, chan
    except Exception:
        try:
            client.close()
        finally:
            raise


async def handle_paramiko_ssh_session(
    websocket: WebSocket,
    asset: ServerAsset,
    username: str,
    client_ip: str,
    guard: Optional[SessionGuard] = None,
):
    """Real Paramiko SSH interactive shell over WebSocket.

    All blocking Paramiko calls (connect/invoke_shell/send/resize/close/recv) run
    in worker threads so one SSH session cannot freeze the asyncio event loop.
    """
    client = None
    try:
        client, chan = await asyncio.to_thread(_open_paramiko_shell, asset, username)
    except SSHHostKeyError as exc:
        await asyncio.to_thread(record_host_key_error, username, asset.ip, asset.port, exc)
        if exc.reason == "unknown":
            message = (
                f"[SSH HOST KEY ERROR] 未知/未确认的主机密钥，已拒绝连接 "
                f"({asset.ip}:{asset.port}; 实际指纹={exc.actual_fingerprint})"
            )
        else:
            message = (
                "[SSH HOST KEY ERROR] 主机密钥不匹配，可能存在中间人攻击 "
                f"({asset.ip}:{asset.port}; 期望指纹={exc.expected_fingerprint}; "
                f"实际指纹={exc.actual_fingerprint})"
            )
        await websocket.send_text(f"\x1b[1;31m{message}\x1b[0m\r\n")
        await websocket.close()
        return
    except paramiko.BadHostKeyException as exc:
        await asyncio.to_thread(
            record_host_key_mismatch, username, asset.ip, asset.port, exc.expected_key, exc.key
        )
        await websocket.send_text(
            "\x1b[1;31m[SSH HOST KEY ERROR] 主机密钥不匹配，可能存在中间人攻击 "
            f"({asset.ip}:{asset.port}; 期望指纹={fingerprint(exc.expected_key)}; "
            f"实际指纹={fingerprint(exc.key)})\x1b[0m\r\n"
        )
        await websocket.close()
        return
    except paramiko.SSHException as exc:
        message = redact_sensitive_text(f"[SSH CONNECTION ERROR] 无法连接到 {asset.ip}:{asset.port} -> {exc}")
        await websocket.send_text(f"\x1b[1;31m{message}\x1b[0m\r\n")
        await websocket.close()
        return
    except Exception as exc:
        await websocket.send_text(
            "\x1b[1;31m"
            + redact_sensitive_text(f"[SSH CONNECTION ERROR] 无法连接到 {asset.ip}:{asset.port} -> {exc}")
            + "\x1b[0m\r\n"
        )
        await websocket.close()
        return

    assembler = TerminalCommandAssembler()
    channel_closed = asyncio.Event()

    def _recv_once():
        if chan.recv_ready():
            return chan.recv(4096), False
        return b"", chan.closed or chan.exit_status_ready()

    async def read_chan():
        try:
            while True:
                data, remote_closed = await asyncio.to_thread(_recv_once)
                if data:
                    await websocket.send_text(data.decode("utf-8", errors="replace"))
                    continue
                if remote_closed:
                    # 远端 shell 退出：先尽量排空剩余输出，再主动关闭 WS，
                    # 否则外层 guard.receive 会一直等待一个已经结束的会话。
                    while True:
                        ready = await asyncio.to_thread(chan.recv_ready)
                        if not ready:
                            break
                        pending = await asyncio.to_thread(chan.recv, 4096)
                        if not pending:
                            break
                        await websocket.send_text(pending.decode("utf-8", errors="replace"))
                    channel_closed.set()
                    try:
                        await websocket.send_text(
                            "\r\n\x1b[1;33m[SSH] 远端 shell 已退出，会话即将关闭。\x1b[0m\r\n"
                        )
                    except Exception:
                        pass
                    try:
                        await websocket.close()
                    except Exception:
                        pass
                    return
                await asyncio.sleep(0.03)
        except asyncio.CancelledError:
            raise
        except Exception:
            channel_closed.set()
            try:
                await websocket.close()
            except Exception:
                pass

    async def receive_once():
        return await guard.receive(websocket) if guard is not None else await websocket.receive_text()

    reader_task = asyncio.create_task(read_chan())
    closed_task = asyncio.create_task(channel_closed.wait())
    try:
        while True:
            receive_task = asyncio.create_task(receive_once())
            done, pending = await asyncio.wait(
                {receive_task, closed_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if closed_task in done and receive_task not in done:
                receive_task.cancel()
                try:
                    await receive_task
                except (asyncio.CancelledError, Exception):
                    pass
                return
            raw = receive_task.result()
            if raw is None:
                return
            if guard is not None and not await guard.before_message():
                return
            kind, msg = parse_client_frame(raw)
            if kind == "resize":
                await asyncio.to_thread(chan.resize_pty, width=msg["cols"], height=msg["rows"])
                continue
            raw = msg["data"]
            await asyncio.to_thread(chan.send, raw)
            for event in assembler.feed(raw):
                if event.eof:
                    continue
                await _audit_terminal_event_async(username, asset.hostname, event, client_ip)
    except WebSocketDisconnect:
        pass
    finally:
        for task in (reader_task, closed_task):
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if client is not None:
            await asyncio.to_thread(client.close)


async def handle_simulated_ssh_session(
    websocket: WebSocket,
    asset: ServerAsset,
    username: str,
    client_ip: str,
    guard: Optional[SessionGuard] = None,
):
    """High-fidelity interactive simulated Linux terminal for demo cluster nodes with live audit."""
    prompt = f"\x1b[1;32m{asset.ssh_user}@{asset.hostname}\x1b[0m:\x1b[1;36m~\x1b[0m# "
    banner = (
        f"\x1b[1;32m╔══════════════════════════════════════════════════════════════════╗\r\n"
        f"║  AETHER-OPS WEB SSH TERMINAL // INTERACTIVE CLUSTER SHELL        ║\r\n"
        f"║  Host: {asset.hostname:<24} IP: {asset.ip:<18}   ║\r\n"
        f"║  Group: {asset.group_name:<20} Status: {asset.status.upper():<12}     ║\r\n"
        f"║  Type 'help' for built-in diagnostics (all commands audited)     ║\r\n"
        f"╚══════════════════════════════════════════════════════════════════╝\x1b[0m\r\n"
    )
    if asset.status == "offline":
        await websocket.send_text(
            f"\x1b[1;31mssh: connect to host {asset.ip} port {asset.port}: Connection timed out (Node OFFLINE)\x1b[0m\r\n"
        )
        await websocket.close()
        return

    await websocket.send_text(banner + prompt)
    line_buf = ""

    def _run_sim_cmd(cmd: str) -> Optional[str]:
        c = cmd.strip()
        if not c:
            return ""
        low = c.lower()
        if low in ("exit", "logout"):
            return "__EXIT__"
        if low == "clear":
            return "\x1b[2J\x1b[H"
        if low == "help":
            return (
                "Available diagnostic commands:\r\n"
                "  uptime | uname -a | df -h | free -m | top | ps aux | ls -la | ip a | systemctl status | date | whoami | clear | exit\r\n"
            )
        if low == "whoami":
            return f"{asset.ssh_user}\r\n"
        if low == "hostname":
            return f"{asset.hostname}\r\n"
        if low == "date":
            return f"{utc_now().strftime('%a %b %d %H:%M:%S UTC %Y')}\r\n"
        if low.startswith("uname"):
            return f"Linux {asset.hostname} 6.5.0-28-generic #29-Ubuntu SMP x86_64 GNU/Linux ({asset.os_info})\r\n"
        if low == "uptime":
            return f" {utc_now().strftime('%H:%M:%S')} up 48 days, 14:22,  1 user,  load average: {asset.load_avg:.2f}, {asset.load_avg * 0.91:.2f}, {asset.load_avg * 0.84:.2f}\r\n"
        if low.startswith("df"):
            used = round(asset.disk_gb * asset.disk_usage / 100.0, 1)
            avail = round(asset.disk_gb - used, 1)
            return (
                "Filesystem      Size  Used Avail Use% Mounted on\r\n"
                f"/dev/nvme0n1p1  {asset.disk_gb:.0f}G  {used:.0f}G  {avail:.0f}G  {asset.disk_usage:.0f}% /\r\n"
            )
        if low.startswith("free"):
            tot = int(asset.memory_gb * 1024)
            used = int(tot * asset.mem_usage / 100.0)
            return (
                "               total        used        free      available\r\n"
                f"Mem:          {tot:>6}      {used:>6}      {tot - used:>6}         {tot - used + 4096:>6}\r\n"
            )
        if low.startswith("ls"):
            return (
                "total 48\r\n"
                "drwxr-xr-x 5 root root 4096 Dec  3 08:12 \x1b[1;36mdeploy\x1b[0m\r\n"
                "-rw-r--r-- 1 root root 2048 Dec  3 09:40 docker-compose.yml\r\n"
                "-rwxr-xr-x 1 root root 1420 Dec  3 10:05 \x1b[1;32mhealthcheck.sh\x1b[0m\r\n"
                "drwxr-xr-x 2 root root 4096 Dec  3 11:30 \x1b[1;36mlogs\x1b[0m\r\n"
            )
        if low.startswith("ip "):
            return (
                "1: lo: <LOOPBACK,UP> inet 127.0.0.1/8\r\n"
                f"2: eth0: <BROADCAST,MULTICAST,UP> inet {asset.ip}/24 brd 10.255.255.255\r\n"
            )
        if low.startswith("top") or low.startswith("ps") or "systemctl" in low:
            try:
                svcs = json.loads(asset.services_json or "{}")
            except Exception:
                svcs = {}
            rows = [f"CPU: {asset.cpu_usage}% | MEM: {asset.mem_usage}% | DISK: {asset.disk_usage}% | LOAD: {asset.load_avg}"]
            for k, v in svcs.items():
                badge = "\x1b[1;32mUP\x1b[0m" if v == "up" else "\x1b[1;31mDOWN\x1b[0m"
                rows.append(f"  [ {badge} ] {k}.service")
            return "\r\n".join(rows) + "\r\n"
        if low.startswith("echo "):
            return c[5:].strip("'\"") + "\r\n"
        return f"[{asset.hostname}] Executed '{c}' -> exit_code=0\r\n"

    try:
        while True:
            raw = await guard.receive(websocket) if guard is not None else await websocket.receive_text()
            if raw is None:
                return
            if guard is not None and not await guard.before_message():
                return
            kind, msg = parse_client_frame(raw)
            if kind == "resize":
                # The simulated shell has no PTY to resize; acknowledge and continue.
                continue
            raw = msg["data"]

            for ch in raw:
                if ch in ("\r", "\n"):
                    await websocket.send_text("\r\n")
                    await asyncio.to_thread(_audit_ssh_cmd, username, asset.hostname, line_buf, client_ip)
                    out = _run_sim_cmd(line_buf)
                    line_buf = ""
                    if out == "__EXIT__":
                        await websocket.send_text("logout\r\nConnection closed.\r\n")
                        await websocket.close()
                        return
                    if out:
                        await websocket.send_text(out)
                    await websocket.send_text(prompt)
                elif ch in ("\x7f", "\b"):
                    if line_buf:
                        line_buf = line_buf[:-1]
                        await websocket.send_text("\b \b")
                elif ch == "\x03":
                    line_buf = ""
                    await websocket.send_text("^C\r\n" + prompt)
                elif ch.isprintable():
                    line_buf += ch
                    await websocket.send_text(ch)
    except WebSocketDisconnect:
        pass
