"""Deterministic time source, async job queue, and idempotency store ports."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID


@runtime_checkable
class ClockPort(Protocol):
    """Deterministic UTC clock abstraction for domain/application logic and tests."""

    def now(self) -> datetime: ...
    def today(self) -> date: ...


@runtime_checkable
class JobQueuePort(Protocol):
    """In-process or distributed async background job dispatch contract."""

    async def enqueue(
        self,
        job_name: str,
        payload: dict[str, Any],
        *,
        delay_seconds: float = 0.0,
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    """Stored outcome or in-flight reservation for an Idempotency-Key."""

    tenant_id: UUID
    key: str
    request_hash: str
    status_code: int | None = None
    response_body: bytes | None = None
    content_type: str = "application/json"
    is_completed: bool = False
    created_at: datetime | None = None
    expires_at: datetime | None = None
    response_headers: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class IdempotencyStorePort(Protocol):
    """Persistence contract for safe idempotent replay on mutating endpoints."""

    async def get(self, tenant_id: UUID, key: str) -> IdempotencyRecord | None: ...

    async def reserve(
        self,
        *,
        tenant_id: UUID,
        key: str,
        request_hash: str,
        ttl_seconds: int = 86_400,
    ) -> bool:
        """Atomically reserve ``(tenant_id, key)``; returns False if already present."""
        ...

    async def complete(
        self,
        *,
        tenant_id: UUID,
        key: str,
        status_code: int,
        response_body: bytes,
        content_type: str = "application/json",
        response_headers: dict[str, str] | None = None,
    ) -> None: ...

    async def release(self, tenant_id: UUID, key: str) -> None:
        """Delete an incomplete reservation after an unhandled error."""
        ...


@runtime_checkable
class PdfRendererPort(Protocol):
    """PDF rendering contract (implemented by ReportLab in infrastructure or stdlib fallback)."""

    def render_table_pdf(
        self,
        *,
        title: str,
        headers: Sequence[str],
        rows: Sequence[Sequence[str]],
    ) -> bytes: ...
