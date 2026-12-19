"""Ephemeral shared state for multi-worker deployments.

Uses Redis when `OPS_REDIS_URL` is configured; otherwise falls back to a per-process
in-memory store and logs a startup warning. The in-memory fallback is correct for a single
process only: WS ticket replay protection, login rate limiting and token revocation are not
shared across workers.

Key namespaces are owned by callers:
  ws:ticket:<jti>       one-shot WebSocket tickets
  login:fails:<key>     sliding-window login failures
  auth:revoked:<jti>    revoked access-token ids
  auth:refresh:<hash>   rotating refresh tokens
"""
import logging
import secrets
import threading
import time
from typing import Dict, List, Optional, Tuple

from backend.core.config import settings

logger = logging.getLogger("uvicorn.error")


class MemoryStateStore:
    """Thread-safe in-process store (single worker only)."""

    shared = False
    MAX_ENTRIES = 10_000
    WINDOW_MAX_SECONDS = 3_600
    # Security-sensitive keys must never be evicted to make room for ordinary
    # counters: losing a revocation would resurrect a revoked session.
    PROTECTED_PREFIXES = ("auth:revoked", "auth:user_epoch", "ws:ticket")

    def __init__(self) -> None:
        self._values: Dict[str, Tuple[str, Optional[float]]] = {}
        self._windows: Dict[str, List[float]] = {}
        self._lock = threading.RLock()

    @classmethod
    def _is_protected_key(cls, key: str) -> bool:
        return any(key.startswith(prefix) for prefix in cls.PROTECTED_PREFIXES)

    def _cleanup(self) -> None:
        """Drop expired keys and cap the store so hostile traffic cannot leak memory."""
        now = time.time()
        expired = [key for key, (_value, expires_at) in self._values.items() if expires_at is not None and expires_at <= now]
        for key in expired:
            self._values.pop(key, None)
            self._windows.pop(key, None)
        overflow = len(self._values) - self.MAX_ENTRIES
        if overflow > 0:
            evictable = [key for key in self._values if not self._is_protected_key(key)]
            for key in evictable[:overflow]:
                self._values.pop(key, None)
                self._windows.pop(key, None)
        for key in list(self._windows):
            self._prune_window(key, self.WINDOW_MAX_SECONDS)
        overflow = len(self._windows) - self.MAX_ENTRIES
        if overflow > 0:
            for key in list(self._windows)[: max(0, overflow)]:
                self._windows.pop(key, None)

    def _prune_value(self, key: str) -> Optional[str]:
        item = self._values.get(key)
        if not item:
            return None
        value, expires_at = item
        if expires_at is not None and expires_at <= time.time():
            self._values.pop(key, None)
            return None
        return value

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            return self._prune_value(key)

    def set(self, key: str, value: str, ttl_seconds: Optional[int] = None) -> None:
        with self._lock:
            self._cleanup()
            expires_at = time.time() + ttl_seconds if ttl_seconds else None
            self._values[key] = (value, expires_at)

    def set_if_absent(self, key: str, value: str, ttl_seconds: Optional[int] = None) -> bool:
        with self._lock:
            self._cleanup()
            if self._prune_value(key) is not None:
                return False
            self.set(key, value, ttl_seconds)
            return True

    def delete(self, key: str) -> bool:
        with self._lock:
            existed = self._values.pop(key, None) is not None
            self._windows.pop(key, None)
            return existed

    def pop(self, key: str) -> Optional[str]:
        """Atomically read and remove one value (used for single-use WS tickets)."""
        with self._lock:
            value = self._prune_value(key)
            self._values.pop(key, None)
            return value

    def _prune_window(self, key: str, window_seconds: int) -> List[float]:
        now = time.time()
        items = [timestamp for timestamp in self._windows.get(key, []) if now - timestamp < window_seconds]
        if items:
            self._windows[key] = items
        else:
            self._windows.pop(key, None)
        return items

    def increment_window(self, key: str, window_seconds: int) -> int:
        now = time.time()
        with self._lock:
            self._cleanup()
            items = [timestamp for timestamp in self._windows.get(key, []) if now - timestamp < window_seconds]
            items.append(now)
            self._windows[key] = items
            return len(items)

    def window_count(self, key: str, window_seconds: int) -> int:
        with self._lock:
            return len(self._prune_window(key, window_seconds))

    def reset_counter(self, key: str) -> None:
        with self._lock:
            self._windows.pop(key, None)

    def incr(self, key: str) -> int:
        with self._lock:
            self._cleanup()
            current = self._prune_value(key)
            try:
                value = int(current or 0)
            except (TypeError, ValueError):
                value = 0
            value += 1
            self._values[key] = (str(value), None)
            return value

    def redis_client(self):
        """内存后端没有底层 Redis 客户端（日志跨进程转发因此不可用）。"""
        return None


class RedisStateStore:
    """Redis-backed store shared by every API/Celery worker."""

    shared = True

    def __init__(self, url: str) -> None:
        import redis  # optional dependency, only required when OPS_REDIS_URL is set

        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        self._client.ping()
        self._redis_errors = (redis.RedisError,)
        # 运行期 Redis 故障时的进程内降级存储（跨 Worker 语义会退化，日志会明确告警）。
        self._fallback = MemoryStateStore()

    def _run(self, method: str, *args, **kwargs):
        """Call Redis; on runtime errors log loudly and degrade to process memory."""
        try:
            return getattr(self._client, method)(*args, **kwargs)
        except self._redis_errors as exc:
            self._degrade(method, exc)
            return getattr(self._fallback, method)(*args, **kwargs)

    def get(self, key: str) -> Optional[str]:
        return self._run("get", key)

    def _degrade(self, method: str, exc: Exception) -> None:
        logger.warning(
            "[SECURITY] Redis %s 调用失败 (%s)，共享状态降级为进程内内存；"
            "多 Worker 的票据防重放/限流/吊销将不一致",
            method,
            type(exc).__name__,
        )

    def set(self, key: str, value: str, ttl_seconds: Optional[int] = None) -> None:
        try:
            if ttl_seconds:
                self._client.setex(key, int(ttl_seconds), value)
            else:
                self._client.set(key, value)
        except self._redis_errors as exc:
            self._degrade("set", exc)
            self._fallback.set(key, value, ttl_seconds)

    def set_if_absent(self, key: str, value: str, ttl_seconds: Optional[int] = None) -> bool:
        try:
            result = self._client.set(
                key, value, nx=True, ex=int(ttl_seconds) if ttl_seconds else None
            )
            return bool(result)
        except self._redis_errors as exc:
            self._degrade("set_if_absent", exc)
            return self._fallback.set_if_absent(key, value, ttl_seconds)

    def delete(self, key: str) -> bool:
        return bool(self._run("delete", key))

    def pop(self, key: str) -> Optional[str]:
        """Atomically GET+DEL. Falls back to a Lua script when GETDEL is unavailable."""
        try:
            value = self._client.getdel(key)
            if isinstance(value, bytes):
                return value.decode("utf-8", errors="replace")
            return value if isinstance(value, str) else None
        except AttributeError:
            script = "local v=redis.call('GET',KEYS[1]); if v then redis.call('DEL',KEYS[1]) end; return v"
            return self._run("eval", script, 1, key)
        except self._redis_errors as exc:
            self._degrade("pop", exc)
            return self._fallback.pop(key)

    def increment_window(self, key: str, window_seconds: int) -> int:
        now = time.time()
        member = f"{now:.6f}:{secrets.token_hex(4)}"
        try:
            pipeline = self._client.pipeline()
            pipeline.zadd(key, {member: now})
            pipeline.zremrangebyscore(key, 0, now - window_seconds)
            pipeline.expire(key, int(window_seconds))
            pipeline.zcard(key)
            results = pipeline.execute()
            return int(results[-1])
        except self._redis_errors as exc:
            logger.warning(
                "[SECURITY] Redis increment_window 失败 (%s)，降级进程内内存", type(exc).__name__
            )
            return self._fallback.increment_window(key, window_seconds)

    def window_count(self, key: str, window_seconds: int) -> int:
        now = time.time()
        try:
            pipeline = self._client.pipeline()
            pipeline.zremrangebyscore(key, 0, now - window_seconds)
            pipeline.zcard(key)
            results = pipeline.execute()
            return int(results[-1])
        except self._redis_errors as exc:
            logger.warning(
                "[SECURITY] Redis window_count 失败 (%s)，降级进程内内存", type(exc).__name__
            )
            return self._fallback.window_count(key, window_seconds)

    def reset_counter(self, key: str) -> None:
        self._run("delete", key)

    def incr(self, key: str) -> int:
        return int(self._run("incr", key))

    def redis_client(self):
        """底层客户端，供日志频道 pub/sub 等共享状态之外的能力复用同一连接配置。"""
        return self._client


_store_instance = None
_store_lock = threading.Lock()


def build_state_store():
    if settings.REDIS_URL:
        try:
            return RedisStateStore(settings.REDIS_URL)
        except Exception as exc:  # noqa: BLE001 - degrade instead of refusing to start
            logger.warning(
                "[SECURITY] OPS_REDIS_URL 连接失败 (%s)，共享状态降级为进程内内存，多 Worker 不安全",
                type(exc).__name__,
            )
    else:
        logger.warning(
            "[SECURITY] OPS_REDIS_URL 未配置：共享状态降级为进程内内存（WS 票据防重放/登录限流/令牌吊销），"
            "单进程部署可接受，多 Worker 必须配置 Redis"
        )
    return MemoryStateStore()


def get_state_store():
    global _store_instance
    if _store_instance is None:
        with _store_lock:
            if _store_instance is None:
                _store_instance = build_state_store()
    return _store_instance


def state_backend_is_shared() -> bool:
    return bool(getattr(get_state_store(), "shared", False))


def get_redis_client():
    """共享 Redis 客户端；内存后端返回 None（调用方需自行降级）。"""
    return getattr(get_state_store(), "redis_client", lambda: None)()


def reset_state_store_for_tests() -> None:
    """Test hook: drop the cached singleton so the next call rebuilds from current settings."""
    global _store_instance
    with _store_lock:
        _store_instance = None
