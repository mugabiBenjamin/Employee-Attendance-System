"""Pluggable Redis and In-Memory LRU cache backends with automatic Redis failover."""

from __future__ import annotations

import contextlib
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class CacheBackend(Protocol):
    """Low-level async byte-storage backend used by CacheService."""

    async def get(self, key: str) -> bytes | None: ...
    async def set(self, key: str, value: bytes, *, ttl_seconds: float) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def delete_prefix(self, prefix: str) -> int: ...
    async def exists(self, key: str) -> bool: ...
    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...


class InMemoryLRUCacheBackend:
    """Thread/task-safe bounded LRU cache with per-entry monotonic TTL expiration."""

    def __init__(
        self,
        *,
        max_size: int = 4096,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        self._max_size = max_size
        self._time = time_fn or time.monotonic
        # key -> (value_bytes, expires_at_monotonic | None)
        self._store: OrderedDict[str, tuple[bytes, float | None]] = OrderedDict()

    @property
    def max_size(self) -> int:
        return self._max_size

    def __len__(self) -> int:
        self._purge_expired()
        return len(self._store)

    def _is_expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and self._time() >= expires_at

    def _purge_expired(self) -> None:
        now = self._time()
        expired = [k for k, (_, exp) in self._store.items() if exp is not None and now >= exp]
        for k in expired:
            self._store.pop(k, None)

    async def get(self, key: str) -> bytes | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if self._is_expired(expires_at):
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return value

    async def set(self, key: str, value: bytes, *, ttl_seconds: float) -> None:
        expires_at = self._time() + max(0.001, float(ttl_seconds)) if ttl_seconds > 0 else None
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = (value, expires_at)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)

    async def delete_prefix(self, prefix: str) -> int:
        matching = [k for k in self._store if k.startswith(prefix)]
        for k in matching:
            self._store.pop(k, None)
        return len(matching)

    async def exists(self, key: str) -> bool:
        return (await self.get(key)) is not None

    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
        raw = await self.get(key)
        current = int(raw.decode("ascii")) if raw is not None else 0
        updated = current + 1
        existing = self._store.get(key)
        expires_at: float | None = None
        if existing is not None and not self._is_expired(existing[1]):
            expires_at = existing[1]
        elif ttl_seconds is not None and ttl_seconds > 0:
            expires_at = self._time() + float(ttl_seconds)
        self._store[key] = (str(updated).encode("ascii"), expires_at)
        self._store.move_to_end(key)
        while len(self._store) > self._max_size:
            self._store.popitem(last=False)
        return updated

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._store.clear()


class RedisCacheBackend:
    """Async Redis backend that automatically falls back to InMemoryLRUCacheBackend on outages."""

    def __init__(
        self,
        redis_url: str,
        *,
        fallback: InMemoryLRUCacheBackend | None = None,
        socket_timeout: float = 0.5,
        socket_connect_timeout: float = 0.5,
        retry_cooldown_seconds: float = 15.0,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        import redis.asyncio as aioredis

        self._redis_url = redis_url
        self._fallback = fallback or InMemoryLRUCacheBackend()
        self._time = time_fn or time.monotonic
        self._retry_cooldown = retry_cooldown_seconds
        self._unhealthy_until: float = 0.0
        self._client: aioredis.Redis = aioredis.from_url(
            redis_url,
            socket_timeout=socket_timeout,
            socket_connect_timeout=socket_connect_timeout,
            decode_responses=False,
        )

    @property
    def is_using_fallback(self) -> bool:
        return self._time() < self._unhealthy_until

    @property
    def fallback_backend(self) -> InMemoryLRUCacheBackend:
        return self._fallback

    def _mark_unhealthy(self, exc: Exception) -> None:
        self._unhealthy_until = self._time() + self._retry_cooldown
        logger.warning(
            "Redis unavailable; falling back to InMemoryLRUCacheBackend for %.1fs: %s",
            self._retry_cooldown,
            exc,
        )

    async def get(self, key: str) -> bytes | None:
        if self.is_using_fallback:
            return await self._fallback.get(key)
        try:
            raw = await self._client.get(key)
            if raw is None:
                return None
            return raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
        except Exception as exc:
            self._mark_unhealthy(exc)
            return await self._fallback.get(key)

    async def set(self, key: str, value: bytes, *, ttl_seconds: float) -> None:
        if self.is_using_fallback:
            await self._fallback.set(key, value, ttl_seconds=ttl_seconds)
            return
        try:
            ms = max(1, int(ttl_seconds * 1000))
            await self._client.set(key, value, px=ms)
        except Exception as exc:
            self._mark_unhealthy(exc)
            await self._fallback.set(key, value, ttl_seconds=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self._fallback.delete(key)
        if self.is_using_fallback:
            return
        try:
            await self._client.delete(key)
        except Exception as exc:
            self._mark_unhealthy(exc)

    async def delete_prefix(self, prefix: str) -> int:
        fallback_deleted = await self._fallback.delete_prefix(prefix)
        if self.is_using_fallback:
            return fallback_deleted
        try:
            deleted = 0
            cursor = 0
            pattern = f"{prefix}*"
            while True:
                cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=200)
                if keys:
                    deleted += int(await self._client.delete(*keys))
                if cursor == 0:
                    break
            return max(deleted, fallback_deleted)
        except Exception as exc:
            self._mark_unhealthy(exc)
            return fallback_deleted

    async def exists(self, key: str) -> bool:
        if self.is_using_fallback:
            return await self._fallback.exists(key)
        try:
            return bool(await self._client.exists(key))
        except Exception as exc:
            self._mark_unhealthy(exc)
            return await self._fallback.exists(key)

    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
        if self.is_using_fallback:
            return await self._fallback.incr(key, ttl_seconds=ttl_seconds)
        try:
            value = int(await self._client.incr(key))
            if value == 1 and ttl_seconds is not None and ttl_seconds > 0:
                await self._client.expire(key, ttl_seconds)
            return value
        except Exception as exc:
            self._mark_unhealthy(exc)
            return await self._fallback.incr(key, ttl_seconds=ttl_seconds)

    async def ping(self) -> bool:
        if self.is_using_fallback:
            return await self._fallback.ping()
        try:
            return bool(await self._client.ping())
        except Exception as exc:
            self._mark_unhealthy(exc)
            return False

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self._client.aclose()
        await self._fallback.close()


def create_cache_backend(
    redis_url: str | None,
    *,
    max_memory_items: int = 4096,
) -> CacheBackend:
    """Create RedisCacheBackend with LRU failover when redis_url is set, else InMemoryLRUCache."""
    fallback = InMemoryLRUCacheBackend(max_size=max_memory_items)
    if redis_url:
        return RedisCacheBackend(redis_url, fallback=fallback)
    return fallback
