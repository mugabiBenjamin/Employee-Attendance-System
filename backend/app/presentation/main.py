"""FastAPI application factory, lifespan management, middleware stack, and routers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.sdk.trace import TracerProvider

from app.application.jobs import (
    JOB_REFRESH_ATTENDANCE_SUMMARY,
    InProcessJobRunner,
    ReportJobHandlers,
)
from app.domain.policies import CentralAuthorizationPolicy
from app.domain.ports import (
    ChallengeStorePort,
    ClockPort,
    IdempotencyStorePort,
    MailerPort,
    PasskeyProviderPort,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.infrastructure.cache import CacheService, create_cache_backend
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork, db_manager
from app.infrastructure.mail import create_mailer_from_settings
from app.infrastructure.observability import (
    MetricsRegistry,
    configure_logging,
    configure_tracing,
    instrument_fastapi_app,
    instrument_sqlalchemy_engine,
)
from app.infrastructure.rate_limit import LayeredTokenBucketLimiter
from app.infrastructure.reporting import ReportLabPdfRenderer
from app.infrastructure.resilience import SqlAlchemyIdempotencyStore
from app.infrastructure.security import (
    Argon2PasswordHasher,
    JwtTokenProvider,
    WebAuthnPasskeyProvider,
    create_challenge_store,
)
from app.presentation.api.health import router as health_router
from app.presentation.api.v1 import v1_router
from app.presentation.dependencies.auth import UtcSystemClock
from app.presentation.errors.problem_details import register_exception_handlers
from app.presentation.middleware import (
    IdempotencyMiddleware,
    ObservabilityMiddleware,
    RateLimitMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
)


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
    cache_service: CacheService | None = None,
    rate_limiter: LayeredTokenBucketLimiter | None = None,
    idempotency_store: IdempotencyStorePort | None = None,
    metrics_registry: MetricsRegistry | None = None,
    tracer_provider: TracerProvider | None = None,
    job_runner: InProcessJobRunner | None = None,
    enable_periodic_refresh: bool | None = None,
    periodic_refresh_interval_seconds: float = 300.0,
) -> FastAPI:
    """Build and configure a clean FastAPI application instance."""
    cfg = settings or get_settings()
    configure_logging(log_level=cfg.log_level, json_output=True)

    active_db_manager = database_manager or db_manager
    owns_db_manager = database_manager is None
    active_metrics = metrics_registry or MetricsRegistry()
    active_mailer = mailer or create_mailer_from_settings(cfg)
    active_cache = cache_service or CacheService(
        backend=create_cache_backend(cfg.redis_url),
        metrics=active_metrics,
    )
    active_rate_limiter = rate_limiter or LayeredTokenBucketLimiter.from_rpm(
        default_rpm=cfg.rate_limit_default_rpm,
        redis_url=cfg.redis_url,
        metrics=active_metrics,
    )
    active_tracer = tracer_provider or configure_tracing(
        service_name=cfg.otel_service_name,
        enabled=cfg.otel_enabled,
        otlp_endpoint=cfg.otel_exporter_otlp_endpoint,
    )
    active_job_runner = job_runner or InProcessJobRunner(max_concurrency=4)
    active_challenge_store = challenge_store or create_challenge_store(cfg.redis_url)
    should_run_periodic = (
        enable_periodic_refresh
        if enable_periodic_refresh is not None
        else (cfg.environment != "test")
    )

    def _uow_factory() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(active_db_manager.session_factory)

    report_handlers = ReportJobHandlers(
        uow_factory=_uow_factory,
        pdf_renderer=ReportLabPdfRenderer(),
        mailer=active_mailer,
    )
    report_handlers.register_all(active_job_runner)

    def _build_idempotency_store() -> IdempotencyStorePort | None:
        if idempotency_store is not None:
            return idempotency_store
        if active_db_manager._session_factory is not None:
            return SqlAlchemyIdempotencyStore(
                active_db_manager.session_factory,
                cache=active_cache,
            )
        return None

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if owns_db_manager:
            active_db_manager.init(settings=cfg)
        if application.state.idempotency_store is None:
            application.state.idempotency_store = _build_idempotency_store()
        if active_tracer is not None and active_db_manager._engine is not None:
            instrument_sqlalchemy_engine(
                active_db_manager._engine,
                tracer_provider=active_tracer,
            )
        if should_run_periodic:
            active_job_runner.schedule_periodic(
                "attendance_summary_refresh",
                interval_seconds=periodic_refresh_interval_seconds,
                job_name=JOB_REFRESH_ATTENDANCE_SUMMARY,
                payload={"concurrently": True},
            )
        try:
            yield
        finally:
            await active_job_runner.shutdown(timeout_seconds=5.0)
            await active_cache.close()
            await active_rate_limiter.close()
            await active_challenge_store.close()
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
    app.state.mailer = active_mailer
    app.state.passkey_provider = passkey_provider or WebAuthnPasskeyProvider.from_settings(cfg)
    app.state.challenge_store = active_challenge_store
    app.state.clock = clock or UtcSystemClock()
    app.state.auth_policy = auth_policy or CentralAuthorizationPolicy()
    app.state.cache_service = active_cache
    app.state.rate_limiter = active_rate_limiter
    app.state.idempotency_store = _build_idempotency_store()
    app.state.metrics = active_metrics
    app.state.tracer_provider = active_tracer
    app.state.job_runner = active_job_runner

    # Exception handlers (RFC 7807 Problem Details)
    register_exception_handlers(app)

    # Middleware stack (add_middleware wraps in reverse: last added is outermost)
    # Execution order: RequestId -> SecurityHeaders -> Observability -> CORS -> RateLimit
    #                  -> Idempotency -> Router
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(ObservabilityMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIdMiddleware)

    # OpenTelemetry FastAPI instrumentation when tracing is enabled
    instrument_fastapi_app(app, tracer_provider=active_tracer)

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
