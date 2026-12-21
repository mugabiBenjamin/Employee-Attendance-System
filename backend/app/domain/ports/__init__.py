"""Domain port (Protocol) interfaces implemented by infrastructure adapters."""

from __future__ import annotations

from app.domain.ports.cache import BloomFilterPort, CachePort
from app.domain.ports.mailer import EmailMessage, MailerPort
from app.domain.ports.repositories import (
    AttendanceRecordRepository,
    AttendanceSummaryRepository,
    DepartmentRepository,
    EmergencyContactRepository,
    EmployeeHierarchyRepository,
    EmployeeInvitationRepository,
    HolidayRepository,
    LeaveApprovalWorkflowRepository,
    LeaveBalanceRepository,
    LeavePolicyRepository,
    LeaveRequestRepository,
    OvertimeRecordRepository,
    PasswordResetTokenRepository,
    RefreshTokenRepository,
    RoleRepository,
    ShiftAssignmentRepository,
    ShiftPatternRepository,
    SystemLogRepository,
    TenantRepository,
    TimeCorrectionRepository,
    UserDepartmentRepository,
    UserRepository,
    UserRoleRepository,
    WebAuthnCredentialRepository,
)
from app.domain.ports.runtime import (
    ClockPort,
    IdempotencyRecord,
    IdempotencyStorePort,
    JobQueuePort,
)
from app.domain.ports.security import (
    PasswordHasherPort,
    TokenPayload,
    TokenProviderPort,
)
from app.domain.ports.unit_of_work import UnitOfWork

__all__ = [
    "AttendanceRecordRepository",
    "AttendanceSummaryRepository",
    "BloomFilterPort",
    "CachePort",
    "ClockPort",
    "DepartmentRepository",
    "EmailMessage",
    "EmergencyContactRepository",
    "EmployeeHierarchyRepository",
    "EmployeeInvitationRepository",
    "HolidayRepository",
    "IdempotencyRecord",
    "IdempotencyStorePort",
    "JobQueuePort",
    "LeaveApprovalWorkflowRepository",
    "LeaveBalanceRepository",
    "LeavePolicyRepository",
    "LeaveRequestRepository",
    "MailerPort",
    "OvertimeRecordRepository",
    "PasswordHasherPort",
    "PasswordResetTokenRepository",
    "RefreshTokenRepository",
    "RoleRepository",
    "ShiftAssignmentRepository",
    "ShiftPatternRepository",
    "SystemLogRepository",
    "TenantRepository",
    "TimeCorrectionRepository",
    "TokenPayload",
    "TokenProviderPort",
    "UnitOfWork",
    "UserDepartmentRepository",
    "UserRepository",
    "UserRoleRepository",
    "WebAuthnCredentialRepository",
]
