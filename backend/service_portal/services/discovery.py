"""Pluggable CMDB asset discovery providers (Kubernetes / Prometheus) and idempotent sync."""

from __future__ import annotations

import ipaddress
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.core.time_utils import utc_now
from backend.models.models import ServerAsset, User
from backend.service_portal.services.common import _loads_json
from backend.services.audit_service import record_audit


class DiscoveryFetchError(RuntimeError):
    """Raised when a configured discovery source cannot be fetched or decoded."""


@dataclass(frozen=True)
class DiscoveredAsset:
    """Normalized asset candidate produced by any discovery provider."""

    hostname: str
    ip: str = ""
    status: str = "unknown"
    group_name: str = "自动发现"
    region: str = ""
    os_info: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()


class DiscoveryProvider:
    """Base class for pluggable discovery providers.

    Register an instance with :func:`register_discovery_provider`; the router will call
    :meth:`fetch` only when :meth:`missing_config` is empty. Providers must never return
    fabricated assets: raise ``DiscoveryFetchError`` when the upstream source is unreachable
    or malformed.
    """

    name: str = ""
    required_env: tuple[str, ...] = ()

    def missing_config(self) -> list[str]:
        return [key for key in self.required_env if not os.environ.get(key, "").strip()]

    def fetch(self) -> list[DiscoveredAsset]:
        raise NotImplementedError


_DISCOVERY_HTTP_TIMEOUT_SECONDS = 10.0
_DISCOVERY_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _http_get_json(
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DiscoveryFetchError("发现源地址必须是合法 http(s) URL")
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "aether-ops-cmdb-discovery/1.0", **(headers or {})},
        method="GET",
    )
    try:
        # scheme is restricted to http/https above; B310 is a false positive here.
        with urllib.request.urlopen(  # nosec B310
            request, timeout=_DISCOVERY_HTTP_TIMEOUT_SECONDS, context=ssl_context
        ) as response:
            body = response.read(_DISCOVERY_MAX_RESPONSE_BYTES + 1)
            if len(body) > _DISCOVERY_MAX_RESPONSE_BYTES:
                raise DiscoveryFetchError("发现源响应体超过 8MiB 上限")
            try:
                return json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise DiscoveryFetchError("发现源响应不是合法 JSON") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DiscoveryFetchError(f"发现源请求失败：{type(exc).__name__}") from exc


def _active_http_get_json() -> Any:
    """Resolve the JSON fetcher, honouring patches applied to the compatibility facade.

    ``_http_get_json`` historically lived in ``backend.service_portal.service`` and callers
    replace it there to stub discovery sources. The facade now re-exports this module's
    function, so an override on either module must be observed by the built-in providers.
    """
    facade = sys.modules.get("backend.service_portal.service")
    facade_fetcher = getattr(facade, "_http_get_json", None) if facade is not None else None
    if facade_fetcher is not None and facade_fetcher is not _http_get_json:
        return facade_fetcher
    return _http_get_json


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


class KubernetesDiscoveryProvider(DiscoveryProvider):
    """Read Kubernetes Node objects from the cluster API as host assets."""

    name = "k8s"
    required_env = ("OPS_K8S_DISCOVERY_URL",)

    def fetch(self) -> list[DiscoveredAsset]:
        base = os.environ.get("OPS_K8S_DISCOVERY_URL", "").strip().rstrip("/")
        token = os.environ.get("OPS_K8S_DISCOVERY_TOKEN", "").strip()
        ca_file = os.environ.get("OPS_K8S_DISCOVERY_CA_FILE", "").strip()
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        ssl_context: Optional[ssl.SSLContext] = None
        if base.startswith("https://") and ca_file:
            try:
                ssl_context = ssl.create_default_context(cafile=ca_file)
            except (OSError, ssl.SSLError) as exc:
                raise DiscoveryFetchError("K8s 发现源 CA 文件不可读取") from exc
        url = base if base.endswith("/api/v1/nodes") else base + "/api/v1/nodes"
        payload = _active_http_get_json()(url, headers=headers, ssl_context=ssl_context)
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            raise DiscoveryFetchError("K8s 节点列表响应格式不合法")
        result: list[DiscoveredAsset] = []
        for item in _as_list(payload.get("items")):
            if not isinstance(item, dict):
                continue
            metadata = _as_dict(item.get("metadata"))
            status_obj = _as_dict(item.get("status"))
            hostname = str(metadata.get("name") or "").strip()
            if not hostname:
                continue
            addresses = _as_list(status_obj.get("addresses"))
            internal_ip = ""
            for address in addresses:
                if isinstance(address, dict) and address.get("type") == "InternalIP":
                    internal_ip = str(address.get("address") or "").strip()
                    break
            conditions = _as_list(status_obj.get("conditions"))
            ready = next(
                (
                    _as_dict(condition).get("status")
                    for condition in conditions
                    if isinstance(condition, dict) and condition.get("type") == "Ready"
                ),
                None,
            )
            asset_status = "online" if ready == "True" else ("offline" if ready == "False" else "unknown")
            labels = _as_dict(metadata.get("labels"))
            node_info = _as_dict(status_obj.get("nodeInfo"))
            tags = ["discovered:k8s", "managed-by:k8s", f"kubernetes.io/hostname={hostname}"]
            for key in ("topology.kubernetes.io/region", "topology.kubernetes.io/zone"):
                if labels.get(key):
                    tags.append(f"{key}={labels[key]}")
            result.append(
                DiscoveredAsset(
                    hostname=hostname,
                    ip=internal_ip,
                    status=asset_status,
                    group_name="K8s 集群节点",
                    region=str(labels.get("topology.kubernetes.io/region") or ""),
                    os_info=str(node_info.get("osImage") or node_info.get("kubeletVersion") or "")[:128],
                    description=f"Kubernetes 自动发现节点 {hostname}",
                    tags=tuple(tags),
                )
            )
        return result


class PrometheusDiscoveryProvider(DiscoveryProvider):
    """Read active Prometheus scrape targets and map reachable instances to host assets."""

    name = "prometheus"
    required_env = ("OPS_PROMETHEUS_DISCOVERY_URL",)

    def fetch(self) -> list[DiscoveredAsset]:
        base = os.environ.get("OPS_PROMETHEUS_DISCOVERY_URL", "").strip().rstrip("/")
        token = os.environ.get("OPS_PROMETHEUS_DISCOVERY_TOKEN", "").strip()
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = base if base.endswith("/api/v1/targets") else base + "/api/v1/targets"
        payload = _active_http_get_json()(url, headers=headers)
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise DiscoveryFetchError("Prometheus targets 响应不是 success 状态")
        data = payload.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("activeTargets"), list):
            raise DiscoveryFetchError("Prometheus targets 响应格式不合法")
        by_hostname: dict[str, DiscoveredAsset] = {}
        for target in _as_list(data.get("activeTargets")):
            if not isinstance(target, dict):
                continue
            labels = _as_dict(target.get("labels"))
            discovered = _as_dict(target.get("discoveredLabels"))
            instance = str(labels.get("instance") or target.get("scrapeUrl") or "").strip()
            instance_host = instance
            instance_port = ""
            if "://" in instance_host:
                instance_host = urllib.parse.urlparse(instance_host).hostname or ""
            if instance_host.count(":") == 1 and not instance_host.startswith("["):
                instance_host, instance_port = instance_host.rsplit(":", 1)
                instance_port = instance_port if instance_port.isdigit() else ""
            hostname = str(
                labels.get("node")
                or labels.get("hostname")
                or labels.get("node_name")
                or discovered.get("__meta_kubernetes_node_name")
                or instance_host
                or ""
            ).strip()
            if not hostname:
                continue
            ip_candidate = instance_host if _is_ip(instance_host) else ""
            job = str(labels.get("job") or "")
            health = str(target.get("health") or "").lower()
            status = "online" if health == "up" else ("offline" if health == "down" else "unknown")
            tags = tuple(
                item
                for item in (
                    "discovered:prometheus",
                    "managed-by:prometheus",
                    f"prometheus:job={job}" if job else "",
                    f"prometheus:instance={instance}" if instance else "",
                )
                if item
            )
            existing = by_hostname.get(hostname)
            if existing is None or (not existing.ip and ip_candidate):
                by_hostname[hostname] = DiscoveredAsset(
                    hostname=hostname,
                    ip=ip_candidate,
                    status=status,
                    group_name="Prometheus 监控目标",
                    region="",
                    os_info="",
                    description=f"Prometheus 自动发现 target job={job or '-'} instance={instance or '-'}",
                    tags=tags,
                )
        return list(by_hostname.values())


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip("[]"))
        return True
    except ValueError:
        return False


_DISCOVERY_REGISTRY: dict[str, DiscoveryProvider] = {}
_DISCOVERY_ALIASES = {"kubernetes": "k8s", "prom": "prometheus"}


def _normalize_provider_name(name: str) -> str:
    normalized = str(name or "").strip().lower()
    return _DISCOVERY_ALIASES.get(normalized, normalized)


def register_discovery_provider(provider: DiscoveryProvider, *, replace: bool = False) -> None:
    name = _normalize_provider_name(provider.name)
    if not name:
        raise ValueError("发现源 provider.name 不能为空")
    if name in _DISCOVERY_REGISTRY and not replace:
        raise ValueError(f"发现源 {name} 已注册；如需替换请显式 replace=True")
    _DISCOVERY_REGISTRY[name] = provider


def list_discovery_providers() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for name in sorted(_DISCOVERY_REGISTRY):
        provider = _DISCOVERY_REGISTRY[name]
        missing = provider.missing_config()
        result.append(
            {
                "provider": name,
                "configured": not missing,
                "status": "configured" if not missing else "unconfigured",
                "required_env": list(provider.required_env),
                "missing_config": missing,
            }
        )
    return result


def sync_discovered_assets(
    db: Session,
    *,
    provider_name: str,
    actor: User,
    dry_run: bool = False,
    client_ip: str = "127.0.0.1",
) -> dict[str, Any]:
    """Run a provider and idempotently upsert only assets it owns.

    Manually curated assets sharing a hostname are counted as ``skipped_manual`` and are
    never overwritten. Tags ending in ``managed-by:<provider>`` mark discovery ownership.
    """
    name = _normalize_provider_name(provider_name)
    provider = _DISCOVERY_REGISTRY.get(name)
    if provider is None:
        raise HTTPException(
            status_code=400,
            detail=f"不支持或未注册的发现源 {provider_name!r}；可用: {sorted(_DISCOVERY_REGISTRY)}",
        )
    missing = provider.missing_config()
    base_result: dict[str, Any] = {
        "provider": name,
        "dry_run": bool(dry_run),
        "discovered": 0,
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped_manual": 0,
        "failed": 0,
        "errors": [],
        "missing_config": missing,
    }
    if missing:
        base_result.update(
            {
                "status": "unconfigured",
                "message": "发现源尚未配置，未访问外部系统，未写入任何资产",
                "items": [],
            }
        )
        return base_result
    try:
        candidates = provider.fetch()
    except DiscoveryFetchError as exc:
        base_result.update({"status": "failed", "message": str(exc), "items": []})
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=f"自动发现失败（未写入资产）: {exc}",
            client_ip=client_ip,
            status="failed",
        )
        return base_result
    except Exception as exc:  # A broken third-party plugin must surface as failure, not fake success.
        base_result.update(
            {"status": "failed", "message": f"发现源插件执行异常：{type(exc).__name__}", "items": []}
        )
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=f"自动发现插件异常（未写入资产）: {type(exc).__name__}",
            client_ip=client_ip,
            status="failed",
        )
        return base_result

    now = utc_now()
    base_result["discovered"] = len(candidates)
    ownership_tag = f"managed-by:{name}"
    items: list[dict[str, Any]] = []
    created_rows: list[ServerAsset] = []
    updated_rows: list[tuple[ServerAsset, list[str]]] = []
    existing_rows = db.query(ServerAsset).order_by(ServerAsset.id.asc()).all()
    by_hostname = {str(row.hostname).casefold(): row for row in existing_rows}
    seen_hostnames: set[str] = set()
    for candidate in candidates:
        try:
            hostname = str(candidate.hostname or "").strip()
            if not hostname or len(hostname) > 128:
                raise ValueError("hostname 为空或超过 128 字符")
            host_key = hostname.casefold()
            if host_key in seen_hostnames:
                base_result["unchanged"] += 1
                continue
            seen_hostnames.add(host_key)
            ip_value = str(candidate.ip or "").strip()
            if ip_value:
                try:
                    ipaddress.ip_address(ip_value)
                except ValueError as exc:
                    raise ValueError(f"{hostname}: IP 地址不合法 {ip_value!r}") from exc
            status_value = str(candidate.status or "unknown").strip().lower()
            if status_value not in ("online", "offline", "warning", "critical", "degraded", "unknown"):
                status_value = "unknown"
            tags = sorted({str(tag).strip() for tag in candidate.tags if str(tag).strip()} | {ownership_tag})
            existing = by_hostname.get(host_key)
            if existing is None:
                if dry_run:
                    items.append({"hostname": hostname, "action": "would_create", "status": status_value})
                    base_result["created"] += 1
                    continue
                row = ServerAsset(
                    hostname=hostname,
                    ip=ip_value,
                    port=22,
                    ssh_user="discovered",
                    # Do not use "simulated" or a made-up auth type here: existing
                    # monitor_service falls through to fake telemetry drift for unknown
                    # auth types. "password" with blank credentials enters only the real
                    # TCP/SSH probe paths, which fail honestly and never invent metrics.
                    auth_type="password",
                    ssh_password="",
                    ssh_key="",
                    ssh_host_key_fingerprint="",
                    group_name=str(candidate.group_name or "自动发现")[:64],
                    region=str(candidate.region or "")[:64],
                    os_info=str(candidate.os_info or "")[:128],
                    cpu_cores=0,
                    memory_gb=0.0,
                    disk_gb=0.0,
                    tags=json.dumps(tags, ensure_ascii=False),
                    description=str(candidate.description or "")[:2000],
                    status=status_value,
                    cpu_usage=0.0,
                    mem_usage=0.0,
                    disk_usage=0.0,
                    disk_io_mbps=0.0,
                    net_in_kbps=0.0,
                    net_out_kbps=0.0,
                    load_avg=0.0,
                    services_json="{}",
                    last_heartbeat=None,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                created_rows.append(row)
                by_hostname[host_key] = row
                items.append({"hostname": hostname, "action": "created", "status": status_value})
                base_result["created"] += 1
                continue
            existing_tags = [str(tag) for tag in _loads_json(existing.tags, [])]
            if ownership_tag not in existing_tags:
                base_result["skipped_manual"] += 1
                items.append({"hostname": hostname, "action": "skipped_manual", "asset_id": int(existing.id)})
                continue
            changes: dict[str, Any] = {}
            if status_value != (existing.status or ""):
                changes["status"] = status_value
            if ip_value and ip_value != (existing.ip or ""):
                changes["ip"] = ip_value
            if candidate.group_name and str(candidate.group_name)[:64] != (existing.group_name or ""):
                changes["group_name"] = str(candidate.group_name)[:64]
            if candidate.region and str(candidate.region)[:64] != (existing.region or ""):
                changes["region"] = str(candidate.region)[:64]
            if candidate.os_info and str(candidate.os_info)[:128] != (existing.os_info or ""):
                changes["os_info"] = str(candidate.os_info)[:128]
            if candidate.description and str(candidate.description)[:2000] != (existing.description or ""):
                changes["description"] = str(candidate.description)[:2000]
            merged_tags = sorted(set(existing_tags) | set(tags))
            if merged_tags != sorted(existing_tags):
                changes["tags"] = json.dumps(merged_tags, ensure_ascii=False)
            if not changes:
                base_result["unchanged"] += 1
                items.append({"hostname": hostname, "action": "unchanged", "asset_id": int(existing.id)})
                continue
            if dry_run:
                items.append(
                    {
                        "hostname": hostname,
                        "action": "would_update",
                        "asset_id": int(existing.id),
                        "fields": sorted(changes),
                    }
                )
                base_result["updated"] += 1
                continue
            for field_name, field_value in changes.items():
                setattr(existing, field_name, field_value)
            existing.updated_at = now
            updated_rows.append((existing, sorted(changes)))
            items.append(
                {
                    "hostname": hostname,
                    "action": "updated",
                    "asset_id": int(existing.id),
                    "fields": sorted(changes),
                }
            )
            base_result["updated"] += 1
        except Exception as exc:
            base_result["failed"] += 1
            base_result["errors"].append(f"{type(exc).__name__}: {exc}")
            items.append({"hostname": str(getattr(candidate, "hostname", "")), "action": "failed", "error": str(exc)})
    base_result["items"] = items
    base_result["status"] = "success" if base_result["failed"] == 0 else "partial"
    base_result["message"] = (
        "已同步自动发现资产"
        if not dry_run
        else "dry-run 仅计算同步计划，未写入资产"
    )
    if not dry_run and (created_rows or updated_rows):
        db.flush()
        if created_rows:
            # ServerAsset.last_heartbeat has a model-level default; a discovery timestamp
            # is not a real agent heartbeat, so keep the column NULL for new assets.
            for created_row in created_rows:
                created_row.last_heartbeat = None
            db.flush()
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=(
                f"自动发现同步: discovered={len(candidates)}, created={base_result['created']}, "
                f"updated={base_result['updated']}, unchanged={base_result['unchanged']}, "
                f"skipped_manual={base_result['skipped_manual']}, failed={base_result['failed']}"
            ),
            client_ip=client_ip,
            status="success" if base_result["failed"] == 0 else "failed",
            commit=False,
        )
        db.commit()
    elif not dry_run:
        record_audit(
            db,
            username=actor.username,
            module="CMDB",
            action="CMDB_DISCOVERY_SYNC",
            target=f"provider:{name}",
            detail=(
                f"自动发现同步无变更: discovered={len(candidates)}, unchanged={base_result['unchanged']}, "
                f"skipped_manual={base_result['skipped_manual']}, failed={base_result['failed']}"
            ),
            client_ip=client_ip,
            status="success" if base_result["failed"] == 0 else "failed",
        )
    return base_result


register_discovery_provider(KubernetesDiscoveryProvider())
register_discovery_provider(PrometheusDiscoveryProvider())
