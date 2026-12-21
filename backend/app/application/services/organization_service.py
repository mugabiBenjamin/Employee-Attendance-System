"""Organization domain use-case services (users, roles, departments, hierarchy, contacts, logs)."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.dto.organization import (
    _UNSET,
    AssignUserDepartmentCommand,
    AssignUserRoleCommand,
    CreateDepartmentCommand,
    CreateEmergencyContactCommand,
    CreateHierarchyCommand,
    CreateRoleCommand,
    CreateUserCommand,
    DepartmentDTO,
    EmergencyContactDTO,
    HierarchyDTO,
    RoleDTO,
    SystemLogActionSummaryDTO,
    SystemLogDTO,
    UpdateDepartmentCommand,
    UpdateEmergencyContactCommand,
    UpdateHierarchyCommand,
    UpdateOwnProfileCommand,
    UpdateRoleCommand,
    UpdateUserCommand,
    UpdateUserDepartmentCommand,
    UserDepartmentDTO,
    UserDTO,
    UserPermissionsDTO,
    UserRoleDTO,
)
from app.application.services._cache_helpers import (
    DEFAULT_READ_CACHE_TTL_SECONDS,
    invalidate_cache_prefix,
    read_cached_json,
    write_cached_dtos,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import (
    Department,
    EmergencyContact,
    EmployeeHierarchy,
    Role,
    SystemLog,
    User,
    UserDepartment,
    UserRole,
)
from app.domain.enums import Permission, RoleName, SystemAction
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.domain.policies import (
    AccessScope,
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import (
    CachePort,
    ClockPort,
    OrganizationUnitOfWork,
    PasswordHasherPort,
)
from app.domain.value_objects import AuditContext, PhoneNumber

MAX_EMERGENCY_CONTACTS = 3


# ======================================================================
# 1. Users
# ======================================================================


class UserService:
    """Tenant-scoped employee directory and profile management use cases."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        password_hasher: PasswordHasherPort,
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._hasher = password_hasher
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()

    async def create_user(
        self,
        actor: ActorContext,
        command: CreateUserCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.USER,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        today = self._clock.today()
        hire_date = command.hire_date or today
        if hire_date > today:
            raise ValidationError("hire_date cannot be in the future", field="hire_date")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)

            existing = await uow.users.get_by_email(actor.tenant_id, command.email)
            if existing is not None and existing.is_active:
                raise ConflictError(f"Email {command.email!r} is already registered")

            if command.department_id is not None:
                dept = await uow.departments.get_by_id(actor.tenant_id, command.department_id)
                if dept is None or not dept.is_active:
                    raise NotFoundError(resource="Department", identifier=command.department_id)

            if command.supervisor_id is not None:
                sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                if sup is None or not sup.is_active:
                    raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)

            user = await uow.users.create(
                User(
                    tenant_id=actor.tenant_id,
                    email=command.email,
                    password_hash=self._hasher.hash(command.password),
                    first_name=command.first_name,
                    last_name=command.last_name,
                    hire_date=hire_date,
                    employee_type=command.employee_type,
                    phone=command.phone,
                    job_title=command.job_title,
                    salary=command.salary,
                    supervisor_id=command.supervisor_id,
                    department_id=command.department_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert user.user_id is not None

            # Keep UserDepartments synced with User.department_id
            if command.department_id is not None:
                await uow.user_departments.create(
                    UserDepartment(
                        tenant_id=actor.tenant_id,
                        user_id=user.user_id,
                        department_id=command.department_id,
                        assigned_by=actor.user_id,
                        assigned_at=now,
                        is_primary=True,
                        updated_at=now,
                    )
                )

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_USER,
                table_affected="users",
                record_id=user.user_id,
                new_values={
                    "email": user.email,
                    "employee_type": user.employee_type.value,
                    "department_id": user.department_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(user)

    async def get_user(self, actor: ActorContext, user_id: int) -> UserDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.USER,
            target_user_id=user_id,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=user_id)
            return self._to_dto(user)

    async def get_own_profile(self, actor: ActorContext) -> UserDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.PROFILE,
            target_user_id=actor.user_id,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, actor.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=actor.user_id)
            return self._to_dto(user)

    async def list_users(
        self,
        actor: ActorContext,
        *,
        limit: int = 50,
        offset: int = 0,
        department_id: int | None = None,
    ) -> list[UserDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.USER)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list users")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                users = await uow.users.list_active(
                    actor.tenant_id,
                    limit=limit,
                    offset=offset,
                    department_id=department_id,
                )
            else:
                # TEAM scope: direct subordinates
                allowed_ids = actor.subordinate_ids | {actor.user_id}
                all_active = await uow.users.list_active(
                    actor.tenant_id,
                    limit=500,
                    offset=0,
                    department_id=department_id,
                )
                filtered = [u for u in all_active if u.user_id in allowed_ids]
                users = filtered[offset : offset + limit]
            return [self._to_dto(u) for u in users]

    async def update_user(
        self,
        actor: ActorContext,
        user_id: int,
        command: UpdateUserCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserDTO:
        # HR/Admin broad update only (employees must use update_own_profile allow-list)
        self._policy.require_permissions(
            actor,
            (Permission.UPDATE_USER, Permission.MANAGE_EMPLOYEES, Permission.MANAGE_USERS),
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=user_id)

            old_snapshot = {
                "first_name": user.first_name,
                "last_name": user.last_name,
                "phone": user.phone,
                "job_title": user.job_title,
                "employee_type": user.employee_type.value,
                "department_id": user.department_id,
                "supervisor_id": user.supervisor_id,
            }

            if command.first_name is not None:
                user.first_name = command.first_name.strip()
            if command.last_name is not None:
                user.last_name = command.last_name.strip()
            if command.phone is not _UNSET:
                user.phone = command.phone
            if command.job_title is not _UNSET:
                user.job_title = command.job_title
            if command.employee_type is not None:
                user.employee_type = command.employee_type
            if command.salary is not _UNSET:
                user.salary = command.salary
            if command.supervisor_id is not _UNSET:
                if command.supervisor_id == user_id:
                    raise ValidationError("User cannot supervise themselves", field="supervisor_id")
                if command.supervisor_id is not None:
                    sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                    if sup is None or not sup.is_active:
                        raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)
                user.supervisor_id = command.supervisor_id

            if command.department_id is not _UNSET and command.department_id != user.department_id:
                if command.department_id is not None:
                    dept = await uow.departments.get_by_id(actor.tenant_id, command.department_id)
                    if dept is None or not dept.is_active:
                        raise NotFoundError(resource="Department", identifier=command.department_id)
                    await self._sync_primary_department(
                        uow,
                        actor=actor,
                        user_id=user_id,
                        department_id=command.department_id,
                        now=now,
                    )
                user.department_id = command.department_id

            user.updated_at = now
            saved = await uow.users.update(user)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_USER,
                table_affected="users",
                record_id=user_id,
                old_values=old_snapshot,
                new_values={
                    "first_name": saved.first_name,
                    "last_name": saved.last_name,
                    "phone": saved.phone,
                    "job_title": saved.job_title,
                    "department_id": saved.department_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def update_own_profile(
        self,
        actor: ActorContext,
        command: UpdateOwnProfileCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.PROFILE,
            target_user_id=actor.user_id,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, actor.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=actor.user_id)

            old_snapshot = {
                "first_name": user.first_name,
                "last_name": user.last_name,
                "phone": user.phone,
                "job_title": user.job_title,
            }
            if command.first_name is not None:
                user.first_name = command.first_name.strip()
            if command.last_name is not None:
                user.last_name = command.last_name.strip()
            if command.phone is not _UNSET:
                user.phone = command.phone
            if command.job_title is not _UNSET:
                user.job_title = command.job_title
            user.updated_at = now
            saved = await uow.users.update(user)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.PROFILE_UPDATE,
                table_affected="users",
                record_id=actor.user_id,
                old_values=old_snapshot,
                new_values={
                    "first_name": saved.first_name,
                    "last_name": saved.last_name,
                    "phone": saved.phone,
                    "job_title": saved.job_title,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def delete_user(
        self,
        actor: ActorContext,
        user_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.USER,
            target_user_id=user_id,
            target_tenant_id=actor.tenant_id,
        )
        if user_id == actor.user_id:
            raise BusinessRuleViolationError("Users cannot delete their own account")

        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=user_id)

            direct_reports = await uow.users.list_by_supervisor(actor.tenant_id, user_id)
            hierarchy_subs = await uow.employee_hierarchy.list_subordinates(
                actor.tenant_id, user_id
            )
            if direct_reports or hierarchy_subs:
                raise BusinessRuleViolationError(
                    "Cannot delete a user who still has active subordinates; reassign them first"
                )

            user.soft_delete(now)
            await uow.users.update(user)
            await uow.refresh_tokens.revoke_all_for_user(actor.tenant_id, user_id, now)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_USER,
                table_affected="users",
                record_id=user_id,
                old_values={"email": user.email, "is_active": True},
                new_values={"is_active": False},
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    async def _sync_primary_department(
        uow: OrganizationUnitOfWork,
        *,
        actor: ActorContext,
        user_id: int,
        department_id: int,
        now: datetime,
    ) -> None:
        memberships = await uow.user_departments.list_for_user(actor.tenant_id, user_id)
        await uow.user_departments.clear_primary_for_user(actor.tenant_id, user_id)
        await uow.flush()

        existing = next(
            (m for m in memberships if m.department_id == department_id and m.is_active),
            None,
        )
        if existing is not None:
            existing.is_primary = True
            existing.updated_at = now
            await uow.user_departments.update(existing)
        else:
            await uow.user_departments.create(
                UserDepartment(
                    tenant_id=actor.tenant_id,
                    user_id=user_id,
                    department_id=department_id,
                    assigned_by=actor.user_id,
                    assigned_at=now,
                    is_primary=True,
                    updated_at=now,
                )
            )

    @staticmethod
    def _to_dto(u: User) -> UserDTO:
        assert u.user_id is not None
        return UserDTO(
            user_id=u.user_id,
            tenant_id=u.tenant_id,
            employee_id=u.employee_id,
            email=u.email,
            first_name=u.first_name,
            last_name=u.last_name,
            full_name=u.full_name,
            hire_date=u.hire_date,
            employee_type=u.employee_type,
            phone=u.phone,
            job_title=u.job_title,
            salary=u.salary,
            supervisor_id=u.supervisor_id,
            department_id=u.department_id,
            is_active=u.is_active,
            last_login=u.last_login,
            created_at=u.created_at,
            updated_at=u.updated_at,
        )


# ======================================================================
# 2. Roles & User Roles
# ======================================================================


class RoleService:
    """Tenant RBAC role CRUD and user-role assignment management."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        cache: CachePort | None = None,
        cache_ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._cache = cache
        self._cache_ttl = cache_ttl_seconds

    async def create_role(
        self,
        actor: ActorContext,
        command: CreateRoleCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> RoleDTO:
        self._policy.authorize(
            actor, PolicyAction.CREATE, PolicyResource.ROLE, target_tenant_id=actor.tenant_id
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            existing = await uow.roles.get_by_name(actor.tenant_id, command.role_name)
            if existing is not None and existing.is_active:
                raise ConflictError(f"Role {command.role_name.value!r} already exists")

            role = await uow.roles.create(
                Role(
                    tenant_id=actor.tenant_id,
                    role_name=command.role_name,
                    description=command.description,
                    permissions=dict(command.permissions),
                    created_at=now,
                    updated_at=now,
                )
            )
            assert role.role_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_ROLE,
                table_affected="roles",
                record_id=role.role_id,
                new_values={"role_name": role.role_name.value},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:roles:")
            return self._to_role_dto(role)

    async def get_role(self, actor: ActorContext, role_id: int) -> RoleDTO:
        self._policy.authorize(
            actor, PolicyAction.READ, PolicyResource.ROLE, target_tenant_id=actor.tenant_id
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            role = await uow.roles.get_by_id(actor.tenant_id, role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=role_id)
            return self._to_role_dto(role)

    async def list_roles(self, actor: ActorContext) -> list[RoleDTO]:
        self._policy.authorize(
            actor, PolicyAction.LIST, PolicyResource.ROLE, target_tenant_id=actor.tenant_id
        )
        cache_key = f"t:{actor.tenant_id}:roles:list"
        cached = await read_cached_json(self._cache, cache_key)
        if cached is not None:
            return [self._role_dto_from_dict(item) for item in cached]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            roles = await uow.roles.list_active(actor.tenant_id)
            result = [self._to_role_dto(r) for r in roles]
        await write_cached_dtos(self._cache, cache_key, result, ttl_seconds=self._cache_ttl)
        return result

    async def update_role(
        self,
        actor: ActorContext,
        role_id: int,
        command: UpdateRoleCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> RoleDTO:
        self._policy.authorize(
            actor, PolicyAction.UPDATE, PolicyResource.ROLE, target_tenant_id=actor.tenant_id
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            role = await uow.roles.get_by_id(actor.tenant_id, role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=role_id)

            old_perms = dict(role.permissions)
            if command.description is not _UNSET:
                role.description = command.description
            if command.permissions is not None:
                role.permissions = dict(command.permissions)
            role.updated_at = now
            saved = await uow.roles.update(role)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_ROLE,
                table_affected="roles",
                record_id=role_id,
                old_values={"permissions_count": len(old_perms)},
                new_values={"permissions_count": len(saved.permissions)},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:roles:")
            return self._to_role_dto(saved)

    async def delete_role(
        self,
        actor: ActorContext,
        role_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor, PolicyAction.DELETE, PolicyResource.ROLE, target_tenant_id=actor.tenant_id
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            role = await uow.roles.get_by_id(actor.tenant_id, role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=role_id)

            active_assignments = [
                a
                for a in await uow.user_roles.list_for_role(actor.tenant_id, role_id)
                if a.is_active
            ]
            if active_assignments:
                raise BusinessRuleViolationError(
                    "Cannot delete role with active user assignments; revoke them first"
                )

            role.is_active = False
            role.deleted_at = now
            role.updated_at = now
            await uow.roles.update(role)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_ROLE,
                table_affected="roles",
                record_id=role_id,
                old_values={"role_name": role.role_name.value},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:roles:")

    async def assign_user_role(
        self,
        actor: ActorContext,
        command: AssignUserRoleCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserRoleDTO:
        self._policy.authorize(
            actor,
            PolicyAction.ASSIGN,
            PolicyResource.USER_ROLE,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, command.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=command.user_id)
            role = await uow.roles.get_by_id(actor.tenant_id, command.role_id)
            if role is None or not role.is_active:
                raise NotFoundError(resource="Role", identifier=command.role_id)

            existing = await uow.user_roles.list_for_user(actor.tenant_id, command.user_id)
            if any(a.role_id == command.role_id and a.is_active for a in existing):
                raise ConflictError("User already holds this role")

            assignment = await uow.user_roles.create(
                UserRole(
                    tenant_id=actor.tenant_id,
                    user_id=command.user_id,
                    role_id=command.role_id,
                    assigned_by=actor.user_id,
                    assigned_at=now,
                    updated_at=now,
                )
            )
            assert assignment.user_role_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.ASSIGN_ROLE,
                table_affected="user_roles",
                record_id=assignment.user_role_id,
                new_values={"user_id": command.user_id, "role_id": command.role_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_user_role_dto(assignment)

    async def list_user_roles(self, actor: ActorContext, user_id: int) -> list[UserRoleDTO]:
        if user_id != actor.user_id:
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.USER_ROLE,
                target_user_id=user_id,
                target_tenant_id=actor.tenant_id,
            )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.user_roles.list_for_user(actor.tenant_id, user_id)
            return [self._to_user_role_dto(r) for r in rows if r.is_active]

    async def get_user_permissions(
        self,
        actor: ActorContext,
        user_id: int,
    ) -> UserPermissionsDTO:
        """Compute effective roles and permissions for ``user_id`` without recursion."""
        if user_id != actor.user_id:
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.USER_ROLE,
                target_user_id=user_id,
                target_tenant_id=actor.tenant_id,
            )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=user_id)

            assignments = await uow.user_roles.list_for_user(actor.tenant_id, user_id)
            active_role_ids = {a.role_id for a in assignments if a.is_active}
            active_roles = await uow.roles.list_active(actor.tenant_id)

            role_names: list[RoleName] = []
            perms: set[Permission] = set()
            for role in active_roles:
                if role.role_id in active_role_ids and role.is_active:
                    role_names.append(role.role_name)
                    perms.update(role.enabled_permissions())

            role_names.sort(key=lambda r: r.value)
            sorted_perms = tuple(sorted(perms, key=lambda p: p.value))
            return UserPermissionsDTO(
                user_id=user_id,
                tenant_id=actor.tenant_id,
                roles=tuple(role_names),
                permissions=sorted_perms,
            )

    async def revoke_user_role(
        self,
        actor: ActorContext,
        user_role_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.REVOKE,
            PolicyResource.USER_ROLE,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            assignment = await uow.user_roles.get_by_id(actor.tenant_id, user_role_id)
            if assignment is None or not assignment.is_active:
                raise NotFoundError(resource="UserRole", identifier=user_role_id)

            user_assignments = [
                a
                for a in await uow.user_roles.list_for_user(actor.tenant_id, assignment.user_id)
                if a.is_active
            ]
            if len(user_assignments) <= 1:
                raise BusinessRuleViolationError(
                    "Cannot revoke a user's last remaining active role"
                )

            assignment.is_active = False
            assignment.deleted_at = now
            assignment.updated_at = now
            await uow.user_roles.update(assignment)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.REVOKE_ROLE,
                table_affected="user_roles",
                record_id=user_role_id,
                old_values={"user_id": assignment.user_id, "role_id": assignment.role_id},
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _role_dto_from_dict(raw: dict[str, Any]) -> RoleDTO:
        return RoleDTO(
            role_id=int(raw["role_id"]),
            tenant_id=UUID(raw["tenant_id"]),
            role_name=RoleName(raw["role_name"]),
            description=raw["description"],
            permissions=dict(raw["permissions"]),
            is_active=bool(raw["is_active"]),
            created_at=datetime.fromisoformat(raw["created_at"]) if raw["created_at"] else None,
            updated_at=datetime.fromisoformat(raw["updated_at"]) if raw["updated_at"] else None,
        )

    @staticmethod
    def _to_role_dto(r: Role) -> RoleDTO:
        assert r.role_id is not None
        return RoleDTO(
            role_id=r.role_id,
            tenant_id=r.tenant_id,
            role_name=r.role_name,
            description=r.description,
            permissions=dict(r.permissions),
            is_active=r.is_active,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_user_role_dto(ur: UserRole) -> UserRoleDTO:
        assert ur.user_role_id is not None
        return UserRoleDTO(
            user_role_id=ur.user_role_id,
            tenant_id=ur.tenant_id,
            user_id=ur.user_id,
            role_id=ur.role_id,
            assigned_by=ur.assigned_by,
            assigned_at=ur.assigned_at,
            is_active=ur.is_active,
        )


# ======================================================================
# 3. Departments & User Departments (with primary sync to users.department_id)
# ======================================================================


class DepartmentService:
    """Department CRUD and authoritative UserDepartment membership management."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        cache: CachePort | None = None,
        cache_ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._cache = cache
        self._cache_ttl = cache_ttl_seconds

    async def create_department(
        self,
        actor: ActorContext,
        command: CreateDepartmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> DepartmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            existing = await uow.departments.get_by_name(actor.tenant_id, command.department_name)
            if existing is not None and existing.is_active:
                raise ConflictError(f"Department {command.department_name!r} already exists")

            if command.supervisor_id is not None:
                sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                if sup is None or not sup.is_active:
                    raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)

            dept = await uow.departments.create(
                Department(
                    tenant_id=actor.tenant_id,
                    department_name=command.department_name,
                    description=command.description,
                    supervisor_id=command.supervisor_id,
                    budget=command.budget,
                    location=command.location,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert dept.department_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_DEPARTMENT,
                table_affected="departments",
                record_id=dept.department_id,
                new_values={"department_name": dept.department_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:departments:")
            return self._to_dept_dto(dept)

    async def get_department(self, actor: ActorContext, department_id: int) -> DepartmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            dept = await uow.departments.get_by_id(actor.tenant_id, department_id)
            if dept is None or not dept.is_active:
                raise NotFoundError(resource="Department", identifier=department_id)
            return self._to_dept_dto(dept)

    async def list_departments(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DepartmentDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.LIST,
            PolicyResource.DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        cache_key = f"t:{actor.tenant_id}:departments:list:{limit}:{offset}"
        cached = await read_cached_json(self._cache, cache_key)
        if cached is not None:
            return [self._dept_dto_from_dict(item) for item in cached]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            depts = await uow.departments.list_active(actor.tenant_id, limit=limit, offset=offset)
            result = [self._to_dept_dto(d) for d in depts]
        await write_cached_dtos(self._cache, cache_key, result, ttl_seconds=self._cache_ttl)
        return result

    async def update_department(
        self,
        actor: ActorContext,
        department_id: int,
        command: UpdateDepartmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> DepartmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            dept = await uow.departments.get_by_id(actor.tenant_id, department_id)
            if dept is None or not dept.is_active:
                raise NotFoundError(resource="Department", identifier=department_id)

            old_name = dept.department_name
            if (
                command.department_name is not None
                and command.department_name != dept.department_name
            ):
                dup = await uow.departments.get_by_name(actor.tenant_id, command.department_name)
                if dup is not None and dup.is_active:
                    raise ConflictError(f"Department {command.department_name!r} already exists")
                dept.department_name = command.department_name
            if command.description is not _UNSET:
                dept.description = command.description
            if command.supervisor_id is not _UNSET:
                if command.supervisor_id is not None:
                    sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                    if sup is None or not sup.is_active:
                        raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)
                dept.supervisor_id = command.supervisor_id
            if command.budget is not _UNSET:
                dept.budget = command.budget
            if command.location is not _UNSET:
                dept.location = command.location

            dept.updated_at = now
            saved = await uow.departments.update(dept)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_DEPARTMENT,
                table_affected="departments",
                record_id=department_id,
                old_values={"department_name": old_name},
                new_values={"department_name": saved.department_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:departments:")
            return self._to_dept_dto(saved)

    async def delete_department(
        self,
        actor: ActorContext,
        department_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            dept = await uow.departments.get_by_id(actor.tenant_id, department_id)
            if dept is None or not dept.is_active:
                raise NotFoundError(resource="Department", identifier=department_id)

            active_members = [
                m
                for m in await uow.user_departments.list_for_department(
                    actor.tenant_id, department_id
                )
                if m.is_active
            ]
            if active_members:
                raise BusinessRuleViolationError(
                    "Cannot delete department with active member assignments"
                )

            dept.is_active = False
            dept.deleted_at = now
            dept.updated_at = now
            await uow.departments.update(dept)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_DEPARTMENT,
                table_affected="departments",
                record_id=department_id,
                old_values={"department_name": dept.department_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:departments:")

    async def assign_user_department(
        self,
        actor: ActorContext,
        command: AssignUserDepartmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserDepartmentDTO:
        """Assign user to a department; syncs ``users.department_id`` when ``is_primary=True``."""
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.USER_DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, command.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=command.user_id)
            dept = await uow.departments.get_by_id(actor.tenant_id, command.department_id)
            if dept is None or not dept.is_active:
                raise NotFoundError(resource="Department", identifier=command.department_id)

            existing = await uow.user_departments.list_for_user(actor.tenant_id, command.user_id)
            if any(m.department_id == command.department_id and m.is_active for m in existing):
                raise ConflictError("User is already assigned to this department")

            if command.is_primary:
                await uow.user_departments.clear_primary_for_user(actor.tenant_id, command.user_id)
                await uow.flush()

            membership = await uow.user_departments.create(
                UserDepartment(
                    tenant_id=actor.tenant_id,
                    user_id=command.user_id,
                    department_id=command.department_id,
                    assigned_by=actor.user_id,
                    assigned_at=now,
                    is_primary=command.is_primary,
                    updated_at=now,
                )
            )
            assert membership.user_department_id is not None

            if command.is_primary:
                user.department_id = command.department_id
                user.updated_at = now
                await uow.users.update(user)

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_USER_DEPARTMENT,
                table_affected="user_departments",
                record_id=membership.user_department_id,
                new_values={
                    "user_id": command.user_id,
                    "department_id": command.department_id,
                    "is_primary": command.is_primary,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_user_dept_dto(membership)

    async def list_user_departments(
        self,
        actor: ActorContext,
        user_id: int,
    ) -> list[UserDepartmentDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.USER_DEPARTMENT,
            target_user_id=user_id,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.user_departments.list_for_user(actor.tenant_id, user_id)
            return [self._to_user_dept_dto(r) for r in rows if r.is_active]

    async def update_user_department(
        self,
        actor: ActorContext,
        user_department_id: int,
        command: UpdateUserDepartmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> UserDepartmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.USER_DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            membership = await uow.user_departments.get_by_id(actor.tenant_id, user_department_id)
            if membership is None or not membership.is_active:
                raise NotFoundError(resource="UserDepartment", identifier=user_department_id)

            if command.is_primary and not membership.is_primary:
                await uow.user_departments.clear_primary_for_user(
                    actor.tenant_id, membership.user_id
                )
                await uow.flush()
                membership.is_primary = True
                user = await uow.users.get_by_id(actor.tenant_id, membership.user_id)
                if user is not None:
                    user.department_id = membership.department_id
                    user.updated_at = now
                    await uow.users.update(user)
            elif not command.is_primary and membership.is_primary:
                raise BusinessRuleViolationError(
                    "Cannot unset a user's sole primary department; "
                    "promote another department instead"
                )

            membership.updated_at = now
            saved = await uow.user_departments.update(membership)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_USER_DEPARTMENT,
                table_affected="user_departments",
                record_id=user_department_id,
                new_values={"is_primary": saved.is_primary},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_user_dept_dto(saved)

    async def delete_user_department(
        self,
        actor: ActorContext,
        user_department_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.USER_DEPARTMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            membership = await uow.user_departments.get_by_id(actor.tenant_id, user_department_id)
            if membership is None or not membership.is_active:
                raise NotFoundError(resource="UserDepartment", identifier=user_department_id)

            if membership.is_primary:
                raise BusinessRuleViolationError(
                    "Cannot delete a user's primary department; "
                    "assign another primary department first"
                )

            membership.is_active = False
            membership.deleted_at = now
            membership.updated_at = now
            await uow.user_departments.update(membership)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_USER_DEPARTMENT,
                table_affected="user_departments",
                record_id=user_department_id,
                old_values={
                    "user_id": membership.user_id,
                    "department_id": membership.department_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _dept_dto_from_dict(raw: dict[str, Any]) -> DepartmentDTO:
        return DepartmentDTO(
            department_id=int(raw["department_id"]),
            tenant_id=UUID(raw["tenant_id"]),
            department_name=str(raw["department_name"]),
            description=raw["description"],
            supervisor_id=raw["supervisor_id"],
            budget=Decimal(raw["budget"]) if raw["budget"] is not None else None,
            location=raw["location"],
            is_active=bool(raw["is_active"]),
            created_at=datetime.fromisoformat(raw["created_at"]) if raw["created_at"] else None,
            updated_at=datetime.fromisoformat(raw["updated_at"]) if raw["updated_at"] else None,
        )

    @staticmethod
    def _to_dept_dto(d: Department) -> DepartmentDTO:
        assert d.department_id is not None
        return DepartmentDTO(
            department_id=d.department_id,
            tenant_id=d.tenant_id,
            department_name=d.department_name,
            description=d.description,
            supervisor_id=d.supervisor_id,
            budget=d.budget,
            location=d.location,
            is_active=d.is_active,
            created_at=d.created_at,
            updated_at=d.updated_at,
        )

    @staticmethod
    def _to_user_dept_dto(ud: UserDepartment) -> UserDepartmentDTO:
        assert ud.user_department_id is not None
        return UserDepartmentDTO(
            user_department_id=ud.user_department_id,
            tenant_id=ud.tenant_id,
            user_id=ud.user_id,
            department_id=ud.department_id,
            assigned_by=ud.assigned_by,
            assigned_at=ud.assigned_at,
            is_primary=ud.is_primary,
            is_active=ud.is_active,
        )


# ======================================================================
# 4. Employee Hierarchy (with ancestor cycle detection)
# ======================================================================


class HierarchyService:
    """Employee reporting hierarchy management with ancestor-graph cycle detection."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()

    async def create_hierarchy(
        self,
        actor: ActorContext,
        command: CreateHierarchyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> HierarchyDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.HIERARCHY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        today = self._clock.today()
        effective_from = command.effective_from or today

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            emp = await uow.users.get_by_id(actor.tenant_id, command.employee_id)
            if emp is None or not emp.is_active:
                raise NotFoundError(resource="Employee", identifier=command.employee_id)
            sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
            if sup is None or not sup.is_active:
                raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)

            await self._assert_no_cycle(
                uow,
                tenant_id=actor.tenant_id,
                employee_id=command.employee_id,
                proposed_supervisor_id=command.supervisor_id,
            )

            entry = await uow.employee_hierarchy.create(
                EmployeeHierarchy(
                    tenant_id=actor.tenant_id,
                    employee_id=command.employee_id,
                    supervisor_id=command.supervisor_id,
                    level=command.level,
                    effective_from=effective_from,
                    effective_to=command.effective_to,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert entry.hierarchy_id is not None

            if command.level == 1:
                emp.supervisor_id = command.supervisor_id
                emp.updated_at = now
                await uow.users.update(emp)

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_HIERARCHY,
                table_affected="employee_hierarchy",
                record_id=entry.hierarchy_id,
                new_values={
                    "employee_id": entry.employee_id,
                    "supervisor_id": entry.supervisor_id,
                    "level": entry.level,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(entry)

    async def get_hierarchy(self, actor: ActorContext, hierarchy_id: int) -> HierarchyDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            entry = await uow.employee_hierarchy.get_by_id(actor.tenant_id, hierarchy_id)
            if entry is None or not entry.is_active:
                raise NotFoundError(resource="EmployeeHierarchy", identifier=hierarchy_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.HIERARCHY,
                target_user_id=entry.employee_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_dto(entry)

    async def list_hierarchy(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[HierarchyDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.HIERARCHY)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list employee hierarchy")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                rows = await uow.employee_hierarchy.list_active(
                    actor.tenant_id, limit=limit, offset=offset
                )
            elif scope == AccessScope.TEAM:
                own_sup = list(
                    await uow.employee_hierarchy.list_supervisors(actor.tenant_id, actor.user_id)
                )
                team_sub = list(
                    await uow.employee_hierarchy.list_subordinates(actor.tenant_id, actor.user_id)
                )
                seen: set[int] = set()
                merged: list[EmployeeHierarchy] = []
                for item in (*own_sup, *team_sub):
                    if item.hierarchy_id is not None and item.hierarchy_id not in seen:
                        seen.add(item.hierarchy_id)
                        merged.append(item)
                rows = merged[offset : offset + limit]
            else:
                own_rows = await uow.employee_hierarchy.list_supervisors(
                    actor.tenant_id, actor.user_id
                )
                rows = own_rows[offset : offset + limit]
            return [self._to_dto(r) for r in rows if r.is_active]

    async def update_hierarchy(
        self,
        actor: ActorContext,
        hierarchy_id: int,
        command: UpdateHierarchyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> HierarchyDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.HIERARCHY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            entry = await uow.employee_hierarchy.get_by_id(actor.tenant_id, hierarchy_id)
            if entry is None or not entry.is_active:
                raise NotFoundError(resource="EmployeeHierarchy", identifier=hierarchy_id)

            old_sup = entry.supervisor_id
            if command.supervisor_id is not None and command.supervisor_id != entry.supervisor_id:
                if command.supervisor_id == entry.employee_id:
                    raise ValidationError(
                        "An employee cannot report to themselves", field="supervisor_id"
                    )
                sup = await uow.users.get_by_id(actor.tenant_id, command.supervisor_id)
                if sup is None or not sup.is_active:
                    raise NotFoundError(resource="Supervisor", identifier=command.supervisor_id)
                await self._assert_no_cycle(
                    uow,
                    tenant_id=actor.tenant_id,
                    employee_id=entry.employee_id,
                    proposed_supervisor_id=command.supervisor_id,
                    ignore_hierarchy_id=hierarchy_id,
                )
                entry.supervisor_id = command.supervisor_id

            if command.level is not None:
                entry.level = command.level
            if command.effective_to is not _UNSET:
                if command.effective_to is not None and command.effective_to < entry.effective_from:
                    raise ValidationError(
                        "effective_to must be on or after effective_from",
                        field="effective_to",
                    )
                entry.effective_to = command.effective_to

            entry.updated_at = now
            saved = await uow.employee_hierarchy.update(entry)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_HIERARCHY,
                table_affected="employee_hierarchy",
                record_id=hierarchy_id,
                old_values={"supervisor_id": old_sup},
                new_values={"supervisor_id": saved.supervisor_id, "level": saved.level},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def delete_hierarchy(
        self,
        actor: ActorContext,
        hierarchy_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.HIERARCHY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            entry = await uow.employee_hierarchy.get_by_id(actor.tenant_id, hierarchy_id)
            if entry is None or not entry.is_active:
                raise NotFoundError(resource="EmployeeHierarchy", identifier=hierarchy_id)

            active_subs = [
                s
                for s in await uow.employee_hierarchy.list_subordinates(
                    actor.tenant_id, entry.employee_id
                )
                if s.is_active
            ]
            if active_subs:
                raise BusinessRuleViolationError(
                    "Cannot delete hierarchy node for an employee who supervises "
                    "active subordinates"
                )

            entry.is_active = False
            entry.deleted_at = now
            entry.updated_at = now
            await uow.employee_hierarchy.update(entry)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_HIERARCHY,
                table_affected="employee_hierarchy",
                record_id=hierarchy_id,
                old_values={
                    "employee_id": entry.employee_id,
                    "supervisor_id": entry.supervisor_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    async def _assert_no_cycle(
        uow: OrganizationUnitOfWork,
        *,
        tenant_id: object,
        employee_id: int,
        proposed_supervisor_id: int,
        ignore_hierarchy_id: int | None = None,
    ) -> None:
        """Walk ancestor reporting graph from ``proposed_supervisor_id`` to reject cycles."""
        from uuid import UUID

        assert isinstance(tenant_id, UUID)
        visited: set[int] = set()
        queue: deque[int] = deque([proposed_supervisor_id])

        while queue:
            current = queue.popleft()
            if current == employee_id:
                raise BusinessRuleViolationError(
                    "Cyclic reporting hierarchy detected: supervisor chain loops back to employee"
                )
            if current in visited:
                continue
            visited.add(current)

            supervisors = await uow.employee_hierarchy.list_supervisors(tenant_id, current)
            for rel in supervisors:
                if not rel.is_active:
                    continue
                if ignore_hierarchy_id is not None and rel.hierarchy_id == ignore_hierarchy_id:
                    continue
                if rel.supervisor_id not in visited:
                    queue.append(rel.supervisor_id)

    @staticmethod
    def _to_dto(h: EmployeeHierarchy) -> HierarchyDTO:
        assert h.hierarchy_id is not None
        return HierarchyDTO(
            hierarchy_id=h.hierarchy_id,
            tenant_id=h.tenant_id,
            employee_id=h.employee_id,
            supervisor_id=h.supervisor_id,
            level=h.level,
            effective_from=h.effective_from,
            effective_to=h.effective_to,
            is_active=h.is_active,
            created_at=h.created_at,
            updated_at=h.updated_at,
        )


# ======================================================================
# 5. Emergency Contacts (max 3 per user, no duplicate phones)
# ======================================================================


class EmergencyContactService:
    """Employee emergency contact management enforcing max-3 cap and phone uniqueness."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        max_contacts_per_user: int = MAX_EMERGENCY_CONTACTS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._max_contacts = max_contacts_per_user

    async def create_contact(
        self,
        actor: ActorContext,
        command: CreateEmergencyContactCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> EmergencyContactDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.EMERGENCY_CONTACT,
            target_user_id=command.user_id,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, command.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=command.user_id)

            existing_contacts = [
                c
                for c in await uow.emergency_contacts.list_for_user(
                    actor.tenant_id, command.user_id
                )
                if c.is_active
            ]
            if len(existing_contacts) >= self._max_contacts:
                raise BusinessRuleViolationError(
                    f"Maximum of {self._max_contacts} emergency contacts allowed per employee"
                )

            self._assert_unique_phones(
                existing_contacts,
                phone=command.phone,
                alternate_phone=command.alternate_phone,
            )

            contact = await uow.emergency_contacts.create(
                EmergencyContact(
                    tenant_id=actor.tenant_id,
                    user_id=command.user_id,
                    contact_name=command.contact_name,
                    relationship=command.relationship,
                    phone=command.phone,
                    alternate_phone=command.alternate_phone,
                    email=command.email,
                    address=command.address,
                    is_primary=command.is_primary,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert contact.contact_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_EMERGENCY_CONTACT,
                table_affected="employee_emergency_contacts",
                record_id=contact.contact_id,
                new_values={"user_id": contact.user_id, "contact_name": contact.contact_name},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(contact)

    async def get_contact(self, actor: ActorContext, contact_id: int) -> EmergencyContactDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            contact = await uow.emergency_contacts.get_by_id(actor.tenant_id, contact_id)
            if contact is None or not contact.is_active:
                raise NotFoundError(resource="EmergencyContact", identifier=contact_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.EMERGENCY_CONTACT,
                target_user_id=contact.user_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_dto(contact)

    async def list_contacts(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[EmergencyContactDTO]:
        scope = self._policy.resolve_scope(
            actor, PolicyAction.LIST, PolicyResource.EMERGENCY_CONTACT
        )
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list emergency contacts")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                rows = await uow.emergency_contacts.list_active(
                    actor.tenant_id, user_id=user_id, limit=limit, offset=offset
                )
            else:
                if user_id is not None and user_id != actor.user_id:
                    raise AuthorizationError(
                        "Cannot view emergency contacts belonging to another user"
                    )
                rows = await uow.emergency_contacts.list_for_user(actor.tenant_id, actor.user_id)
                rows = rows[offset : offset + limit]
            return [self._to_dto(c) for c in rows if c.is_active]

    async def update_contact(
        self,
        actor: ActorContext,
        contact_id: int,
        command: UpdateEmergencyContactCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> EmergencyContactDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            contact = await uow.emergency_contacts.get_by_id(actor.tenant_id, contact_id)
            if contact is None or not contact.is_active:
                raise NotFoundError(resource="EmergencyContact", identifier=contact_id)

            self._policy.authorize(
                actor,
                PolicyAction.UPDATE,
                PolicyResource.EMERGENCY_CONTACT,
                target_user_id=contact.user_id,
                target_tenant_id=actor.tenant_id,
            )

            new_phone = command.phone if command.phone is not None else contact.phone
            new_alt = (
                command.alternate_phone
                if command.alternate_phone is not _UNSET
                else contact.alternate_phone
            )
            if new_alt is not None and PhoneNumber(new_phone).e164 == PhoneNumber(new_alt).e164:
                raise ValidationError(
                    "alternate_phone cannot duplicate primary phone",
                    field="alternate_phone",
                )

            others = [
                c
                for c in await uow.emergency_contacts.list_for_user(
                    actor.tenant_id, contact.user_id
                )
                if c.is_active and c.contact_id != contact_id
            ]
            self._assert_unique_phones(others, phone=new_phone, alternate_phone=new_alt)

            if command.contact_name is not None:
                contact.contact_name = command.contact_name.strip()
            if command.relationship is not None:
                contact.relationship = command.relationship.strip()
            contact.phone = new_phone
            contact.alternate_phone = new_alt
            if command.email is not _UNSET:
                contact.email = command.email
            if command.address is not _UNSET:
                contact.address = command.address
            if command.is_primary is not None:
                contact.is_primary = command.is_primary
            contact.updated_at = now

            saved = await uow.emergency_contacts.update(contact)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_EMERGENCY_CONTACT,
                table_affected="employee_emergency_contacts",
                record_id=contact_id,
                new_values={"contact_name": saved.contact_name, "is_primary": saved.is_primary},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def delete_contact(
        self,
        actor: ActorContext,
        contact_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            contact = await uow.emergency_contacts.get_by_id(actor.tenant_id, contact_id)
            if contact is None or not contact.is_active:
                raise NotFoundError(resource="EmergencyContact", identifier=contact_id)

            self._policy.authorize(
                actor,
                PolicyAction.DELETE,
                PolicyResource.EMERGENCY_CONTACT,
                target_user_id=contact.user_id,
                target_tenant_id=actor.tenant_id,
            )

            contact.is_active = False
            contact.deleted_at = now
            contact.updated_at = now
            await uow.emergency_contacts.update(contact)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_EMERGENCY_CONTACT,
                table_affected="employee_emergency_contacts",
                record_id=contact_id,
                old_values={"contact_name": contact.contact_name},
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _assert_unique_phones(
        existing_contacts: list[EmergencyContact],
        *,
        phone: str,
        alternate_phone: str | None,
    ) -> None:
        existing_e164: set[str] = set()
        for c in existing_contacts:
            existing_e164.add(PhoneNumber(c.phone).e164)
            if c.alternate_phone is not None:
                existing_e164.add(PhoneNumber(c.alternate_phone).e164)

        candidate_primary = PhoneNumber(phone).e164
        if candidate_primary in existing_e164:
            raise ConflictError("Phone number is already used by another emergency contact")
        if alternate_phone is not None:
            candidate_alt = PhoneNumber(alternate_phone).e164
            if candidate_alt == candidate_primary:
                raise ValidationError(
                    "alternate_phone cannot duplicate primary phone",
                    field="alternate_phone",
                )
            if candidate_alt in existing_e164:
                raise ConflictError(
                    "Alternate phone number is already used by another emergency contact"
                )

    @staticmethod
    def _to_dto(c: EmergencyContact) -> EmergencyContactDTO:
        assert c.contact_id is not None
        return EmergencyContactDTO(
            contact_id=c.contact_id,
            tenant_id=c.tenant_id,
            user_id=c.user_id,
            contact_name=c.contact_name,
            relationship=c.relationship,
            phone=c.phone,
            alternate_phone=c.alternate_phone,
            email=c.email,
            address=c.address,
            is_primary=c.is_primary,
            is_active=c.is_active,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )


# ======================================================================
# 6. System Logs (Immutable Audit Query Service)
# ======================================================================


class SystemLogService:
    """Admin query & analytics service for immutable tenant audit logs."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], OrganizationUnitOfWork],
        policy: CentralAuthorizationPolicy | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._policy = policy or CentralAuthorizationPolicy()

    async def get_log(self, actor: ActorContext, log_id: int) -> SystemLogDTO:
        self._policy.authorize(
            actor, PolicyAction.READ, PolicyResource.SYSTEM_LOG, target_tenant_id=actor.tenant_id
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            entry = await uow.system_logs.get_by_id(actor.tenant_id, log_id)
            if entry is None:
                raise NotFoundError(resource="SystemLog", identifier=log_id)
            return self._to_dto(entry)

    async def list_logs(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        action: SystemAction | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SystemLogDTO]:
        self._policy.authorize(
            actor, PolicyAction.LIST, PolicyResource.SYSTEM_LOG, target_tenant_id=actor.tenant_id
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.system_logs.list_logs(
                actor.tenant_id,
                user_id=user_id,
                action=action,
                start_time=start_time,
                end_time=end_time,
                limit=limit,
                offset=offset,
            )
            return [self._to_dto(r) for r in rows]

    async def get_action_summary(
        self,
        actor: ActorContext,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> SystemLogActionSummaryDTO:
        self._policy.authorize(
            actor, PolicyAction.LIST, PolicyResource.SYSTEM_LOG, target_tenant_id=actor.tenant_id
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            raw_counts = await uow.system_logs.count_by_action(
                actor.tenant_id,
                start_time=start_time,
                end_time=end_time,
            )
            counts = {action.value: count for action, count in raw_counts.items()}
            return SystemLogActionSummaryDTO(counts=counts, total=sum(counts.values()))

    async def delete_log(self, actor: ActorContext, log_id: int) -> None:
        """Reject log deletion after authorization check to preserve audit immutability."""
        self._policy.authorize(
            actor, PolicyAction.DELETE, PolicyResource.SYSTEM_LOG, target_tenant_id=actor.tenant_id
        )
        _ = log_id
        raise BusinessRuleViolationError("System audit logs are immutable and cannot be deleted")

    @staticmethod
    def _to_dto(entry: SystemLog) -> SystemLogDTO:
        assert entry.log_id is not None
        return SystemLogDTO(
            log_id=entry.log_id,
            tenant_id=entry.tenant_id,
            user_id=entry.user_id,
            action=entry.action,
            table_affected=entry.table_affected,
            record_id=str(entry.record_id) if entry.record_id is not None else None,
            old_values=entry.old_values,
            new_values=entry.new_values,
            ip_address=entry.ip_address,
            user_agent=entry.user_agent,
            request_id=entry.request_id,
            timestamp=entry.timestamp,
        )
