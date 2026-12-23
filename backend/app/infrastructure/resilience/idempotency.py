"""PostgreSQL + cache backed Idempotency-Key store for safe retries on mutating endpoints."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.ports.cache import CachePort
from app.domain.ports.runtime import IdempotencyRecord
from app.domain.value_objects import IdempotencyKey
from app.infrastructure.db.models.security import IdempotencyKeyModel


def compute_request_hash(*, method: str, path: str, body: bytes) -> str:
    """Compute a deterministic SHA-256 hex digest of an HTTP request payload."""
    hasher = hashlib.sha256()
    hasher.update(method.upper().encode("utf-8"))
    hasher.update(b":")
    hasher.update(path.encode("utf-8"))
    hasher.update(b":")
    hasher.update(body)
    return hasher.hexdigest()


class SqlAlchemyIdempotencyStore:
    """Async PostgreSQL idempotency store (with optional cache fast-path) respecting RLS."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cache: CachePort | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cache = cache

    @staticmethod
    def _split_scoped_key(key: str) -> tuple[str, str, str]:
        """Parse and validate ``METHOD:PATH:RAW_KEY`` (defaulting to ``POST:/``)."""
        parts = key.split(":", 2)
        if len(parts) == 3 and parts[0] in {"POST", "PUT", "PATCH", "DELETE"}:
            method, path, raw_key = parts
        else:
            method, path, raw_key = "POST", "/", key
        return method, path, IdempotencyKey(raw_key).value

    @staticmethod
    def make_scoped_key(*, method: str, path: str, key: str) -> str:
        validated_key = IdempotencyKey(key).value
        return f"{method.upper()}:{path}:{validated_key}"

    @staticmethod
    def _normalize_headers(headers: dict[str, Any] | None) -> dict[str, str]:
        if not isinstance(headers, dict):
            return {}
        return {
            str(name).lower(): str(value)
            for name, value in headers.items()
            if str(name).lower() != "content-type"
        }

    @staticmethod
    def _cache_key(tenant_id: UUID, key: str) -> str:
        return f"idem:{tenant_id}:{key}"

    @staticmethod
    async def _set_rls_tenant(session: AsyncSession, tenant_id: UUID) -> None:
        await session.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )

    @staticmethod
    def _encode_body(body: bytes, content_type: str) -> dict[str, Any]:
        if "json" in content_type.lower():
            try:
                parsed = json.loads(body.decode("utf-8"))
                return {"kind": "json", "data": parsed, "content_type": content_type}
            except Exception:
                pass
        return {
            "kind": "b64",
            "data": base64.b64encode(body).decode("ascii"),
            "content_type": content_type,
        }

    @staticmethod
    def _decode_body(stored: dict[str, Any] | None) -> tuple[bytes | None, str]:
        if stored is None:
            return None, "application/json"
        content_type = str(stored.get("content_type", "application/json"))
        kind = stored.get("kind")
        if kind == "json":
            raw = json.dumps(stored.get("data"), separators=(",", ":")).encode("utf-8")
            return raw, content_type
        if kind == "b64":
            return base64.b64decode(str(stored.get("data", ""))), content_type
        return json.dumps(stored, separators=(",", ":")).encode("utf-8"), content_type

    async def get(self, tenant_id: UUID, key: str) -> IdempotencyRecord | None:
        if self._cache is not None:
            cached = await self._cache.get(self._cache_key(tenant_id, key))
            if cached is not None:
                try:
                    data = json.loads(cached.decode("utf-8"))
                    body_b64 = data.get("response_body_b64")
                    return IdempotencyRecord(
                        tenant_id=tenant_id,
                        key=key,
                        request_hash=data["request_hash"],
                        status_code=data.get("status_code"),
                        response_body=(
                            base64.b64decode(body_b64) if body_b64 is not None else None
                        ),
                        content_type=data.get("content_type", "application/json"),
                        is_completed=bool(data.get("is_completed", False)),
                        response_headers=self._normalize_headers(data.get("response_headers")),
                    )
                except Exception:
                    pass

        method, path, raw_key = self._split_scoped_key(key)
        async with self._session_factory() as session:
            await self._set_rls_tenant(session, tenant_id)
            stmt = select(IdempotencyKeyModel).where(
                IdempotencyKeyModel.tenant_id == tenant_id,
                IdempotencyKeyModel.idempotency_key == raw_key,
                IdempotencyKeyModel.method == method,
                IdempotencyKeyModel.path == path,
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                return None
            now = datetime.now(UTC)
            if row.expires_at <= now:
                await session.delete(row)
                await session.commit()
                return None
            body_bytes, content_type = self._decode_body(row.response_body)
            return IdempotencyRecord(
                tenant_id=row.tenant_id,
                key=key,
                request_hash=row.request_hash,
                status_code=row.response_status,
                response_body=body_bytes,
                content_type=content_type,
                is_completed=row.response_status is not None,
                created_at=row.created_at,
                expires_at=row.expires_at,
                response_headers=self._normalize_headers(row.response_headers),
            )

    async def reserve(
        self,
        *,
        tenant_id: UUID,
        key: str,
        request_hash: str,
        ttl_seconds: int = 86_400,
    ) -> bool:
        """Atomically reserve ``(tenant_id, method, path, key)`` using PG ON CONFLICT DO NOTHING."""
        method, path, raw_key = self._split_scoped_key(key)
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=ttl_seconds)

        async with self._session_factory() as session:
            await self._set_rls_tenant(session, tenant_id)
            # Clean up expired entry with same composite key if one exists
            await session.execute(
                delete(IdempotencyKeyModel).where(
                    IdempotencyKeyModel.tenant_id == tenant_id,
                    IdempotencyKeyModel.idempotency_key == raw_key,
                    IdempotencyKeyModel.method == method,
                    IdempotencyKeyModel.path == path,
                    IdempotencyKeyModel.expires_at <= now,
                )
            )
            stmt = (
                pg_insert(IdempotencyKeyModel)
                .values(
                    tenant_id=tenant_id,
                    idempotency_key=raw_key,
                    method=method,
                    path=path,
                    request_hash=request_hash,
                    response_status=None,
                    response_body=None,
                    response_headers=None,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "idempotency_key", "method", "path"]
                )
                .returning(IdempotencyKeyModel.idempotency_id)
            )
            inserted = (await session.execute(stmt)).scalar_one_or_none()
            await session.commit()
            return inserted is not None

    async def complete(
        self,
        *,
        tenant_id: UUID,
        key: str,
        status_code: int,
        response_body: bytes,
        content_type: str = "application/json",
        response_headers: dict[str, str] | None = None,
    ) -> None:
        method, path, raw_key = self._split_scoped_key(key)
        encoded = self._encode_body(response_body, content_type)
        extra_headers = self._normalize_headers(response_headers)
        request_hash = ""
        ttl_remaining = 3600

        async with self._session_factory() as session:
            await self._set_rls_tenant(session, tenant_id)
            stmt = select(IdempotencyKeyModel).where(
                IdempotencyKeyModel.tenant_id == tenant_id,
                IdempotencyKeyModel.idempotency_key == raw_key,
                IdempotencyKeyModel.method == method,
                IdempotencyKeyModel.path == path,
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is not None:
                row.response_status = status_code
                row.response_body = encoded
                row.response_headers = {"content-type": content_type, **extra_headers}
                request_hash = row.request_hash
                ttl_remaining = max(
                    60, int((row.expires_at - datetime.now(UTC)).total_seconds())
                )
                await session.commit()

        if self._cache is not None and request_hash:
            payload = {
                "request_hash": request_hash,
                "status_code": status_code,
                "response_body_b64": base64.b64encode(response_body).decode("ascii"),
                "content_type": content_type,
                "is_completed": True,
                "response_headers": extra_headers,
            }
            await self._cache.set(
                self._cache_key(tenant_id, key),
                json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                ttl_seconds=ttl_remaining,
            )

    async def release(self, tenant_id: UUID, key: str) -> None:
        method, path, raw_key = self._split_scoped_key(key)
        async with self._session_factory() as session:
            await self._set_rls_tenant(session, tenant_id)
            await session.execute(
                delete(IdempotencyKeyModel).where(
                    IdempotencyKeyModel.tenant_id == tenant_id,
                    IdempotencyKeyModel.idempotency_key == raw_key,
                    IdempotencyKeyModel.method == method,
                    IdempotencyKeyModel.path == path,
                    IdempotencyKeyModel.response_status.is_(None),
                )
            )
            await session.commit()
        if self._cache is not None:
            await self._cache.delete(self._cache_key(tenant_id, key))
