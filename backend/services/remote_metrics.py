"""远程资产（password/key）真实指标采集。

对 TCP 可达的远程资产，经 SSH 执行一段**写死的只读 POSIX sh 脚本**，一次性读取
/proc/stat、/proc/meminfo、df -P /、/proc/loadavg、/proc/net/dev、/proc/diskstats、
nproc，解析为与 psutil 同口径的指标字典。

设计要点：
- 所有 SSH 连接必须走 `ssh_hostkeys.create_ssh_client`（严格资产指纹校验），
   未知或变化的主机密钥会被拒绝并写审计，绝不降级。
- CPU / 网络 / 磁盘 IO 是速率，需要两次采样做差。模块级按 asset_id 缓存上一次原始
  计数器与时间戳；首次采样或计数器回绕时这几项返回 None（不伪造 0 或负数）。
- 采集在工作线程执行，**不使用任何 DB session**：入参是资产快照（纯 dict），
  结果由调用方在主 session 统一写库。
- 日志与异常摘要中不出现密码、私钥内容。
"""
import logging
import re
import threading
import time
from typing import Dict, Optional, Tuple

import paramiko

from backend.core.config import settings
from backend.core.redaction import redact_sensitive_text
from backend.services.ssh_hostkeys import (
    SSHHostKeyError,
    create_ssh_client,
    fingerprint,
    record_host_key_error,
    record_host_key_mismatch,
)
from backend.services.ssh_service import exec_command_bounded, load_ssh_private_key

logger = logging.getLogger("uvicorn.error")

# 采集脚本是写死的常量，绝不拼接任何用户输入（资产字段只用于连接参数，不进入脚本）。
METRICS_SCRIPT = r"""
cat /proc/stat /proc/meminfo /proc/loadavg /proc/net/dev /proc/diskstats 2>/dev/null
echo "@@DF@@"
df -P / 2>/dev/null
echo "@@CPU@@"
nproc 2>/dev/null
echo "@@OS@@"
cat /etc/os-release 2>/dev/null
uname -m 2>/dev/null
echo "@@END@@"
""".strip()


class MetricsParseError(ValueError):
    """脚本输出无法解析出必需字段（/proc 缺失或格式异常）。"""


class HostKeyMismatchError(RuntimeError):
    """主机密钥不匹配：调用方必须把资产标记为采集失败（unknown），不得重试或降级。"""


# ---- 解析：纯函数，便于单元测试 -------------------------------------------------------------------------

def _parse_stat_line(line: str) -> Optional[Tuple[int, ...]]:
    """解析 /proc/stat 的聚合行 `cpu  ...`，返回 (user,nice,system,idle,iowait,irq,softirq,steal)。"""
    fields = line.split()
    if not fields or fields[0] != "cpu":
        return None
    values = [int(v) for v in fields[1:]]
    # 内核版本不同，字段数可能略有差异；至少需要 idle 与 iowait 才能算 busy。
    if len(values) < 5:
        return None
    while len(values) < 8:
        values.append(0)
    return tuple(values[:8])


def _parse_meminfo_kb(text: str) -> Tuple[Optional[float], Optional[float]]:
    """返回 (MemTotal, MemAvailable)，单位 KB；缺失字段为 None。"""
    total: Optional[float] = None
    available: Optional[float] = None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    total = float(parts[1])
                except ValueError:
                    pass
        elif line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    available = float(parts[1])
                except ValueError:
                    pass
    return total, available


def _parse_df_root_percent(text: str) -> Optional[float]:
    """解析 `df -P /` 输出中根分区使用率（%）。"""
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[-1] == "/" and fields[4].endswith("%"):
            try:
                return float(fields[4].rstrip("%"))
            except ValueError:
                return None
    return None


def _parse_df_total_gb(text: str) -> Optional[float]:
    """解析 `df -P /` 输出中根分区总容量（GB，1024 进制）。"""
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[-1] == "/" and fields[4].endswith("%"):
            try:
                return round(int(fields[1]) / 1024.0 / 1024.0, 1)
            except ValueError:
                return None
    return None


def _parse_cpu_cores(text: str) -> Optional[int]:
    """解析 nproc 输出的逻辑核数。"""
    try:
        value = int((text or "").strip().split()[0])
    except (IndexError, ValueError):
        return None
    return value if value > 0 else None


def _parse_os_info(text: str) -> Optional[str]:
    """从 /etc/os-release 的 PRETTY_NAME 与 `uname -m` 组装操作系统描述。"""
    pretty_name: Optional[str] = None
    machine: Optional[str] = None
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("PRETTY_NAME="):
            pretty_name = line.split("=", 1)[1].strip().strip('"').strip("'") or None
        elif line and "=" not in line and " " not in line:
            # os-release 的字段都带 `=`；无等号的最后一行是 uname -m 的架构。
            machine = line
    if pretty_name and machine:
        return f"{pretty_name} {machine}"
    return pretty_name


def _parse_loadavg_1m(text: str) -> Optional[float]:
    """解析 /proc/loadavg：三个浮点 + `运行/总线程` + 最近进程 pid 的一行。"""
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        try:
            one, five, fifteen = float(fields[0]), float(fields[1]), float(fields[2])
        except ValueError:
            continue
        if "/" not in fields[3] or not fields[4].isdigit():
            continue
        return one
    return None


def _parse_net_dev(text: str) -> Tuple[Optional[int], Optional[int]]:
    """累加所有非 lo 网卡的 (接收字节, 发送字节)。行格式：`eth0: 123 4 ... 9 10 ...`。"""
    rx_total = 0
    tx_total = 0
    found = False
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip()
        # 跳过表头（`Inter-| ...`）与回环口；保留常见网卡命名（eth0、ens3、wlPp1s0 等）
        if not name or name == "lo" or not re.fullmatch(r"[A-Za-z0-9_.\-]+", name):
            continue
        fields = rest.split()
        # 数据行有 16 个数值字段；表头行（含 `|bytes` 等粘连词）不足 16 个，自然被排除
        if len(fields) < 16:
            continue
        try:
            rx = int(fields[0])
            tx = int(fields[8])
        except ValueError:
            continue
        rx_total += rx
        tx_total += tx
        found = True
    if not found:
        return None, None
    return rx_total, tx_total


def _parse_diskstats(text: str) -> Tuple[Optional[int], Optional[int]]:
    """累加所有物理块设备的 (读字节, 写字节)。diskstats 字段 6/10 为读/写扇区数。"""
    read_bytes = 0
    write_bytes = 0
    found = False
    for line in text.splitlines():
        fields = line.split()
        # 标准 diskstats 行有 14 个数值字段；/proc/net/dev 表头粘连词等噪声行不足 14 个
        if len(fields) < 14:
            continue
        # 只统计物理盘（排除分区、loop、ram、dm 虚拟设备等，避免重复计数）
        name = fields[2]
        if not re.fullmatch(r"(nvme\d+n\d+|sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+|mmcblk\d+)", name):
            continue
        if name.startswith(("loop", "ram", "dm-", "zram")):
            continue
        # 内核 4.18+ 的字段序：0 基 fields[3]/[7] 为读/写完成次数，
        # fields[5]/[9] 为读/写扇区数（512 字节/扇区，Linux 约定值）。
        try:
            read_sectors = int(fields[5])
            write_sectors = int(fields[9])
        except ValueError:
            continue
        read_bytes += read_sectors * 512
        write_bytes += write_sectors * 512
        found = True
    if not found:
        return None, None
    return read_bytes, write_bytes


def _split_sections(raw_text: str) -> Dict[str, str]:
    """按 @@DF@@ / @@CPU@@ / @@OS@@ / @@END@@ 分隔符切分脚本输出。"""
    sections = {"proc": raw_text, "df": "", "cpu": "", "os": ""}
    if "@@DF@@" in raw_text:
        proc, rest = raw_text.split("@@DF@@", 1)
        sections["proc"] = proc
        if "@@CPU@@" in rest:
            df, cpu_part = rest.split("@@CPU@@", 1)
            sections["df"] = df
            if "@@OS@@" in cpu_part:
                cpu, os_part = cpu_part.split("@@OS@@", 1)
                sections["cpu"] = cpu
                sections["os"] = os_part.split("@@END@@")[0]
            else:
                sections["cpu"] = cpu_part.split("@@END@@")[0]
    return sections


def parse_metrics(
    raw_text: str,
    prev_sample: Optional[Dict],
    *,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, object], Dict]:
    """把脚本输出解析为指标字典，并生成新的原始计数器样本。

    返回 (metrics, new_sample)：
      - metrics 中 cpu_usage / mem_usage / disk_usage / load_avg 为单次采样即得的百分比或数值；
      - cpu_rate 依赖两次采样的 /proc/stat 差值；首次采样或计数器回绕时为 None；
      - net_in_kbps / net_out_kbps / disk_io_mbps 同理依赖两次采样，缺失时为 None；
      - new_sample 始终包含本次原始计数器与时间戳，供下一轮做差。
    必需字段（/proc/stat、/proc/meminfo、df、loadavg）缺失时抛 MetricsParseError。
    """
    now = time.time() if now_ts is None else now_ts
    sections = _split_sections(raw_text or "")
    proc_text = sections["proc"]

    # /proc/stat 聚合行
    cpu_fields = None
    for line in proc_text.splitlines():
        cpu_fields = _parse_stat_line(line)
        if cpu_fields is not None:
            break
    if cpu_fields is None:
        raise MetricsParseError("缺少 /proc/stat 聚合 cpu 行")
    user, nice, system, idle, iowait, irq, softirq, steal = cpu_fields
    total = user + nice + system + idle + iowait + irq + softirq + steal
    idle_all = idle + iowait

    # CPU 速率（两次采样做差）
    cpu_usage: Optional[float] = None
    if prev_sample and prev_sample.get("cpu_total") is not None:
        prev_total = prev_sample["cpu_total"]
        prev_idle = prev_sample["cpu_idle"]
        d_total = total - prev_total
        d_idle = idle_all - prev_idle
        # 计数器回绕（本次总数小于上次）或非单调增长时不可信，本轮放弃 CPU 速率
        if d_total > 0 and d_idle >= 0:
            cpu_usage = round(max(0.0, min(100.0, (d_total - d_idle) / d_total * 100.0)), 1)

    # 内存（单次采样）
    mem_total, mem_available = _parse_meminfo_kb(proc_text)
    if mem_total is None or mem_total <= 0:
        raise MetricsParseError("缺少 /proc/meminfo MemTotal")
    mem_usage: Optional[float] = None
    if mem_available is not None:
        mem_usage = round(max(0.0, min(100.0, (mem_total - mem_available) / mem_total * 100.0)), 1)

    # 磁盘（df -P / 单次采样）
    disk_usage = _parse_df_root_percent(sections["df"])
    if disk_usage is None:
        raise MetricsParseError("缺少 df -P / 根分区使用率")

    # 负载（单次采样）
    load_avg = _parse_loadavg_1m(proc_text)
    if load_avg is None:
        raise MetricsParseError("缺少 /proc/loadavg")

    # 网络速率（两次采样做差，排除 lo）
    rx, tx = _parse_net_dev(proc_text)
    net_in_kbps: Optional[float] = None
    net_out_kbps: Optional[float] = None
    prev_net = prev_sample or {}
    if (
        rx is not None
        and tx is not None
        and prev_net.get("net_rx") is not None
        and prev_net.get("net_tx") is not None
    ):
        d_rx = rx - prev_net["net_rx"]
        d_tx = tx - prev_net["net_tx"]
        elapsed = max(1e-6, now - prev_net.get("ts", now))
        # 网卡重置/换名会导致计数器回退，此时本轮放弃网络速率
        if d_rx >= 0 and d_tx >= 0:
            net_in_kbps = round(max(0.0, d_rx / 1024.0 / elapsed), 1)
            net_out_kbps = round(max(0.0, d_tx / 1024.0 / elapsed), 1)

    # 磁盘 IO 速率（两次采样做差，单位 MB/s）
    rbytes, wbytes = _parse_diskstats(proc_text)
    disk_io_mbps: Optional[float] = None
    prev_disk = prev_sample or {}
    if (
        rbytes is not None
        and wbytes is not None
        and prev_disk.get("disk_read_bytes") is not None
        and prev_disk.get("disk_write_bytes") is not None
    ):
        d_bytes = (rbytes - prev_disk["disk_read_bytes"]) + (wbytes - prev_disk["disk_write_bytes"])
        elapsed = max(1e-6, now - prev_disk.get("ts", now))
        if d_bytes >= 0:
            disk_io_mbps = round(max(0.0, d_bytes / (1024.0 * 1024.0) / elapsed), 2)

    new_sample = {
        "ts": now,
        "cpu_total": total,
        "cpu_idle": idle_all,
        "net_rx": rx,
        "net_tx": tx,
        "disk_read_bytes": rbytes,
        "disk_write_bytes": wbytes,
    }
    metrics: Dict[str, object] = {
        "cpu_usage": cpu_usage,
        "mem_usage": mem_usage,
        "disk_usage": disk_usage,
        "disk_io_mbps": disk_io_mbps,
        "net_in_kbps": net_in_kbps,
        "net_out_kbps": net_out_kbps,
        "load_avg": load_avg,
        # 资产硬件事实：仅用于“字段为空/0 时回填”，不参与告警与快照。
        "cpu_cores": _parse_cpu_cores(sections["cpu"]),
        "memory_gb": round(mem_total / 1024.0 / 1024.0, 1) if mem_total else None,
        "disk_gb": _parse_df_total_gb(sections["df"]),
        "os_info": _parse_os_info(sections["os"]),
    }
    return metrics, new_sample


# ---- 模块级缓存：按 asset_id 保存上一次原始计数器与时间戳 -------------------------------------------------

_samples_lock = threading.Lock()
_prev_samples: Dict[int, Dict] = {}


def _get_prev_sample(asset_id: int) -> Optional[Dict]:
    with _samples_lock:
        sample = _prev_samples.get(asset_id)
        return dict(sample) if sample else None


def _store_sample(asset_id: int, sample: Dict) -> None:
    with _samples_lock:
        _prev_samples[asset_id] = sample


def clear_sample_cache() -> None:
    """清空速率缓存（测试隔离用）。"""
    with _samples_lock:
        _prev_samples.clear()


# ---- SSH 采集 --------------------------------------------------------------------------------------------


def _connection_timeout() -> float:
    return float(settings.REMOTE_METRICS_TIMEOUT)


def _connect_and_collect(asset_snapshot: Dict) -> Dict[str, object]:
    """连接资产并执行只读采集脚本，返回解析后的指标字典。

    asset_snapshot 是纯 dict（见 batch_service._asset_snapshot 的字段），不含 DB session。
    抛 HostKeyMismatchError / RuntimeError 表示采集失败；返回的 metrics 中速率项可能为 None。
    """
    client = create_ssh_client(
        asset_snapshot["ip"],
        asset_snapshot["port"],
        expected_fingerprint=asset_snapshot.get("ssh_host_key_fingerprint", ""),
    )
    try:
        timeout = _connection_timeout()
        connect_kwargs = {
            "hostname": asset_snapshot["ip"],
            "port": asset_snapshot["port"],
            "username": asset_snapshot.get("ssh_user") or "root",
            "timeout": timeout,
            "banner_timeout": timeout,
            "auth_timeout": timeout,
            "allow_agent": False,
            "look_for_keys": False,
        }
        if asset_snapshot.get("auth_type") == "key":
            if not asset_snapshot.get("ssh_key"):
                raise RuntimeError("SSH key 资产未配置私钥，拒绝连接")
            connect_kwargs["pkey"] = load_ssh_private_key(asset_snapshot["ssh_key"])
        elif asset_snapshot.get("auth_type") == "password":
            if not asset_snapshot.get("ssh_password"):
                raise RuntimeError("SSH password 资产未配置密码，拒绝连接")
            connect_kwargs["password"] = asset_snapshot["ssh_password"]
        else:
            raise RuntimeError(f"不支持的远程认证类型: {asset_snapshot.get('auth_type')}")
        client.connect(**connect_kwargs)
        exit_code, out_text, err_text = exec_command_bounded(client, METRICS_SCRIPT, timeout)
        if exit_code != 0:
            # 只记录 stderr 摘要与退出码，不回显任何凭据
            raise RuntimeError(
                redact_sensitive_text(
                    f"采集脚本退出码 {exit_code}: {err_text.strip()[:200] or '无 stderr'}"
                )
            )
        metrics, new_sample = parse_metrics(out_text, _get_prev_sample(int(asset_snapshot["id"])))
        # 先保存样本再返回：即使调用方后续写库失败，下一轮仍能正常做差
        _store_sample(int(asset_snapshot["id"]), new_sample)
        return metrics, new_sample
    except SSHHostKeyError as exc:
        record_host_key_error("system", asset_snapshot["ip"], asset_snapshot["port"], exc)
        prefix = "SSH 主机密钥未确认" if exc.reason == "unknown" else "SSH 主机密钥不匹配"
        raise HostKeyMismatchError(
            f"{prefix}，已拒绝采集 ({asset_snapshot['ip']}:{asset_snapshot['port']})"
        ) from exc
    except paramiko.BadHostKeyException as exc:
        # 沿用统一审计；调用方必须拒绝该资产，不得降级重试
        record_host_key_mismatch(
            "system", asset_snapshot["ip"], asset_snapshot["port"], exc.expected_key, exc.key
        )
        raise HostKeyMismatchError(
            f"SSH 主机密钥不匹配，已拒绝采集 ({asset_snapshot['ip']}:{asset_snapshot['port']}; "
            f"期望指纹={fingerprint(exc.expected_key)}; 实际指纹={fingerprint(exc.key)})"
        ) from exc
    finally:
        client.close()


def collect_remote_metrics(asset_snapshot: Dict) -> Tuple[Optional[Dict[str, object]], Optional[str]]:
    """安全包装：成功返回 (metrics, None)，失败返回 (None, 中文错误摘要)。

    错误摘要不含密码/私钥内容。主机密钥不匹配同样以错误摘要返回，调用方置 unknown。
    原始计数器样本在 _connect_and_collect 内部已保存，这里不再重复。
    """
    try:
        metrics, _new_sample = _connect_and_collect(asset_snapshot)
    except HostKeyMismatchError as exc:
        return None, str(exc)
    except Exception as exc:  # 认证失败、超时、解析失败等：统一为错误摘要
        return None, redact_sensitive_text(
            f"远程指标采集失败 ({asset_snapshot.get('ip')}:{asset_snapshot.get('port')}): {exc}"
        )
    return metrics, None
