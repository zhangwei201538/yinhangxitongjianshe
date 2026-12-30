#!/usr/bin/env python3
"""无 Docker 本地六进程运行器：AAM + dev / audit / infra / obs / itsm 六个独立子系统。

一条命令启动 6 个 uvicorn 进程（默认 8181..8186），共用一个全新的临时 SQLite 库，
自动向 AAM 登记 5 个 OIDC 客户端并等待 6 个 /health/ready 就绪。
默认不触碰仓库 data/ 目录；Ctrl+C 统一退出并清理子进程。

用法：
  python deploy/local_subsystems.py
  python deploy/local_subsystems.py --port-base 8181 --no-seed

浏览器访问：http://aam.localhost:8181、http://dev.localhost:8182、
http://audit.localhost:8183、http://infra.localhost:8184、http://obs.localhost:8185、
http://itsm.localhost:8186
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Sequence

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.scripts.sync_aam_clients import sync_clients  # noqa: E402

LOCAL_EMAIL_DOMAINS = "aether-ops.io,bank.internal,bank.local"
ROLE_MAP = '{"admin":"admin","operator":"operator","viewer":"viewer"}'

# key, host, uvicorn module, frontend dist dir name, OIDC client id, OIDC client secret env, local port offset
APPS: list[dict[str, Any]] = [
    {
        "key": "aam",
        "host": "aam.localhost",
        "module": "backend.aam_portal.main:app",
        "dist": "aam",
        "offset": 0,
        "client_id": None,
    },
    {
        "key": "dev",
        "host": "dev.localhost",
        "module": "backend.dev_release_hub.main:app",
        "dist": "dev-release",
        "offset": 1,
        "client_id": "bank-dev-release-hub",
        "secret_env": "DEV_AAM_CLIENT_SECRET",
    },
    {
        "key": "audit",
        "host": "audit.localhost",
        "module": "backend.release_audit_hub.main:app",
        "dist": "release-audit",
        "offset": 2,
        "client_id": "bank-release-audit",
        "secret_env": "AUDIT_AAM_CLIENT_SECRET",
    },
    {
        "key": "infra",
        "host": "infra.localhost",
        "module": "backend.infra_ops.main:app",
        "dist": "infra",
        "offset": 3,
        "client_id": "bank-infra-ops",
        "secret_env": "INFRA_AAM_CLIENT_SECRET",
    },
    {
        "key": "obs",
        "host": "obs.localhost",
        "module": "backend.obs_collab.main:app",
        "dist": "obs",
        "offset": 4,
        "client_id": "bank-observability-collab",
        "secret_env": "OBS_AAM_CLIENT_SECRET",
    },
    {
        "key": "itsm",
        "host": "itsm.localhost",
        "module": "backend.itsm_hub.main:app",
        "dist": "itsm",
        "offset": 5,
        "client_id": "bank-itsm-service-hub",
        "secret_env": "ITSM_AAM_CLIENT_SECRET",
    },
]

CLIENT_NAMES = {
    "bank-dev-release-hub": ("应用与研发交付中心", "DEV-HUB"),
    "bank-release-audit": ("发布审核与合规中心", "REL-AUDIT"),
    "bank-infra-ops": ("基础设施与运维中心", "INFRA-OPS"),
    "bank-observability-collab": ("可观测性与协同中心", "OBS-COLLAB"),
    "bank-itsm-service-hub": ("ITSM 服务管理中心", "ITSM-HUB"),
}


def local_runtime_dirs(run_root: Path) -> dict[str, Path]:
    """Return the per-run mutable runtime directories consumed by all six processes."""
    return {
        "OPS_UPLOAD_DIR": run_root / "uploads",
        "OPS_COMPLIANCE_ARCHIVE_DIR": run_root / "compliance_archives",
        "OPS_SSH_RECORDING_DIR": run_root / "recordings" / "ssh",
    }


def prepare_runtime_dirs(run_root: Path) -> dict[str, Path]:
    """Create an isolated runtime directory tree and return its env value mapping."""
    runtime_dirs = local_runtime_dirs(run_root)
    for path in runtime_dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return runtime_dirs


def runtime_dir_env(run_root: Path) -> dict[str, str]:
    return {key: str(path) for key, path in local_runtime_dirs(run_root).items()}


def local_origins(port_base: int) -> dict[str, str]:
    return {app["key"]: f"http://{app['host']}:{port_base + app['offset']}" for app in APPS}


def resolve_local_admin_password(
    explicit: str | None = None, *, environ: Mapping[str, str] | None = None
) -> tuple[str, bool]:
    """Resolve the local administrator password without shipping a shared credential.

    The runner is intentionally convenient for a developer, so a missing password
    creates a strong one-time value and prints it once at startup.  A fixed default
    would be unsafe even though the database is temporary because copied shell
    history, screenshots, and forwarded ports routinely outlive a local run.
    """
    source = dict(environ if environ is not None else os.environ)
    supplied = (explicit or source.get("OPS_ADMIN_PASS") or "").strip()
    if supplied:
        return supplied, False
    # Add explicit character classes so the generated value also passes the
    # production password policy when it is reused for a local smoke run.
    return f"{secrets.token_urlsafe(24)}Aa1!", True


def local_client_specs(port_base: int, client_secrets: Mapping[str, str]) -> list[dict[str, Any]]:
    origins = local_origins(port_base)
    specs: list[dict[str, Any]] = []
    for app in APPS:
        client_id = app["client_id"]
        if not client_id:
            continue
        name, code = CLIENT_NAMES[client_id]
        specs.append(
            {
                "client_id": client_id,
                "client_name": name,
                "app_code": code,
                "client_secret": client_secrets[client_id],
                "redirect_uri": f"{origins[app['key']]}/api/v1/auth/aam/callback",
                "scopes": "openid profile email roles",
                "require_pkce": True,
                "token_ttl_minutes": 30,
                "owner": "本地演示环境",
            }
        )
    return specs


def build_launch_plan(
    *,
    port_base: int = 8181,
    admin_user: str = "admin",
    admin_pass: str | None = None,
    seed_demo: bool = True,
    run_collector: bool = True,
    database_url: str | None = None,
    secret_key: str | None = None,
    data_key: str | None = None,
    client_secrets: Mapping[str, str] | None = None,
    base_dir: Path | None = None,
    parent_env: Mapping[str, str] | None = None,
    runtime_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Build the six process definitions (pure; used by main and offline tests)."""
    root = Path(base_dir or ROOT)
    resolved_admin_pass, _ = resolve_local_admin_password(admin_pass, environ=parent_env)
    origins = local_origins(port_base)
    secrets_map = dict(
        client_secrets or {app["client_id"]: secrets.token_urlsafe(24) for app in APPS if app["client_id"]}
    )
    db_url = (
        database_url or f"sqlite:///{(Path(tempfile.gettempdir()) / 'dsh-local-subsystems-placeholder.db').as_posix()}"
    )
    shared_secret = secret_key or secrets.token_urlsafe(48)
    shared_data_key = data_key or secrets.token_urlsafe(48)
    base_env = {
        k: v for k, v in dict(parent_env if parent_env is not None else os.environ).items() if not k.startswith("OPS_")
    }
    # Callers that only inspect the pure plan still get one shared, non-repository
    # runtime root; the real runner allocates and prepares it in ``run``.
    plan_runtime_root = runtime_dir or (Path(tempfile.gettempdir()) / f"dsh-local-subsystems-{secrets.token_hex(6)}")
    runtime_dirs = runtime_dir_env(plan_runtime_root)
    post_logout = ",".join(origins.values())
    plan: list[dict[str, Any]] = []
    for app in APPS:
        port = port_base + app["offset"]
        origin = origins[app["key"]]
        dist = root / "frontend" / "dist" / app["dist"]
        env = dict(base_env)
        env.update(
            {
                **runtime_dirs,
                "OPS_ENV": "development",
                "OPS_DATABASE_URL": db_url,
                "OPS_SECRET_KEY": shared_secret,
                "OPS_DATA_KEY": shared_data_key,
                "OPS_ADMIN_USER": admin_user,
                "OPS_ADMIN_PASS": resolved_admin_pass,
                "OPS_SEED_DEMO": "true" if seed_demo else "false",
                "OPS_RUN_COLLECTOR": "false",
                "OPS_REMOTE_METRICS_ENABLED": "false",
                "OPS_REGISTRY_MODE": "simulation",
                "OPS_ALLOW_LOCAL_EXEC": "false",
                "OPS_FRONTEND_DIST": str(dist),
                "OPS_CORS_ORIGINS": ",".join(origins.values()),
                "OPS_FORWARDED_ALLOW_IPS": "127.0.0.1",
            }
        )
        if app["key"] == "aam":
            env.update(
                {
                    "OPS_AAM_ENABLED": "false",
                    "OPS_AAM_REQUIRED": "false",
                    "OPS_AAM_DEV_AUTO_APPROVE": "false",
                    "OPS_AAM_POST_LOGOUT_REDIRECTS": post_logout,
                }
            )
        else:
            env.update(
                {
                    "OPS_AAM_ENABLED": "true",
                    "OPS_AAM_REQUIRED": "true",
                    "OPS_AAM_PROVIDER_NAME": "AAM",
                    "OPS_AAM_AUTHORIZATION_URL": f"{origins['aam']}/oauth/authorize",
                    "OPS_AAM_TOKEN_URL": f"http://127.0.0.1:{port_base}/oauth/token",
                    "OPS_AAM_USERINFO_URL": f"http://127.0.0.1:{port_base}/oauth/userinfo",
                    "OPS_AAM_JWKS_URL": f"http://127.0.0.1:{port_base}/.well-known/jwks.json",
                    "OPS_AAM_ISSUER": "",
                    # Server-to-server dual-control verification (SSH/batch hard gate) points at
                    # the local AAM process; in compose it derives from OPS_AAM_ISSUER instead.
                    "OPS_AAM_DUAL_CONTROL_VERIFY_URL": f"http://127.0.0.1:{port_base}/api/v1/aam/dual-control/verify",
                    "OPS_AAM_CLIENT_ID": app["client_id"],
                    "OPS_AAM_CLIENT_SECRET": secrets_map[app["client_id"]],
                    "OPS_AAM_REDIRECT_URI": f"{origin}/api/v1/auth/aam/callback",
                    "OPS_AAM_SCOPES": "openid profile email roles",
                    "OPS_AAM_USERNAME_CLAIM": "preferred_username",
                    "OPS_AAM_DISPLAY_NAME_CLAIM": "name",
                    "OPS_AAM_EMAIL_CLAIM": "email",
                    "OPS_AAM_ROLE_CLAIM": "role",
                    "OPS_AAM_ROLE_MAP": ROLE_MAP,
                    "OPS_AAM_DEFAULT_ROLE": "viewer",
                    "OPS_AAM_ALLOWED_EMAIL_DOMAINS": LOCAL_EMAIL_DOMAINS,
                    "OPS_AAM_AUTO_CREATE_USERS": "true",
                    "OPS_AAM_TOKEN_AUTH_METHOD": "client_secret_basic",
                    "OPS_AAM_PKCE": "true",
                    "OPS_AAM_VERIFY_TLS": "true",
                    "OPS_AAM_HTTP_TIMEOUT": "10",
                }
            )
        plan.append(
            {
                "key": app["key"],
                "host": app["host"],
                "origin": origin,
                "port": port,
                "module": app["module"],
                "dist": dist,
                "client_id": app["client_id"],
                "env": env,
            }
        )
    return plan


def _ready(url: str) -> bool:
    try:
        resp = httpx.get(url, timeout=1.5, trust_env=False)
        return resp.status_code == 200
    except Exception:
        return False


def _wait_ready(proc: subprocess.Popen, url: str, label: str, timeout: float) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{label} 进程提前退出（exit={proc.returncode}）")
        if _ready(url):
            return
        time.sleep(0.4)
    raise RuntimeError(f"等待 {label} 就绪超时：{url}")


def _spawn(entry: dict[str, Any], root: Path) -> subprocess.Popen:
    if entry.get("kind") == "scheduler":
        cmd = [sys.executable, "-m", entry["module"]]
    else:
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            entry["module"],
            "--host",
            "127.0.0.1",
            "--port",
            str(entry["port"]),
            "--proxy-headers",
            "--forwarded-allow-ips",
            "127.0.0.1",
        ]
    kwargs: dict[str, Any] = {"cwd": str(root), "env": entry["env"]}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen(cmd, **kwargs)


class StaleDist(NamedTuple):
    key: str
    index_path: Path
    dist_mtime: float
    source_mtime: float
    source_path: Path


def _format_mtime(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def latest_frontend_source(frontend_dir: Path) -> Optional[tuple[float, Path]]:
    """Return (mtime, path) of the newest shared frontend source file, or None if undeterminable."""
    src_dir = frontend_dir / "src"
    if not src_dir.is_dir():
        return None
    candidates: list[Path] = []
    for base in (src_dir, frontend_dir / "apps"):
        if base.is_dir():
            candidates.extend(path for path in base.rglob("*") if path.is_file() and "node_modules" not in path.parts)
    for name in ("package.json", "vite.config.ts"):
        direct = frontend_dir / name
        if direct.is_file():
            candidates.append(direct)
    if not candidates:
        return None
    newest = max(candidates, key=lambda path: path.stat().st_mtime)
    return newest.stat().st_mtime, newest


def find_stale_dists(
    root: Path, plan: Sequence[Mapping[str, Any]]
) -> tuple[list[StaleDist], tuple[float, Path] | None]:
    """Compare every dist index.html mtime with the newest shared frontend source file."""
    source = latest_frontend_source(root / "frontend")
    if source is None:
        return [], None
    source_mtime, source_path = source
    stale: list[StaleDist] = []
    for entry in plan:
        index_path = Path(entry["dist"]) / "index.html"
        try:
            dist_mtime = index_path.stat().st_mtime
        except OSError:
            continue
        if dist_mtime < source_mtime:
            stale.append(
                StaleDist(
                    key=str(entry["key"]),
                    index_path=index_path,
                    dist_mtime=dist_mtime,
                    source_mtime=source_mtime,
                    source_path=source_path,
                )
            )
    return stale, source


def _stop_all(procs: list[subprocess.Popen]) -> None:
    for proc in procs:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    deadline = time.time() + 45
    for proc in procs:
        remaining = max(0.1, deadline - time.time())
        if proc.poll() is None:
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass


def run(args: argparse.Namespace) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(line_buffering=True)  # type: ignore[attr-defined]
        except Exception:
            pass
    port_base = int(args.port_base)
    max_port_base = 65535 - (len(APPS) - 1)
    if not (1024 <= port_base <= max_port_base):
        print(f"--port-base 必须在 1024..{max_port_base} 之间（需要连续 {len(APPS)} 个端口）", file=sys.stderr)
        return 2
    temp_dir = Path(tempfile.mkdtemp(prefix="dsh-local-subsystems-"))
    prepare_runtime_dirs(temp_dir)
    db_path = temp_dir / "ops_center.db"
    database_url = f"sqlite:///{db_path.as_posix()}"
    admin_pass, generated_password = resolve_local_admin_password(args.admin_pass)
    client_secrets = {app["client_id"]: secrets.token_urlsafe(24) for app in APPS if app["client_id"]}
    plan = build_launch_plan(
        port_base=port_base,
        admin_user="admin",
        admin_pass=admin_pass,
        seed_demo=not args.no_seed,
        run_collector=not args.no_collector,
        database_url=database_url,
        client_secrets=client_secrets,
        runtime_dir=temp_dir,
    )
    if not args.skip_dist_check:
        missing_entries = [entry for entry in plan if not (entry["dist"] / "index.html").is_file()]
        # D-89: the ITSM frontend dist is delivered by the antigravity workstream.
        # Before it lands, health/ready and every delivered SPA stay strict; the ITSM
        # missing artifact is disclosed here and its SPA checks are reported as deferred
        # (never passed) by smoke_subsystems.py.
        deferred = [entry for entry in missing_entries if entry["key"] == "itsm"]
        missing = [str(entry["dist"]) for entry in missing_entries if entry["key"] != "itsm"]
        for entry in deferred:
            print(
                f"[pending] {entry['key']} 前端构建产物尚未交付：{entry['dist']}/index.html"
                "（其余 5 个 SPA 存在性/新鲜度仍严格检查；smoke 的 ITSM SPA 项明确列为 deferred）",
                file=sys.stderr,
            )
        if missing:
            print("前端构建产物缺失，请先执行：cd frontend && npm ci && npm run build", file=sys.stderr)
            for item in missing:
                print(f"  缺少：{item}/index.html", file=sys.stderr)
            shutil.rmtree(temp_dir, ignore_errors=True)
            return 2
        stale, source = find_stale_dists(ROOT, plan)
        if source is None:
            print("[warning] 无法判定前端 dist 新鲜度（未找到 frontend/src 共享源码），跳过新鲜度检查", file=sys.stderr)
        elif stale:
            allow_stale = bool(getattr(args, "allow_stale_dist", False))
            stream = sys.stderr
            if allow_stale:
                print("[warning] 前端 dist 落后于源码（--allow-stale-dist 放行，仅警告）：", file=stream)
            else:
                print("前端构建产物已过期，请先执行：cd frontend && npm ci && npm run build", file=stream)
            for item in stale:
                print(
                    f"stale: {item.key} (dist {_format_mtime(item.dist_mtime)} < 源码 "
                    f"{_format_mtime(item.source_mtime)} {_display_path(item.source_path, ROOT)})",
                    file=stream,
                )
            if not allow_stale:
                shutil.rmtree(temp_dir, ignore_errors=True)
                return 2

    print("=" * 72)
    print("AETHER 六子系统本地运行器（AAM OIDC/PKCE 单点登录）")
    print(f"临时数据库：{db_path}（不触碰仓库 data/）")
    if not args.no_seed:
        print("演示数据：OPS_SEED_DEMO=true（仅本地演示，非生产）")
    if generated_password:
        print(
            f"管理员登录：admin / {admin_pass}（本次运行随机生成，退出后失效；"
            "可用 --admin-pass 或 OPS_ADMIN_PASS 固定）"
        )
    else:
        print("管理员登录：admin / ********（来自 --admin-pass / OPS_ADMIN_PASS）")
    print("=" * 72)

    procs: list[subprocess.Popen] = []
    exit_code = 0
    try:
        # 先启动 AAM（身份提供方，负责初始化共享数据库/演示数据与 OIDC 客户端同步）。
        aam_entry = plan[0]
        print(f"[start] {aam_entry['host']}:{aam_entry['port']} → {aam_entry['module']}")
        aam_proc = _spawn(aam_entry, ROOT)
        procs.append(aam_proc)
        _wait_ready(aam_proc, f"http://127.0.0.1:{port_base}/health/ready", "aam", args.timeout)

        specs = local_client_specs(port_base, client_secrets)
        synced = sync_clients(f"http://127.0.0.1:{port_base}", "admin", admin_pass, specs)
        for line in synced:
            print(f"[sync] {line}")

        for entry in plan[1:]:
            print(f"[start] {entry['host']}:{entry['port']} → {entry['module']}")
            proc = _spawn(entry, ROOT)
            procs.append(proc)
            # Each standalone host performs its first seed alone; subsequent hosts
            # join an already initialized temporary database.
            _wait_ready(proc, f"http://127.0.0.1:{entry['port']}/health/ready", entry["key"], args.timeout)

        running_entries = list(plan)
        if not args.no_collector:
            scheduler_env = dict(plan[0]["env"])
            scheduler_env["OPS_RUN_COLLECTOR"] = "true"
            scheduler_env["OPS_SCHEDULER_HEARTBEAT_FILE"] = str(temp_dir / "scheduler_health.json")
            scheduler_entry = {
                "key": "scheduler",
                "kind": "scheduler",
                "module": "backend.scheduler",
                "env": scheduler_env,
            }
            print("[start] scheduler → backend.scheduler（唯一采集者）")
            scheduler_proc = _spawn(scheduler_entry, ROOT)
            procs.append(scheduler_proc)
            running_entries.append(scheduler_entry)
            deadline = time.time() + min(15.0, args.timeout)
            while time.time() < deadline and scheduler_proc.poll() is None:
                if (temp_dir / "scheduler_health.json").is_file():
                    break
                time.sleep(0.2)
            if scheduler_proc.poll() is not None or not (temp_dir / "scheduler_health.json").is_file():
                raise RuntimeError("唯一 scheduler 未能写入健康心跳")

        print("\n6 个子系统已就绪（Ctrl+C 统一退出；采集由恰好一个 scheduler 负责）：")
        for entry in plan:
            print(f"  {entry['key']:5s} {entry['origin']}/  → {entry['module']}")
        print("\n登录提示：首次访问任意业务子系统会自动跳转 AAM 登录页，使用 admin 与上面的管理员口令；")
        print("在 AAM 登录一次后，其余子系统将直接免密进入。")
        print("冒烟测试（另开终端）：python deploy/smoke_subsystems.py --local --admin-pass <管理员口令>")

        while True:
            time.sleep(0.5)
            dead = [
                (entry["key"], proc.returncode)
                for entry, proc in zip(running_entries, procs, strict=True)
                if proc.poll() is not None
            ]
            if dead:
                print(f"\n[error] 子系统进程已退出：{dead}", file=sys.stderr)
                exit_code = 1
                break
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在统一退出 6 个子系统…")
    except Exception as exc:  # noqa: BLE001
        print(f"\n[error] {exc}", file=sys.stderr)
        exit_code = 1
    finally:
        _stop_all(procs)
        if not args.keep_data:
            shutil.rmtree(temp_dir, ignore_errors=True)
        else:
            print(f"已保留临时数据目录：{temp_dir}")
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="AETHER 六子系统本地运行器（无 Docker）")
    parser.add_argument("--port-base", type=int, default=8181, help="AAM 端口，其余依次 +1..+5（默认 8181）")
    parser.add_argument(
        "--admin-pass", default="", help="管理员 admin 的本地口令（可选；未提供时生成一次性随机口令）"
    )
    parser.add_argument("--no-seed", action="store_true", help="关闭演示数据种子（OPS_SEED_DEMO=false）")
    parser.add_argument("--no-collector", action="store_true", help="关闭采集循环（OPS_RUN_COLLECTOR=false）")
    parser.add_argument("--timeout", type=float, default=90.0, help="每个子系统健康检查等待秒数（默认 90）")
    parser.add_argument("--keep-data", action="store_true", help="退出后保留临时 SQLite 目录用于排障")
    parser.add_argument("--skip-dist-check", action="store_true", help="跳过前端 dist 存在性与新鲜度检查（仅后端排障）")
    parser.add_argument(
        "--allow-stale-dist",
        action="store_true",
        help="前端 dist 落后于源码时只警告不失败（默认退出码 2 并提示重建：cd frontend && npm ci && npm run build）",
    )
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
