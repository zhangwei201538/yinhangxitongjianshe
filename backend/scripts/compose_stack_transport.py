"""Real HTTP and Docker CLI transports for live Compose acceptance checks."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from backend.scripts.compose_stack_common import COMPOSE_RELATIVE

MAX_BODY_CHARS = 262_144


class ProbeError(Exception):
    """Reachable transport/probe failure (FAIL)."""


class ProbeUnavailable(Exception):
    """Optional prerequisite/tool absent (UNCONFIGURED, never PASS)."""


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: str
    headers: Mapping[str, str]


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str = ""


class LiveTransport(Protocol):
    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult: ...

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult: ...

    def celery_ping(self, worker: str, timeout: float) -> CommandResult: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class HttpTransport:
    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with self._opener.open(request, timeout=timeout) as response:
                body = response.read(MAX_BODY_CHARS).decode("utf-8", "replace")
                return HttpResult(response.status, body, dict(response.headers.items()))
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(MAX_BODY_CHARS).decode("utf-8", "replace")
            except OSError:
                body = ""
            return HttpResult(exc.code, body, dict(exc.headers.items()) if exc.headers else {})
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ProbeError(f"HTTP 不可达 {type(exc).__name__}: {reason}") from exc


class DockerCliTransport:
    def __init__(self, *, root: Path, mode: str, env_file: Path | None = None) -> None:
        self.root = Path(root)
        self.mode = mode
        self.env_file = env_file

    def _compose_base(self) -> list[str]:
        docker = shutil.which("docker")
        if not docker:
            raise ProbeUnavailable("未找到 docker CLI；请安装 Docker Compose 或在部署主机运行")
        compose_path = self.root / COMPOSE_RELATIVE[self.mode]
        if not compose_path.is_file():
            raise ProbeUnavailable(f"Compose 文件不存在: {compose_path}")
        env_file = self.env_file
        if env_file is None:
            candidate = self.root / (".env" if self.mode == "standalone" else ".env.ha")
            env_file = candidate if candidate.is_file() else None
        command = [docker, "compose"]
        if env_file is not None:
            if not Path(env_file).is_file():
                raise ProbeUnavailable(f"env 文件不存在: {env_file}")
            command.extend(["--env-file", str(env_file)])
        command.extend(["-f", str(compose_path), "exec", "-T"])
        return command

    def _run(self, command: list[str], timeout: float) -> CommandResult:
        try:
            completed = subprocess.run(
                command,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError as exc:
            raise ProbeUnavailable(f"无法启动 docker: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProbeError(f"容器探针超时（{timeout:.0f}s）") from exc
        return CommandResult(completed.returncode, completed.stdout, completed.stderr)

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult:
        service = "redis" if self.mode == "standalone" else "redis-master"
        script = f'REDISCLI_AUTH="$REDIS_PASSWORD" exec redis-cli --no-auth-warning -n {int(db)} --raw ' + shlex.join(
            args
        )
        return self._run([*self._compose_base(), service, "sh", "-c", script], timeout + 5)

    def celery_ping(self, worker: str, timeout: float) -> CommandResult:
        inspect_timeout = str(max(1, int(timeout)))
        script = (
            "exec celery -A backend.tasks.celery_app.celery_app inspect "
            '--timeout "$1" --destination "celery@$HOSTNAME" ping'
        )
        return self._run([*self._compose_base(), worker, "sh", "-c", script, "sh", inspect_timeout], timeout + 10)


class RuntimeTransport:
    """Real transport: HTTP via urllib, Redis/Celery via `docker compose exec`."""

    def __init__(self, *, root: Path, mode: str, env_file: Path | None = None, timeout: float = 10.0) -> None:
        self._http = HttpTransport(timeout)
        self._docker = DockerCliTransport(root=root, mode=mode, env_file=env_file)

    def http_get(self, url: str, headers: Mapping[str, str], timeout: float) -> HttpResult:
        return self._http.http_get(url, headers, timeout)

    def redis_command(self, db: int, args: Sequence[str], timeout: float) -> CommandResult:
        return self._docker.redis_command(db, args, timeout)

    def celery_ping(self, worker: str, timeout: float) -> CommandResult:
        return self._docker.celery_ping(worker, timeout)
