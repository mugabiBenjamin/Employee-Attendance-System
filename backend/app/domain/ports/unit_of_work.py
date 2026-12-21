"""Unit of Work transaction boundary protocols."""

from __future__ import annotations

from types import TracebackType
from typing import Protocol, Self, runtime_checkable
from uuid import UUID

from app.domain.ports.repositories import (
    DepartmentRepository,
    EmergencyContactRepository,
    EmployeeHierarchyRepository,
    EmployeeInvitationRepository,
    LeaveBalanceRepository,
    LeavePolicyRepository,
    PasswordResetTokenRepository,
    RefreshTokenRepository,
    RoleRepository,
    ShiftAssignmentRepository,
    ShiftPatternRepository,
    SystemLogRepository,
    TenantRepository,
    UserDepartmentRepository,
    UserRepository,
    UserRoleRepository,
    WebAuthnCredentialRepository,
)


@runtime_checkable
class UnitOfWork(Protocol):
    """Transactional boundary with PostgreSQL Row-Level Security tenant scoping."""

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...

    async def set_tenant_context(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
    ) -> None:
        """Bind transaction-local RLS session parameters (SET LOCAL)."""
        ...

    async def flush(self) -> None:
        """Flush pending changes to the database without committing."""
        ...

    async def commit(self) -> None:
        """Commit the current transaction."""
        ...

    async def rollback(self) -> None:
        """Roll back the current transaction."""
        ...


@runtime_checkable
class AuthUnitOfWork(UnitOfWork, Protocol):
    """Unit of Work exposing repositories required by authentication and audit use cases."""

    tenants: TenantRepository
    users: UserRepository
    roles: RoleRepository
    user_roles: UserRoleRepository
    employee_hierarchy: EmployeeHierarchyRepository
    refresh_tokens: RefreshTokenRepository
    password_reset_tokens: PasswordResetTokenRepository
    webauthn_credentials: WebAuthnCredentialRepository
    system_logs: SystemLogRepository


@runtime_checkable
class OrganizationUnitOfWork(AuthUnitOfWork, Protocol):
    """Unit of Work exposing repositories for multi-tenant onboarding and org domains."""

    departments: DepartmentRepository
    user_departments: UserDepartmentRepository
    emergency_contacts: EmergencyContactRepository
    invitations: EmployeeInvitationRepository
    leave_policies: LeavePolicyRepository
    leave_balances: LeaveBalanceRepository
    shift_patterns: ShiftPatternRepository
    shift_assignments: ShiftAssignmentRepository
