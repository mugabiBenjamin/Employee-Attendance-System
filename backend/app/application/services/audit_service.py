"""Immutable audit trail service recording domain and security events in system_logs."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from app.domain.entities import SystemLog
from app.domain.enums import SystemAction
from app.domain.ports import ClockPort, SystemLogRepository
from app.domain.sanitization import scrub_log_text
from app.domain.value_objects import AuditContext

_REDACTED_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "new_password",
        "token",
        "access_token",
        "refresh_token",
        "token_hash",
        "secret",
        "client_secret",
        "api_key",
        "api_secret",
        "private_key",
        "public_key",
        "authorization",
        "cookie",
        "set_cookie",
        "session_id",
        "passphrase",
    }
)


def sanitize_audit_payload(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Recursively convert values to JSON-safe primitives and redact sensitive fields."""
    if payload is None:
        return None
    sanitized: dict[str, Any] = {}
    for raw_key, value in payload.items():
        key = scrub_log_text(str(raw_key), max_length=128)
        if key.lower() in _REDACTED_KEYS:
            sanitized[key] = "[REDACTED]"
        else:
            sanitized[key] = _serialize_value(value)
    return sanitized


def _serialize_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_log_text(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, bytes):
        return f"<bytes:{len(value)}>"
    if isinstance(value, Mapping):
        return sanitize_audit_payload(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_serialize_value(item) for item in value]
    return scrub_log_text(str(value))


class AuditService:
    """Append-only audit logger writing sanitized :class:`SystemLog` rows.

    Always operates inside the caller's active :class:`UnitOfWork` transaction so
    audit entries commit or roll back atomically with the audited state change.
    """

    def __init__(self, clock: ClockPort) -> None:
        self._clock = clock

    async def record(
        self,
        repo: SystemLogRepository,
        *,
        tenant_id: UUID,
        action: SystemAction,
        user_id: int | None = None,
        table_affected: str | None = None,
        record_id: int | str | UUID | None = None,
        old_values: Mapping[str, Any] | None = None,
        new_values: Mapping[str, Any] | None = None,
        audit_context: AuditContext | None = None,
    ) -> SystemLog:
        """Persist an immutable, JSON-safe :class:`SystemLog` entry."""
        effective_user_id = (
            user_id
            if user_id is not None
            else (audit_context.user_id if audit_context is not None else None)
        )
        entry = SystemLog(
            tenant_id=tenant_id,
            user_id=effective_user_id,
            action=action,
            table_affected=table_affected,
            record_id=str(record_id) if record_id is not None else None,
            old_values=sanitize_audit_payload(old_values),
            new_values=sanitize_audit_payload(new_values),
            ip_address=audit_context.ip_address if audit_context is not None else None,
            user_agent=audit_context.user_agent if audit_context is not None else None,
            request_id=audit_context.request_id if audit_context is not None else None,
            timestamp=self._clock.now(),
        )
        return await repo.create(entry)
