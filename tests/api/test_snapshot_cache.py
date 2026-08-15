from __future__ import annotations

import threading
import time

import pytest

from api.snapshot_cache import SnapshotCache, SnapshotPolicy


@pytest.mark.unit
def test_snapshot_cache_reuses_fresh_value() -> None:
    cache = SnapshotCache(background_enabled=False)
    calls = {"count": 0}

    def compute() -> dict[str, int]:
        calls["count"] += 1
        return {"value": calls["count"]}

    policy = SnapshotPolicy(ttl_seconds=60.0)
    first = cache.get("demo", policy=policy, compute=compute)
    second = cache.get("demo", policy=policy, compute=compute)

    assert first.payload == {"value": 1}
    assert second.payload == {"value": 1}
    assert first.metadata.cached is False
    assert second.metadata.cached is True
    assert calls["count"] == 1


@pytest.mark.unit
def test_snapshot_cache_stale_refresh_preserves_last_good() -> None:
    cache = SnapshotCache(background_enabled=False)
    state = {"count": 0, "fail": False}

    def compute() -> dict[str, int]:
        state["count"] += 1
        if state["fail"]:
            raise RuntimeError("provider unavailable")
        return {"value": state["count"]}

    policy = SnapshotPolicy(ttl_seconds=0.01)
    first = cache.get("demo", policy=policy, compute=compute)
    time.sleep(0.02)
    state["fail"] = True
    stale = cache.get("demo", policy=policy, compute=compute)
    time.sleep(0.05)
    repeat = cache.get("demo", policy=policy, compute=compute)

    assert first.payload == {"value": 1}
    assert stale.payload == {"value": 1}
    assert stale.metadata.stale is True
    assert repeat.payload == {"value": 1}
    assert repeat.metadata.last_error == "provider unavailable"


@pytest.mark.unit
def test_snapshot_cache_coalesces_identical_concurrent_calls() -> None:
    cache = SnapshotCache(background_enabled=False)
    calls = {"count": 0}
    gate = threading.Event()
    results: list[dict[str, int]] = []

    def compute() -> dict[str, int]:
        calls["count"] += 1
        gate.wait(timeout=1.0)
        return {"value": 7}

    policy = SnapshotPolicy(ttl_seconds=60.0, stale_while_revalidate=False)

    def worker() -> None:
        results.append(cache.get("coalesce", policy=policy, compute=compute).payload)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    time.sleep(0.05)
    gate.set()
    for thread in threads:
        thread.join(timeout=1.0)

    assert calls["count"] == 1
    assert results == [{"value": 7}, {"value": 7}, {"value": 7}]
