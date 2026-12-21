"""Presentation FastAPI dependencies package."""

from app.presentation.dependencies.auth import (
    UtcSystemClock,
    extract_audit_context,
    get_audit_service,
    get_auth_service,
    get_current_actor,
    get_policy,
    get_rls_uow,
    require_permissions,
    require_policy,
)

__all__ = [
    "UtcSystemClock",
    "extract_audit_context",
    "get_audit_service",
    "get_auth_service",
    "get_current_actor",
    "get_policy",
    "get_rls_uow",
    "require_permissions",
    "require_policy",
]
