"""Pure Python domain entities for all multi-tenant aggregates."""

from __future__ import annotations

from app.domain.entities.attendance import (
    AttendanceRecord,
    AttendanceSummary,
    OvertimeRecord,
    TimeCorrection,
)
from app.domain.entities.audit import SystemLog
from app.domain.entities.auth import (
    PasswordResetToken,
    RefreshToken,
    WebAuthnCredential,
)
from app.domain.entities.holiday import Holiday
from app.domain.entities.leave import (
    LeaveApprovalWorkflow,
    LeaveBalance,
    LeavePolicy,
    LeaveRequest,
)
from app.domain.entities.onboarding import EmployeeInvitation
from app.domain.entities.organization import (
    Department,
    EmergencyContact,
    EmployeeHierarchy,
    UserDepartment,
)
from app.domain.entities.role import Role, UserRole
from app.domain.entities.shift import ShiftAssignment, ShiftPattern
from app.domain.entities.tenant import Tenant
from app.domain.entities.user import User

__all__ = [
    "AttendanceRecord",
    "AttendanceSummary",
    "Department",
    "EmergencyContact",
    "EmployeeHierarchy",
    "EmployeeInvitation",
    "Holiday",
    "LeaveApprovalWorkflow",
    "LeaveBalance",
    "LeavePolicy",
    "LeaveRequest",
    "OvertimeRecord",
    "PasswordResetToken",
    "RefreshToken",
    "Role",
    "ShiftAssignment",
    "ShiftPattern",
    "SystemLog",
    "Tenant",
    "TimeCorrection",
    "User",
    "UserDepartment",
    "UserRole",
    "WebAuthnCredential",
]
