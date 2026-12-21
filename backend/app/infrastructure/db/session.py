"""Async SQLAlchemy 2.0 engine (local + Neon-aware), RLS context helpers, and UnitOfWork."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from types import TracebackType
from typing import Self
from uuid import UUID

from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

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
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.repositories import (
    SqlAlchemyAttendanceRecordRepository,
    SqlAlchemyAttendanceSummaryRepository,
    SqlAlchemyDepartmentRepository,
    SqlAlchemyEmergencyContactRepository,
    SqlAlchemyEmployeeHierarchyRepository,
    SqlAlchemyEmployeeInvitationRepository,
    SqlAlchemyHolidayRepository,
    SqlAlchemyLeaveApprovalWorkflowRepository,
    SqlAlchemyLeaveBalanceRepository,
    SqlAlchemyLeavePolicyRepository,
    SqlAlchemyLeaveRequestRepository,
    SqlAlchemyOvertimeRecordRepository,
    SqlAlchemyPasswordResetTokenRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyRoleRepository,
    SqlAlchemyShiftAssignmentRepository,
    SqlAlchemyShiftPatternRepository,
    SqlAlchemySystemLogRepository,
    SqlAlchemyTenantRepository,
    SqlAlchemyTimeCorrectionRepository,
    SqlAlchemyUserDepartmentRepository,
    SqlAlchemyUserRepository,
    SqlAlchemyUserRoleRepository,
    SqlAlchemyWebAuthnCredentialRepository,
)


def create_db_engine(
    settings: Settings | None = None,
    *,
    for_migrations: bool = False,
    use_null_pool: bool = False,
) -> AsyncEngine:
    """Create an asyncpg-backed SQLAlchemy ``AsyncEngine``.

    Supports both local PostgreSQL 16 and Neon Serverless PostgreSQL:
    - Normalizes ``postgres://`` / ``postgresql://`` URLs to ``postgresql+asyncpg://``
    - Translates ``sslmode=require`` / ``neon.tech`` host into asyncpg SSL connect_args
    - Disables asyncpg statement caches when using PgBouncer or Neon pooler endpoints
    - Configures ``pool_pre_ping`` and ``pool_recycle`` to recover cleanly from Neon scale-to-zero
    """
    cfg = settings or get_settings()
    url, connect_args = cfg.build_asyncpg_engine_config(for_migrations=for_migrations)

    if use_null_pool or for_migrations:
        return create_async_engine(
            url,
            echo=cfg.db_echo,
            poolclass=pool.NullPool,
            connect_args=connect_args,
        )

    return create_async_engine(
        url,
        echo=cfg.db_echo,
        pool_size=cfg.db_pool_size,
        max_overflow=cfg.db_max_overflow,
        pool_pre_ping=cfg.db_pool_pre_ping,
        pool_recycle=cfg.db_pool_recycle,
        pool_timeout=cfg.db_pool_timeout,
        connect_args=connect_args,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create an ``async_sessionmaker`` bound to ``engine``."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def set_rls_context(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    user_id: int | None = None,
) -> None:
    """Bind transaction-local PostgreSQL RLS session variables.

    Uses ``set_config(..., is_local => true)``, which is transaction-scoped identically to
    ``SET LOCAL app.current_tenant_id = ...`` while safely supporting bound parameters in
    asyncpg and resetting automatically at ``COMMIT`` or ``ROLLBACK``.
    """
    await session.execute(
        text("SELECT set_config('app.current_tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )
    if user_id is not None:
        await session.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": str(user_id)},
        )


async def clear_rls_context(session: AsyncSession) -> None:
    """Clear transaction-local RLS session variables inside the current transaction."""
    await session.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
    await session.execute(text("SELECT set_config('app.current_user_id', '', true)"))


class DatabaseManager:
    """Manages lifecycle of the application's ``AsyncEngine`` and session factory."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            self.init()
        assert self._engine is not None
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            self.init()
        assert self._session_factory is not None
        return self._session_factory

    def init(self, *, settings: Settings | None = None, use_null_pool: bool = False) -> None:
        if settings is not None:
            self._settings = settings
        self._engine = create_db_engine(self._settings, use_null_pool=use_null_pool)
        self._session_factory = create_session_factory(self._engine)

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None

    async def check_health(self) -> bool:
        """Execute ``SELECT 1`` to confirm PostgreSQL connectivity."""
        async with self.session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            return result.scalar() == 1


class SqlAlchemyUnitOfWork:
    """Async SQLAlchemy implementation of ``app.domain.ports.UnitOfWork``.

    Guarantees transactional atomicity and transaction-local PostgreSQL RLS scoping.
    """

    tenants: TenantRepository
    users: UserRepository
    roles: RoleRepository
    user_roles: UserRoleRepository
    employee_hierarchy: EmployeeHierarchyRepository
    refresh_tokens: RefreshTokenRepository
    password_reset_tokens: PasswordResetTokenRepository
    webauthn_credentials: WebAuthnCredentialRepository
    system_logs: SystemLogRepository
    departments: DepartmentRepository
    user_departments: UserDepartmentRepository
    emergency_contacts: EmergencyContactRepository
    invitations: EmployeeInvitationRepository
    leave_policies: LeavePolicyRepository
    leave_balances: LeaveBalanceRepository
    shift_patterns: ShiftPatternRepository
    shift_assignments: ShiftAssignmentRepository
    holidays: HolidayRepository
    attendance_records: AttendanceRecordRepository
    attendance_summaries: AttendanceSummaryRepository
    time_corrections: TimeCorrectionRepository
    overtime_records: OvertimeRecordRepository
    leave_requests: LeaveRequestRepository
    leave_approval_workflows: LeaveApprovalWorkflowRepository

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tenant_id: UUID | None = None,
        user_id: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._initial_tenant_id = tenant_id
        self._initial_user_id = user_id
        self._session: AsyncSession | None = None
        self._committed = False

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("SqlAlchemyUnitOfWork must be entered with 'async with'")
        return self._session

    async def __aenter__(self) -> Self:
        self._session = self._session_factory()
        self._committed = False
        self.tenants = SqlAlchemyTenantRepository(self._session)
        self.users = SqlAlchemyUserRepository(self._session)
        self.roles = SqlAlchemyRoleRepository(self._session)
        self.user_roles = SqlAlchemyUserRoleRepository(self._session)
        self.employee_hierarchy = SqlAlchemyEmployeeHierarchyRepository(self._session)
        self.refresh_tokens = SqlAlchemyRefreshTokenRepository(self._session)
        self.password_reset_tokens = SqlAlchemyPasswordResetTokenRepository(self._session)
        self.webauthn_credentials = SqlAlchemyWebAuthnCredentialRepository(self._session)
        self.system_logs = SqlAlchemySystemLogRepository(self._session)
        self.departments = SqlAlchemyDepartmentRepository(self._session)
        self.user_departments = SqlAlchemyUserDepartmentRepository(self._session)
        self.emergency_contacts = SqlAlchemyEmergencyContactRepository(self._session)
        self.invitations = SqlAlchemyEmployeeInvitationRepository(self._session)
        self.leave_policies = SqlAlchemyLeavePolicyRepository(self._session)
        self.leave_balances = SqlAlchemyLeaveBalanceRepository(self._session)
        self.shift_patterns = SqlAlchemyShiftPatternRepository(self._session)
        self.shift_assignments = SqlAlchemyShiftAssignmentRepository(self._session)
        self.holidays = SqlAlchemyHolidayRepository(self._session)
        self.attendance_records = SqlAlchemyAttendanceRecordRepository(self._session)
        self.attendance_summaries = SqlAlchemyAttendanceSummaryRepository(self._session)
        self.time_corrections = SqlAlchemyTimeCorrectionRepository(self._session)
        self.overtime_records = SqlAlchemyOvertimeRecordRepository(self._session)
        self.leave_requests = SqlAlchemyLeaveRequestRepository(self._session)
        self.leave_approval_workflows = SqlAlchemyLeaveApprovalWorkflowRepository(self._session)
        await self._session.begin()
        if self._initial_tenant_id is not None:
            await self.set_tenant_context(
                self._initial_tenant_id,
                user_id=self._initial_user_id,
            )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None or not self._committed:
                await self._session.rollback()
        finally:
            await self._session.close()
            self._session = None

    async def set_tenant_context(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
    ) -> None:
        await set_rls_context(self.session, tenant_id, user_id=user_id)

    async def flush(self) -> None:
        await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()
        self._committed = True

    async def rollback(self) -> None:
        await self.session.rollback()


# Default module-level manager used by FastAPI lifespan & session helpers.
db_manager = DatabaseManager()


def AsyncSessionLocal() -> AsyncSession:
    """Convenience factory returning a new ``AsyncSession`` from the active engine."""
    return db_manager.session_factory()


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """Yield an ``AsyncSession`` with automatic rollback on failure."""
    async with db_manager.session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
