"""Concrete async SQLAlchemy repositories for Phase 2 identity, hierarchy, and auth aggregates."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import (
    EmployeeHierarchy,
    PasswordResetToken,
    RefreshToken,
    Role,
    SystemLog,
    Tenant,
    User,
    UserRole,
    WebAuthnCredential,
)
from app.domain.enums import RoleName, SystemAction
from app.domain.exceptions import NotFoundError
from app.infrastructure.db.models import (
    EmployeeHierarchyModel,
    PasswordResetTokenModel,
    RefreshTokenModel,
    RoleModel,
    SystemLogModel,
    TenantModel,
    UserModel,
    UserRoleModel,
    WebAuthnCredentialModel,
)


def _to_tenant(row: TenantModel) -> Tenant:
    return Tenant(
        tenant_id=row.tenant_id,
        slug=row.slug,
        name=row.name,
        timezone=row.default_timezone,
        plan=row.plan,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_user(row: UserModel) -> User:
    return User(
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        employee_id=row.employee_id,
        email=row.email,
        password_hash=row.password_hash,
        first_name=row.first_name,
        last_name=row.last_name,
        hire_date=row.hire_date,
        employee_type=row.employee_type,
        phone=row.phone,
        job_title=row.job_title,
        salary=row.salary,
        supervisor_id=row.supervisor_id,
        department_id=row.department_id,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        last_login=row.last_login,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_role(row: RoleModel) -> Role:
    perms: dict[str, bool] = {str(k): bool(v) for k, v in (row.permissions or {}).items()}
    return Role(
        tenant_id=row.tenant_id,
        role_id=row.role_id,
        role_name=row.role_name,
        description=row.description,
        permissions=perms,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_user_role(row: UserRoleModel) -> UserRole:
    return UserRole(
        tenant_id=row.tenant_id,
        user_role_id=row.user_role_id,
        user_id=row.user_id,
        role_id=row.role_id,
        assigned_by=row.assigned_by,
        assigned_at=row.assigned_at,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        updated_at=row.updated_at,
    )


def _to_hierarchy(row: EmployeeHierarchyModel) -> EmployeeHierarchy:
    return EmployeeHierarchy(
        tenant_id=row.tenant_id,
        hierarchy_id=row.hierarchy_id,
        employee_id=row.employee_id,
        supervisor_id=row.supervisor_id,
        level=row.level,
        effective_from=row.effective_from,
        effective_to=row.effective_to,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_refresh_token(row: RefreshTokenModel) -> RefreshToken:
    return RefreshToken(
        tenant_id=row.tenant_id,
        token_id=row.token_id,
        user_id=row.user_id,
        family_id=row.family_id,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        replaced_by_token_id=row.replaced_by_token_id,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        user_agent=row.user_agent,
        created_at=row.created_at,
    )


def _to_password_reset_token(row: PasswordResetTokenModel) -> PasswordResetToken:
    return PasswordResetToken(
        tenant_id=row.tenant_id,
        reset_id=row.reset_token_id,
        user_id=row.user_id,
        token_hash=row.token_hash,
        expires_at=row.expires_at,
        used_at=row.used_at,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        created_at=row.created_at,
    )


def _to_webauthn_credential(row: WebAuthnCredentialModel) -> WebAuthnCredential:
    return WebAuthnCredential(
        tenant_id=row.tenant_id,
        credential_id=row.credential_pk,
        user_id=row.user_id,
        webauthn_credential_id=bytes(row.credential_id),
        public_key=bytes(row.public_key),
        sign_count=row.sign_count,
        transports=tuple(str(t) for t in (row.transports or [])),
        aaguid=row.aaguid,
        nickname=row.device_name,
        backed_up=row.backed_up,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_system_log(row: SystemLogModel) -> SystemLog:
    parsed_record_id: int | str | None = row.record_id
    if row.record_id is not None and row.record_id.isdigit():
        parsed_record_id = int(row.record_id)
    return SystemLog(
        tenant_id=row.tenant_id,
        log_id=row.log_id,
        user_id=row.user_id,
        action=row.action,
        table_affected=row.table_affected,
        record_id=parsed_record_id,
        old_values=row.old_values,
        new_values=row.new_values,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        user_agent=row.user_agent,
        request_id=row.request_id,
        timestamp=row.timestamp,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
    )


class SqlAlchemyTenantRepository:
    """Async SQLAlchemy implementation of ``TenantRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID) -> Tenant | None:
        stmt = select(TenantModel).where(
            TenantModel.tenant_id == tenant_id,
            TenantModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_tenant(row) if row is not None else None

    async def get_by_slug(self, slug: str) -> Tenant | None:
        stmt = select(TenantModel).where(
            TenantModel.slug == slug.strip().lower(),
            TenantModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_tenant(row) if row is not None else None

    async def create(self, tenant: Tenant) -> Tenant:
        model = TenantModel(
            tenant_id=tenant.tenant_id,
            slug=tenant.slug,
            name=tenant.name,
            default_timezone=tenant.timezone,
            plan=tenant.plan,
            is_active=tenant.is_active,
            deleted_at=tenant.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_tenant(model)

    async def update(self, tenant: Tenant) -> Tenant:
        model = await self._session.get(TenantModel, tenant.tenant_id)
        if model is None:
            raise NotFoundError(resource="Tenant", identifier=tenant.tenant_id)
        model.slug = tenant.slug
        model.name = tenant.name
        model.default_timezone = tenant.timezone
        model.plan = tenant.plan
        model.is_active = tenant.is_active
        model.deleted_at = tenant.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_tenant(model)


class SqlAlchemyUserRepository:
    """Async SQLAlchemy implementation of ``UserRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, user_id: int) -> User | None:
        stmt = select(UserModel).where(
            UserModel.tenant_id == tenant_id,
            UserModel.user_id == user_id,
            UserModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_user(row) if row is not None else None

    async def get_by_email(self, tenant_id: UUID, email: str) -> User | None:
        stmt = select(UserModel).where(
            UserModel.tenant_id == tenant_id,
            UserModel.email == email.strip().lower(),
            UserModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_user(row) if row is not None else None

    async def get_by_employee_id(self, tenant_id: UUID, employee_id: str) -> User | None:
        stmt = select(UserModel).where(
            UserModel.tenant_id == tenant_id,
            UserModel.employee_id == employee_id,
            UserModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_user(row) if row is not None else None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        department_id: int | None = None,
    ) -> Sequence[User]:
        stmt = select(UserModel).where(
            UserModel.tenant_id == tenant_id,
            UserModel.is_active.is_(True),
            UserModel.deleted_at.is_(None),
        )
        if department_id is not None:
            stmt = stmt.where(UserModel.department_id == department_id)
        stmt = stmt.order_by(UserModel.user_id.asc()).limit(limit).offset(offset)
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user(r) for r in rows]

    async def list_by_supervisor(self, tenant_id: UUID, supervisor_id: int) -> Sequence[User]:
        stmt = select(UserModel).where(
            UserModel.tenant_id == tenant_id,
            UserModel.supervisor_id == supervisor_id,
            UserModel.is_active.is_(True),
            UserModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user(r) for r in rows]

    async def create(self, user: User) -> User:
        kwargs: dict[str, Any] = {
            "tenant_id": user.tenant_id,
            "email": user.email,
            "password_hash": user.password_hash,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "hire_date": user.hire_date,
            "employee_type": user.employee_type,
            "phone": user.phone,
            "job_title": user.job_title,
            "salary": user.salary,
            "supervisor_id": user.supervisor_id,
            "department_id": user.department_id,
            "is_active": user.is_active,
            "deleted_at": user.deleted_at,
            "last_login": user.last_login,
        }
        if user.employee_id is not None:
            kwargs["employee_id"] = user.employee_id
        model = UserModel(**kwargs)
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user(model)

    async def update(self, user: User) -> User:
        if user.user_id is None:
            raise NotFoundError(resource="User", identifier=None)
        stmt = select(UserModel).where(
            UserModel.tenant_id == user.tenant_id,
            UserModel.user_id == user.user_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="User", identifier=user.user_id)
        model.email = user.email
        model.password_hash = user.password_hash
        model.first_name = user.first_name
        model.last_name = user.last_name
        model.phone = user.phone
        model.job_title = user.job_title
        model.hire_date = user.hire_date
        model.employee_type = user.employee_type
        model.salary = user.salary
        model.supervisor_id = user.supervisor_id
        model.department_id = user.department_id
        model.is_active = user.is_active
        model.deleted_at = user.deleted_at
        model.last_login = user.last_login
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user(model)


class SqlAlchemyRoleRepository:
    """Async SQLAlchemy implementation of ``RoleRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, role_id: int) -> Role | None:
        stmt = select(RoleModel).where(
            RoleModel.tenant_id == tenant_id,
            RoleModel.role_id == role_id,
            RoleModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_role(row) if row is not None else None

    async def get_by_name(self, tenant_id: UUID, role_name: RoleName) -> Role | None:
        stmt = select(RoleModel).where(
            RoleModel.tenant_id == tenant_id,
            RoleModel.role_name == role_name,
            RoleModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_role(row) if row is not None else None

    async def list_active(self, tenant_id: UUID) -> Sequence[Role]:
        stmt = (
            select(RoleModel)
            .where(
                RoleModel.tenant_id == tenant_id,
                RoleModel.is_active.is_(True),
                RoleModel.deleted_at.is_(None),
            )
            .order_by(RoleModel.role_id.asc())
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_role(r) for r in rows]

    async def create(self, role: Role) -> Role:
        model = RoleModel(
            tenant_id=role.tenant_id,
            role_name=role.role_name,
            description=role.description,
            permissions=dict(role.permissions),
            is_active=role.is_active,
            deleted_at=role.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_role(model)

    async def update(self, role: Role) -> Role:
        if role.role_id is None:
            raise NotFoundError(resource="Role", identifier=None)
        stmt = select(RoleModel).where(
            RoleModel.tenant_id == role.tenant_id,
            RoleModel.role_id == role.role_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="Role", identifier=role.role_id)
        model.role_name = role.role_name
        model.description = role.description
        model.permissions = dict(role.permissions)
        model.is_active = role.is_active
        model.deleted_at = role.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_role(model)


class SqlAlchemyUserRoleRepository:
    """Async SQLAlchemy implementation of ``UserRoleRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, user_role_id: int) -> UserRole | None:
        stmt = select(UserRoleModel).where(
            UserRoleModel.tenant_id == tenant_id,
            UserRoleModel.user_role_id == user_role_id,
            UserRoleModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_user_role(row) if row is not None else None

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserRole]:
        stmt = select(UserRoleModel).where(
            UserRoleModel.tenant_id == tenant_id,
            UserRoleModel.user_id == user_id,
            UserRoleModel.is_active.is_(True),
            UserRoleModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user_role(r) for r in rows]

    async def list_for_role(self, tenant_id: UUID, role_id: int) -> Sequence[UserRole]:
        stmt = select(UserRoleModel).where(
            UserRoleModel.tenant_id == tenant_id,
            UserRoleModel.role_id == role_id,
            UserRoleModel.is_active.is_(True),
            UserRoleModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_user_role(r) for r in rows]

    async def list_roles_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[Role]:
        """Helper returning all active ``Role`` aggregates assigned to ``user_id``."""
        stmt = (
            select(RoleModel)
            .join(UserRoleModel, UserRoleModel.role_id == RoleModel.role_id)
            .where(
                UserRoleModel.tenant_id == tenant_id,
                UserRoleModel.user_id == user_id,
                UserRoleModel.is_active.is_(True),
                UserRoleModel.deleted_at.is_(None),
                RoleModel.tenant_id == tenant_id,
                RoleModel.is_active.is_(True),
                RoleModel.deleted_at.is_(None),
            )
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_role(r) for r in rows]

    async def create(self, assignment: UserRole) -> UserRole:
        model = UserRoleModel(
            tenant_id=assignment.tenant_id,
            user_id=assignment.user_id,
            role_id=assignment.role_id,
            assigned_by=assignment.assigned_by,
            is_active=assignment.is_active,
            deleted_at=assignment.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user_role(model)

    async def update(self, assignment: UserRole) -> UserRole:
        if assignment.user_role_id is None:
            raise NotFoundError(resource="UserRole", identifier=None)
        stmt = select(UserRoleModel).where(
            UserRoleModel.tenant_id == assignment.tenant_id,
            UserRoleModel.user_role_id == assignment.user_role_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="UserRole", identifier=assignment.user_role_id)
        model.is_active = assignment.is_active
        model.deleted_at = assignment.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_user_role(model)


class SqlAlchemyEmployeeHierarchyRepository:
    """Async SQLAlchemy implementation of ``EmployeeHierarchyRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, hierarchy_id: int) -> EmployeeHierarchy | None:
        stmt = select(EmployeeHierarchyModel).where(
            EmployeeHierarchyModel.tenant_id == tenant_id,
            EmployeeHierarchyModel.hierarchy_id == hierarchy_id,
            EmployeeHierarchyModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_hierarchy(row) if row is not None else None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[EmployeeHierarchy]:
        stmt = (
            select(EmployeeHierarchyModel)
            .where(
                EmployeeHierarchyModel.tenant_id == tenant_id,
                EmployeeHierarchyModel.is_active.is_(True),
                EmployeeHierarchyModel.deleted_at.is_(None),
            )
            .order_by(EmployeeHierarchyModel.hierarchy_id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_hierarchy(r) for r in rows]

    async def list_supervisors(
        self, tenant_id: UUID, employee_id: int
    ) -> Sequence[EmployeeHierarchy]:
        stmt = select(EmployeeHierarchyModel).where(
            EmployeeHierarchyModel.tenant_id == tenant_id,
            EmployeeHierarchyModel.employee_id == employee_id,
            EmployeeHierarchyModel.is_active.is_(True),
            EmployeeHierarchyModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_hierarchy(r) for r in rows]

    async def list_subordinates(
        self, tenant_id: UUID, supervisor_id: int
    ) -> Sequence[EmployeeHierarchy]:
        stmt = select(EmployeeHierarchyModel).where(
            EmployeeHierarchyModel.tenant_id == tenant_id,
            EmployeeHierarchyModel.supervisor_id == supervisor_id,
            EmployeeHierarchyModel.is_active.is_(True),
            EmployeeHierarchyModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_hierarchy(r) for r in rows]

    async def get_subordinate_ids(self, tenant_id: UUID, supervisor_id: int) -> frozenset[int]:
        """Return effective subordinate user IDs from both ``employee_hierarchy`` and ``users``."""
        today = date.today()
        hier_stmt = select(EmployeeHierarchyModel.employee_id).where(
            EmployeeHierarchyModel.tenant_id == tenant_id,
            EmployeeHierarchyModel.supervisor_id == supervisor_id,
            EmployeeHierarchyModel.is_active.is_(True),
            EmployeeHierarchyModel.deleted_at.is_(None),
            EmployeeHierarchyModel.effective_from <= today,
            or_(
                EmployeeHierarchyModel.effective_to.is_(None),
                EmployeeHierarchyModel.effective_to >= today,
            ),
        )
        hier_ids = set((await self._session.execute(hier_stmt)).scalars().all())

        direct_stmt = select(UserModel.user_id).where(
            UserModel.tenant_id == tenant_id,
            UserModel.supervisor_id == supervisor_id,
            UserModel.is_active.is_(True),
            UserModel.deleted_at.is_(None),
        )
        direct_ids = set((await self._session.execute(direct_stmt)).scalars().all())
        return frozenset(hier_ids | direct_ids)

    async def create(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        model = EmployeeHierarchyModel(
            tenant_id=hierarchy.tenant_id,
            employee_id=hierarchy.employee_id,
            supervisor_id=hierarchy.supervisor_id,
            level=hierarchy.level,
            effective_from=hierarchy.effective_from,
            effective_to=hierarchy.effective_to,
            is_active=hierarchy.is_active,
            deleted_at=hierarchy.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_hierarchy(model)

    async def update(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        if hierarchy.hierarchy_id is None:
            raise NotFoundError(resource="EmployeeHierarchy", identifier=None)
        stmt = select(EmployeeHierarchyModel).where(
            EmployeeHierarchyModel.tenant_id == hierarchy.tenant_id,
            EmployeeHierarchyModel.hierarchy_id == hierarchy.hierarchy_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="EmployeeHierarchy", identifier=hierarchy.hierarchy_id)
        model.level = hierarchy.level
        model.effective_from = hierarchy.effective_from
        model.effective_to = hierarchy.effective_to
        model.is_active = hierarchy.is_active
        model.deleted_at = hierarchy.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_hierarchy(model)


class SqlAlchemyRefreshTokenRepository:
    """Async SQLAlchemy implementation of ``RefreshTokenRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_tenant_id(self, token_hash: str) -> UUID | None:
        """Resolve tenant_id for a hashed refresh token via RLS-safe SECURITY DEFINER function."""
        result = await self._session.execute(
            text("SELECT resolve_tenant_for_refresh_token(:token_hash)"),
            {"token_hash": token_hash},
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, UUID) else (UUID(str(value)) if value else None)

    async def _ensure_tenant_context_from_hash(self, token_hash: str) -> bool:
        """Bind RLS tenant context ONLY when no tenant context is active yet."""
        current = (
            await self._session.execute(
                text("SELECT NULLIF(current_setting('app.current_tenant_id', true), '')")
            )
        ).scalar_one_or_none()
        if current is not None:
            return True
        tenant_id = await self.resolve_tenant_id(token_hash)
        if tenant_id is None:
            return False
        await self._session.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
        return True

    async def get_by_token_hash(self, token_hash: str) -> RefreshToken | None:
        if not await self._ensure_tenant_context_from_hash(token_hash):
            return None
        stmt = select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash)
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_refresh_token(row) if row is not None else None

    async def create(self, token: RefreshToken) -> RefreshToken:
        model = RefreshTokenModel(
            token_id=token.token_id,
            tenant_id=token.tenant_id,
            user_id=token.user_id,
            token_hash=token.token_hash,
            family_id=token.family_id,
            expires_at=token.expires_at,
            revoked_at=token.revoked_at,
            replaced_by_token_id=token.replaced_by_token_id,
            user_agent=token.user_agent,
            ip_address=token.ip_address,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_refresh_token(model)

    async def revoke_token(
        self,
        tenant_id: UUID,
        token_id: UUID,
        revoked_at: datetime,
        *,
        replaced_by: UUID | None = None,
    ) -> None:
        values: dict[str, Any] = {"revoked_at": revoked_at}
        if replaced_by is not None:
            values["replaced_by_token_id"] = replaced_by
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.tenant_id == tenant_id,
                RefreshTokenModel.token_id == token_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(**values)
        )
        await self._session.execute(stmt)
        await self._session.flush()

    async def revoke_family(
        self, tenant_id: UUID, family_id: UUID, revoked_at: datetime
    ) -> int:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.tenant_id == tenant_id,
                RefreshTokenModel.family_id == family_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        return int(getattr(result, "rowcount", 0) or 0)

    async def revoke_all_for_user(
        self, tenant_id: UUID, user_id: int, revoked_at: datetime
    ) -> int:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.tenant_id == tenant_id,
                RefreshTokenModel.user_id == user_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        result = await self._session.execute(stmt)
        await self._session.flush()
        return int(getattr(result, "rowcount", 0) or 0)


class SqlAlchemyPasswordResetTokenRepository:
    """Async SQLAlchemy implementation of ``PasswordResetTokenRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_tenant_id(self, token_hash: str) -> UUID | None:
        """Resolve tenant_id for a hashed reset token via RLS-safe SECURITY DEFINER function."""
        result = await self._session.execute(
            text("SELECT resolve_tenant_for_password_reset(:token_hash)"),
            {"token_hash": token_hash},
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, UUID) else (UUID(str(value)) if value else None)

    async def get_by_token_hash(self, token_hash: str) -> PasswordResetToken | None:
        current = (
            await self._session.execute(
                text("SELECT NULLIF(current_setting('app.current_tenant_id', true), '')")
            )
        ).scalar_one_or_none()
        if current is None:
            tenant_id = await self.resolve_tenant_id(token_hash)
            if tenant_id is None:
                return None
            await self._session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        stmt = select(PasswordResetTokenModel).where(
            PasswordResetTokenModel.token_hash == token_hash
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_password_reset_token(row) if row is not None else None

    async def create(self, token: PasswordResetToken) -> PasswordResetToken:
        model = PasswordResetTokenModel(
            reset_token_id=token.reset_id,
            tenant_id=token.tenant_id,
            user_id=token.user_id,
            token_hash=token.token_hash,
            expires_at=token.expires_at,
            used_at=token.used_at,
            ip_address=token.ip_address,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_password_reset_token(model)

    async def mark_used(self, tenant_id: UUID, reset_id: UUID, used_at: datetime) -> None:
        stmt = (
            update(PasswordResetTokenModel)
            .where(
                PasswordResetTokenModel.tenant_id == tenant_id,
                PasswordResetTokenModel.reset_token_id == reset_id,
                PasswordResetTokenModel.used_at.is_(None),
            )
            .values(used_at=used_at)
        )
        await self._session.execute(stmt)
        await self._session.flush()


class SqlAlchemyWebAuthnCredentialRepository:
    """Async SQLAlchemy implementation of ``WebAuthnCredentialRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def resolve_tenant_id(self, webauthn_credential_id: bytes) -> UUID | None:
        """Resolve tenant_id for a WebAuthn credential_id via SECURITY DEFINER function."""
        result = await self._session.execute(
            text("SELECT resolve_tenant_for_webauthn_credential(:cred_id)"),
            {"cred_id": webauthn_credential_id},
        )
        value = result.scalar_one_or_none()
        return value if isinstance(value, UUID) else (UUID(str(value)) if value else None)

    async def get_by_id(
        self, tenant_id: UUID, credential_id: UUID
    ) -> WebAuthnCredential | None:
        stmt = select(WebAuthnCredentialModel).where(
            WebAuthnCredentialModel.tenant_id == tenant_id,
            WebAuthnCredentialModel.credential_pk == credential_id,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_webauthn_credential(row) if row is not None else None

    async def get_by_webauthn_id(
        self, webauthn_credential_id: bytes
    ) -> WebAuthnCredential | None:
        current = (
            await self._session.execute(
                text("SELECT NULLIF(current_setting('app.current_tenant_id', true), '')")
            )
        ).scalar_one_or_none()
        if current is None:
            tenant_id = await self.resolve_tenant_id(webauthn_credential_id)
            if tenant_id is None:
                return None
            await self._session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        stmt = select(WebAuthnCredentialModel).where(
            WebAuthnCredentialModel.credential_id == webauthn_credential_id,
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_webauthn_credential(row) if row is not None else None

    async def list_active_for_user(
        self, tenant_id: UUID, user_id: int
    ) -> Sequence[WebAuthnCredential]:
        stmt = select(WebAuthnCredentialModel).where(
            WebAuthnCredentialModel.tenant_id == tenant_id,
            WebAuthnCredentialModel.user_id == user_id,
            WebAuthnCredentialModel.is_active.is_(True),
            WebAuthnCredentialModel.revoked_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_webauthn_credential(r) for r in rows]

    async def create(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        model = WebAuthnCredentialModel(
            credential_pk=credential.credential_id,
            tenant_id=credential.tenant_id,
            user_id=credential.user_id,
            credential_id=credential.webauthn_credential_id,
            public_key=credential.public_key,
            sign_count=credential.sign_count,
            aaguid=credential.aaguid,
            device_name=credential.nickname,
            transports=list(credential.transports),
            backed_up=credential.backed_up,
            is_active=credential.is_active,
            revoked_at=credential.revoked_at,
            last_used_at=credential.last_used_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_webauthn_credential(model)

    async def update(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        stmt = select(WebAuthnCredentialModel).where(
            WebAuthnCredentialModel.tenant_id == credential.tenant_id,
            WebAuthnCredentialModel.credential_pk == credential.credential_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="WebAuthnCredential", identifier=credential.credential_id)
        model.sign_count = credential.sign_count
        model.device_name = credential.nickname
        model.transports = list(credential.transports)
        model.backed_up = credential.backed_up
        model.is_active = credential.is_active
        model.revoked_at = credential.revoked_at
        model.last_used_at = credential.last_used_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_webauthn_credential(model)


class SqlAlchemySystemLogRepository:
    """Async SQLAlchemy implementation of immutable ``SystemLogRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, log_id: int) -> SystemLog | None:
        stmt = select(SystemLogModel).where(
            SystemLogModel.tenant_id == tenant_id,
            SystemLogModel.log_id == log_id,
            SystemLogModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_system_log(row) if row is not None else None

    async def create(self, log: SystemLog) -> SystemLog:
        model = SystemLogModel(
            tenant_id=log.tenant_id,
            user_id=log.user_id,
            action=log.action,
            table_affected=log.table_affected,
            record_id=str(log.record_id) if log.record_id is not None else None,
            old_values=log.old_values,
            new_values=log.new_values,
            ip_address=log.ip_address,
            user_agent=log.user_agent,
            request_id=log.request_id,
            is_active=log.is_active,
            deleted_at=log.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_system_log(model)

    async def update(self, log: SystemLog) -> SystemLog:
        if log.log_id is None:
            raise NotFoundError(resource="SystemLog", identifier=None)
        stmt = select(SystemLogModel).where(
            SystemLogModel.tenant_id == log.tenant_id,
            SystemLogModel.log_id == log.log_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="SystemLog", identifier=log.log_id)
        model.is_active = log.is_active
        model.deleted_at = log.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_system_log(model)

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
        conditions = [
            SystemLogModel.tenant_id == tenant_id,
            SystemLogModel.is_active.is_(True),
            SystemLogModel.deleted_at.is_(None),
        ]
        if user_id is not None:
            conditions.append(SystemLogModel.user_id == user_id)
        if action is not None:
            conditions.append(SystemLogModel.action == action)
        if start_time is not None:
            conditions.append(SystemLogModel.timestamp >= start_time)
        if end_time is not None:
            conditions.append(SystemLogModel.timestamp <= end_time)

        stmt = (
            select(SystemLogModel)
            .where(and_(*conditions))
            .order_by(SystemLogModel.timestamp.desc(), SystemLogModel.log_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_system_log(r) for r in rows]

    async def count_by_action(
        self,
        tenant_id: UUID,
        *,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
    ) -> dict[SystemAction, int]:
        conditions = [
            SystemLogModel.tenant_id == tenant_id,
            SystemLogModel.is_active.is_(True),
            SystemLogModel.deleted_at.is_(None),
        ]
        if start_time is not None:
            conditions.append(SystemLogModel.timestamp >= start_time)
        if end_time is not None:
            conditions.append(SystemLogModel.timestamp <= end_time)
        stmt = (
            select(SystemLogModel.action, func.count(SystemLogModel.log_id))
            .where(and_(*conditions))
            .group_by(SystemLogModel.action)
        )
        rows = (await self._session.execute(stmt)).all()
        return {SystemAction(action): int(count) for action, count in rows}
