"""Command risk assessment for batch execution.

Levels:
  * ``block``   - catastrophic / irreversible; refused for every role.
  * ``confirm`` - dangerous; requires an explicit ``confirm=true`` from the caller.
  * ``ok``      - no known risky pattern.

This is a guard-rail against mistakes, NOT a sandbox: a determined operator can obfuscate commands.
RBAC, audit and the OPS_ALLOW_LOCAL_EXEC switch remain the real controls.
"""
import re
from typing import List, Tuple

_F = re.IGNORECASE

# (regex, reason)
BLOCK_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\brm\s+(-[a-z]*\s+)*-[a-z]*[rf][a-z]*\s+(-[a-z]*\s+)*(--no-preserve-root\s+)?(/|/\*|~|~/|\$HOME)(\s|$|;|&|\|)", _F), "递归强制删除根目录/家目录"),
    (re.compile(r"--no-preserve-root", _F), "使用 --no-preserve-root"),
    (re.compile(r"\bmkfs(\.\w+)?\b", _F), "格式化文件系统 (mkfs)"),
    (re.compile(r"\bdd\b[^|;&]*\bof=/dev/(sd|vd|nvme|hd|xvd|mmcblk)", _F), "dd 直接写入块设备"),
    (re.compile(r">\s*/dev/(sd|vd|nvme|hd|xvd|mmcblk)\w*", _F), "重定向写入块设备"),
    (re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "fork 炸弹"),
    (re.compile(r"\bchmod\s+(-[a-z]+\s+)*[0-7]{3,4}\s+/(\s|$)", _F), "修改根目录权限"),
    (re.compile(r"\bchown\s+-R\s+\S+\s+/(\s|$)", _F), "递归修改根目录属主"),
]

CONFIRM_RULES: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b", _F), "关机/重启主机"),
    (re.compile(r"\binit\s+[06]\b", _F), "切换到关机/重启运行级别"),
    (re.compile(r"\bsystemctl\s+(stop|disable|mask|isolate|poweroff|reboot)\b", _F), "停止/禁用系统服务"),
    (re.compile(r"\bservice\s+\S+\s+stop\b", _F), "停止系统服务"),
    (re.compile(r"\brm\s+(-[a-z]+\s+)*-[a-z]*[rf]", _F), "递归/强制删除文件"),
    (re.compile(r"\bkill(all)?\s+(-9|-KILL|-SIGKILL)\b", _F), "强制终止进程"),
    (re.compile(r"\bpkill\b", _F), "按名称终止进程"),
    (re.compile(r"\b(iptables|nft|ufw)\b.*(-F|--flush|flush|disable|reset)", _F), "清空/关闭防火墙规则"),
    (re.compile(r"\bchmod\s+-R\b|\bchown\s+-R\b", _F), "递归修改权限/属主"),
    (re.compile(r"\b(drop|truncate)\s+(database|table|schema)\b", _F), "删除/清空数据库对象"),
    (re.compile(r"\b(curl|wget)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", _F), "下载并直接执行脚本"),
    (re.compile(r"\b(passwd|userdel|usermod|visudo)\b", _F), "修改账号/提权配置"),
    (re.compile(r"\bcrontab\s+-r\b", _F), "清空定时任务"),
    (re.compile(r"\b(fdisk|parted|wipefs|shred)\b", _F), "磁盘分区/擦除工具"),
]


def assess_command(command: str) -> Tuple[str, List[str]]:
    """Return (level, reasons). Multi-line / chained commands are scanned as a whole."""
    text = command or ""
    blocked = [reason for rx, reason in BLOCK_RULES if rx.search(text)]
    if blocked:
        return "block", blocked
    risky = [reason for rx, reason in CONFIRM_RULES if rx.search(text)]
    if risky:
        return "confirm", risky
    return "ok", []
