import json
import logging
import os
import platform
import secrets
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from typing import Dict, List, Optional, Tuple

import paramiko
import psutil
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.database import SessionLocal
from backend.core.redaction import redact_sensitive_text
from backend.core.time_utils import utc_now
from backend.models.models import BatchJob, BatchJobResult, ServerAsset
from backend.services.audit_service import record_audit
from backend.services.ssh_hostkeys import (
    SSHHostKeyError,
    create_ssh_client,
    fingerprint,
    record_host_key_error,
    record_host_key_mismatch,
)
from backend.services.ssh_service import SSHCommandTimeout, exec_command_bounded, load_ssh_private_key
from backend.services.terminal_audit import sanitize_exec_env

logger = logging.getLogger("uvicorn.error")


class BatchDispatchError(RuntimeError):
    """Broker submission failed; the job is failed durably and the API returns 503."""


# Mirrored by frontend/src/utils/batchPolling.ts.
TERMINAL_JOB_STATUSES = ("completed", "partial_failed", "failed")

# Two independent pools: slow per-host work must never occupy every worker that
# job dispatch needs. Sizes are taken from settings and re-created if the
# configured limit changes (tests change it at runtime; production does not).
_POOL_LOCK = threading.Lock()
_JOB_EXECUTOR: Optional[ThreadPoolExecutor] = None
_HOST_EXECUTOR: Optional[ThreadPoolExecutor] = None
_JOB_EXECUTOR_WORKERS: Optional[int] = None
_HOST_EXECUTOR_WORKERS: Optional[int] = None

# Thread-safe counter of submitted-but-not-finished async-pool jobs
# (queued + running). Used to enforce OPS_BATCH_MAX_QUEUED_JOBS.
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_JOBS = 0


def _get_job_executor() -> ThreadPoolExecutor:
    global _JOB_EXECUTOR, _JOB_EXECUTOR_WORKERS
    with _POOL_LOCK:
        workers = max(1, int(settings.BATCH_MAX_CONCURRENT_JOBS))
        if _JOB_EXECUTOR is None or _JOB_EXECUTOR_WORKERS != workers:
            if _JOB_EXECUTOR is not None:
                _JOB_EXECUTOR.shutdown(wait=False)
            _JOB_EXECUTOR = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="batch-job")
            _JOB_EXECUTOR_WORKERS = workers
        return _JOB_EXECUTOR


def _get_host_executor() -> ThreadPoolExecutor:
    global _HOST_EXECUTOR, _HOST_EXECUTOR_WORKERS
    with _POOL_LOCK:
        workers = max(1, int(settings.BATCH_MAX_CONCURRENT_HOSTS))
        if _HOST_EXECUTOR is None or _HOST_EXECUTOR_WORKERS != workers:
            if _HOST_EXECUTOR is not None:
                _HOST_EXECUTOR.shutdown(wait=False)
            _HOST_EXECUTOR = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="batch-host")
            _HOST_EXECUTOR_WORKERS = workers
        return _HOST_EXECUTOR


def shutdown_batch_executors(wait: bool = True) -> None:
    """Shut down module-level pools. Used by tests; production keeps them alive."""
    global _JOB_EXECUTOR, _HOST_EXECUTOR, _JOB_EXECUTOR_WORKERS, _HOST_EXECUTOR_WORKERS
    with _POOL_LOCK:
        executors = [ex for ex in (_JOB_EXECUTOR, _HOST_EXECUTOR) if ex is not None]
        _JOB_EXECUTOR = None
        _HOST_EXECUTOR = None
        _JOB_EXECUTOR_WORKERS = None
        _HOST_EXECUTOR_WORKERS = None
    for executor in executors:
        executor.shutdown(wait=wait, cancel_futures=True)


def _queue_limit() -> int:
    return max(1, settings.BATCH_MAX_QUEUED_JOBS)


def get_inflight_job_count() -> int:
    with _INFLIGHT_LOCK:
        return _INFLIGHT_JOBS


def reserve_batch_slot() -> bool:
    """Atomically reserve a queued/running slot; False means the queue is full."""
    global _INFLIGHT_JOBS
    with _INFLIGHT_LOCK:
        if _INFLIGHT_JOBS >= _queue_limit():
            return False
        _INFLIGHT_JOBS += 1
        return True


def release_batch_slot() -> None:
    global _INFLIGHT_JOBS
    with _INFLIGHT_LOCK:
        if _INFLIGHT_JOBS > 0:
            _INFLIGHT_JOBS -= 1


def _terminate_local_process_tree(proc: subprocess.Popen) -> None:
    """Terminate the whole process group/tree so children cannot outlive the job."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _read_stream_bounded(stream, limit: int, sink: List[str], done: threading.Event) -> None:
    """Drain a pipe continuously but retain at most `limit` bytes (prevents OOM)."""
    size = 0
    try:
        while True:
            chunk = stream.read(1024)
            if not chunk:
                break
            if size < limit:
                take = min(len(chunk), limit - size)
                sink.append(chunk[:take])
                size += take
    except Exception:
        # Stream closed underneath us when the timeout path force-closes pipes.
        pass
    finally:
        done.set()


def _execute_local(command: str, timeout: int = 20) -> Tuple[int, str, str]:
    if os.name == "nt":
        low = command.strip().lower()
        if low.startswith("uname"):
            u = platform.uname()
            return 0, f"{u.system} {u.node} {u.release} {u.version} {u.machine}\n", ""
        if low in ("uptime", "w"):
            up_sec = int(time.time() - psutil.boot_time())
            hrs, rem = divmod(up_sec, 3600)
            mins, _ = divmod(rem, 60)
            return 0, f"up {hrs} hours, {mins} minutes | CPU: {psutil.cpu_percent()}%\n", ""
        if low.startswith("df"):
            du = psutil.disk_usage("/")
            gb = 1024**3
            return (
                0,
                (
                    "Filesystem      Size  Used Avail Use% Mounted on\n"
                    f"LocalDisk     {du.total / gb:5.0f}G {du.used / gb:4.0f}G "
                    f"{du.free / gb:4.0f}G  {du.percent:.0f}% /\n"
                ),
                "",
            )
        if low.startswith("free"):
            vm = psutil.virtual_memory()
            mb = 1024**2
            return (
                0,
                (
                    "               total        used        free   available\n"
                    f"Mem:          {vm.total // mb:>6}      {vm.used // mb:>6}      "
                    f"{vm.free // mb:>6}      {vm.available // mb:>6}\n"
                ),
                "",
            )

    session_kwargs = {"start_new_session": True} if os.name != "nt" else {}
    # Never let an operator command inherit backend secrets (OPS_SECRET_KEY,
    # OPS_DATA_KEY, OPS_DATABASE_URL, REDIS_PASSWORD, ...) from the service env.
    cleaned_env = sanitize_exec_env(os.environ)
    try:
        proc = subprocess.Popen(
            command,
            # shell=True is intentional here: command is guard-assessed and restricted to approved executors.
            shell=True,  # nosec B602
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=cleaned_env,
            **session_kwargs,
        )
    except Exception as exc:
        return 1, "", str(exc)

    stdout_parts: List[str] = []
    stderr_parts: List[str] = []
    stdout_done = threading.Event()
    stderr_done = threading.Event()
    stdout_thread = threading.Thread(
        target=_read_stream_bounded,
        args=(proc.stdout, 8000, stdout_parts, stdout_done),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_read_stream_bounded,
        args=(proc.stderr, 4000, stderr_parts, stderr_done),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_local_process_tree(proc)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    finally:
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)
        # 读取线程超时未结束说明子进程仍有未关闭的管道句柄；关闭它们避免泄漏。
        if not stdout_done.is_set() and proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
        if not stderr_done.is_set() and proc.stderr is not None:
            try:
                proc.stderr.close()
            except Exception:
                pass

    out = "".join(stdout_parts)
    err = "".join(stderr_parts)
    if timed_out:
        return 124, out, (err + f"\n命令执行超时 (>{timeout}s)").strip()
    return int(proc.returncode or 0), out, err


def _execute_paramiko_ssh(
    asset: ServerAsset, command: str, timeout: int = 20, operator: str = "system"
) -> Tuple[int, str, str]:
    try:
        client = create_ssh_client(
            asset.ip,
            asset.port,
            expected_fingerprint=getattr(asset, "ssh_host_key_fingerprint", ""),
        )
    except Exception as exc:
        return 255, "", f"SSH 主机密钥配置加载失败 ({asset.ip}:{asset.port}): {exc}"
    try:
        connect_kwargs = {
            "hostname": asset.ip,
            "port": asset.port,
            "username": asset.ssh_user or "root",
            "timeout": 8,
            "banner_timeout": 8,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if asset.auth_type == "key":
            if not asset.ssh_key:
                return 255, "", "SSH key 资产未配置私钥，拒绝连接"
            connect_kwargs["pkey"] = load_ssh_private_key(asset.ssh_key)
        elif asset.auth_type == "password":
            if not asset.ssh_password:
                return 255, "", "SSH password 资产未配置密码，拒绝连接"
            connect_kwargs["password"] = asset.ssh_password
        else:
            return 255, "", f"不支持的远程认证类型: {asset.auth_type}"

        client.connect(**connect_kwargs)
        code, stdout, stderr = exec_command_bounded(client, command, timeout)
        return code, redact_sensitive_text(stdout), redact_sensitive_text(stderr)
    except SSHCommandTimeout:
        return 124, "", f"命令执行超时 (>{timeout}s)"
    except SSHHostKeyError as exc:
        record_host_key_error(operator, asset.ip, asset.port, exc)
        prefix = "SSH 主机密钥未确认" if exc.reason == "unknown" else "SSH 主机密钥不匹配"
        return 255, "", f"{prefix}，已拒绝连接 ({asset.ip}:{asset.port})"
    except paramiko.BadHostKeyException as exc:
        record_host_key_mismatch(operator, asset.ip, asset.port, exc.expected_key, exc.key)
        return (
            255,
            "",
            (
                f"SSH 主机密钥不匹配，可能存在中间人攻击 ({asset.ip}:{asset.port}; "
                f"期望指纹={fingerprint(exc.expected_key)}; 实际指纹={fingerprint(exc.key)})"
            ),
        )
    except paramiko.SSHException as exc:
        return 255, "", redact_sensitive_text(f"SSH 连接/执行失败 ({asset.ip}:{asset.port}): {exc}")
    except Exception as exc:
        return 255, "", redact_sensitive_text(f"SSH 连接/执行失败 ({asset.ip}:{asset.port}): {exc}")
    finally:
        client.close()


def _execute_simulated(asset: ServerAsset, command: str) -> Tuple[int, str, str]:
    if asset.status == "offline":
        return 255, "", f"ssh: connect to host {asset.ip} port {asset.port}: Connection timed out"

    cmd_clean = command.strip()
    lower = cmd_clean.lower()
    if lower in ("uptime", "w"):
        return (
            0,
            f" 11:54:02 up 48 days, 14:22,  1 user,  load average: {asset.load_avg:.2f}, "
            f"{asset.load_avg * 0.92:.2f}, {asset.load_avg * 0.85:.2f}\n",
            "",
        )
    if lower.startswith("uname"):
        return (
            0,
            f"Linux {asset.hostname} 6.5.0-28-generic #29~22.04.1-Ubuntu SMP PREEMPT_DYNAMIC x86_64 GNU/Linux\n",
            "",
        )
    if lower.startswith("hostname"):
        return 0, f"{asset.hostname}\n", ""
    if lower.startswith("df"):
        used = round(asset.disk_gb * asset.disk_usage / 100.0, 1)
        avail = round(asset.disk_gb - used, 1)
        return (
            0,
            (
                "Filesystem      Size  Used Avail Use% Mounted on\n"
                f"/dev/nvme0n1p1  {asset.disk_gb:.0f}G  {used:.0f}G  {avail:.0f}G  {asset.disk_usage:.0f}% /\n"
            ),
            "",
        )
    if lower.startswith("free"):
        used_m = int(asset.memory_gb * 1024 * asset.mem_usage / 100.0)
        tot_m = int(asset.memory_gb * 1024)
        free_m = tot_m - used_m
        return (
            0,
            (
                "               total        used        free      shared  buff/cache   available\n"
                f"Mem:          {tot_m:>6}      {used_m:>6}      {free_m:>6}        "
                f"1024       12288      {free_m + 8192:>6}\n"
            ),
            "",
        )
    if lower.startswith("whoami"):
        return 0, f"{asset.ssh_user}\n", ""
    if lower.startswith("echo "):
        return 0, cmd_clean[5:].strip("'\"") + "\n", ""
    if "systemctl status" in lower or "ps aux" in lower:
        try:
            svcs = json.loads(asset.services_json or "{}")
        except Exception:
            svcs = {}
        lines = [
            f"● {k}.service - Active: active (running)" if v == "up" else f"○ {k}.service - Inactive (dead)"
            for k, v in svcs.items()
        ]
        return 0, ("\n".join(lines) or "All services healthy") + "\n", ""

    return (
        0,
        (
            f"[{asset.hostname} ({asset.ip})] Executed successfully:\n"
            f"$ {cmd_clean}\n"
            f"-> OK (CPU: {asset.cpu_usage}%, MEM: {asset.mem_usage}%, Load: {asset.load_avg})\n"
        ),
        "",
    )


def _run_on_single_asset(asset_snapshot: Dict, command: str, operator: str = "system") -> Dict:
    t0 = time.time()

    # Lightweight object proxy
    class _A:
        pass

    a = _A()
    for k, v in asset_snapshot.items():
        setattr(a, k, v)

    if a.auth_type == "local":
        code, out, err = _execute_local(command)
    elif a.auth_type in ("password", "key"):
        code, out, err = _execute_paramiko_ssh(a, command, operator=operator)
    else:
        time.sleep(0.15)
        code, out, err = _execute_simulated(a, command)

    duration_ms = int((time.time() - t0) * 1000)
    return {
        "asset_id": a.id,
        "hostname": a.hostname,
        "ip": a.ip,
        "status": "success" if code == 0 else "failed",
        "exit_code": code,
        "stdout": redact_sensitive_text(out),
        "stderr": redact_sensitive_text(err),
        "duration_ms": duration_ms,
    }


def _asset_snapshot(asset: ServerAsset) -> Dict:
    return {
        "id": asset.id,
        "hostname": asset.hostname,
        "ip": asset.ip,
        "port": asset.port,
        "ssh_user": asset.ssh_user,
        "auth_type": asset.auth_type,
        "ssh_password": asset.ssh_password,
        "ssh_key": asset.ssh_key,
        "ssh_host_key_fingerprint": getattr(asset, "ssh_host_key_fingerprint", "") or "",
        "status": asset.status,
        "cpu_usage": asset.cpu_usage,
        "mem_usage": asset.mem_usage,
        "disk_usage": asset.disk_usage,
        "disk_gb": asset.disk_gb,
        "memory_gb": asset.memory_gb,
        "load_avg": asset.load_avg,
        "services_json": asset.services_json,
    }


def _load_job_context(
    job_id: int, *, resume: bool = False, claim_stale_seconds: Optional[int] = None
) -> Optional[Dict]:
    """Claim pending work, or explicitly resume incomplete hosts after a crash."""
    db: Session = SessionLocal()
    try:
        token = secrets.token_urlsafe(24)
        claimed_at = utc_now()
        claimed = (
            db.query(BatchJob)
            .filter(BatchJob.id == job_id, BatchJob.status == "pending")
            .update(
                {BatchJob.status: "running", BatchJob.claim_token: token, BatchJob.claimed_at: claimed_at},
                synchronize_session=False,
            )
        )
        db.commit()
        if not claimed:
            if not resume:
                logger.info("批量任务已被抢占或非 pending 状态，跳过重复执行 job_id=%s", job_id)
                return None
            # Hold the row/database write lock across read+CAS. Without it two
            # crash recoverers can both read the old token before either commits.
            if db.get_bind().dialect.name == "sqlite":
                db.execute(text("BEGIN IMMEDIATE"))
            previous = (
                db.query(BatchJob)
                .with_for_update()
                .filter(BatchJob.id == job_id, BatchJob.status == "running")
                .first()
            )
            if previous is None:
                return None
            # Explicit resume is fenced by the old-token CAS below. A zero default
            # supports immediate crash recovery; queued callers never use resume.
            stale_after = 0 if claim_stale_seconds is None else max(0, claim_stale_seconds)
            resume_before = claimed_at - timedelta(seconds=stale_after)
            claim_filter = (
                (BatchJob.claimed_at <= resume_before)
                | (BatchJob.claimed_at.is_(None))
                | (BatchJob.claim_token.is_(None))
            )
            resumed = (
                db.query(BatchJob)
                .filter(
                    BatchJob.id == job_id,
                    BatchJob.status == "running",
                    BatchJob.claim_token == previous.claim_token,
                    claim_filter,
                )
                .update(
                    {BatchJob.claim_token: token, BatchJob.claimed_at: claimed_at},
                    synchronize_session=False,
                )
            )
            db.commit()
            if not resumed:
                return None

        job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
        if not job:
            return None

        target_ids = json.loads(job.target_asset_ids or "[]")
        assets = db.query(ServerAsset).filter(ServerAsset.id.in_(target_ids)).all()
        asset_map = {asset.id: asset for asset in assets}
        existing = db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id).all()
        completed_assets = {row.asset_id for row in existing if row.asset_id is not None}
        completed_missing = {row.hostname for row in existing if row.asset_id is None}
        snapshots = []
        missing_results = []
        for target_id in target_ids:
            asset = asset_map.get(target_id)
            if asset is not None:
                if target_id not in completed_assets:
                    snapshots.append(_asset_snapshot(asset))
                continue
            hostname = f"missing:{target_id}"
            if hostname not in completed_missing:
                missing_results.append(
                    {
                        "asset_id": None,
                        "hostname": hostname,
                        "ip": "",
                        "status": "failed",
                        "exit_code": 404,
                        "stdout": "",
                        "stderr": f"目标资产 {target_id} 在执行前已删除或不存在",
                        "duration_ms": 0,
                    }
                )
        return {
            "id": job.id,
            "name": job.name,
            "command": job.command,
            "operator": job.operator,
            "claim_token": token,
            "total_targets": job.total_targets,
            "target_ids": target_ids,
            "snapshots": snapshots,
            "missing_results": missing_results,
        }
    finally:
        db.close()


def _execute_on_hosts(snapshots: List[Dict], command: str, operator: str = "system", on_result=None) -> List[Dict]:
    """Fan out to the dedicated host pool. One host's exception never aborts others."""
    if not snapshots:
        return []
    executor = _get_host_executor()
    futures = {executor.submit(_run_on_single_asset, snap, command, operator): snap for snap in snapshots}
    results: List[Dict] = []
    for fut in as_completed(futures):
        snapshot = futures[fut]
        try:
            result = fut.result()
            if on_result is not None:
                on_result(result)
            results.append(result)
        except Exception as exc:
            result = {
                "asset_id": snapshot.get("id"),
                "hostname": snapshot.get("hostname"),
                "ip": snapshot.get("ip"),
                "status": "failed",
                "exit_code": 255,
                "stdout": "",
                "stderr": redact_sensitive_text(f"主机执行异常: {exc}")[:4000],
                "duration_ms": 0,
            }
            if on_result is not None:
                on_result(result)
            results.append(result)
    return results


def _persist_host_result(job_id: int, result: Dict, claim_token: Optional[str] = None) -> None:
    """Persist one host result immediately; resume never repeats a recorded host."""
    db: Session = SessionLocal()
    try:
        if claim_token is not None:
            claimed = db.query(BatchJob).filter(BatchJob.id == job_id, BatchJob.claim_token == claim_token).first()
            if claimed is None:
                return
            claimed.claimed_at = utc_now()
        query = db.query(BatchJobResult).filter(BatchJobResult.job_id == job_id)
        if result.get("asset_id") is not None:
            query = query.filter(BatchJobResult.asset_id == result["asset_id"])
        else:
            query = query.filter(BatchJobResult.hostname == result.get("hostname"))
        if query.first() is not None:
            return
        db.add(
            BatchJobResult(
                job_id=job_id,
                asset_id=result.get("asset_id"),
                hostname=result.get("hostname"),
                ip=result.get("ip"),
                status=result["status"],
                exit_code=result.get("exit_code"),
                stdout=result.get("stdout") or "",
                stderr=result.get("stderr") or "",
                duration_ms=result.get("duration_ms") or 0,
                executed_at=utc_now(),
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
    finally:
        db.close()


def _persist_job_results(
    context: Dict, results: List[Dict], duration_ms: int, *, results_persisted: bool = False
) -> None:
    """Second short session: write per-host results, final counters/status, and audit.

    The status/counters update is guarded by `status NOT IN terminal` so a result
    arriving after the watchdog already marked the job failed/timeout cannot
    overwrite that terminal state.
    """
    db: Session = SessionLocal()
    try:
        updated = (
            db.query(BatchJob)
            .filter(
                BatchJob.id == context["id"],
                BatchJob.status.notin_(TERMINAL_JOB_STATUSES),
                BatchJob.claim_token == context.get("claim_token"),
            )
            .update(
                {
                    BatchJob.duration_ms: duration_ms,
                },
                synchronize_session=False,
            )
        )
        if not updated:
            db.rollback()
            logger.warning(
                "批量任务已处于终态，跳过结果覆写 job_id=%s（watchdog 可能已标记超时失败）",
                context["id"],
            )
            return

        if not results_persisted:
            for res in results:
                exists = (
                    db.query(BatchJobResult)
                    .filter(
                        BatchJobResult.job_id == context["id"],
                        BatchJobResult.hostname == res.get("hostname"),
                    )
                    .first()
                )
                if exists is None:
                    db.add(
                        BatchJobResult(
                            job_id=context["id"],
                            asset_id=res["asset_id"],
                            hostname=res["hostname"],
                            ip=res["ip"],
                            status=res["status"],
                            exit_code=res["exit_code"],
                            stdout=res["stdout"],
                            stderr=res["stderr"],
                            duration_ms=res["duration_ms"],
                            executed_at=utc_now(),
                        )
                    )
            db.flush()
        stored = db.query(BatchJobResult).filter(BatchJobResult.job_id == context["id"]).all()
        success_count = sum(1 for row in stored if row.status == "success")
        failed_count = len(stored) - success_count
        expected = max(int(context.get("total_targets") or 0), len(context.get("target_ids") or []))
        if len(stored) < expected:
            failed_count += expected - len(stored)
        job = db.query(BatchJob).filter(BatchJob.id == context["id"]).one()
        final_status = (
            "completed"
            if failed_count == 0 and success_count == expected
            else ("partial_failed" if success_count else "failed")
        )
        job.success_count = success_count
        job.failed_count = failed_count
        job.finished_at = utc_now()
        job.status = final_status
        db.commit()

        record_audit(
            db,
            username=context.get("operator") or "system",
            module="BATCH",
            action="BATCH_EXECUTE_DONE",
            target=f"Job#{context['id']} ({context.get('name') or ''})",
            detail=(
                f"目标节点: {context.get('total_targets', len(results))} 台 | 成功: {success_count} | "
                f"失败: {failed_count} | 耗时: {duration_ms}ms | 命令: {(context.get('command') or '')[:200]}"
            ),
            status="success" if failed_count == 0 else "failed",
        )
    finally:
        db.close()


def mark_batch_job_failed(job_id: int, error: object) -> bool:
    """Best-effort task-level failure handler: Job -> failed + BATCH_EXECUTE_FAILED audit.

    A job that already reached a terminal state is left untouched: the usual
    cause is a post-commit audit failure after results/status were persisted.
    """
    try:
        db: Session = SessionLocal()
    except Exception:
        logger.error("批量任务失败状态写入无法打开数据库 job_id=%s", job_id, exc_info=True)
        return False
    try:
        job = db.query(BatchJob).filter(BatchJob.id == job_id).first()
        if not job:
            return True
        if job.status in TERMINAL_JOB_STATUSES:
            logger.error(
                "批量任务已处于终态 %s，跳过失败状态改写 job_id=%s（结果/状态已提交，通常是收尾审计写入失败）",
                job.status,
                job.id,
            )
            return True
        job.status = "failed"
        job.finished_at = utc_now()
        db.commit()
        record_audit(
            db,
            username=job.operator,
            module="BATCH",
            action="BATCH_EXECUTE_FAILED",
            target=f"Job#{job.id} ({job.name})",
            detail=f"任务执行异常: {error}",
            status="failed",
        )
        return True
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.error("批量任务失败状态写入失败 job_id=%s", job_id, exc_info=True)
        return False
    finally:
        db.close()


def execute_batch_job_sync(job_id: int, *, resume: bool = False, claim_stale_seconds: Optional[int] = None):
    """Execute a BatchJob with short DB sessions; never hold a connection while waiting."""
    t_start = time.time()
    try:
        context = _load_job_context(job_id, resume=resume, claim_stale_seconds=claim_stale_seconds)
        if context is None:
            return
        for result in context["missing_results"]:
            _persist_host_result(job_id, result, context["claim_token"])
        results = _execute_on_hosts(
            context["snapshots"],
            context["command"],
            context.get("operator") or "system",
            on_result=lambda result: _persist_host_result(job_id, result, context["claim_token"]),
        )
        _persist_job_results(context, results, int((time.time() - t_start) * 1000), results_persisted=True)
    except Exception as exc:
        if not mark_batch_job_failed(job_id, exc):
            logger.error("批量任务执行失败且失败状态写入失败 job_id=%s: %s", job_id, exc, exc_info=True)


def _execute_batch_job_and_release(job_id: int) -> None:
    try:
        execute_batch_job_sync(job_id)
    finally:
        release_batch_slot()


def dispatch_batch_job(job_id: int, slot_reserved: bool = False) -> str:
    """Dispatch via Celery when enabled and reachable; otherwise use the job pool.

    The API reserves a queue slot before creating the job (and passes
    slot_reserved=True). Celery fallback keeps its previous semantics and may
    still run when the async queue is at capacity.
    """
    if settings.USE_CELERY:
        try:
            from backend.tasks.celery_app import run_batch_job_task

            run_batch_job_task.delay(job_id)
            if slot_reserved:
                release_batch_slot()
            return "celery"
        except Exception as exc:
            logger.error("Celery broker dispatch failed job_id=%s: %s", job_id, exc, exc_info=True)
            raise BatchDispatchError(f"Celery broker 投递失败: {exc}") from exc

    reserved_here = False
    if not slot_reserved:
        slot_reserved = reserve_batch_slot()
        reserved_here = slot_reserved
        if not slot_reserved:
            raise BatchDispatchError("批量任务队列已满")

    target = _execute_batch_job_and_release if slot_reserved else execute_batch_job_sync
    try:
        _get_job_executor().submit(target, job_id)
    except Exception:
        if reserved_here:
            release_batch_slot()
        raise
    return "async_pool"


def reap_stale_batch_jobs(db: Session, timeout_seconds: Optional[int] = None) -> int:
    """Mark pending/running batch jobs older than timeout_seconds as failed.

    Recovers jobs orphaned by a worker or process crash so they do not stay
    stuck in non-terminal states indefinitely. Setting timeout_seconds <= 0
    disables reaping.
    """
    effective_timeout = settings.BATCH_JOB_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    if effective_timeout <= 0:
        return 0

    now = utc_now()
    cutoff = now - timedelta(seconds=effective_timeout)
    stale_jobs = (
        db.query(BatchJob.id, BatchJob.name, BatchJob.operator, BatchJob.created_at)
        .filter(
            BatchJob.status.in_(("pending", "running")),
            BatchJob.created_at <= cutoff,
        )
        .all()
    )
    if not stale_jobs:
        return 0

    reaped_meta: List[Tuple[int, str, str]] = []
    for job in stale_jobs:
        updated = (
            db.query(BatchJob)
            .filter(
                BatchJob.id == job.id,
                BatchJob.status.in_(("pending", "running")),
                BatchJob.created_at <= cutoff,
            )
            .update(
                {
                    BatchJob.status: "failed",
                    BatchJob.finished_at: now,
                    BatchJob.duration_ms: max(0, int((now - job.created_at).total_seconds() * 1000)),
                },
                synchronize_session=False,
            )
        )
        db.commit()
        if not updated:
            continue
        reaped_meta.append((job.id, job.name, job.operator or "system"))
        logger.warning(
            "批量任务超时回收 job_id=%s prev_status=%s created_at=%s timeout=%ss",
            job.id,
            "pending/running",
            job.created_at,
            effective_timeout,
        )

    for job_id, job_name, operator in reaped_meta:
        try:
            record_audit(
                db,
                username=operator,
                module="BATCH",
                action="BATCH_JOB_TIMEOUT",
                target=f"Job#{job_id} ({job_name})",
                detail=f"任务超时未完成，已被调度器 watchdog 自动回收为 failed（超时阈值: {effective_timeout}s）",
                status="failed",
            )
        except Exception:
            logger.error("批量任务超时审计写入失败 job_id=%s", job_id, exc_info=True)

    return len(reaped_meta)
