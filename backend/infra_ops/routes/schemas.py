"""Pydantic request schemas for the infrastructure & operations API."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ChangeControlled(BaseModel):
    change_ticket: Optional[str] = Field(None, max_length=64)


class ClusterCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(..., min_length=2, max_length=128)
    description: str = Field("", max_length=255)
    region: str = Field("张江 / 亦庄", max_length=64)


class HostCreate(ChangeControlled):
    cluster_id: int
    hostname: str = Field(..., min_length=2, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    role: str = Field("应用节点", max_length=64)
    ip: str = Field(..., min_length=3, max_length=64)
    port: int = Field(22, ge=1, le=65535)
    ssh_user: str = Field("ops", max_length=64)
    conn_timeout: int = Field(10, ge=1, le=120)
    tofu_policy: str = Field("reject", max_length=32)
    idc: str = Field("张江", max_length=64)
    env: str = Field("生产", max_length=32)
    spec: str = Field("", max_length=64)
    os_info: str = Field("", max_length=128)
    key_state: str = Field("pending", max_length=32)
    fingerprint: str = Field("", max_length=128)
    latency_ms: Optional[float] = Field(None, ge=0, le=60000)
    status: str = Field("online", max_length=32)


class HostUpdate(ChangeControlled):
    role: Optional[str] = Field(None, max_length=64)
    ip: Optional[str] = Field(None, min_length=3, max_length=64)
    port: Optional[int] = Field(None, ge=1, le=65535)
    ssh_user: Optional[str] = Field(None, max_length=64)
    conn_timeout: Optional[int] = Field(None, ge=1, le=120)
    tofu_policy: Optional[str] = None
    idc: Optional[str] = Field(None, max_length=64)
    env: Optional[str] = None
    spec: Optional[str] = Field(None, max_length=64)
    os_info: Optional[str] = Field(None, max_length=128)
    key_state: Optional[str] = None
    fingerprint: Optional[str] = Field(None, max_length=128)
    status: Optional[str] = None


class InspectRequest(BaseModel):
    live_probe: bool = False


class InspectBatchRequest(BaseModel):
    cluster_id: Optional[int] = None
    host_ids: Optional[list[int]] = None
    live_probe: bool = False


class DrillCreate(ChangeControlled):
    cluster_id: int
    name: str = Field(..., min_length=2, max_length=160)
    mode: str = Field("switchover", pattern=r"^(switchover|failback)$")
    target_rpo_seconds: int = Field(0, ge=0, le=86400)
    target_rto_seconds: int = Field(300, ge=1, le=86400)
    steps: Optional[list[str]] = None
    note: str = Field("", max_length=4000)


class MiddlewareParamCreate(ChangeControlled):
    cluster_id: int
    component: str = Field(..., min_length=1, max_length=64)
    instance: str = Field("", max_length=128)
    env: str = Field("生产", max_length=32)
    param_key: str = Field(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    param_value: str = Field(..., min_length=1, max_length=512)
    unit: str = Field("", max_length=32)
    risk_level: str = Field("medium", max_length=16)
    description: str = Field("", max_length=512)


class MiddlewareParamUpdate(ChangeControlled):
    instance: Optional[str] = Field(None, max_length=128)
    env: Optional[str] = None
    param_value: Optional[str] = Field(None, min_length=1, max_length=512)
    unit: Optional[str] = Field(None, max_length=32)
    risk_level: Optional[str] = None
    description: Optional[str] = Field(None, max_length=512)


class NetworkPolicyCreate(ChangeControlled):
    cluster_id: int
    name: str = Field(..., min_length=2, max_length=128)
    kind: str = Field("network", max_length=32)
    source: str = Field("", max_length=128)
    destination: str = Field(..., min_length=1, max_length=128)
    port: Optional[int] = Field(None, ge=1, le=65535)
    protocol: str = Field("TCP", max_length=16)
    action: str = Field("allow", max_length=16)
    priority: int = Field(100, ge=0, le=10000)
    tls_mode: str = Field("", max_length=64)
    enabled: bool = True
    description: str = Field("", max_length=512)


class NetworkPolicyUpdate(ChangeControlled):
    name: Optional[str] = Field(None, min_length=2, max_length=128)
    kind: Optional[str] = None
    source: Optional[str] = Field(None, max_length=128)
    destination: Optional[str] = Field(None, min_length=1, max_length=128)
    port: Optional[int] = Field(None, ge=1, le=65535)
    protocol: Optional[str] = None
    action: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=10000)
    tls_mode: Optional[str] = Field(None, max_length=64)
    enabled: Optional[bool] = None
    description: Optional[str] = Field(None, max_length=512)


class ChangeWindowCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    reason: str = Field("", max_length=2000)
    scope: str = Field("all", pattern=r"^(all|batch|infra)$")
    starts_at: datetime
    ends_at: datetime


class ChangeTicketCreate(BaseModel):
    ticket_no: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]+$")
    title: str = Field(..., min_length=1, max_length=200)
    scope: str = Field("all", pattern=r"^(all|batch|infra)$")
    valid_from: datetime
    valid_until: datetime
    note: str = Field("", max_length=1000)
