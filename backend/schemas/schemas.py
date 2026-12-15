import json
import math
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, get_args

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from backend.core.time_utils import utc_iso_z


# ---------- Auth ----------
class LoginRequest(BaseModel):
    # Bounded to the DB column sizes: oversized credentials are rejected by the
    # schema (422) instead of reaching password hashing / audit writes.
    username: str = Field(..., max_length=64)
    password: str = Field(..., max_length=256)


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str
    role: str
    email: str
    is_active: bool
    last_login_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("last_login_at")
    def _serialize_last_login(self, value: Optional[datetime]) -> Optional[str]:
        return utc_iso_z(value)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- CMDB ----------
class ServerAssetCreate(BaseModel):
    hostname: str = Field(..., min_length=1, max_length=128)
    ip: str = Field(..., min_length=1, max_length=64)
    port: int = Field(22, ge=1, le=65535)
    ssh_user: str = Field("root", max_length=64)
    auth_type: str = "simulated"  # local / password / key / simulated
    ssh_password: str = ""
    ssh_key: str = ""
    # 非演示模式的新资产默认不携带任何虚构硬件信息（0/空值由前端显示为 “—”）。
    group_name: str = Field("未分组", max_length=64)
    region: str = Field("", max_length=64)
    os_info: str = Field("", max_length=128)
    cpu_cores: int = Field(0, ge=0)
    memory_gb: float = Field(0.0, ge=0, allow_inf_nan=False)
    disk_gb: float = Field(0.0, ge=0, allow_inf_nan=False)
    tags: List[str] = Field(default_factory=list)
    description: str = ""


class ServerAssetUpdate(BaseModel):
    hostname: Optional[str] = Field(None, min_length=1, max_length=128)
    ip: Optional[str] = Field(None, min_length=1, max_length=64)
    port: Optional[int] = Field(None, ge=1, le=65535)
    ssh_user: Optional[str] = Field(None, max_length=64)
    auth_type: Optional[str] = None
    ssh_password: Optional[str] = None
    ssh_key: Optional[str] = None
    group_name: Optional[str] = Field(None, max_length=64)
    region: Optional[str] = Field(None, max_length=64)
    os_info: Optional[str] = Field(None, max_length=128)
    cpu_cores: Optional[int] = Field(None, ge=0)
    memory_gb: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    disk_gb: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    tags: Optional[List[str]] = None
    description: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_nulls(cls, data):
        """非空列（hostname/ip/port 等）不允许通过显式 null 被清空。"""
        if isinstance(data, dict):
            null_fields = [key for key, value in data.items() if value is None and key in cls.model_fields]
            if null_fields:
                raise ValueError(
                    f"字段不允许为 null: {', '.join(null_fields)}；不修改的字段请不要传"
                )
        return data


class ServerAssetOut(BaseModel):
    id: int
    hostname: str
    ip: str
    port: int
    ssh_user: str
    auth_type: str
    group_name: str
    region: str
    os_info: str
    cpu_cores: int
    memory_gb: float
    disk_gb: float
    tags: List[str] = Field(default_factory=list)
    status: str
    cpu_usage: float
    mem_usage: float
    disk_usage: float
    disk_io_mbps: float
    net_in_kbps: float
    net_out_kbps: float
    load_avg: float
    services: Dict[str, str] = Field(default_factory=dict)
    description: str
    last_heartbeat: Optional[datetime] = None
    created_at: Optional[datetime] = None

    @field_serializer("last_heartbeat", "created_at")
    def _serialize_asset_times(self, value: Optional[datetime]) -> Optional[str]:
        return utc_iso_z(value)


# ---------- Observability ----------
class LogCreate(BaseModel):
    hostname: str = Field("control-plane-01", max_length=128)
    service: str = Field("app-gateway", max_length=64)
    level: str = Field("INFO", max_length=16)
    message: str = Field(..., max_length=8192)
    source: str = Field("/var/log/aether-ops.log", max_length=128)


# ---------- Alerts ----------
AlertMetric = Literal["cpu_usage", "mem_usage", "disk_usage", "load_avg", "offline"]
AlertOperator = Literal[">", ">=", "<", "<=", "=="]
AlertSeverity = Literal["info", "warning", "critical"]

# Single source of truth for runtime alert-rule validation outside of Pydantic schemas.
ALERT_METRICS = frozenset(get_args(AlertMetric))
ALERT_OPERATORS = frozenset(get_args(AlertOperator))
ALERT_SEVERITIES = frozenset(get_args(AlertSeverity))


def _normalize_rule_name(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("规则名称不能为空")
    return value


MAX_CHANNEL_CONFIG_BYTES = 8 * 1024


def _validate_channel_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Notification configs are flat maps of scalars / string arrays, <= 8 KB."""
    if not isinstance(config, dict):
        raise ValueError("config 必须是 JSON 对象")
    for key, value in config.items():
        if not isinstance(key, str):
            raise ValueError("config 的键必须是字符串")
        if value is None:
            raise ValueError(f"config 字段 {key!r} 不允许为 null；不修改的键请不要传")
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"config 字段 {key!r} 必须是有限数值")
        elif isinstance(value, str):
            continue
        elif isinstance(value, list):
            if not all(isinstance(item, str) for item in value):
                raise ValueError(f"config 字段 {key!r} 的数组只能包含字符串")
        else:
            raise ValueError(f"config 字段 {key!r} 仅支持标量或字符串数组，不支持嵌套对象")
    try:
        serialized = json.dumps(config, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("config 无法序列化为 JSON") from exc
    if len(serialized.encode("utf-8")) > MAX_CHANNEL_CONFIG_BYTES:
        raise ValueError("config 序列化后不能超过 8 KB")
    return config


def _validate_optional_channel_config(config: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if config is None:
        return None
    return _validate_channel_config(config)


ChannelType = Literal["webhook", "dingtalk", "wecom", "email"]


def _normalize_channel_type(value):
    return value.strip().lower() if isinstance(value, str) else value


class NotificationChannelCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    channel_type: ChannelType  # webhook / dingtalk / wecom / email
    config: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

    _validate_config = field_validator("config")(_validate_channel_config)
    _validate_type = field_validator("channel_type", mode="before")(_normalize_channel_type)


class NotificationChannelUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    channel_type: Optional[ChannelType] = None
    config: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None

    _validate_type = field_validator("channel_type", mode="before")(_normalize_channel_type)

    _validate_config = field_validator("config")(_validate_optional_channel_config)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_nulls(cls, data):
        """Partial update may omit fields, but must never explicitly clear one."""
        if isinstance(data, dict):
            null_fields = [key for key, value in data.items() if value is None and key in cls.model_fields]
            if null_fields:
                raise ValueError(
                    f"字段不允许为 null: {', '.join(null_fields)}；不修改的字段请不要传"
                )
        return data


class AlertRuleCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    metric: AlertMetric
    operator: AlertOperator = ">="
    threshold: float = Field(85.0, ge=0, allow_inf_nan=False)
    severity: AlertSeverity = "warning"
    target_group: str = Field("ALL", max_length=64)
    denoise_window_seconds: int = Field(180, ge=0)
    for_seconds: int = Field(0, ge=0, le=86400)
    notify_on_resolve: bool = True
    enabled: bool = True
    channel_ids: List[int] = Field(default_factory=list)

    _normalize_name = field_validator("name")(_normalize_rule_name)


class AlertRuleUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=128)
    metric: Optional[AlertMetric] = None
    operator: Optional[AlertOperator] = None
    threshold: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    severity: Optional[AlertSeverity] = None
    target_group: Optional[str] = Field(None, max_length=64)
    denoise_window_seconds: Optional[int] = Field(None, ge=0)
    for_seconds: Optional[int] = Field(None, ge=0, le=86400)
    notify_on_resolve: Optional[bool] = None
    enabled: Optional[bool] = None
    channel_ids: Optional[List[int]] = None

    _normalize_name = field_validator("name")(_normalize_rule_name)

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_nulls(cls, data):
        """Partial update may omit fields, but must never explicitly clear one."""
        if isinstance(data, dict):
            null_fields = [key for key, value in data.items() if value is None and key in cls.model_fields]
            if null_fields:
                raise ValueError(
                    f"字段不允许为 null: {', '.join(null_fields)}；不修改的字段请不要传"
                )
        return data


class SilenceRequest(BaseModel):
    minutes: int = Field(30, ge=0, le=10080)


# ---------- Batch Operations ----------
class BatchJobCreate(BaseModel):
    name: str = Field("批量命令下发", max_length=128)
    execution_type: Literal["command", "script"] = "command"  # command / script
    command: str = Field(..., min_length=1)
    target_asset_ids: List[int] = Field(..., min_length=1)
    confirm: bool = False  # must be true to run commands flagged as dangerous by the command guard
