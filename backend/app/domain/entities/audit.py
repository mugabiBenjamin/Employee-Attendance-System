"""Immutable audit log entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.enums import SystemAction
from app.domain.exceptions import ValidationError


@dataclass(slots=True)
class SystemLog:
    """Tenant-scoped audit trail entry recorded for security and business mutations."""

    tenant_id: UUID
    action: SystemAction
    log_id: int | None = None
    user_id: int | None = None
    table_affected: str | None = None
    record_id: int | str | None = None
    old_values: dict[str, Any] | None = None
    new_values: dict[str, Any] | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    timestamp: datetime | None = None
    is_active: bool = True
    deleted_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.table_affected is not None and len(self.table_affected) > 50:
            raise ValidationError(
                "table_affected cannot exceed 50 characters", field="table_affected"
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted system log cannot have is_active=True", field="is_active"
            )
