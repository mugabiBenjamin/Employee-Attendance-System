"""SQLAlchemy 2.0 multi-tenant ORM models and read models."""

from __future__ import annotations

from app.infrastructure.db.base import PG_ENUM_DEFINITIONS, PG_ENUMS, Base, ReadModelBase
from app.infrastructure.db.models.attendance import (
    AttendanceRecordModel,
    AttendanceSummaryView,
    HolidayCalendarModel,
    OvertimeRecordModel,
    ShiftAssignmentModel,
    ShiftPatternModel,
    TimeCorrectionModel,
)
from app.infrastructure.db.models.leave import (
    LeaveApprovalWorkflowModel,
    LeaveBalanceModel,
    LeavePolicyModel,
    LeaveRequestModel,
)
from app.infrastructure.db.models.organization import (
    DepartmentModel,
    EmployeeEmergencyContactModel,
    EmployeeHierarchyModel,
    EmployeeInvitationModel,
    RoleModel,
    UserDepartmentModel,
    UserModel,
    UserRoleModel,
    employee_id_seq,
)
from app.infrastructure.db.models.security import (
    IdempotencyKeyModel,
    PasswordResetTokenModel,
    RefreshTokenModel,
    SystemLogModel,
    WebAuthnCredentialModel,
)
from app.infrastructure.db.models.tenant import TenantModel

# Every tenant-owned table protected by PostgreSQL Row-Level Security (RLS).
TENANT_SCOPED_TABLES: tuple[str, ...] = (
    "users",
    "roles",
    "user_roles",
    "departments",
    "user_departments",
    "employee_hierarchy",
    "employee_emergency_contacts",
    "employee_invitations",
    "shift_patterns",
    "shift_assignments",
    "holiday_calendar",
    "attendance_records",
    "time_corrections",
    "overtime_records",
    "leave_policies",
    "leave_balances",
    "leave_requests",
    "leave_approval_workflow",
    "system_logs",
    "refresh_tokens",
    "password_reset_tokens",
    "webauthn_credentials",
    "idempotency_keys",
)

__all__ = [
    "PG_ENUMS",
    "PG_ENUM_DEFINITIONS",
    "TENANT_SCOPED_TABLES",
    "AttendanceRecordModel",
    "AttendanceSummaryView",
    "Base",
    "DepartmentModel",
    "EmployeeEmergencyContactModel",
    "EmployeeHierarchyModel",
    "EmployeeInvitationModel",
    "HolidayCalendarModel",
    "IdempotencyKeyModel",
    "LeaveApprovalWorkflowModel",
    "LeaveBalanceModel",
    "LeavePolicyModel",
    "LeaveRequestModel",
    "OvertimeRecordModel",
    "PasswordResetTokenModel",
    "ReadModelBase",
    "RefreshTokenModel",
    "RoleModel",
    "ShiftAssignmentModel",
    "ShiftPatternModel",
    "SystemLogModel",
    "TenantModel",
    "TimeCorrectionModel",
    "UserDepartmentModel",
    "UserModel",
    "UserRoleModel",
    "WebAuthnCredentialModel",
    "employee_id_seq",
]
