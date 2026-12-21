"""Unit tests for CacheService (single-flight, XFetch, jitter, negative cache, Bloom, LRU)."""

from __future__ import annotations

import asyncio

import pytest
from app.infrastructure.cache import (
    CacheService,
    InMemoryBloomFilter,
    InMemoryLRUCacheBackend,
)
from app.infrastructure.observability.metrics import MetricsRegistry


class _ManualClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


async def test_single_flight_stampede_coalescing() -> None:
    clock = _ManualClock()
    backend = InMemoryLRUCacheBackend(max_size=64, time_fn=clock)
    cache = CacheService(
        backend,
        metrics=MetricsRegistry(),
        time_fn=clock,
        random_fn=lambda: 0.5,
    )

    loader_calls = 0

    async def slow_loader() -> dict[str, int]:
        nonlocal loader_calls
        loader_calls += 1
        await asyncio.sleep(0.03)
        return {"value": 42}

    results = await asyncio.gather(
        *[cache.get_or_set("items:hot", slow_loader, ttl=60.0) for _ in range(20)]
    )
    assert loader_calls == 1
    assert all(r == {"value": 42} for r in results)


def test_jittered_ttl_bounds() -> None:
    low_cache = CacheService(metrics=MetricsRegistry(), random_fn=lambda: 0.0)
    high_cache = CacheService(metrics=MetricsRegistry(), random_fn=lambda: 1.0)
    mid_cache = CacheService(metrics=MetricsRegistry(), random_fn=lambda: 0.5)

    assert low_cache.compute_jittered_ttl(100.0, jitter_ratio=0.1) == pytest.approx(90.0)
    assert high_cache.compute_jittered_ttl(100.0, jitter_ratio=0.1) == pytest.approx(110.0)
    assert mid_cache.compute_jittered_ttl(100.0, jitter_ratio=0.1) == pytest.approx(100.0)
    assert low_cache.compute_jittered_ttl(100.0, jitter_ratio=0.0) == pytest.approx(100.0)


async def test_probabilistic_early_refresh_xfetch() -> None:
    clock = _ManualClock()
    rand_val = 0.5
    backend = InMemoryLRUCacheBackend(max_size=64, time_fn=clock)
    cache = CacheService(
        backend,
        metrics=MetricsRegistry(),
        time_fn=clock,
        random_fn=lambda: rand_val,
    )

    version = 0

    async def loader() -> dict[str, int]:
        nonlocal version
        version += 1
        return {"v": version}

    first = await cache.get_or_set(
        "hot:key", loader, ttl=100.0, jitter_ratio=0.0, early_refresh_ratio=0.2
    )
    assert first == {"v": 1}

    # Outside early-refresh window (remaining=50 > 20): cache hit, no refresh
    clock.advance(50.0)
    rand_val = 0.0001
    second = await cache.get_or_set(
        "hot:key", loader, ttl=100.0, jitter_ratio=0.0, early_refresh_ratio=0.2
    )
    assert second == {"v": 1}
    assert version == 1

    # Inside early-refresh window (remaining=5 <= 20) with low random draw -> triggers XFetch
    clock.advance(45.0)
    rand_val = 0.0001
    refreshed = await cache.get_or_set(
        "hot:key", loader, ttl=100.0, jitter_ratio=0.0, early_refresh_ratio=0.2
    )
    assert refreshed == {"v": 2}
    assert version == 2


async def test_negative_cache_and_bloom_filter_screening() -> None:
    clock = _ManualClock()
    backend = InMemoryLRUCacheBackend(max_size=64, time_fn=clock)
    cache = CacheService(
        backend,
        metrics=MetricsRegistry(),
        time_fn=clock,
        random_fn=lambda: 0.5,
    )

    # Negative sentinel caches None for negative_ttl
    miss_calls = 0

    async def missing_loader() -> dict[str, str] | None:
        nonlocal miss_calls
        miss_calls += 1
        return None

    assert await cache.get_or_set("users:999", missing_loader, ttl=100.0, negative_ttl=10.0) is None
    assert await cache.get_or_set("users:999", missing_loader, ttl=100.0, negative_ttl=10.0) is None
    assert miss_calls == 1

    clock.advance(11.0)
    assert await cache.get_or_set("users:999", missing_loader, ttl=100.0, negative_ttl=10.0) is None
    assert miss_calls == 2

    # Bloom filter screens impossible keys before touching loader
    bf = InMemoryBloomFilter(capacity=500, error_rate=0.001)
    cache.register_bloom_filter("emp", bf)
    cache.bloom_add("emp", "emp:existing")

    bloom_loader_calls = 0

    async def emp_loader() -> dict[str, str]:
        nonlocal bloom_loader_calls
        bloom_loader_calls += 1
        return {"id": "existing"}

    assert (
        await cache.get_or_set("emp:impossible-key-xyz", emp_loader, bloom_namespace="emp") is None
    )
    assert bloom_loader_calls == 0

    found = await cache.get_or_set("emp:existing", emp_loader, bloom_namespace="emp")
    assert found == {"id": "existing"}
    assert bloom_loader_calls == 1


async def test_in_memory_lru_eviction_and_prefix_invalidation() -> None:
    clock = _ManualClock()
    backend = InMemoryLRUCacheBackend(max_size=2, time_fn=clock)

    await backend.set("ns:a", b"1", ttl_seconds=60.0)
    await backend.set("ns:b", b"2", ttl_seconds=60.0)
    # Touch ns:a so ns:b becomes least-recently-used
    assert await backend.get("ns:a") == b"1"
    await backend.set("ns:c", b"3", ttl_seconds=60.0)

    assert await backend.get("ns:b") is None  # evicted!
    assert await backend.get("ns:a") == b"1"
    assert await backend.get("ns:c") == b"3"

    removed = await backend.delete_prefix("ns:")
    assert removed == 2
    assert await backend.get("ns:a") is None
