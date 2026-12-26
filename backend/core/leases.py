"""Distributed heartbeat leases on Redis, with an atomic in-process fallback lock."""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from backend.core.state_store import get_state_store

logger = logging.getLogger("aether.leases")

_LOCAL_LOCK = threading.RLock()
_LOCAL_LEASES: dict[str, dict[str, Any]] = {}
_RENEW_LUA = (
    "local v=redis.call('get',KEYS[1]); "
    "if v then local ok,obj=pcall(cjson.decode,v); "
    "if ok and obj.token==ARGV[1] and obj.owner==ARGV[2] then "
    "obj.expires_at=tonumber(ARGV[3]); obj.heartbeat_at=tonumber(ARGV[4]); "
    "redis.call('set',KEYS[1],cjson.encode(obj)); redis.call('pexpire',KEYS[1],ARGV[5]); return 1 end end; "
    "return 0"
)
_REDEEM_LUA = (
    "local v=redis.call('get',KEYS[1]); "
    "if v then local ok,obj=pcall(cjson.decode,v); "
    "if ok and obj.token==ARGV[1] and obj.owner==ARGV[2] then "
    "obj.token=ARGV[3]; obj.acquired_at=tonumber(ARGV[4]); obj.heartbeat_at=tonumber(ARGV[4]); "
    "obj.expires_at=tonumber(ARGV[5]); "
    "redis.call('set',KEYS[1],cjson.encode(obj)); redis.call('pexpire',KEYS[1],ARGV[6]); return 1 end end; "
    "return 0"
)
_RELEASE_LUA = (
    "local v=redis.call('get',KEYS[1]); "
    "if v then local ok,obj=pcall(cjson.decode,v); "
    "if ok and obj.token==ARGV[1] and obj.owner==ARGV[2] then return redis.call('del',KEYS[1]) end end; "
    "return 0"
)


@dataclass(frozen=True)
class Lease:
    name: str
    owner: str
    fencing_token: str
    expires_at: float
    acquired_at: float
    backend: str = "memory"

    @property
    def token(self) -> str:
        return self.fencing_token


class LeaseManager:
    """Acquire/renew/release leases with fencing tokens.

    Redis keys carry a TTL, so a dead worker's lease disappears automatically and a
    new owner can acquire a fresh fencing token. If Redis is absent or fails at
    runtime, an in-process reader-writer lock fallback keeps single-worker safety;
    multi-worker exclusivity then degrades explicitly and is logged.
    """

    def __init__(
        self,
        *,
        store: Any = None,
        clock: Optional[Callable[[], float]] = None,
        namespace: str = "aether:lease",
        owner: Optional[str] = None,
        allow_memory: bool = True,
    ) -> None:
        self._store = store
        self._clock = clock or time.time
        self.namespace = namespace
        self.owner = owner or f"{secrets.token_hex(4)}"
        self.allow_memory = bool(allow_memory)
        self.last_error: str | None = None

    def _key(self, name: str) -> str:
        return f"{self.namespace}:{name}"

    def _redis(self):
        store = self._store if self._store is not None else get_state_store()
        if not getattr(store, "shared", False):
            return None
        try:
            client = store.redis_client()
            if client is not None and hasattr(client, "set") and hasattr(client, "eval"):
                return client
        except Exception as exc:  # noqa: BLE001 - optional runtime capability probe
            self.last_error = f"redis_client:{type(exc).__name__}"
            logger.warning("[LEASE] Redis client unavailable (%s), local fallback active", type(exc).__name__)
        return None

    def _degrade(self, operation: str, exc: Exception) -> None:
        self.last_error = f"{operation}:{type(exc).__name__}"
        logger.warning(
            "[LEASE] Redis %s failed (%s); lease now uses process-local fallback and cannot coordinate workers",
            operation,
            type(exc).__name__,
        )

    def _redis_errors(self, exc: Exception) -> bool:
        try:
            import redis

            return isinstance(exc, (redis.RedisError, OSError, TimeoutError))
        except ImportError:
            return isinstance(exc, (OSError, TimeoutError))

    def _local_acquire(self, name: str, owner: str, ttl_seconds: float) -> Optional[Lease]:
        if not self.allow_memory:
            self.last_error = "shared_unavailable"
            logger.error("[LEASE] shared lease unavailable; memory fallback is disabled for this manager")
            return None
        key = self._key(name)
        now = float(self._clock())
        with _LOCAL_LOCK:
            current = _LOCAL_LEASES.get(key)
            if current is not None and float(current["expires_at"]) > now:
                return None
            token = secrets.token_hex(16)
            record: dict[str, Any] = {
                "name": name,
                "owner": owner,
                "token": token,
                "acquired_at": now,
                "heartbeat_at": now,
                "expires_at": now + float(ttl_seconds),
                "backend": "memory",
            }
            _LOCAL_LEASES[key] = record
            return Lease(
                name=name,
                owner=owner,
                fencing_token=token,
                expires_at=float(record["expires_at"]),
                acquired_at=now,
                backend="memory",
            )

    def acquire(self, name: str, *, owner: Optional[str] = None, ttl_seconds: float = 30.0) -> Optional[Lease]:
        owner_value = owner or self.owner
        ttl = max(0.05, float(ttl_seconds))
        now = float(self._clock())
        token = secrets.token_hex(16)
        record: dict[str, Any] = {
            "name": name,
            "owner": owner_value,
            "token": token,
            "acquired_at": now,
            "heartbeat_at": now,
            "expires_at": now + ttl,
            "backend": "redis",
        }
        client = self._redis()
        if client is not None:
            try:
                acquired = client.set(
                    self._key(name), json.dumps(record, separators=(",", ":")), nx=True, px=max(50, int(ttl * 1000))
                )
                if not acquired:
                    return None
                self.last_error = None
                return Lease(
                    name=name,
                    owner=owner_value,
                    fencing_token=token,
                    expires_at=float(record["expires_at"]),
                    acquired_at=now,
                    backend="redis",
                )
            except Exception as exc:  # noqa: BLE001
                if not self._redis_errors(exc):
                    raise
                self._degrade("acquire", exc)
        return self._local_acquire(name, owner_value, ttl)

    def renew(self, name: str, *, owner: Optional[str] = None, fencing_token: str, ttl_seconds: float = 30.0) -> bool:
        owner_value = owner or self.owner
        ttl = max(0.05, float(ttl_seconds))
        now = float(self._clock())
        client = self._redis()
        if client is not None:
            try:
                result = client.eval(
                    _RENEW_LUA,
                    1,
                    self._key(name),
                    fencing_token,
                    owner_value,
                    str(now + ttl),
                    str(now),
                    str(max(50, int(ttl * 1000))),
                )
                return bool(result)
            except Exception as exc:  # noqa: BLE001
                if not self._redis_errors(exc):
                    raise
                self._degrade("renew", exc)
        if not self.allow_memory:
            return False
        key = self._key(name)
        with _LOCAL_LOCK:
            current = _LOCAL_LEASES.get(key)
            if (
                current is None
                or float(current["expires_at"]) <= now
                or current.get("owner") != owner_value
                or current.get("token") != fencing_token
            ):
                return False
            current["expires_at"] = now + ttl
            current["heartbeat_at"] = now
            return True

    def redeem(
        self,
        name: str,
        *,
        owner: Optional[str] = None,
        fencing_token: str,
        new_fencing_token: str,
        ttl_seconds: float = 30.0,
    ) -> Optional[Lease]:
        """Rotate a still-owned lease to a fresh fencing token, atomically.

        Used when a lease travels with a queued job (or before a worker starts executing):
        only the first consumer of the old token can redeem it. Duplicate messages carrying the
        same token therefore cannot both pass the pre-execution check.
        """
        owner_value = owner or self.owner
        ttl = max(0.05, float(ttl_seconds))
        now = float(self._clock())
        client = self._redis()
        if client is not None:
            try:
                result = client.eval(
                    _REDEEM_LUA,
                    1,
                    self._key(name),
                    fencing_token,
                    owner_value,
                    new_fencing_token,
                    str(now),
                    str(now + ttl),
                    str(max(50, int(ttl * 1000))),
                )
                if not result:
                    return None
                return Lease(
                    name=name,
                    owner=owner_value,
                    fencing_token=new_fencing_token,
                    expires_at=now + ttl,
                    acquired_at=now,
                    backend="redis",
                )
            except Exception as exc:  # noqa: BLE001
                if not self._redis_errors(exc):
                    raise
                self._degrade("redeem", exc)
        if not self.allow_memory:
            return None
        key = self._key(name)
        with _LOCAL_LOCK:
            current = _LOCAL_LEASES.get(key)
            if (
                current is None
                or float(current["expires_at"]) <= now
                or current.get("owner") != owner_value
                or current.get("token") != fencing_token
            ):
                return None
            current["token"] = new_fencing_token
            current["acquired_at"] = now
            current["heartbeat_at"] = now
            current["expires_at"] = now + ttl
            return Lease(
                name=name,
                owner=owner_value,
                fencing_token=new_fencing_token,
                expires_at=now + ttl,
                acquired_at=now,
                backend="memory",
            )

    def release(self, name: str, *, owner: Optional[str] = None, fencing_token: str) -> bool:
        owner_value = owner or self.owner
        client = self._redis()
        if client is not None:
            try:
                return bool(client.eval(_RELEASE_LUA, 1, self._key(name), fencing_token, owner_value))
            except Exception as exc:  # noqa: BLE001
                if not self._redis_errors(exc):
                    raise
                self._degrade("release", exc)
        if not self.allow_memory:
            return False
        key = self._key(name)
        with _LOCAL_LOCK:
            current = _LOCAL_LEASES.get(key)
            if current is None or current.get("owner") != owner_value or current.get("token") != fencing_token:
                return False
            _LOCAL_LEASES.pop(key, None)
            return True

    def inspect(self, name: str) -> Optional[dict[str, Any]]:
        now = float(self._clock())
        client = self._redis()
        if client is not None:
            try:
                raw = client.get(self._key(name))
                if not raw:
                    return None
                value = json.loads(raw)
                return value if isinstance(value, dict) and float(value.get("expires_at", 0)) > now else None
            except Exception as exc:  # noqa: BLE001
                if not self._redis_errors(exc):
                    raise
                self._degrade("inspect", exc)
        if not self.allow_memory:
            return None
        key = self._key(name)
        with _LOCAL_LOCK:
            current = _LOCAL_LEASES.get(key)
            if current is None or float(current["expires_at"]) <= now:
                return None
            return dict(current)

    def is_held(self, name: str) -> bool:
        return self.inspect(name) is not None
