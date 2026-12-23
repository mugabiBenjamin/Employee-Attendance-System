"""Pydantic-settings configuration supporting local Postgres, Neon Serverless, and Render."""

from __future__ import annotations

import contextlib
import ssl
from functools import lru_cache
from typing import Any, Literal, Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_MIN_PRODUCTION_SECRET_LENGTH = 32
_INSECURE_SECRET_PREFIXES = (
    "dev-insecure",
    "change-me",
    "changeme",
    "replace-me",
)


def normalize_asyncpg_url(raw_url: str) -> tuple[str, dict[str, str]]:
    """Normalize a PostgreSQL URL to ``postgresql+asyncpg://`` and extract query params.

    Neon and Render often provide ``postgres://`` or ``postgresql://`` URLs containing
    libpq-specific parameters like ``sslmode`` or ``channel_binding`` which ``asyncpg``
    rejects as unexpected keyword arguments. This helper converts the scheme and strips
    incompatible query parameters while returning them so callers can translate them into
    ``connect_args``.
    """
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    elif url.startswith("postgresql+psycopg://"):
        url = "postgresql+asyncpg://" + url[len("postgresql+psycopg://") :]
    elif url.startswith("postgresql+psycopg2://"):
        url = "postgresql+asyncpg://" + url[len("postgresql+psycopg2://") :]

    parts = urlsplit(url)
    extracted: dict[str, str] = {}
    kept_params: list[tuple[str, str]] = []
    libpq_only_keys = {"sslmode", "channel_binding", "options", "connect_timeout"}

    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower = key.lower()
        if lower in libpq_only_keys:
            extracted[lower] = value
        else:
            kept_params.append((key, value))

    clean_query = urlencode(kept_params)
    clean_url = urlunsplit((parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment))
    return clean_url, extracted


class Settings(BaseSettings):
    """Typed, environment-driven settings for the backend service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Employee Attendance System"
    app_version: str = "0.2.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    default_timezone: str = "UTC"

    # Database
    database_url: str = Field(
        default="postgresql+asyncpg://eas_owner:eas_owner_pass@localhost:5432/employee_attendance",
        description="Primary async PostgreSQL connection URL.",
    )
    database_migration_url: str | None = Field(
        default=None,
        description="Optional direct (unpooled) Postgres URL used by Alembic migrations.",
    )
    database_app_url: str | None = Field(
        default=None,
        description="Optional least-privilege app role URL (NOSUPERUSER NOBYPASSRLS) for runtime.",
    )
    database_ssl_mode: Literal["disable", "prefer", "require", "verify-full"] = "prefer"
    database_use_pooler: bool = False
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_pool_pre_ping: bool = True
    db_pool_recycle: int = Field(default=300, ge=30)
    db_pool_timeout: int = Field(default=30, ge=1)
    db_echo: bool = False

    # Cache (optional; falls back to in-memory LRU when None/empty)
    redis_url: str | None = None

    # Security & Authentication
    secret_key: str = "dev-insecure-secret-key-change-in-production-min-32-chars"
    jwt_secret_key: str = "dev-insecure-jwt-secret-key-change-in-production-32"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # WebAuthn / Passkeys
    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "Employee Attendance System"
    webauthn_origin: str = "http://localhost:3000"

    # CORS
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:8000"]
    )

    # SMTP Mailer
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "noreply@example.com"
    smtp_use_tls: bool = True
    smtp_timeout_seconds: float = Field(default=10.0, gt=0)

    # Rate Limiting & Idempotency
    rate_limit_enabled: bool = True
    rate_limit_default_rpm: int = Field(default=120, ge=1)
    idempotency_ttl_seconds: int = Field(default=86400, ge=60)
    # Number of reverse-proxy hops whose X-Forwarded-For entries are trusted.
    # 0 ignores X-Forwarded-For entirely (safe default); set to 1 behind one proxy (e.g. Render).
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)

    # Observability
    metrics_enabled: bool = True
    otel_enabled: bool = False
    otel_service_name: str = "employee-attendance-backend"
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator(
        "redis_url",
        "database_migration_url",
        "database_app_url",
        "smtp_host",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> Self:
        """Refuse insecure or placeholder signing secrets when running in production."""
        if self.environment != "production":
            return self

        for field_name in ("secret_key", "jwt_secret_key"):
            value = str(getattr(self, field_name)).strip()
            if (
                len(value) < _MIN_PRODUCTION_SECRET_LENGTH
                or value.lower().startswith(_INSECURE_SECRET_PREFIXES)
            ):
                raise ValueError(
                    f"{field_name.upper()} must be a secure random value of at least "
                    f"{_MIN_PRODUCTION_SECRET_LENGTH} characters in production"
                )
        if self.secret_key.strip() == self.jwt_secret_key.strip():
            raise ValueError("SECRET_KEY and JWT_SECRET_KEY must be different in production")
        return self

    def get_effective_database_url(self, *, for_migrations: bool = False) -> str:
        """Return the raw DB URL appropriate for runtime or migrations."""
        if for_migrations:
            return self.database_migration_url or self.database_url
        return self.database_app_url or self.database_url

    def build_asyncpg_engine_config(
        self,
        *,
        for_migrations: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """Build a clean ``postgresql+asyncpg://`` URL and ``connect_args`` dict.

        Automatically handles:
        - Neon Serverless Postgres (`*.neon.tech`): enforces SSL (`require`).
        - Neon pooler (`-pooler.`) or PgBouncer (`database_use_pooler=True`):
          disables asyncpg statement caches (`statement_cache_size=0`,
          `prepared_statement_cache_size=0`) so pooled transactions never fail with
          `DuplicatePreparedStatementError`.
        """
        raw_url = self.get_effective_database_url(for_migrations=for_migrations)
        clean_url, params = normalize_asyncpg_url(raw_url)

        parts = urlsplit(clean_url)
        host = (parts.hostname or "").lower()
        is_neon = "neon.tech" in host
        is_pooler = self.database_use_pooler or ("-pooler." in host)

        connect_args: dict[str, Any] = {}

        # SSL handling
        sslmode = params.get("sslmode", self.database_ssl_mode).lower()
        if sslmode == "disable":
            connect_args["ssl"] = False
        elif sslmode == "verify-full":
            ctx = ssl.create_default_context()
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED
            connect_args["ssl"] = ctx
        elif sslmode == "require" or is_neon:
            connect_args["ssl"] = "require"

        # PgBouncer / Neon pooler safety
        if is_pooler:
            connect_args["statement_cache_size"] = 0
            connect_args["prepared_statement_cache_size"] = 0

        if "connect_timeout" in params:
            with contextlib.suppress(ValueError):
                connect_args["timeout"] = float(params["connect_timeout"])

        return clean_url, connect_args


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings singleton (clear with ``get_settings.cache_clear()`` in tests)."""
    return Settings()
