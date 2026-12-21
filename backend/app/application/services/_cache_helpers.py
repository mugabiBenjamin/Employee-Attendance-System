"""Pure-Python cache-aside JSON serialization helpers for application services."""

from __future__ import annotations

import contextlib
import json
from dataclasses import asdict
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from app.domain.ports import CachePort

DEFAULT_READ_CACHE_TTL_SECONDS = 300


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (datetime, date, time)):
        return obj.isoformat()
    if isinstance(obj, (UUID, Decimal)):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def encode_dtos(dtos: list[Any]) -> bytes:
    """Serialize a list of dataclass DTOs to UTF-8 JSON bytes."""
    payload = [asdict(item) for item in dtos]
    return json.dumps(payload, default=_json_default, separators=(",", ":")).encode("utf-8")


async def read_cached_json(cache: CachePort | None, key: str) -> list[dict[str, Any]] | None:
    """Fetch and decode a cached JSON list; returns None on miss or transient cache error."""
    if cache is None:
        return None
    try:
        raw = await cache.get(key)
        if raw is None:
            return None
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


async def write_cached_dtos(
    cache: CachePort | None,
    key: str,
    dtos: list[Any],
    *,
    ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
) -> None:
    """Store serialized DTO list in cache, suppressing transient cache backend failures."""
    if cache is None:
        return
    with contextlib.suppress(Exception):
        await cache.set(key, encode_dtos(dtos), ttl_seconds=ttl_seconds)


async def invalidate_cache_prefix(cache: CachePort | None, prefix: str) -> None:
    """Invalidate all tenant-scoped keys matching ``prefix`` after a write."""
    if cache is None:
        return
    with contextlib.suppress(Exception):
        await cache.delete_prefix(prefix)
