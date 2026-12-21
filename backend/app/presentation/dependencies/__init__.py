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
from app.presentation.dependencies.organization import (
    get_department_service,
    get_emergency_contact_service,
    get_hierarchy_service,
    get_onboarding_service,
    get_role_service,
    get_system_log_service,
    get_user_service,
)
from app.presentation.dependencies.workforce import (
    get_attendance_service,
    get_holiday_service,
    get_leave_service,
    get_overtime_service,
    get_shift_service,
    get_time_correction_service,
)

__all__ = [
    "UtcSystemClock",
    "extract_audit_context",
    "get_attendance_service",
    "get_audit_service",
    "get_auth_service",
    "get_current_actor",
    "get_department_service",
    "get_emergency_contact_service",
    "get_hierarchy_service",
    "get_holiday_service",
    "get_leave_service",
    "get_onboarding_service",
    "get_overtime_service",
    "get_policy",
    "get_rls_uow",
    "get_role_service",
    "get_shift_service",
    "get_system_log_service",
    "get_time_correction_service",
    "get_user_service",
    "require_permissions",
    "require_policy",
]
