"""In-memory OrganizationUnitOfWork and repository doubles for organization unit tests."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from types import TracebackType
from typing import Self
from uuid import UUID

from app.domain.entities import (
    Department,
    EmergencyContact,
    EmployeeHierarchy,
    EmployeeInvitation,
    LeaveBalance,
    LeavePolicy,
    PasswordResetToken,
    RefreshToken,
    Role,
    ShiftAssignment,
    ShiftPattern,
    SystemLog,
    Tenant,
    User,
    UserDepartment,
    UserRole,
    WebAuthnCredential,
)
from app.domain.enums import EmployeeType, InvitationStatus, LeaveType, RoleName, SystemAction
from app.domain.exceptions import OptimisticLockError


class InMemoryOrgStore:
    """Shared in-memory database across transactions for organization unit tests."""

    def __init__(self) -> None:
        self.tenants: dict[UUID, Tenant] = {}
        self.users: dict[tuple[UUID, int], User] = {}
        self.roles: dict[tuple[UUID, int], Role] = {}
        self.user_roles: dict[int, UserRole] = {}
        self.departments: dict[tuple[UUID, int], Department] = {}
        self.user_departments: dict[int, UserDepartment] = {}
        self.hierarchy: dict[int, EmployeeHierarchy] = {}
        self.emergency_contacts: dict[int, EmergencyContact] = {}
        self.invitations: dict[UUID, EmployeeInvitation] = {}
        self.leave_policies: dict[int, LeavePolicy] = {}
        self.leave_balances: dict[int, LeaveBalance] = {}
        self.shift_patterns: dict[int, ShiftPattern] = {}
        self.shift_assignments: dict[int, ShiftAssignment] = {}
        self.refresh_tokens: dict[UUID, RefreshToken] = {}
        self.password_reset_tokens: dict[UUID, PasswordResetToken] = {}
        self.webauthn_credentials: dict[UUID, WebAuthnCredential] = {}
        self.system_logs: list[SystemLog] = []
        self._seq: dict[str, int] = {}

    def next_id(self, name: str) -> int:
        val = self._seq.get(name, 0) + 1
        self._seq[name] = val
        return val


class _TenantRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID) -> Tenant | None:
        return self._s.tenants.get(tenant_id)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        return next((t for t in self._s.tenants.values() if t.slug == slug), None)

    async def create(self, tenant: Tenant) -> Tenant:
        self._s.tenants[tenant.tenant_id] = tenant
        return tenant

    async def update(self, tenant: Tenant) -> Tenant:
        self._s.tenants[tenant.tenant_id] = tenant
        return tenant


class _UserRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, user_id: int) -> User | None:
        return self._s.users.get((tenant_id, user_id))

    async def get_by_email(self, tenant_id: UUID, email: str) -> User | None:
        return next(
            (u for (tid, _), u in self._s.users.items() if tid == tenant_id and u.email == email),
            None,
        )

    async def get_by_employee_id(self, tenant_id: UUID, employee_id: str) -> User | None:
        return next(
            (
                u
                for (tid, _), u in self._s.users.items()
                if tid == tenant_id and u.employee_id == employee_id
            ),
            None,
        )

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        department_id: int | None = None,
    ) -> Sequence[User]:
        items = [
            u
            for (tid, _), u in self._s.users.items()
            if tid == tenant_id
            and u.is_active
            and (department_id is None or u.department_id == department_id)
        ]
        return items[offset : offset + limit]

    async def list_by_supervisor(self, tenant_id: UUID, supervisor_id: int) -> Sequence[User]:
        return [
            u
            for (tid, _), u in self._s.users.items()
            if tid == tenant_id and u.supervisor_id == supervisor_id and u.is_active
        ]

    async def create(self, user: User) -> User:
        if user.user_id is None:
            user.user_id = self._s.next_id("user")
        if user.employee_id is None:
            user.employee_id = f"EMP{user.user_id:06d}"
        self._s.users[(user.tenant_id, user.user_id)] = user
        return user

    async def update(self, user: User) -> User:
        assert user.user_id is not None
        self._s.users[(user.tenant_id, user.user_id)] = user
        return user


class _RoleRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, role_id: int) -> Role | None:
        return self._s.roles.get((tenant_id, role_id))

    async def get_by_name(self, tenant_id: UUID, role_name: RoleName) -> Role | None:
        return next(
            (
                r
                for (tid, _), r in self._s.roles.items()
                if tid == tenant_id and r.role_name == role_name and r.is_active
            ),
            None,
        )

    async def list_active(self, tenant_id: UUID) -> Sequence[Role]:
        return [r for (tid, _), r in self._s.roles.items() if tid == tenant_id and r.is_active]

    async def create(self, role: Role) -> Role:
        if role.role_id is None:
            role.role_id = self._s.next_id("role")
        self._s.roles[(role.tenant_id, role.role_id)] = role
        return role

    async def update(self, role: Role) -> Role:
        assert role.role_id is not None
        self._s.roles[(role.tenant_id, role.role_id)] = role
        return role


class _UserRoleRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, user_role_id: int) -> UserRole | None:
        ur = self._s.user_roles.get(user_role_id)
        return ur if ur is not None and ur.tenant_id == tenant_id else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserRole]:
        return [
            ur
            for ur in self._s.user_roles.values()
            if ur.tenant_id == tenant_id and ur.user_id == user_id and ur.is_active
        ]

    async def list_for_role(self, tenant_id: UUID, role_id: int) -> Sequence[UserRole]:
        return [
            ur
            for ur in self._s.user_roles.values()
            if ur.tenant_id == tenant_id and ur.role_id == role_id and ur.is_active
        ]

    async def create(self, assignment: UserRole) -> UserRole:
        if assignment.user_role_id is None:
            assignment.user_role_id = self._s.next_id("user_role")
        self._s.user_roles[assignment.user_role_id] = assignment
        return assignment

    async def update(self, assignment: UserRole) -> UserRole:
        assert assignment.user_role_id is not None
        self._s.user_roles[assignment.user_role_id] = assignment
        return assignment


class _DepartmentRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, department_id: int) -> Department | None:
        return self._s.departments.get((tenant_id, department_id))

    async def get_by_name(self, tenant_id: UUID, department_name: str) -> Department | None:
        return next(
            (
                d
                for (tid, _), d in self._s.departments.items()
                if tid == tenant_id and d.department_name == department_name and d.is_active
            ),
            None,
        )

    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[Department]:
        items = [
            d for (tid, _), d in self._s.departments.items() if tid == tenant_id and d.is_active
        ]
        return items[offset : offset + limit]

    async def create(self, department: Department) -> Department:
        if department.department_id is None:
            department.department_id = self._s.next_id("department")
        self._s.departments[(department.tenant_id, department.department_id)] = department
        return department

    async def update(self, department: Department) -> Department:
        assert department.department_id is not None
        self._s.departments[(department.tenant_id, department.department_id)] = department
        return department


class _UserDepartmentRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, user_department_id: int) -> UserDepartment | None:
        ud = self._s.user_departments.get(user_department_id)
        return ud if ud is not None and ud.tenant_id == tenant_id else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserDepartment]:
        return [
            ud
            for ud in self._s.user_departments.values()
            if ud.tenant_id == tenant_id and ud.user_id == user_id and ud.is_active
        ]

    async def list_for_department(
        self, tenant_id: UUID, department_id: int
    ) -> Sequence[UserDepartment]:
        return [
            ud
            for ud in self._s.user_departments.values()
            if ud.tenant_id == tenant_id and ud.department_id == department_id and ud.is_active
        ]

    async def clear_primary_for_user(self, tenant_id: UUID, user_id: int) -> None:
        for ud in self._s.user_departments.values():
            if ud.tenant_id == tenant_id and ud.user_id == user_id and ud.is_active:
                ud.is_primary = False

    async def create(self, membership: UserDepartment) -> UserDepartment:
        if membership.user_department_id is None:
            membership.user_department_id = self._s.next_id("user_dept")
        self._s.user_departments[membership.user_department_id] = membership
        return membership

    async def update(self, membership: UserDepartment) -> UserDepartment:
        assert membership.user_department_id is not None
        self._s.user_departments[membership.user_department_id] = membership
        return membership


class _HierarchyRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, hierarchy_id: int) -> EmployeeHierarchy | None:
        h = self._s.hierarchy.get(hierarchy_id)
        return h if h is not None and h.tenant_id == tenant_id else None

    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[EmployeeHierarchy]:
        items = [h for h in self._s.hierarchy.values() if h.tenant_id == tenant_id and h.is_active]
        return items[offset : offset + limit]

    async def list_supervisors(
        self, tenant_id: UUID, employee_id: int
    ) -> Sequence[EmployeeHierarchy]:
        return [
            h
            for h in self._s.hierarchy.values()
            if h.tenant_id == tenant_id and h.employee_id == employee_id and h.is_active
        ]

    async def list_subordinates(
        self, tenant_id: UUID, supervisor_id: int
    ) -> Sequence[EmployeeHierarchy]:
        return [
            h
            for h in self._s.hierarchy.values()
            if h.tenant_id == tenant_id and h.supervisor_id == supervisor_id and h.is_active
        ]

    async def get_subordinate_ids(self, tenant_id: UUID, supervisor_id: int) -> frozenset[int]:
        return frozenset(
            h.employee_id
            for h in self._s.hierarchy.values()
            if h.tenant_id == tenant_id and h.supervisor_id == supervisor_id and h.is_active
        )

    async def create(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        if hierarchy.hierarchy_id is None:
            hierarchy.hierarchy_id = self._s.next_id("hierarchy")
        self._s.hierarchy[hierarchy.hierarchy_id] = hierarchy
        return hierarchy

    async def update(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        assert hierarchy.hierarchy_id is not None
        self._s.hierarchy[hierarchy.hierarchy_id] = hierarchy
        return hierarchy


class _EmergencyContactRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, contact_id: int) -> EmergencyContact | None:
        c = self._s.emergency_contacts.get(contact_id)
        return c if c is not None and c.tenant_id == tenant_id else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[EmergencyContact]:
        return [
            c
            for c in self._s.emergency_contacts.values()
            if c.tenant_id == tenant_id and c.user_id == user_id and c.is_active
        ]

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[EmergencyContact]:
        items = [
            c
            for c in self._s.emergency_contacts.values()
            if c.tenant_id == tenant_id
            and c.is_active
            and (user_id is None or c.user_id == user_id)
        ]
        return items[offset : offset + limit]

    async def count_active_for_user(self, tenant_id: UUID, user_id: int) -> int:
        return sum(
            1
            for c in self._s.emergency_contacts.values()
            if c.tenant_id == tenant_id and c.user_id == user_id and c.is_active
        )

    async def create(self, contact: EmergencyContact) -> EmergencyContact:
        if contact.contact_id is None:
            contact.contact_id = self._s.next_id("contact")
        self._s.emergency_contacts[contact.contact_id] = contact
        return contact

    async def update(self, contact: EmergencyContact) -> EmergencyContact:
        assert contact.contact_id is not None
        self._s.emergency_contacts[contact.contact_id] = contact
        return contact


class _InvitationRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, invitation_id: UUID) -> EmployeeInvitation | None:
        inv = self._s.invitations.get(invitation_id)
        return inv if inv is not None and inv.tenant_id == tenant_id else None

    async def get_by_token_hash(self, token_hash: str) -> EmployeeInvitation | None:
        return next(
            (i for i in self._s.invitations.values() if i.token_hash == token_hash),
            None,
        )

    async def list_for_tenant(
        self,
        tenant_id: UUID,
        *,
        status: InvitationStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[EmployeeInvitation]:
        items = [
            i
            for i in self._s.invitations.values()
            if i.tenant_id == tenant_id and (status is None or i.status == status)
        ]
        return items[offset : offset + limit]

    async def create(self, invitation: EmployeeInvitation) -> EmployeeInvitation:
        self._s.invitations[invitation.invitation_id] = invitation
        return invitation

    async def update(self, invitation: EmployeeInvitation) -> EmployeeInvitation:
        self._s.invitations[invitation.invitation_id] = invitation
        return invitation


class _LeavePolicyRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, policy_id: int) -> LeavePolicy | None:
        p = self._s.leave_policies.get(policy_id)
        return p if p is not None and p.tenant_id == tenant_id else None

    async def get_effective_policy(
        self,
        tenant_id: UUID,
        employee_type: EmployeeType,
        leave_type: LeaveType,
        on_date: date,
    ) -> LeavePolicy | None:
        matches = [
            p
            for p in self._s.leave_policies.values()
            if p.tenant_id == tenant_id
            and p.leave_type == leave_type
            and p.employee_type in {employee_type, EmployeeType.ALL}
            and p.is_effective_on(on_date)
        ]
        return matches[0] if matches else None

    async def list_active(self, tenant_id: UUID) -> Sequence[LeavePolicy]:
        return [
            p for p in self._s.leave_policies.values() if p.tenant_id == tenant_id and p.is_active
        ]

    async def create(self, policy: LeavePolicy) -> LeavePolicy:
        if policy.policy_id is None:
            policy.policy_id = self._s.next_id("leave_policy")
        self._s.leave_policies[policy.policy_id] = policy
        return policy

    async def update(self, policy: LeavePolicy) -> LeavePolicy:
        assert policy.policy_id is not None
        self._s.leave_policies[policy.policy_id] = policy
        return policy


class _LeaveBalanceRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, balance_id: int) -> LeaveBalance | None:
        b = self._s.leave_balances.get(balance_id)
        return b if b is not None and b.tenant_id == tenant_id else None

    async def get_for_user_type_year(
        self, tenant_id: UUID, user_id: int, leave_type: LeaveType, year: int
    ) -> LeaveBalance | None:
        return next(
            (
                b
                for b in self._s.leave_balances.values()
                if b.tenant_id == tenant_id
                and b.user_id == user_id
                and b.leave_type == leave_type
                and b.year == year
                and b.is_active
            ),
            None,
        )

    async def list_for_user(
        self, tenant_id: UUID, user_id: int, *, year: int | None = None
    ) -> Sequence[LeaveBalance]:
        return [
            b
            for b in self._s.leave_balances.values()
            if b.tenant_id == tenant_id
            and b.user_id == user_id
            and b.is_active
            and (year is None or b.year == year)
        ]

    async def create(self, balance: LeaveBalance) -> LeaveBalance:
        if balance.balance_id is None:
            balance.balance_id = self._s.next_id("leave_balance")
        self._s.leave_balances[balance.balance_id] = balance
        return balance

    async def update_with_version(
        self, balance: LeaveBalance, expected_version: int
    ) -> LeaveBalance:
        assert balance.balance_id is not None
        existing = self._s.leave_balances.get(balance.balance_id)
        if existing is None or existing.version != expected_version:
            raise OptimisticLockError(expected_version=expected_version)
        self._s.leave_balances[balance.balance_id] = balance
        return balance


class _ShiftPatternRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, pattern_id: int) -> ShiftPattern | None:
        p = self._s.shift_patterns.get(pattern_id)
        return p if p is not None and p.tenant_id == tenant_id else None

    async def list_active(
        self, tenant_id: UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[ShiftPattern]:
        items = [
            p for p in self._s.shift_patterns.values() if p.tenant_id == tenant_id and p.is_active
        ]
        return items[offset : offset + limit]

    async def create(self, pattern: ShiftPattern) -> ShiftPattern:
        if pattern.pattern_id is None:
            pattern.pattern_id = self._s.next_id("shift_pattern")
        self._s.shift_patterns[pattern.pattern_id] = pattern
        return pattern

    async def update(self, pattern: ShiftPattern) -> ShiftPattern:
        assert pattern.pattern_id is not None
        self._s.shift_patterns[pattern.pattern_id] = pattern
        return pattern


class _ShiftAssignmentRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, assignment_id: int) -> ShiftAssignment | None:
        a = self._s.shift_assignments.get(assignment_id)
        return a if a is not None and a.tenant_id == tenant_id else None

    async def get_active_for_user_on_date(
        self, tenant_id: UUID, user_id: int, target_date: date
    ) -> ShiftAssignment | None:
        return next(
            (
                a
                for a in self._s.shift_assignments.values()
                if a.tenant_id == tenant_id
                and a.user_id == user_id
                and a.is_effective_on(target_date)
            ),
            None,
        )

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[ShiftAssignment]:
        return [
            a
            for a in self._s.shift_assignments.values()
            if a.tenant_id == tenant_id and a.user_id == user_id and a.is_active
        ]

    async def create(self, assignment: ShiftAssignment) -> ShiftAssignment:
        if assignment.assignment_id is None:
            assignment.assignment_id = self._s.next_id("shift_assignment")
        self._s.shift_assignments[assignment.assignment_id] = assignment
        return assignment

    async def update(self, assignment: ShiftAssignment) -> ShiftAssignment:
        assert assignment.assignment_id is not None
        self._s.shift_assignments[assignment.assignment_id] = assignment
        return assignment


class _RefreshTokenRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_token_hash(self, token_hash: str) -> RefreshToken | None:
        return next(
            (t for t in self._s.refresh_tokens.values() if t.token_hash == token_hash),
            None,
        )

    async def create(self, token: RefreshToken) -> RefreshToken:
        self._s.refresh_tokens[token.token_id] = token
        return token

    async def revoke_token(
        self,
        tenant_id: UUID,
        token_id: UUID,
        revoked_at: datetime,
        *,
        replaced_by: UUID | None = None,
    ) -> None:
        tok = self._s.refresh_tokens.get(token_id)
        if tok is not None and tok.tenant_id == tenant_id:
            tok.revoke(revoked_at, replaced_by=replaced_by)

    async def revoke_family(self, tenant_id: UUID, family_id: UUID, revoked_at: datetime) -> int:
        count = 0
        for tok in self._s.refresh_tokens.values():
            if tok.tenant_id == tenant_id and tok.family_id == family_id and not tok.is_revoked:
                tok.revoke(revoked_at)
                count += 1
        return count

    async def revoke_all_for_user(self, tenant_id: UUID, user_id: int, revoked_at: datetime) -> int:
        count = 0
        for tok in self._s.refresh_tokens.values():
            if tok.tenant_id == tenant_id and tok.user_id == user_id and not tok.is_revoked:
                tok.revoke(revoked_at)
                count += 1
        return count


class _PasswordResetRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_token_hash(self, token_hash: str) -> PasswordResetToken | None:
        return next(
            (t for t in self._s.password_reset_tokens.values() if t.token_hash == token_hash),
            None,
        )

    async def create(self, token: PasswordResetToken) -> PasswordResetToken:
        self._s.password_reset_tokens[token.reset_id] = token
        return token

    async def mark_used(self, tenant_id: UUID, reset_id: UUID, used_at: datetime) -> None:
        tok = self._s.password_reset_tokens.get(reset_id)
        if tok is not None and tok.tenant_id == tenant_id:
            tok.used_at = used_at


class _WebAuthnRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def get_by_id(self, tenant_id: UUID, credential_id: UUID) -> WebAuthnCredential | None:
        c = self._s.webauthn_credentials.get(credential_id)
        return c if c is not None and c.tenant_id == tenant_id else None

    async def get_by_webauthn_id(self, webauthn_credential_id: bytes) -> WebAuthnCredential | None:
        return next(
            (
                c
                for c in self._s.webauthn_credentials.values()
                if c.webauthn_credential_id == webauthn_credential_id
            ),
            None,
        )

    async def list_active_for_user(
        self, tenant_id: UUID, user_id: int
    ) -> Sequence[WebAuthnCredential]:
        return [
            c
            for c in self._s.webauthn_credentials.values()
            if c.tenant_id == tenant_id and c.user_id == user_id and c.is_active
        ]

    async def create(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        self._s.webauthn_credentials[credential.credential_id] = credential
        return credential

    async def update(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        self._s.webauthn_credentials[credential.credential_id] = credential
        return credential


class _SystemLogRepo:
    def __init__(self, store: InMemoryOrgStore) -> None:
        self._s = store

    async def create(self, log: SystemLog) -> SystemLog:
        log.log_id = self._s.next_id("system_log")
        self._s.system_logs.append(log)
        return log

    async def get_by_id(self, tenant_id: UUID, log_id: int) -> SystemLog | None:
        return next(
            (
                entry
                for entry in self._s.system_logs
                if entry.tenant_id == tenant_id and entry.log_id == log_id
            ),
            None,
        )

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
    ) -> Sequence[SystemLog]:
        items = [
            entry
            for entry in self._s.system_logs
            if entry.tenant_id == tenant_id
            and (user_id is None or entry.user_id == user_id)
            and (action is None or entry.action == action)
            and (
                start_time is None
                or (entry.timestamp is not None and entry.timestamp >= start_time)
            )
            and (end_time is None or (entry.timestamp is not None and entry.timestamp <= end_time))
        ]
        return items[offset : offset + limit]

    async def count_by_action(
        self,
        tenant_id: UUID,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[SystemAction, int]:
        logs = await self.list_logs(
            tenant_id, start_time=start_time, end_time=end_time, limit=10_000
        )
        counter = Counter(entry.action for entry in logs)
        return dict(counter)


class InMemoryOrgUnitOfWork:
    """In-memory OrganizationUnitOfWork satisfying every organization repository port."""

    def __init__(self, store: InMemoryOrgStore) -> None:
        self.tenants = _TenantRepo(store)
        self.users = _UserRepo(store)
        self.roles = _RoleRepo(store)
        self.user_roles = _UserRoleRepo(store)
        self.departments = _DepartmentRepo(store)
        self.user_departments = _UserDepartmentRepo(store)
        self.employee_hierarchy = _HierarchyRepo(store)
        self.emergency_contacts = _EmergencyContactRepo(store)
        self.invitations = _InvitationRepo(store)
        self.leave_policies = _LeavePolicyRepo(store)
        self.leave_balances = _LeaveBalanceRepo(store)
        self.shift_patterns = _ShiftPatternRepo(store)
        self.shift_assignments = _ShiftAssignmentRepo(store)
        self.refresh_tokens = _RefreshTokenRepo(store)
        self.password_reset_tokens = _PasswordResetRepo(store)
        self.webauthn_credentials = _WebAuthnRepo(store)
        self.system_logs = _SystemLogRepo(store)
        self.committed = False
        self.rls_calls: list[tuple[UUID, int | None]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None

    async def set_tenant_context(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
    ) -> None:
        self.rls_calls.append((tenant_id, user_id))

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        return None
