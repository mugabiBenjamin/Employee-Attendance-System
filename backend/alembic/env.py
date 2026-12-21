"""Async Alembic migration environment for local PostgreSQL and Neon Serverless."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import Any

import app.infrastructure.db.models  # noqa: F401  -- registers all ORM tables on Base.metadata
from alembic import context
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.base import Base
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _include_object(
    obj: Any,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    """Exclude materialized views from autogenerate table diffing."""
    return not (type_ == "table" and getattr(obj, "info", {}).get("is_view"))


def _resolve_engine_config() -> tuple[str, dict[str, Any]]:
    """Resolve asyncpg URL and connect_args, honoring ``-x db_url=...`` or Settings."""
    x_args = context.get_x_argument(as_dictionary=True)
    if x_args.get("db_url"):
        override_settings = Settings(database_url=x_args["db_url"], database_migration_url=None)
        return override_settings.build_asyncpg_engine_config(for_migrations=True)

    configured_url = config.get_main_option("sqlalchemy.url")
    if configured_url:
        override_settings = Settings(database_url=configured_url, database_migration_url=None)
        return override_settings.build_asyncpg_engine_config(for_migrations=True)

    return Settings().build_asyncpg_engine_config(for_migrations=True)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (SQL script generation)."""
    url, _ = _resolve_engine_config()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=_include_object,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an asyncpg NullPool engine and run migrations inside a sync bridge."""
    url, connect_args = _resolve_engine_config()
    connectable = create_async_engine(
        url,
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
