"""Stampede-proof Cache-Aside coordinator with single-flight, XFetch, jitter, and Bloom filters."""

from __future__ import annotations

import asyncio
import json
import math
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from app.domain.ports.cache import BloomFilterPort
from app.infrastructure.cache.backends import CacheBackend, InMemoryLRUCacheBackend
from app.infrastructure.cache.bloom import InMemoryBloomFilter
from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics

T = TypeVar("T")

NEGATIVE_SENTINEL = "__NOT_FOUND__"


def _namespace_of(key: str) -> str:
    return key.split(":", 1)[0] if ":" in key else "default"


class CacheService:
    """Stampede-proof Cache-Aside coordinator implementing ``app.domain.ports.CachePort``.

    Features:
    - Pluggable ``CacheBackend`` (Redis with automatic LRU fallback).
    - Single-flight per-key ``asyncio.Lock`` coalescing concurrent misses into 1 loader call.
    - Probabilistic early refresh (XFetch-style) before expiry to prevent hot-key stampedes.
    - Jittered TTLs (``ttl * uniform(1 - jitter_ratio, 1 + jitter_ratio)``).
    - Negative ``"__NOT_FOUND__"`` sentinel caching with configurable shorter ``negative_ttl``.
    - Optional per-namespace Bloom filters screening impossible keys before DB/cache fetches.
    - Prometheus ``cache_operations_total`` metrics recording.
    """

    def __init__(
        self,
        backend: CacheBackend | None = None,
        *,
        metrics: MetricsRegistry | None = None,
        time_fn: Callable[[], float] | None = None,
        random_fn: Callable[[], float] | None = None,
        default_negative_ttl: float = 30.0,
        default_jitter_ratio: float = 0.1,
        default_early_refresh_ratio: float = 0.15,
    ) -> None:
        self._backend: CacheBackend = backend or InMemoryLRUCacheBackend()
        self._metrics = metrics or default_metrics
        self._time = time_fn or time.monotonic
        self._random = random_fn or random.random
        self._default_negative_ttl = default_negative_ttl
        self._default_jitter_ratio = default_jitter_ratio
        self._default_early_refresh_ratio = default_early_refresh_ratio
        self._locks: dict[str, asyncio.Lock] = {}
        self._blooms: dict[str, BloomFilterPort] = {}

    @property
    def backend(self) -> CacheBackend:
        return self._backend

    def register_bloom_filter(
        self,
        namespace: str,
        bloom_filter: BloomFilterPort | None = None,
        *,
        capacity: int = 10_000,
        error_rate: float = 0.01,
    ) -> BloomFilterPort:
        """Register or replace a Bloom filter protecting a logical cache namespace."""
        bf = bloom_filter or InMemoryBloomFilter(capacity=capacity, error_rate=error_rate)
        self._blooms[namespace] = bf
        return bf

    def bloom_add(self, namespace: str, key: str) -> None:
        """Record a known-existing key into the namespace's Bloom filter."""
        bf = self._blooms.get(namespace)
        if bf is not None:
            bf.add(key)

    def get_bloom_filter(self, namespace: str) -> BloomFilterPort | None:
        return self._blooms.get(namespace)

    def _get_lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def compute_jittered_ttl(self, ttl: float, *, jitter_ratio: float | None = None) -> float:
        """Return ``ttl`` jittered symmetrically within ``[1 - ratio, 1 + ratio]``."""
        ratio = self._default_jitter_ratio if jitter_ratio is None else jitter_ratio
        if ratio <= 0:
            return max(0.01, float(ttl))
        # Map uniform [0, 1) -> [1 - ratio, 1 + ratio]
        factor = (1.0 - ratio) + (2.0 * ratio * self._random())
        return max(0.01, float(ttl) * factor)

    def _should_early_refresh(
        self,
        *,
        now: float,
        expires_at: float,
        ttl: float,
        delta: float,
        early_refresh_ratio: float,
    ) -> bool:
        if early_refresh_ratio <= 0 or ttl <= 0:
            return False
        remaining = expires_at - now
        if remaining <= 0:
            return True
        if remaining > ttl * early_refresh_ratio:
            return False
        # XFetch probabilistic trigger inside the early-refresh window
        u = max(1e-9, self._random())
        beta = 1.0
        effective_delta = max(delta, ttl * early_refresh_ratio * 0.25)
        return (now - effective_delta * beta * math.log(u)) >= expires_at

    @staticmethod
    def _encode_envelope(
        *,
        value: Any,
        expires_at: float,
        ttl: float,
        delta: float,
        is_negative: bool,
        serializer: Callable[[Any], Any] | None = None,
    ) -> bytes:
        payload = NEGATIVE_SENTINEL if is_negative else (serializer(value) if serializer else value)
        envelope = {
            "v": payload,
            "n": is_negative,
            "e": expires_at,
            "t": ttl,
            "d": delta,
        }
        return json.dumps(envelope, separators=(",", ":"), default=str).encode("utf-8")

    @staticmethod
    def _decode_envelope(
        raw: bytes,
        *,
        deserializer: Callable[[Any], T] | None = None,
    ) -> tuple[bool, Any, float, float, float] | None:
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict) or "e" not in data or "n" not in data:
            return None
        is_negative = bool(data["n"]) or data.get("v") == NEGATIVE_SENTINEL
        value = None if is_negative else (deserializer(data["v"]) if deserializer else data["v"])
        return (
            is_negative,
            value,
            float(data["e"]),
            float(data.get("t", 0.0)),
            float(data.get("d", 0.0)),
        )

    async def get_or_set(
        self,
        key: str,
        loader: Callable[[], Awaitable[T | None]],
        *,
        ttl: float = 300.0,
        negative_ttl: float | None = None,
        early_refresh_ratio: float | None = None,
        jitter_ratio: float | None = None,
        bloom_namespace: str | None = None,
        serializer: Callable[[T], Any] | None = None,
        deserializer: Callable[[Any], T] | None = None,
    ) -> T | None:
        """Stampede-proof cache-aside fetch with Bloom screening, single-flight, & XFetch."""
        namespace = bloom_namespace or _namespace_of(key)
        neg_ttl = self._default_negative_ttl if negative_ttl is None else negative_ttl
        er_ratio = (
            self._default_early_refresh_ratio
            if early_refresh_ratio is None
            else early_refresh_ratio
        )

        # 1. Bloom filter pre-check blocks impossible keys before hitting cache/DB
        if bloom_namespace is not None:
            bf = self._blooms.get(bloom_namespace)
            if bf is not None and not bf.might_contain(key):
                self._metrics.record_cache_operation(namespace=namespace, outcome="bloom_reject")
                return None

        # 2. Fast-path cache read
        raw = await self._backend.get(key)
        now = self._time()
        if raw is not None:
            decoded = self._decode_envelope(raw, deserializer=deserializer)
            if decoded is not None:
                is_neg, val, expires_at, stored_ttl, delta = decoded
                if is_neg:
                    if now < expires_at:
                        self._metrics.record_cache_operation(
                            namespace=namespace, outcome="negative_hit"
                        )
                        return None
                elif now < expires_at and not self._should_early_refresh(
                    now=now,
                    expires_at=expires_at,
                    ttl=stored_ttl,
                    delta=delta,
                    early_refresh_ratio=er_ratio,
                ):
                    self._metrics.record_cache_operation(namespace=namespace, outcome="hit")
                    return val  # type: ignore[no-any-return]
                elif now < expires_at:
                    self._metrics.record_cache_operation(
                        namespace=namespace, outcome="early_refresh"
                    )

        # 3. Single-flight lock so concurrent misses execute ONE loader() call
        lock = self._get_lock(key)
        async with lock:
            # Double-check after acquiring lock in case a peer just populated it
            raw_after = await self._backend.get(key)
            now_after = self._time()
            if raw_after is not None:
                decoded_after = self._decode_envelope(raw_after, deserializer=deserializer)
                if decoded_after is not None:
                    is_neg2, val2, exp2, ttl2, delta2 = decoded_after
                    if is_neg2 and now_after < exp2:
                        self._metrics.record_cache_operation(
                            namespace=namespace, outcome="negative_hit"
                        )
                        return None
                    if not is_neg2 and now_after < exp2 and not self._should_early_refresh(
                        now=now_after,
                        expires_at=exp2,
                        ttl=ttl2,
                        delta=delta2,
                        early_refresh_ratio=er_ratio,
                    ):
                        self._metrics.record_cache_operation(namespace=namespace, outcome="hit")
                        return val2  # type: ignore[no-any-return]

            self._metrics.record_cache_operation(namespace=namespace, outcome="miss")
            started = self._time()
            loaded = await loader()
            elapsed = max(0.0001, self._time() - started)

            if loaded is None:
                if neg_ttl > 0:
                    eff_neg_ttl = self.compute_jittered_ttl(neg_ttl, jitter_ratio=jitter_ratio)
                    env = self._encode_envelope(
                        value=None,
                        expires_at=self._time() + eff_neg_ttl,
                        ttl=eff_neg_ttl,
                        delta=elapsed,
                        is_negative=True,
                    )
                    await self._backend.set(key, env, ttl_seconds=eff_neg_ttl)
                return None

            eff_ttl = self.compute_jittered_ttl(ttl, jitter_ratio=jitter_ratio)
            env = self._encode_envelope(
                value=loaded,
                expires_at=self._time() + eff_ttl,
                ttl=eff_ttl,
                delta=elapsed,
                is_negative=False,
                serializer=serializer,
            )
            await self._backend.set(key, env, ttl_seconds=eff_ttl)
            if bloom_namespace is not None:
                self.bloom_add(bloom_namespace, key)
            return loaded

    async def invalidate(self, key: str) -> None:
        await self._backend.delete(key)
        self._metrics.record_cache_operation(namespace=_namespace_of(key), outcome="invalidate")

    async def invalidate_prefix(self, prefix: str) -> int:
        removed = await self._backend.delete_prefix(prefix)
        self._metrics.record_cache_operation(namespace=_namespace_of(prefix), outcome="invalidate")
        return removed

    # --- CachePort protocol implementation ---

    async def get(self, key: str) -> bytes | None:
        val = await self._backend.get(key)
        outcome = "hit" if val is not None else "miss"
        self._metrics.record_cache_operation(namespace=_namespace_of(key), outcome=outcome)
        return val

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        eff_ttl = self.compute_jittered_ttl(float(ttl_seconds))
        await self._backend.set(key, value, ttl_seconds=eff_ttl)

    async def delete(self, key: str) -> None:
        await self.invalidate(key)

    async def delete_prefix(self, prefix: str) -> int:
        return await self.invalidate_prefix(prefix)

    async def exists(self, key: str) -> bool:
        return await self._backend.exists(key)

    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
        return await self._backend.incr(key, ttl_seconds=ttl_seconds)

    async def ping(self) -> bool:
        return await self._backend.ping()

    async def close(self) -> None:
        await self._backend.close()
