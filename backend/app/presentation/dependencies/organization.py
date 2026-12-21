"""FastAPI dependency providers for Phase 3 onboarding and organization services."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends

from app.application.services.audit_service import AuditService
from app.application.services.onboarding_service import OnboardingService
from app.application.services.organization_service import (
    DepartmentService,
    EmergencyContactService,
    HierarchyService,
    RoleService,
    SystemLogService,
    UserService,
)
from app.domain.policies import CentralAuthorizationPolicy
from app.domain.ports import (
    CachePort,
    ClockPort,
    MailerPort,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.presentation.dependencies.auth import (
    get_app_settings,
    get_audit_service,
    get_cache_service,
    get_clock,
    get_db_manager,
    get_mailer,
    get_password_hasher,
    get_policy,
    get_token_provider,
)


def _make_uow_factory(db_mgr: DatabaseManager) -> Callable[[], SqlAlchemyUnitOfWork]:
    def _factory() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(db_mgr.session_factory)

    return _factory


def get_onboarding_service(
    settings: Settings = Depends(get_app_settings),
    db_mgr: DatabaseManager = Depends(get_db_manager),
    hasher: PasswordHasherPort = Depends(get_password_hasher),
    tokens: TokenProviderPort = Depends(get_token_provider),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    mailer: MailerPort = Depends(get_mailer),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> OnboardingService:
    return OnboardingService(
        uow_factory=_make_uow_factory(db_mgr),
        password_hasher=hasher,
        token_provider=tokens,
        clock=clock,
        audit_service=audit_service,
        mailer=mailer,
        policy=policy,
        refresh_token_ttl_days=settings.refresh_token_expire_days,
    )


def get_user_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    hasher: PasswordHasherPort = Depends(get_password_hasher),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> UserService:
    return UserService(
        uow_factory=_make_uow_factory(db_mgr),
        password_hasher=hasher,
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_role_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
    cache: CachePort | None = Depends(get_cache_service),
) -> RoleService:
    return RoleService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
        cache=cache,
    )


def get_department_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
    cache: CachePort | None = Depends(get_cache_service),
) -> DepartmentService:
    return DepartmentService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
        cache=cache,
    )


def get_hierarchy_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> HierarchyService:
    return HierarchyService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_emergency_contact_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> EmergencyContactService:
    return EmergencyContactService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_system_log_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> SystemLogService:
    return SystemLogService(
        uow_factory=_make_uow_factory(db_mgr),
        policy=policy,
    )
