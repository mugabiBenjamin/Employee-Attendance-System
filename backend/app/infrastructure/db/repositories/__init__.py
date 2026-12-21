"""Concrete SQLAlchemy repositories package."""

from app.infrastructure.db.repositories.auth_repositories import (
    SqlAlchemyEmployeeHierarchyRepository,
    SqlAlchemyPasswordResetTokenRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyRoleRepository,
    SqlAlchemySystemLogRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyUserRepository,
    SqlAlchemyUserRoleRepository,
    SqlAlchemyWebAuthnCredentialRepository,
)
from app.infrastructure.db.repositories.organization_repositories import (
    SqlAlchemyDepartmentRepository,
    SqlAlchemyEmergencyContactRepository,
    SqlAlchemyEmployeeInvitationRepository,
    SqlAlchemyLeaveBalanceRepository,
    SqlAlchemyLeavePolicyRepository,
    SqlAlchemyShiftAssignmentRepository,
    SqlAlchemyShiftPatternRepository,
    SqlAlchemyUserDepartmentRepository,
)
from app.infrastructure.db.repositories.workforce_repositories import (
    SqlAlchemyAttendanceRecordRepository,
    SqlAlchemyAttendanceSummaryRepository,
    SqlAlchemyHolidayRepository,
    SqlAlchemyLeaveApprovalWorkflowRepository,
    SqlAlchemyLeaveRequestRepository,
    SqlAlchemyOvertimeRecordRepository,
    SqlAlchemyTimeCorrectionRepository,
)

__all__ = [
    "SqlAlchemyAttendanceRecordRepository",
    "SqlAlchemyAttendanceSummaryRepository",
    "SqlAlchemyDepartmentRepository",
    "SqlAlchemyEmergencyContactRepository",
    "SqlAlchemyEmployeeHierarchyRepository",
    "SqlAlchemyEmployeeInvitationRepository",
    "SqlAlchemyHolidayRepository",
    "SqlAlchemyLeaveApprovalWorkflowRepository",
    "SqlAlchemyLeaveBalanceRepository",
    "SqlAlchemyLeavePolicyRepository",
    "SqlAlchemyLeaveRequestRepository",
    "SqlAlchemyOvertimeRecordRepository",
    "SqlAlchemyPasswordResetTokenRepository",
    "SqlAlchemyRefreshTokenRepository",
    "SqlAlchemyRoleRepository",
    "SqlAlchemyShiftAssignmentRepository",
    "SqlAlchemyShiftPatternRepository",
    "SqlAlchemySystemLogRepository",
    "SqlAlchemyTenantRepository",
    "SqlAlchemyTimeCorrectionRepository",
    "SqlAlchemyUserDepartmentRepository",
    "SqlAlchemyUserRepository",
    "SqlAlchemyUserRoleRepository",
    "SqlAlchemyWebAuthnCredentialRepository",
]
