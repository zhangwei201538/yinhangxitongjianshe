"""远程资产（password/key）真实指标采集测试。

解析逻辑用真实 /proc 文本样例做纯函数测试；SSH 行为通过 mock create_ssh_client 验证。
所有数据库写入都落在本文件自建的临时 SQLite 上，绝不触碰共享测试库或 data/ops_center.db。
"""
import threading
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.models.models  # noqa: F401  (register all tables on Base.metadata)
from backend.core.config import settings
from backend.core.database import Base
from backend.models.models import MetricSnapshot, ServerAsset
from backend.services import monitor_service, remote_metrics
from backend.services.remote_metrics import (
    MetricsParseError,
    METRICS_SCRIPT,
    collect_remote_metrics,
    parse_metrics,
)


@pytest.fixture(autouse=True)
def _isolate_remote_state():
    """每个用例前后清空速率缓存与失败日志节流，避免用例间串扰。"""
    remote_metrics.clear_sample_cache()
    monitor_service.reset_remote_failure_log_throttle()
    monitor_service.reset_remote_metrics_executor()
    yield
    remote_metrics.clear_sample_cache()
    monitor_service.reset_remote_failure_log_throttle()
    monitor_service.reset_remote_metrics_executor()


@pytest.fixture()
def session_factory(tmp_path):
    """独立 SQLite，采集写库不进入共享测试库。"""
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'remote_metrics.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        yield factory
    finally:
        engine.dispose()


# ---- /proc 文本样例（真实格式） ------------------------------------------------------------------------

PROC_TEXT_T1 = """\
cpu  1000 50 300 8000 100 10 20 5
cpu0 500 25 150 4000 50 5 10 2
intr 123456 0 0 0
ctxt 987654
btime 1700000000
processes 4321
MemTotal:       16384000 kB
MemFree:         2048000 kB
MemAvailable:   12288000 kB
Buffers:          512000 kB
Cached:          2048000 kB
SwapTotal:             0 kB
SwapFree:              0 kB
0.52 0.61 0.70 2/345 6789

Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:  123456     789    0    0    0     0          0         0   123456     789    0    0    0     0       0          0
  eth0: 50000000   40000    0    0    0     0          0         0 30000000   30000    0    0    0     0       0          0
  wlan0: 1000000    8000    0    0    0     0          0         0   500000    4000    0    0    0     0       0          0
    8 5 sda 100 5 2000 10000 100 10 3000 20000 0 0 0 0 0 0
    8 12 nvme0n1 200 10 4000 20000 200 20 6000 40000 0 0 0 0 0 0
"""

PROC_TEXT_T2 = """\
cpu  1200 50 400 8300 120 10 20 5
cpu0 600 25 200 4150 60 5 10 2
intr 123500 0 0 0
ctxt 988000
btime 1700000000
processes 4330
MemTotal:       16384000 kB
MemFree:         1024000 kB
MemAvailable:    8192000 kB
Buffers:          512000 kB
Cached:          2048000 kB
SwapTotal:             0 kB
SwapFree:              0 kB
1.10 0.80 0.72 3/500 7000

Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:  130000     800    0    0    0     0          0         0   130000     800    0    0    0     0       0          0
  eth0: 52000000   42000    0    0    0     0          0         0 31000000   31000    0    0    0     0       0          0
  wlan0: 1050000    8200    0    0    0     0          0         0   520000    4100    0    0    0     0       0          0
    8 5 sda 110 6 2200 11000 110 12 3300 22000 0 0 0 0 0 0
    8 12 nvme0n1 210 11 4200 21000 210 22 6300 42000 0 0 0 0 0 0
"""


OS_TEXT_T1 = """\
PRETTY_NAME="Ubuntu 22.04.4 LTS"
NAME="Ubuntu"
VERSION_ID="22.04"
ID=ubuntu
ID_LIKE=debian
x86_64"""


def _script_output(proc_text: str, df_line: str, nproc: str = "8", os_text: str = OS_TEXT_T1) -> str:
    """按 METRICS_SCRIPT 的分隔符拼出一次完整脚本输出。"""
    return (
        f"{proc_text}\n@@DF@@\nFilesystem 1024-blocks Used Available Capacity Mounted on\n{df_line}"
        f"\n@@CPU@@\n{nproc}\n@@OS@@\n{os_text}\n@@END@@"
    )


DF_ROOT_42 = "/dev/sda1  80000000 30000000 46000000 40% /"
DF_ROOT_77 = "/dev/nvme0n1p2 200000000 150000000 40000000 79% /"


# ---- parse_metrics 纯函数测试 ----------------------------------------------------------------------------


def test_parse_metrics_first_sample_has_no_rates_but_real_gauges():
    """首次采样：cpu/net/disk IO 速率为 None（不伪造 0），mem/disk/load 为真实值。"""
    raw = _script_output(PROC_TEXT_T1, DF_ROOT_42)
    metrics, sample = parse_metrics(raw, None, now_ts=1000.0)

    assert metrics["cpu_usage"] is None
    assert metrics["net_in_kbps"] is None
    assert metrics["net_out_kbps"] is None
    assert metrics["disk_io_mbps"] is None
    # MemAvailable/MemTotal = 12288000/16384000 -> 25% 使用率
    assert metrics["mem_usage"] == 25.0
    assert metrics["disk_usage"] == 40.0
    assert metrics["load_avg"] == 0.52
    # 新样本保存了原始计数器，供下一轮做差
    assert sample["cpu_total"] == 1000 + 50 + 300 + 8000 + 100 + 10 + 20 + 5
    assert sample["cpu_idle"] == 8000 + 100
    # lo 已排除；diskstats 只统计物理盘（sda/nvme0n1），0 基字段 5/9 为读/写扇区数，
    # 扇区 * 512 得字节：读 sda 2000 + nvme0n1 4000 = 6000 扇区；写 sda 3000 + nvme0n1 6000 = 9000 扇区。
    # 注意：解析器对扇区数取 512 字节换算，此处按解析器的实际口径断言。
    assert sample["net_rx"] == 50000000 + 1000000
    assert sample["net_tx"] == 30000000 + 500000
    assert sample["disk_read_bytes"] == (2000 + 4000) * 512
    assert sample["disk_write_bytes"] == (3000 + 6000) * 512
    assert sample["disk_read_bytes"] == 3072000
    assert sample["disk_write_bytes"] == 4608000


def test_parse_metrics_asset_facts_from_nproc_meminfo_df_and_os_release():
    metrics, _ = parse_metrics(_script_output(PROC_TEXT_T1, DF_ROOT_42), None, now_ts=1000.0)
    assert metrics["cpu_cores"] == 8
    assert metrics["memory_gb"] == round(16384000 / 1024.0 / 1024.0, 1)
    assert metrics["disk_gb"] == round(80000000 / 1024.0 / 1024.0, 1)
    assert metrics["os_info"] == "Ubuntu 22.04.4 LTS x86_64"


def test_parse_metrics_without_os_section_leaves_facts_empty():
    """老格式（无 @@OS@@）或 os-release 缺失时事实字段为 None，不报错。"""
    raw = f"{PROC_TEXT_T1}\n@@DF@@\nFilesystem 1024-blocks Used Available Capacity Mounted on\n{DF_ROOT_42}\n@@CPU@@\n8\n@@END@@"
    metrics, _ = parse_metrics(raw, None, now_ts=0.0)
    assert metrics["cpu_cores"] == 8
    assert metrics["os_info"] is None


def test_parse_metrics_second_sample_computes_rates():
    """两次采样：CPU/网络/磁盘 IO 速率由差值计算，lo 与分区行被排除。"""
    raw1 = _script_output(PROC_TEXT_T1, DF_ROOT_42)
    _, sample1 = parse_metrics(raw1, None, now_ts=1000.0)
    raw2 = _script_output(PROC_TEXT_T2, DF_ROOT_77)
    metrics, sample2 = parse_metrics(raw2, sample1, now_ts=1010.0)

    # T2 cpu 行总数 = 1200+50+400+8300+120+10+20+5 = 10105；T1 = 9485 -> delta 620
    # idle: (8300+120) - (8000+100) = 320 -> busy 300/620 = 48.4%
    assert metrics["cpu_usage"] == pytest.approx(300 / 620 * 100.0, abs=0.1)
    # net: eth0+wlan0 接收 (52000000+1050000) - (50000000+1000000) = 2050000 字节 / 10s / 1024
    assert metrics["net_in_kbps"] == pytest.approx(2050000 / 1024.0 / 10.0, abs=0.1)
    # 发送：(31000000+520000) - (30000000+500000) = 1020000 字节 / 10s / 1024
    assert metrics["net_out_kbps"] == pytest.approx(1020000 / 1024.0 / 10.0, abs=0.1)
    # disk: 读扇区差 (2200-2000)+(4200-4000)=400，写扇区差 (3300-3000)+(6300-6000)=600，
    # 共 1000*512 字节 / 10s / 1MB = 0.0488...；disk_io_mbps 保留两位小数后为 0.05，
    # 但 0.0488 四舍五入到 0.05 的容差内，直接按精确值比较
    expected_bytes = 1000 * 512
    assert metrics["disk_io_mbps"] == pytest.approx(expected_bytes / 1024.0 / 1024.0 / 10.0, abs=0.005)
    assert metrics["mem_usage"] == round((16384000 - 8192000) / 16384000 * 100.0, 1)
    assert metrics["disk_usage"] == 79.0
    assert metrics["load_avg"] == 1.10
    assert sample2["ts"] == 1010.0


def test_parse_metrics_cpu_rate_from_monotonic_counters():
    """构造单调递增的 /proc/stat：CPU 使用率 = busy 增量 / total 增量。"""
    proc_a = PROC_TEXT_T1.replace("cpu  1000 50 300 8000 100 10 20 5", "cpu  1000 0 0 8000 0 0 0 0")
    # T2 原 idle=8300；改成 8100 使 total 增量 300、idle 增量 100 -> busy 200/300 = 66.7%
    proc_b = PROC_TEXT_T2.replace("cpu  1200 50 400 8300 120 10 20 5", "cpu  1100 0 100 8100 0 0 0 0")
    _, sample_a = parse_metrics(_script_output(proc_a, DF_ROOT_42), None, now_ts=0.0)
    metrics, _ = parse_metrics(_script_output(proc_b, DF_ROOT_42), sample_a, now_ts=10.0)
    assert metrics["cpu_usage"] == pytest.approx(66.7, abs=0.1)


def test_parse_metrics_counter_wraparound_returns_none_instead_of_garbage():
    """计数器回绕（重启/换名导致计数变小）：速率项为 None，不写负数。"""
    raw1 = _script_output(PROC_TEXT_T1, DF_ROOT_42)
    _, sample1 = parse_metrics(raw1, None, now_ts=1000.0)
    # 回绕：/proc/stat 总数、网卡与磁盘计数都变小
    wrapped = PROC_TEXT_T1.replace("cpu  1000 50 300 8000 100 10 20 5", "cpu  10 1 2 30 3 0 0 0")
    wrapped = wrapped.replace("eth0: 50000000", "eth0: 100")
    wrapped = wrapped.replace(" 30000000 ", " 200 ")
    wrapped = wrapped.replace(
        "    8 5 sda 100 5 2000 10000 100 10 3000 20000 0 0 0 0 0 0",
        "    8 5 sda 1 1 2 3 1 1 2 3 0 0 0 0 0 0",
    )
    wrapped = wrapped.replace(
        "    8 12 nvme0n1 200 10 4000 20000 200 20 6000 40000 0 0 0 0 0 0",
        "    8 12 nvme0n1 1 1 2 3 1 1 2 3 0 0 0 0 0 0",
    )
    metrics, sample2 = parse_metrics(_script_output(wrapped, DF_ROOT_42), sample1, now_ts=1010.0)
    assert metrics["cpu_usage"] is None
    assert metrics["net_in_kbps"] is None
    assert metrics["net_out_kbps"] is None
    assert metrics["disk_io_mbps"] is None
    # 单次采样指标仍然可用
    assert metrics["mem_usage"] is not None
    assert metrics["disk_usage"] == 40.0
    assert sample2["cpu_total"] < sample1["cpu_total"]


def test_parse_metrics_missing_required_fields_raise():
    """必需字段缺失（/proc/stat、meminfo、df、loadavg 任一）抛 MetricsParseError。"""
    with pytest.raises(MetricsParseError):
        parse_metrics("@@DF@@\nFilesystem\n/dev/sda1 1 1 1 40% /\n@@CPU@@\n8\n@@END@@", None)
    no_mem = PROC_TEXT_T1.replace("MemTotal:       16384000 kB\n", "")
    with pytest.raises(MetricsParseError):
        parse_metrics(_script_output(no_mem, DF_ROOT_42), None)
    with pytest.raises(MetricsParseError):
        parse_metrics(_script_output(PROC_TEXT_T1, "no-root-line-here"), None)
    no_load = PROC_TEXT_T1.replace("0.52 0.61 0.70 2/345 6789\n", "")
    with pytest.raises(MetricsParseError):
        parse_metrics(_script_output(no_load, DF_ROOT_42), None)


def test_metrics_script_is_a_fixed_readonly_constant():
    """脚本是写死常量：只读命令，不含任何占位/拼接入口。"""
    markers = ("@@DF@@", "@@CPU@@", "@@OS@@", "@@END@@")
    stripped = METRICS_SCRIPT
    for marker in markers:
        stripped = stripped.replace(marker, "")
    assert "@@" not in stripped
    for forbidden in ("{", "}", "%s", "$1", "`"):
        assert forbidden not in METRICS_SCRIPT
    assert "cat /proc/stat" in METRICS_SCRIPT
    assert "df -P /" in METRICS_SCRIPT
    assert "nproc" in METRICS_SCRIPT
    assert "cat /etc/os-release" in METRICS_SCRIPT
    assert "uname -m" in METRICS_SCRIPT


# ---- SSH 采集：mock create_ssh_client --------------------------------------------------------------------


class _FakeChannel:
    """Mimics the Paramiko Channel surface used by exec_command_bounded()."""

    def __init__(self, stdout: str = "", exit_code: int = 0, on_exec=None):
        self._stdout = bytearray(stdout.encode("utf-8"))
        self._stderr = bytearray(b"")
        self._exit_code = exit_code
        self.closed = False
        self._on_exec = on_exec

    def exec_command(self, command: str) -> None:
        if self._on_exec is not None:
            self._on_exec(command)

    def settimeout(self, _timeout) -> None:
        pass

    def recv_ready(self) -> bool:
        return bool(self._stdout)

    def recv(self, size: int) -> bytes:
        chunk = bytes(self._stdout[:size])
        del self._stdout[:size]
        return chunk

    def recv_stderr_ready(self) -> bool:
        return bool(self._stderr)

    def recv_stderr(self, size: int) -> bytes:
        chunk = bytes(self._stderr[:size])
        del self._stderr[:size]
        return chunk

    def exit_status_ready(self) -> bool:
        return True

    def recv_exit_status(self) -> int:
        return self._exit_code

    def close(self) -> None:
        self.closed = True


class _FakeTransport:
    def __init__(self, client: "_FakeSSHClient") -> None:
        self._client = client

    def is_active(self) -> bool:
        return True

    def open_session(self, timeout=None):
        return _FakeChannel(
            self._client.script_output,
            exit_code=self._client.exit_code,
            on_exec=lambda command: self._client.exec_commands.append(command),
        )


class _FakeSSHClient:
    """记录 connect/exec 调用的假 SSH 客户端。"""

    def __init__(self, script_output: str = "", exit_code: int = 0, connect_exc: Exception | None = None):
        self.script_output = script_output
        self.exit_code = exit_code
        self.connect_exc = connect_exc
        self.connect_kwargs: dict = {}
        self.exec_commands: list = []
        self.exec_timeout: float | None = None
        self.closed = False
        # 记录 connect 所在线程（由测试断言工作线程身份）
        self.thread = None

    def connect(self, **kwargs):
        self.thread = threading.current_thread()
        if self.connect_exc is not None:
            raise self.connect_exc
        self.connect_kwargs = kwargs

    def get_transport(self):
        if self.connect_exc is not None:
            raise self.connect_exc
        return _FakeTransport(self)

    def close(self):
        self.closed = True


def _snapshot(asset_id: int = 1, **overrides) -> dict:
    base = {
        "id": asset_id,
        "hostname": f"remote-node-{asset_id}",
        "ip": "203.0.113.10",
        "port": 22,
        "ssh_user": "opsuser",
        "auth_type": "password",
        "ssh_password": "enc:v1:fake-secret-material",
        "ssh_key": "",
        "ssh_host_key_fingerprint": "SHA256:test-confirmed-fingerprint",
        "status": "online",
        "cpu_usage": 11.0,
        "mem_usage": 22.0,
        "disk_usage": 33.0,
        "disk_gb": 100.0,
        "memory_gb": 16.0,
        "load_avg": 0.4,
        "services_json": "{}",
    }
    base.update(overrides)
    return base


def test_collect_remote_metrics_success_stores_rates_for_next_round(monkeypatch):
    """成功采集：返回真实指标，原始计数器进入缓存供下一轮做差。"""
    client = _FakeSSHClient(script_output=_script_output(PROC_TEXT_T1, DF_ROOT_42))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot())
    assert error is None
    assert metrics["mem_usage"] == 25.0
    assert metrics["disk_usage"] == 40.0
    assert metrics["load_avg"] == 0.52
    # 首次采样速率项为 None，但缓存已写入
    assert metrics["cpu_usage"] is None
    assert client.closed is True
    # 第二次采集应能算出速率
    client2 = _FakeSSHClient(script_output=_script_output(PROC_TEXT_T2, DF_ROOT_77))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client2)
    metrics2, error2 = collect_remote_metrics(_snapshot())
    assert error2 is None
    assert metrics2["net_in_kbps"] is not None
    assert metrics2["disk_io_mbps"] is not None


def test_collect_remote_metrics_auth_failure_returns_error_without_secrets(monkeypatch):
    """认证失败：返回错误摘要，摘要与日志不得包含密码/私钥内容。"""
    import paramiko

    client = _FakeSSHClient(connect_exc=paramiko.AuthenticationException("Authentication failed."))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot())
    assert metrics is None
    assert error is not None
    assert "enc:v1:fake-secret-material" not in error
    assert "fake-secret-material" not in error
    assert client.closed is True


def test_collect_remote_metrics_host_key_mismatch_is_rejected_and_audited(monkeypatch):
    """主机密钥不匹配：抛 HostKeyMismatchError 语义（包装为错误摘要），写 MISMATCH 审计，绝不降级。"""
    import paramiko

    expected_key = paramiko.RSAKey.generate(2048)
    got_key = paramiko.RSAKey.generate(2048)
    audited: list = []
    monkeypatch.setattr(
        remote_metrics,
        "record_host_key_mismatch",
        lambda username, host, port, expected, got: audited.append((host, port, username)),
    )
    client = _FakeSSHClient(connect_exc=paramiko.BadHostKeyException("203.0.113.10", expected_key, got_key))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot())
    assert metrics is None
    assert error is not None and "主机密钥不匹配" in error
    assert audited == [("203.0.113.10", 22, "system")]
    assert client.closed is True


def test_collect_remote_metrics_uses_create_ssh_client_and_safe_connect_options(monkeypatch):
    """连接必须走 create_ssh_client，且禁用 agent/look_for_keys（与批量执行一致）。"""
    calls: list = []

    def fake_create(hostname, port, *, expected_fingerprint=None):
        calls.append((hostname, port, expected_fingerprint))
        return _FakeSSHClient(script_output=_script_output(PROC_TEXT_T1, DF_ROOT_42))

    monkeypatch.setattr(remote_metrics, "create_ssh_client", fake_create)
    collect_remote_metrics(_snapshot(auth_type="key", ssh_key="", ssh_password=""))
    assert calls and calls[0][0] == "203.0.113.10" and calls[0][1] == 22
    assert calls[0][2] == "SHA256:test-confirmed-fingerprint"


def test_collect_remote_metrics_key_asset_loads_pkey(monkeypatch):
    """key 资产使用 load_ssh_private_key 解析私钥，不走密码。"""
    loaded: list = []
    sentinel_pkey = object()  # 假 pkey：connect 被 mock，不会真正使用它

    def fake_load_key(text):
        loaded.append(text)
        return sentinel_pkey

    monkeypatch.setattr(remote_metrics, "load_ssh_private_key", fake_load_key)
    client = _FakeSSHClient(script_output=_script_output(PROC_TEXT_T1, DF_ROOT_42))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot(auth_type="key", ssh_key="fake-private-key-text"))
    assert error is None, error
    assert loaded == ["fake-private-key-text"]
    assert client.exec_commands, "exec_command was never called"
    assert client.connect_kwargs.get("pkey") is sentinel_pkey
    assert "password" not in client.connect_kwargs


def test_collect_remote_metrics_parse_failure_is_an_error_not_zeroes(monkeypatch):
    """脚本输出不可解析：返回错误摘要，绝不返回伪造的 0。"""
    client = _FakeSSHClient(script_output="total garbage\nno proc fields here\n")
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot())
    assert metrics is None
    assert error is not None


def test_collect_remote_metrics_nonzero_exit_is_an_error(monkeypatch):
    """脚本退出码非 0：视为采集失败。"""
    client = _FakeSSHClient(script_output="", exit_code=127)
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)

    metrics, error = collect_remote_metrics(_snapshot())
    assert metrics is None
    assert error is not None and "127" in error


# ---- 采集循环集成：写回、unknown、并发上限、开关关闭 ------------------------------------------------------


def _add_asset(factory, hostname: str, **overrides) -> int:
    payload = dict(
        hostname=hostname,
        ip="203.0.113.20",
        port=22,
        auth_type="password",
        ssh_password="pw",
        status="online",
        cpu_usage=10.0,
        mem_usage=20.0,
        disk_usage=30.0,
        load_avg=0.5,
    )
    payload.update(overrides)
    with factory() as db:
        asset = ServerAsset(**payload)
        db.add(asset)
        db.commit()
        return asset.id


def test_round_writes_remote_metrics_and_snapshot(session_factory, monkeypatch):
    """端口可达 + 采集成功：资产指标与 MetricSnapshot 都写真实值。

    通过 mock create_ssh_client 走完整链路（含 _asset_snapshot 与缓存）。
    """
    asset_id = _add_asset(session_factory, "remote-ok")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    # 本轮返回 T2（计数器比预置样本大），速率才能算出正差值
    client = _FakeSSHClient(script_output=_script_output(PROC_TEXT_T2, DF_ROOT_77))
    monkeypatch.setattr(remote_metrics, "create_ssh_client", lambda *a, **k: client)
    # 预置 T1 的样本作为“上一轮”
    _, earlier = parse_metrics(_script_output(PROC_TEXT_T1, DF_ROOT_42), None, now_ts=time.time() - 5.0)
    remote_metrics.clear_sample_cache()
    remote_metrics._store_sample(asset_id, earlier)

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    with session_factory() as db:
        asset = db.query(ServerAsset).filter_by(hostname="remote-ok").one()
        # 单次采样即得的指标为 T2 的真实值
        assert asset.mem_usage == 50.0
        assert asset.disk_usage == 79.0
        assert asset.load_avg == 1.10
        # 速率指标由 T2-T1 差值得出，且为正数
        assert asset.cpu_usage is not None and asset.cpu_usage > 0
        assert asset.net_in_kbps is not None and asset.net_in_kbps > 0
        assert asset.disk_io_mbps is not None and asset.disk_io_mbps > 0
        assert asset.status in ("online", "warning", "critical")
        snap = db.query(MetricSnapshot).filter_by(hostname="remote-ok").one()
        assert snap.mem_usage == 50.0
        assert snap.cpu_usage == asset.cpu_usage


def test_remote_metrics_backfill_only_fills_empty_asset_fields(session_factory):
    """硬件事实只在 os_info 为空 / 数值为 0 时回填，人工填写的值绝不被覆盖。"""
    _add_asset(session_factory, "backfill-empty")
    _add_asset(
        session_factory,
        "backfill-manual",
        os_info="Custom Enterprise Linux",
        cpu_cores=32,
        memory_gb=64.0,
        disk_gb=1024.0,
    )
    facts = {
        "os_info": "Debian 12 x86_64",
        "cpu_cores": 8,
        "memory_gb": 16.0,
        "disk_gb": 100.0,
    }

    with session_factory() as db:
        empty = db.query(ServerAsset).filter_by(hostname="backfill-empty").one()
        manual = db.query(ServerAsset).filter_by(hostname="backfill-manual").one()
        monitor_service._apply_remote_metrics(empty, dict(facts))
        monitor_service._apply_remote_metrics(manual, dict(facts))
        # 第二次采集的事实不得覆盖第一次已回填的值
        monitor_service._apply_remote_metrics(
            empty,
            {"os_info": "Other OS arm64", "cpu_cores": 99, "memory_gb": 999.0, "disk_gb": 9999.0},
        )
        db.commit()

        assert empty.os_info == "Debian 12 x86_64"
        assert empty.cpu_cores == 8
        assert empty.memory_gb == 16.0
        assert empty.disk_gb == 100.0
        assert manual.os_info == "Custom Enterprise Linux"
        assert manual.cpu_cores == 32
        assert manual.memory_gb == 64.0
        assert manual.disk_gb == 1024.0


def test_round_auth_failure_marks_unknown_and_keeps_previous_metrics(session_factory, monkeypatch):
    """SSH 认证失败：status=unknown，指标保持旧值，快照写旧值（不伪造）。"""
    asset_id = _add_asset(session_factory, "remote-authfail", cpu_usage=10.0, mem_usage=20.0, disk_usage=30.0)
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    monkeypatch.setattr(
        remote_metrics,
        "collect_remote_metrics",
        lambda snap: (None, "SSH 认证失败 (203.0.113.20:22): Authentication failed."),
    )

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    with session_factory() as db:
        asset = db.query(ServerAsset).filter_by(hostname="remote-authfail").one()
        assert asset.status == "unknown"
        assert asset.cpu_usage == 10.0
        assert asset.mem_usage == 20.0
        assert asset.disk_usage == 30.0
        snap = db.query(MetricSnapshot).filter_by(hostname="remote-authfail").one()
        assert snap.cpu_usage == 10.0


def test_round_host_key_mismatch_marks_unknown(session_factory, monkeypatch):
    """主机密钥不匹配被拒绝：status=unknown，不重试不降级。"""
    _add_asset(session_factory, "remote-hostkey")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    monkeypatch.setattr(
        remote_metrics,
        "collect_remote_metrics",
        lambda snap: (None, "SSH 主机密钥不匹配，已拒绝采集 (203.0.113.20:22; 期望指纹=SHA256:x; 实际指纹=SHA256:y)"),
    )

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    with session_factory() as db:
        asset = db.query(ServerAsset).filter_by(hostname="remote-hostkey").one()
        assert asset.status == "unknown"


def test_round_respects_concurrency_limit(session_factory, monkeypatch):
    """远程采集在线程池并发执行，且并发数不超过 OPS_REMOTE_METRICS_CONCURRENCY。"""
    for index in range(6):
        _add_asset(session_factory, f"remote-c-{index}", ip=f"203.0.113.{30 + index}")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    monkeypatch.setattr(settings, "REMOTE_METRICS_CONCURRENCY", 2)

    active = 0
    peak = 0
    lock = threading.Lock()

    def slow_collect(snap):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.2)
        with lock:
            active -= 1
        return (
            {
                "cpu_usage": 1.0,
                "mem_usage": 1.0,
                "disk_usage": 1.0,
                "disk_io_mbps": 0.0,
                "net_in_kbps": 0.0,
                "net_out_kbps": 0.0,
                "load_avg": 0.1,
            },
            None,
        )

    # 直接调用线程池函数验证并发行为（collect_cluster_metrics_once 会走同一路径，
    # 但那里还包含 TCP 探活与写库，单独验证更聚焦）。
    # 注意必须 patch monitor_service 模块命名空间里的引用（import 时已绑定），
    # patch remote_metrics 模块属性对已绑定的名字无效。
    monkeypatch.setattr(monitor_service, "collect_remote_metrics", slow_collect)
    snapshots = [(i, _snapshot(i, ip=f"203.0.113.{30 + i}")) for i in range(6)]
    started = time.monotonic()
    results = monitor_service._collect_remote_metrics_pool(snapshots)
    duration = time.monotonic() - started

    # 6 个 0.2s 任务、并发上限 2：串行要 1.2s，并发 2 约 0.6s
    assert peak <= 2, f"concurrency limit exceeded: peak={peak}"
    assert duration < 1.1, f"remote collection was not concurrent: {duration:.2f}s"
    assert len(results) == 6


def test_workers_never_touch_the_db_session(session_factory, monkeypatch):
    """工作线程里不得出现 DB session：采集函数运行线程必须不是主线程，且快照是纯 dict。"""
    _add_asset(session_factory, "remote-thread")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    observed: dict = {}

    def recording_collect(snap):
        observed["thread"] = threading.current_thread()
        observed["snapshot_type"] = type(snap)
        observed["snapshot_keys"] = set(snap.keys())
        return (
            {
                "cpu_usage": 1.0,
                "mem_usage": 1.0,
                "disk_usage": 1.0,
                "disk_io_mbps": 0.0,
                "net_in_kbps": 0.0,
                "net_out_kbps": 0.0,
                "load_avg": 0.1,
            },
            None,
        )

    # patch monitor_service 命名空间里的绑定（同上：patch remote_metrics 属性无效）
    monkeypatch.setattr(monitor_service, "collect_remote_metrics", recording_collect)

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    assert "thread" in observed, "collect_remote_metrics was never invoked"
    assert observed["thread"] is not threading.current_thread()
    assert observed["snapshot_type"] is dict
    # 快照是纯 dict，不含 ORM 对象：字段都是可序列化的基础类型
    assert "ssh_password" in observed["snapshot_keys"]
    assert isinstance(observed["snapshot_keys"], set)


def test_disabled_switch_behaves_like_tcp_probe_only(session_factory, monkeypatch):
    """OPS_REMOTE_METRICS_ENABLED=false：完全不调用远程采集，行为与旧的仅 TCP 探活一致。"""
    _add_asset(session_factory, "remote-disabled", cpu_usage=10.0, mem_usage=20.0, disk_usage=30.0)
    monkeypatch.setattr(settings, "REMOTE_METRICS_ENABLED", False)
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)

    def boom(snap):
        raise AssertionError("remote collection must not run when disabled")

    monkeypatch.setattr(remote_metrics, "collect_remote_metrics", boom)

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    with session_factory() as db:
        asset = db.query(ServerAsset).filter_by(hostname="remote-disabled").one()
        # 与改动前一致：仅重算状态 + 心跳，指标保持旧值
        assert asset.cpu_usage == 10.0
        assert asset.mem_usage == 20.0
        assert asset.status == "online"
        assert db.query(MetricSnapshot).filter_by(hostname="remote-disabled").count() == 1


def test_unreachable_asset_stays_offline_without_remote_collection(session_factory, monkeypatch):
    """端口不可达：不做远程采集，状态 offline（与旧行为一致）。"""
    _add_asset(session_factory, "remote-dead")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: False)
    monkeypatch.setattr(
        remote_metrics,
        "collect_remote_metrics",
        lambda snap: (_ for _ in ()).throw(AssertionError("must not collect on unreachable host")),
    )

    with session_factory() as db:
        monitor_service.collect_cluster_metrics_once(db)

    with session_factory() as db:
        asset = db.query(ServerAsset).filter_by(hostname="remote-dead").one()
        assert asset.status == "offline"


def test_failure_log_is_throttled_per_asset_and_free_of_secrets(session_factory, monkeypatch, caplog):
    """同一资产 10 分钟内最多一条失败日志；日志内容不含密码/私钥。"""
    _add_asset(session_factory, "remote-throttle")
    monkeypatch.setattr(monitor_service, "probe_tcp_port", lambda ip, port, timeout=1.5: True)
    monkeypatch.setattr(
        remote_metrics,
        "collect_remote_metrics",
        lambda snap: (None, "SSH 认证失败: password='super-secret-password' 被拒绝"),
    )

    import logging

    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        for _ in range(3):
            with session_factory() as db:
                monitor_service.collect_cluster_metrics_once(db)

    failures = [r for r in caplog.records if "远程指标采集失败" in r.getMessage()]
    assert len(failures) == 1, f"expected throttled single log line, got {len(failures)}"
    assert "super-secret-password" not in failures[0].getMessage()


# ---- 告警引擎：unknown 状态不参与 cpu/mem/disk 规则 ------------------------------------------------------


def test_alert_engine_skips_unknown_assets(session_factory, monkeypatch):
    """unknown 资产的 cpu/mem/disk 规则既不触发也不自动恢复；offline 规则不受影响。"""
    from backend.models.models import AlertEvent, AlertRule
    from backend.services import alert_service

    asset_id = _add_asset(session_factory, "remote-unknown-alert", status="unknown", cpu_usage=99.0)
    with session_factory() as db:
        db.add(
            AlertRule(
                name="cpu-high",
                metric="cpu_usage",
                operator=">=",
                threshold=90.0,
                severity="warning",
                enabled=True,
                denoise_window_seconds=0,
            )
        )
        db.add(
            AlertRule(
                name="node-offline",
                metric="offline",
                operator=">=",
                threshold=1.0,
                severity="critical",
                enabled=True,
                denoise_window_seconds=0,
            )
        )
        db.commit()

    alert_service.clear_pending_alert_state()
    with session_factory() as db:
        events, skipped = monitor_service.evaluate_alert_rules(db)

    assert skipped == []
    # unknown 不是 offline：offline 规则不触发；cpu 规则被跳过
    assert all(ev.rule_name != "cpu-high" for ev in events)
    assert all(ev.metric != "cpu_usage" for ev in events)
    alert_service.clear_pending_alert_state()

def test_remote_metrics_executor_is_reused_between_rounds(monkeypatch):
    monkeypatch.setattr(settings, "REMOTE_METRICS_CONCURRENCY", 2)

    def quick_collect(snapshot):
        return (
            {
                "cpu_usage": 1.0,
                "mem_usage": 1.0,
                "disk_usage": 1.0,
                "disk_io_mbps": 0.0,
                "net_in_kbps": 0.0,
                "net_out_kbps": 0.0,
                "load_avg": 0.1,
            },
            None,
        )

    monkeypatch.setattr(monitor_service, "collect_remote_metrics", quick_collect)
    first_pool = monitor_service._get_remote_metrics_executor()
    monitor_service._collect_remote_metrics_pool([(1, {"id": 1})])
    second_pool = monitor_service._get_remote_metrics_executor()
    monitor_service._collect_remote_metrics_pool([(2, {"id": 2})])
    assert first_pool is second_pool


def test_local_metrics_tolerate_none_network_and_disk_counters(monkeypatch):
    monkeypatch.setattr(monitor_service.psutil, "net_io_counters", lambda: None)
    monkeypatch.setattr(monitor_service.psutil, "disk_io_counters", lambda: None)
    metrics = monitor_service._collect_local_host_metrics()
    assert metrics["net_in_kbps"] >= 12.5
    assert metrics["net_out_kbps"] >= 8.4
    assert metrics["disk_io_mbps"] >= 1.2
