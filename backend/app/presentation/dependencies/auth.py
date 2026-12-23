"""FastAPI dependency injection for authentication, RLS-scoped UoW, and central policy."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable, Coroutine
from datetime import UTC, date, datetime
from typing import Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.application.jobs import InProcessJobRunner
from app.application.services.audit_service import AuditService
from app.application.services.auth_service import AuthService
from app.domain.enums import Permission
from app.domain.exceptions import AuthenticationError
from app.domain.policies import (
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import (
    CachePort,
    ChallengeStorePort,
    ClockPort,
    MailerPort,
    PasskeyProviderPort,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.domain.value_objects import AuditContext
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.presentation.client_ip import resolve_client_ip
from app.presentation.middleware.request_id import get_request_id

_bearer_scheme = HTTPBearer(auto_error=False)


class UtcSystemClock:
    """Default ``ClockPort`` returning current UTC time."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return datetime.now(UTC).date()


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db_manager(request: Request) -> DatabaseManager:
    manager: DatabaseManager = request.app.state.db_manager
    return manager


def get_token_provider(request: Request) -> TokenProviderPort:
    provider: TokenProviderPort = request.app.state.token_provider
    return provider


def get_password_hasher(request: Request) -> PasswordHasherPort:
    hasher: PasswordHasherPort = request.app.state.password_hasher
    return hasher


def get_mailer(request: Request) -> MailerPort:
    mailer: MailerPort = request.app.state.mailer
    return mailer


def get_passkey_provider(request: Request) -> PasskeyProviderPort:
    provider: PasskeyProviderPort = request.app.state.passkey_provider
    return provider


def get_challenge_store(request: Request) -> ChallengeStorePort:
    store: ChallengeStorePort = request.app.state.challenge_store
    return store


def get_clock(request: Request) -> ClockPort:
    clock: ClockPort = request.app.state.clock
    return clock


def get_policy(request: Request) -> CentralAuthorizationPolicy:
    policy: CentralAuthorizationPolicy = request.app.state.auth_policy
    return policy


def get_cache_service(request: Request) -> CachePort | None:
    cache: CachePort | None = getattr(request.app.state, "cache_service", None)
    return cache


def get_job_runner(request: Request) -> InProcessJobRunner | None:
    runner: InProcessJobRunner | None = getattr(request.app.state, "job_runner", None)
    return runner


def get_audit_service(clock: ClockPort = Depends(get_clock)) -> AuditService:
    return AuditService(clock=clock)


def get_auth_service(
    settings: Settings = Depends(get_app_settings),
    db_mgr: DatabaseManager = Depends(get_db_manager),
    hasher: PasswordHasherPort = Depends(get_password_hasher),
    tokens: TokenProviderPort = Depends(get_token_provider),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    mailer: MailerPort = Depends(get_mailer),
    passkeys: PasskeyProviderPort = Depends(get_passkey_provider),
    challenges: ChallengeStorePort = Depends(get_challenge_store),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> AuthService:
    def _uow_factory() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(db_mgr.session_factory)

    return AuthService(
        uow_factory=_uow_factory,
        password_hasher=hasher,
        token_provider=tokens,
        clock=clock,
        audit_service=audit_service,
        mailer=mailer,
        passkey_provider=passkeys,
        challenge_store=challenges,
        policy=policy,
        access_token_ttl_seconds=settings.access_token_expire_minutes * 60,
        refresh_token_ttl_days=settings.refresh_token_expire_days,
    )


def extract_audit_context(
    request: Request,
    *,
    user_id: int | None = None,
) -> AuditContext:
    """Build an ``AuditContext`` from HTTP request headers, client IP, and correlation ID."""
    settings = getattr(request.app.state, "settings", None)
    trusted_proxy_hops = (
        int(getattr(settings, "trusted_proxy_hops", 0)) if settings is not None else 0
    )
    forwarded_values = request.headers.getlist("x-forwarded-for")
    forwarded = ", ".join(forwarded_values) if forwarded_values else None
    ip_address = resolve_client_ip(
        client_host=request.client.host if request.client is not None else None,
        x_forwarded_for=forwarded,
        trusted_proxy_hops=trusted_proxy_hops,
    )

    return AuditContext(
        request_id=get_request_id(request),
        ip_address=ip_address,
        user_agent=request.headers.get("user-agent"),
        user_id=user_id,
    )


async def get_current_actor(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    tokens: TokenProviderPort = Depends(get_token_provider),
    db_mgr: DatabaseManager = Depends(get_db_manager),
    auth_service: AuthService = Depends(get_auth_service),
) -> ActorContext:
    """Verify Bearer JWT, set RLS context, verify active user, and build ``ActorContext``."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing Bearer authentication token", code="missing_token")

    payload = tokens.decode_access_token(credentials.credentials)

    async with SqlAlchemyUnitOfWork(
        db_mgr.session_factory,
        tenant_id=payload.tenant_id,
        user_id=payload.user_id,
    ) as uow:
        user = await uow.users.get_by_id(payload.tenant_id, payload.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("Authenticated user account is inactive or missing")
        actor = await auth_service.build_actor_context(
            uow,
            tenant_id=payload.tenant_id,
            user_id=payload.user_id,
        )

    request.state.actor = actor
    request.state.tenant_id = actor.tenant_id
    request.state.user_id = actor.user_id
    return actor


async def get_rls_uow(
    actor: ActorContext = Depends(get_current_actor),
    db_mgr: DatabaseManager = Depends(get_db_manager),
) -> AsyncGenerator[SqlAlchemyUnitOfWork]:
    """Yield a transaction-scoped ``SqlAlchemyUnitOfWork`` bound to the actor's RLS context."""
    async with SqlAlchemyUnitOfWork(
        db_mgr.session_factory,
        tenant_id=actor.tenant_id,
        user_id=actor.user_id,
    ) as uow:
        yield uow


def require_policy(
    action: PolicyAction | str,
    resource: PolicyResource | str,
) -> Callable[..., Coroutine[Any, Any, ActorContext]]:
    """Dependency factory enforcing ``CentralAuthorizationPolicy.authorize``."""

    async def _dependency(
        actor: ActorContext = Depends(get_current_actor),
        policy: CentralAuthorizationPolicy = Depends(get_policy),
    ) -> ActorContext:
        policy.authorize(
            actor,
            action,
            resource,
            target_tenant_id=actor.tenant_id,
        )
        return actor

    return _dependency


def require_permissions(
    *permissions: Permission,
    require_all: bool = False,
) -> Callable[..., Coroutine[Any, Any, ActorContext]]:
    """Dependency factory enforcing explicit RBAC permission grants."""

    async def _dependency(
        actor: ActorContext = Depends(get_current_actor),
        policy: CentralAuthorizationPolicy = Depends(get_policy),
    ) -> ActorContext:
        policy.require_permissions(
            actor,
            permissions,
            require_all=require_all,
            target_tenant_id=actor.tenant_id,
        )
        return actor

    return _dependency
