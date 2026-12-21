"""Unit of Work transaction boundary protocol."""

from __future__ import annotations

from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID


@runtime_checkable
class UnitOfWork(Protocol):
    """Transactional boundary with PostgreSQL Row-Level Security tenant scoping."""

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...

    async def set_tenant_context(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
    ) -> None:
        """Bind transaction-local RLS session parameters (SET LOCAL)."""
        ...

    async def flush(self) -> None:
        """Flush pending changes to the database without committing."""
        ...

    async def commit(self) -> None:
        """Commit the current transaction."""
        ...

    async def rollback(self) -> None:
        """Roll back the current transaction."""
        ...
