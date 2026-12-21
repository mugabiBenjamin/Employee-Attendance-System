"""FastAPI application factory, lifespan management, middleware stack, and routers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.domain.policies import CentralAuthorizationPolicy
from app.domain.ports import (
    ChallengeStorePort,
    ClockPort,
    MailerPort,
    PasskeyProviderPort,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.session import DatabaseManager, db_manager
from app.infrastructure.mail import create_mailer_from_settings
from app.infrastructure.security import (
    Argon2PasswordHasher,
    InMemoryChallengeStore,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
)
from app.presentation.api.health import router as health_router
from app.presentation.api.v1 import v1_router
from app.presentation.dependencies.auth import UtcSystemClock
from app.presentation.errors.problem_details import register_exception_handlers
from app.presentation.middleware.request_id import RequestIdMiddleware


def create_app(
    settings: Settings | None = None,
    *,
    database_manager: DatabaseManager | None = None,
    password_hasher: PasswordHasherPort | None = None,
    token_provider: TokenProviderPort | None = None,
    mailer: MailerPort | None = None,
    passkey_provider: PasskeyProviderPort | None = None,
    challenge_store: ChallengeStorePort | None = None,
    clock: ClockPort | None = None,
    auth_policy: CentralAuthorizationPolicy | None = None,
) -> FastAPI:
    """Build and configure a clean FastAPI application instance."""
    cfg = settings or get_settings()
    active_db_manager = database_manager or db_manager
    owns_db_manager = database_manager is None

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if owns_db_manager:
            active_db_manager.init(settings=cfg)
        try:
            yield
        finally:
            if owns_db_manager:
                await active_db_manager.dispose()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        debug=cfg.debug,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db_manager = active_db_manager
    app.state.password_hasher = password_hasher or Argon2PasswordHasher()
    app.state.token_provider = token_provider or JwtTokenProvider.from_settings(cfg)
    app.state.mailer = mailer or create_mailer_from_settings(cfg)
    app.state.passkey_provider = passkey_provider or WebAuthnPasskeyProvider.from_settings(cfg)
    app.state.challenge_store = challenge_store or InMemoryChallengeStore()
    app.state.clock = clock or UtcSystemClock()
    app.state.auth_policy = auth_policy or CentralAuthorizationPolicy()

    # Exception handlers (RFC 7807 Problem Details)
    register_exception_handlers(app)

    # Middleware stack (outermost added last -> RequestIdMiddleware wraps CORS and everything else)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestIdMiddleware)

    # Routes
    app.include_router(health_router)
    app.include_router(v1_router, prefix=cfg.api_v1_prefix)

    @app.get("/", tags=["meta"])
    async def root() -> dict[str, str]:
        return {
            "service": cfg.app_name,
            "version": cfg.app_version,
            "status": "ok",
        }

    return app
