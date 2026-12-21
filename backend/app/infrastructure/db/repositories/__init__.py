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

__all__ = [
    "SqlAlchemyDepartmentRepository",
    "SqlAlchemyEmergencyContactRepository",
    "SqlAlchemyEmployeeHierarchyRepository",
    "SqlAlchemyEmployeeInvitationRepository",
    "SqlAlchemyLeaveBalanceRepository",
    "SqlAlchemyLeavePolicyRepository",
    "SqlAlchemyPasswordResetTokenRepository",
    "SqlAlchemyRefreshTokenRepository",
    "SqlAlchemyRoleRepository",
    "SqlAlchemyShiftAssignmentRepository",
    "SqlAlchemyShiftPatternRepository",
    "SqlAlchemySystemLogRepository",
    "SqlAlchemyTenantRepository",
    "SqlAlchemyUserDepartmentRepository",
    "SqlAlchemyUserRepository",
    "SqlAlchemyUserRoleRepository",
    "SqlAlchemyWebAuthnCredentialRepository",
]
