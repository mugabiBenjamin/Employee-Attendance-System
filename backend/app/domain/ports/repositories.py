"""Repository protocol interfaces for all domain aggregates."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.domain.entities import (
    AttendanceRecord,
    AttendanceSummary,
    Department,
    EmergencyContact,
    EmployeeHierarchy,
    EmployeeInvitation,
    Holiday,
    LeaveApprovalWorkflow,
    LeaveBalance,
    LeavePolicy,
    LeaveRequest,
    OvertimeRecord,
    PasswordResetToken,
    RefreshToken,
    Role,
    ShiftAssignment,
    ShiftPattern,
    SystemLog,
    Tenant,
    TimeCorrection,
    User,
    UserDepartment,
    UserRole,
    WebAuthnCredential,
)
from app.domain.enums import (
    CorrectionStatus,
    EmployeeType,
    InvitationStatus,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    RoleName,
    SystemAction,
)


@runtime_checkable
class TenantRepository(Protocol):
    """Persistence contract for :class:`Tenant` aggregates."""

    async def get_by_id(self, tenant_id: UUID) -> Tenant | None: ...
    async def get_by_slug(self, slug: str) -> Tenant | None: ...
    async def create(self, tenant: Tenant) -> Tenant: ...
    async def update(self, tenant: Tenant) -> Tenant: ...


@runtime_checkable
class UserRepository(Protocol):
    """Persistence contract for tenant-scoped :class:`User` aggregates."""

    async def get_by_id(self, tenant_id: UUID, user_id: int) -> User | None: ...
    async def get_by_email(self, tenant_id: UUID, email: str) -> User | None: ...
    async def get_by_employee_id(self, tenant_id: UUID, employee_id: str) -> User | None: ...
    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        department_id: int | None = None,
    ) -> Sequence[User]: ...
    async def list_by_supervisor(self, tenant_id: UUID, supervisor_id: int) -> Sequence[User]: ...
    async def create(self, user: User) -> User: ...
    async def update(self, user: User) -> User: ...


@runtime_checkable
class RoleRepository(Protocol):
    """Persistence contract for tenant-scoped :class:`Role` aggregates."""

    async def get_by_id(self, tenant_id: UUID, role_id: int) -> Role | None: ...
    async def get_by_name(self, tenant_id: UUID, role_name: RoleName) -> Role | None: ...
    async def list_active(self, tenant_id: UUID) -> Sequence[Role]: ...
    async def create(self, role: Role) -> Role: ...
    async def update(self, role: Role) -> Role: ...


@runtime_checkable
class UserRoleRepository(Protocol):
    """Persistence contract for :class:`UserRole` assignments."""

    async def get_by_id(self, tenant_id: UUID, user_role_id: int) -> UserRole | None: ...
    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserRole]: ...
    async def list_for_role(self, tenant_id: UUID, role_id: int) -> Sequence[UserRole]: ...
    async def create(self, assignment: UserRole) -> UserRole: ...
    async def update(self, assignment: UserRole) -> UserRole: ...


@runtime_checkable
class DepartmentRepository(Protocol):
    """Persistence contract for :class:`Department` aggregates."""

    async def get_by_id(self, tenant_id: UUID, department_id: int) -> Department | None: ...
    async def get_by_name(self, tenant_id: UUID, department_name: str) -> Department | None: ...
    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[Department]: ...
    async def create(self, department: Department) -> Department: ...
    async def update(self, department: Department) -> Department: ...


@runtime_checkable
class UserDepartmentRepository(Protocol):
    """Persistence contract for :class:`UserDepartment` memberships."""

    async def get_by_id(
        self, tenant_id: UUID, user_department_id: int
    ) -> UserDepartment | None: ...
    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserDepartment]: ...
    async def list_for_department(
        self, tenant_id: UUID, department_id: int
    ) -> Sequence[UserDepartment]: ...
    async def clear_primary_for_user(self, tenant_id: UUID, user_id: int) -> None: ...
    async def create(self, membership: UserDepartment) -> UserDepartment: ...
    async def update(self, membership: UserDepartment) -> UserDepartment: ...


@runtime_checkable
class EmployeeHierarchyRepository(Protocol):
    """Persistence contract for :class:`EmployeeHierarchy` reporting lines."""

    async def get_by_id(self, tenant_id: UUID, hierarchy_id: int) -> EmployeeHierarchy | None: ...
    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[EmployeeHierarchy]: ...
    async def list_supervisors(
        self, tenant_id: UUID, employee_id: int
    ) -> Sequence[EmployeeHierarchy]: ...
    async def list_subordinates(
        self, tenant_id: UUID, supervisor_id: int
    ) -> Sequence[EmployeeHierarchy]: ...
    async def get_subordinate_ids(self, tenant_id: UUID, supervisor_id: int) -> frozenset[int]: ...
    async def create(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy: ...
    async def update(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy: ...


@runtime_checkable
class EmergencyContactRepository(Protocol):
    """Persistence contract for :class:`EmergencyContact` records."""

    async def get_by_id(self, tenant_id: UUID, contact_id: int) -> EmergencyContact | None: ...
    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[EmergencyContact]: ...
    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[EmergencyContact]: ...
    async def count_active_for_user(self, tenant_id: UUID, user_id: int) -> int: ...
    async def create(self, contact: EmergencyContact) -> EmergencyContact: ...
    async def update(self, contact: EmergencyContact) -> EmergencyContact: ...


@runtime_checkable
class EmployeeInvitationRepository(Protocol):
    """Persistence contract for :class:`EmployeeInvitation` onboarding tokens."""

    async def get_by_id(
        self, tenant_id: UUID, invitation_id: UUID
    ) -> EmployeeInvitation | None: ...
    async def get_by_token_hash(self, token_hash: str) -> EmployeeInvitation | None: ...
    async def list_for_tenant(
        self,
        tenant_id: UUID,
        *,
        status: InvitationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[EmployeeInvitation]: ...
    async def create(self, invitation: EmployeeInvitation) -> EmployeeInvitation: ...
    async def update(self, invitation: EmployeeInvitation) -> EmployeeInvitation: ...


@runtime_checkable
class ShiftPatternRepository(Protocol):
    """Persistence contract for :class:`ShiftPattern` templates."""

    async def get_by_id(self, tenant_id: UUID, pattern_id: int) -> ShiftPattern | None: ...
    async def get_by_name(self, tenant_id: UUID, pattern_name: str) -> ShiftPattern | None: ...
    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[ShiftPattern]: ...
    async def create(self, pattern: ShiftPattern) -> ShiftPattern: ...
    async def update(self, pattern: ShiftPattern) -> ShiftPattern: ...


@runtime_checkable
class ShiftAssignmentRepository(Protocol):
    """Persistence contract for :class:`ShiftAssignment` schedules."""

    async def get_by_id(self, tenant_id: UUID, assignment_id: int) -> ShiftAssignment | None: ...
    async def get_active_for_user_on_date(
        self,
        tenant_id: UUID,
        user_id: int,
        target_date: date,
    ) -> ShiftAssignment | None: ...
    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[ShiftAssignment]: ...
    async def list_for_pattern(
        self, tenant_id: UUID, pattern_id: int
    ) -> Sequence[ShiftAssignment]: ...
    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        pattern_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[ShiftAssignment]: ...
    async def create(self, assignment: ShiftAssignment) -> ShiftAssignment: ...
    async def update(self, assignment: ShiftAssignment) -> ShiftAssignment: ...


@runtime_checkable
class HolidayRepository(Protocol):
    """Persistence contract for :class:`Holiday` calendar entries."""

    async def get_by_id(self, tenant_id: UUID, holiday_id: int) -> Holiday | None: ...
    async def list_active(
        self,
        tenant_id: UUID,
        *,
        year: int | None = None,
        department_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Holiday]: ...
    async def list_in_range(
        self,
        tenant_id: UUID,
        start_date: date,
        end_date: date,
        *,
        department_id: int | None = None,
    ) -> Sequence[Holiday]: ...
    async def create(self, holiday: Holiday) -> Holiday: ...
    async def update(self, holiday: Holiday) -> Holiday: ...


@runtime_checkable
class AttendanceRecordRepository(Protocol):
    """Persistence contract for :class:`AttendanceRecord` aggregates."""

    async def get_by_id(self, tenant_id: UUID, attendance_id: int) -> AttendanceRecord | None: ...
    async def get_for_user_on_date(
        self,
        tenant_id: UUID,
        user_id: int,
        target_date: date,
    ) -> AttendanceRecord | None: ...
    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]: ...
    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]: ...
    async def create(self, record: AttendanceRecord) -> AttendanceRecord: ...
    async def update(self, record: AttendanceRecord) -> AttendanceRecord: ...


@runtime_checkable
class AttendanceSummaryRepository(Protocol):
    """Read-only persistence contract for the ``attendance_summary`` materialized view."""

    async def list_summaries(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceSummary]: ...
    async def refresh_materialized_view(self, *, concurrently: bool = True) -> None: ...


@runtime_checkable
class TimeCorrectionRepository(Protocol):
    """Persistence contract for :class:`TimeCorrection` requests."""

    async def get_by_id(self, tenant_id: UUID, correction_id: int) -> TimeCorrection | None: ...
    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: CorrectionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]: ...
    async def list_corrections(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: CorrectionStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]: ...
    async def create(self, correction: TimeCorrection) -> TimeCorrection: ...
    async def update(self, correction: TimeCorrection) -> TimeCorrection: ...


@runtime_checkable
class OvertimeRecordRepository(Protocol):
    """Persistence contract for :class:`OvertimeRecord` claims."""

    async def get_by_id(self, tenant_id: UUID, overtime_id: int) -> OvertimeRecord | None: ...
    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: OvertimeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]: ...
    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: OvertimeStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]: ...
    async def list_for_attendance(
        self, tenant_id: UUID, attendance_id: int
    ) -> Sequence[OvertimeRecord]: ...
    async def create(self, record: OvertimeRecord) -> OvertimeRecord: ...
    async def update(self, record: OvertimeRecord) -> OvertimeRecord: ...


@runtime_checkable
class LeavePolicyRepository(Protocol):
    """Persistence contract for :class:`LeavePolicy` rules."""

    async def get_by_id(self, tenant_id: UUID, policy_id: int) -> LeavePolicy | None: ...
    async def get_effective_policy(
        self,
        tenant_id: UUID,
        employee_type: EmployeeType,
        leave_type: LeaveType,
        on_date: date,
    ) -> LeavePolicy | None: ...
    async def list_active(self, tenant_id: UUID) -> Sequence[LeavePolicy]: ...
    async def create(self, policy: LeavePolicy) -> LeavePolicy: ...
    async def update(self, policy: LeavePolicy) -> LeavePolicy: ...
    async def update_with_version(
        self, policy: LeavePolicy, expected_version: int
    ) -> LeavePolicy: ...


@runtime_checkable
class LeaveBalanceRepository(Protocol):
    """Persistence contract for :class:`LeaveBalance` with optimistic locking."""

    async def get_by_id(self, tenant_id: UUID, balance_id: int) -> LeaveBalance | None: ...
    async def get_for_user_type_year(
        self,
        tenant_id: UUID,
        user_id: int,
        leave_type: LeaveType,
        year: int,
    ) -> LeaveBalance | None: ...
    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        year: int | None = None,
    ) -> Sequence[LeaveBalance]: ...
    async def create(self, balance: LeaveBalance) -> LeaveBalance: ...
    async def update_with_version(
        self, balance: LeaveBalance, expected_version: int
    ) -> LeaveBalance: ...


@runtime_checkable
class LeaveRequestRepository(Protocol):
    """Persistence contract for :class:`LeaveRequest` aggregates."""

    async def get_by_id(self, tenant_id: UUID, leave_id: int) -> LeaveRequest | None: ...
    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: LeaveRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]: ...
    async def list_requests(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: LeaveRequestStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]: ...
    async def has_overlapping_request(
        self,
        tenant_id: UUID,
        user_id: int,
        start_date: date,
        end_date: date,
        *,
        exclude_leave_id: int | None = None,
    ) -> bool: ...
    async def create(self, request: LeaveRequest) -> LeaveRequest: ...
    async def update(self, request: LeaveRequest) -> LeaveRequest: ...


@runtime_checkable
class LeaveApprovalWorkflowRepository(Protocol):
    """Persistence contract for :class:`LeaveApprovalWorkflow` steps."""

    async def get_by_id(
        self, tenant_id: UUID, workflow_id: int
    ) -> LeaveApprovalWorkflow | None: ...
    async def list_for_leave(
        self, tenant_id: UUID, leave_id: int
    ) -> Sequence[LeaveApprovalWorkflow]: ...
    async def create(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow: ...
    async def update(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow: ...


@runtime_checkable
class SystemLogRepository(Protocol):
    """Persistence contract for immutable :class:`SystemLog` audit entries."""

    async def create(self, log: SystemLog) -> SystemLog: ...
    async def get_by_id(self, tenant_id: UUID, log_id: int) -> SystemLog | None: ...
    async def list_logs(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        action: SystemAction | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[SystemLog]: ...
    async def count_by_action(
        self,
        tenant_id: UUID,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[SystemAction, int]: ...


@runtime_checkable
class RefreshTokenRepository(Protocol):
    """Persistence contract for rotating :class:`RefreshToken` records."""

    async def get_by_token_hash(self, token_hash: str) -> RefreshToken | None: ...
    async def create(self, token: RefreshToken) -> RefreshToken: ...
    async def revoke_token(
        self,
        tenant_id: UUID,
        token_id: UUID,
        revoked_at: datetime,
        *,
        replaced_by: UUID | None = None,
    ) -> None: ...
    async def revoke_family(
        self, tenant_id: UUID, family_id: UUID, revoked_at: datetime
    ) -> int: ...
    async def revoke_all_for_user(
        self, tenant_id: UUID, user_id: int, revoked_at: datetime
    ) -> int: ...


@runtime_checkable
class PasswordResetTokenRepository(Protocol):
    """Persistence contract for single-use :class:`PasswordResetToken` records."""

    async def get_by_token_hash(self, token_hash: str) -> PasswordResetToken | None: ...
    async def create(self, token: PasswordResetToken) -> PasswordResetToken: ...
    async def mark_used(self, tenant_id: UUID, reset_id: UUID, used_at: datetime) -> None: ...


@runtime_checkable
class WebAuthnCredentialRepository(Protocol):
    """Persistence contract for :class:`WebAuthnCredential` passkeys."""

    async def get_by_id(
        self, tenant_id: UUID, credential_id: UUID
    ) -> WebAuthnCredential | None: ...
    async def get_by_webauthn_id(
        self, webauthn_credential_id: bytes
    ) -> WebAuthnCredential | None: ...
    async def list_active_for_user(
        self, tenant_id: UUID, user_id: int
    ) -> Sequence[WebAuthnCredential]: ...
    async def create(self, credential: WebAuthnCredential) -> WebAuthnCredential: ...
    async def update(self, credential: WebAuthnCredential) -> WebAuthnCredential: ...
