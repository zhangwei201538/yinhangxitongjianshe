"""D-5: RedisStateStore semantics against a real Redis service (skipped when unset)."""

import os
import threading
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("OPS_REDIS_URL"), reason="OPS_REDIS_URL 未设置（Redis CI job）")


def test_redis_state_store_set_get_pop_incr_window_and_atomic_pop():
    from backend.core.state_store import RedisStateStore

    store = RedisStateStore(os.environ["OPS_REDIS_URL"])
    p = "pytest-redis-" + uuid.uuid4().hex[:10]
    try:
        assert store.get(f"{p}:missing") is None
        store.set(f"{p}:k", "v1", 60)
        assert store.get(f"{p}:k") == "v1"
        store.set(f"{p}:k", "v2", 60)
        assert store.get(f"{p}:k") == "v2"
        assert store.pop(f"{p}:k") == "v2"
        assert store.pop(f"{p}:k") is None
        assert store.set_if_absent(f"{p}:once", "1", 60) is True
        assert store.set_if_absent(f"{p}:once", "2", 60) is False
        assert store.incr(f"{p}:counter") == 1 and store.incr(f"{p}:counter") == 2
        assert store.increment_window(f"{p}:win", 60) == 1
        assert store.increment_window(f"{p}:win", 60) == 2
        assert store.window_count(f"{p}:win", 60) == 2
        store.reset_counter(f"{p}:win")
        assert store.window_count(f"{p}:win", 60) == 0
        # Two threads race to pop the same ticket; Redis DEL is atomic so only one wins.
        store.set(f"{p}:ticket", "ticket-once", 60)
        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            results.append(store.pop(f"{p}:ticket"))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count("ticket-once") == 1 and results.count(None) == 1
    finally:
        for key in ("k", "once", "counter", "win", "ticket"):
            store.delete(f"{p}:{key}")
