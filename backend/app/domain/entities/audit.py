"""Immutable audit log entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.enums import SystemAction
from app.domain.exceptions import ValidationError
from app.domain.sanitization import sanitize_optional_text, scrub_header_text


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
        if self.table_affected is not None:
            self.table_affected = sanitize_optional_text(
                self.table_affected, field="table_affected", max_length=50
            )
        if isinstance(self.record_id, str):
            self.record_id = sanitize_optional_text(
                self.record_id, field="record_id", max_length=255
            )
        if self.ip_address is not None:
            self.ip_address = sanitize_optional_text(
                self.ip_address, field="ip_address", max_length=64
            )
        if self.user_agent is not None:
            self.user_agent = scrub_header_text(self.user_agent, max_length=255)
        if self.request_id is not None:
            self.request_id = sanitize_optional_text(
                self.request_id, field="request_id", max_length=64
            )
        if self.deleted_at is not None and self.is_active:
            raise ValidationError(
                "Soft-deleted system log cannot have is_active=True", field="is_active"
            )
