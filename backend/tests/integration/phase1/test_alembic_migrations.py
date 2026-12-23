"""Integration tests for Alembic lifecycle, schema objects, RLS metadata, and Neon config."""

from __future__ import annotations

import pytest
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.models import PG_ENUM_DEFINITIONS, TENANT_SCOPED_TABLES
from app.infrastructure.db.session import DatabaseManager
from sqlalchemy import text
from tests.integration.phase1.conftest import PostgresTestServer, run_alembic


@pytest.mark.asyncio
async def test_alembic_upgrade_downgrade_upgrade_cycle(
    migrated_pg_server: PostgresTestServer,
    owner_db_manager: DatabaseManager,
) -> None:
    """Verify full Alembic downgrade to base and re-upgrade to head succeed cleanly."""
    # Downgrade everything to base
    run_alembic("downgrade", "base", migrated_pg_server.owner_url)

    async with owner_db_manager.session_factory() as session:
        remaining_tables = (
            await session.execute(
                text(
                    """
                    SELECT tablename FROM pg_tables
                    WHERE schemaname = 'public' AND tablename != 'alembic_version'
                    """
                )
            )
        ).scalars().all()
        assert remaining_tables == []

        remaining_enums = (
            await session.execute(
                text(
                    """
                    SELECT t.typname
                    FROM pg_type t
                    JOIN pg_namespace n ON n.oid = t.typnamespace
                    WHERE n.nspname = 'public' AND t.typtype = 'e'
                    """
                )
            )
        ).scalars().all()
        assert remaining_enums == []

    # Re-upgrade cleanly to head
    run_alembic("upgrade", "head", migrated_pg_server.owner_url)

    async with owner_db_manager.session_factory() as session:
        tables = set(
            (
                await session.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            )
            .scalars()
            .all()
        )
        expected_tables = {"tenants", *TENANT_SCOPED_TABLES}
        assert expected_tables.issubset(tables)

        enums = set(
            (
                await session.execute(
                    text(
                        """
                        SELECT t.typname
                        FROM pg_type t
                        JOIN pg_namespace n ON n.oid = t.typnamespace
                        WHERE n.nspname = 'public' AND t.typtype = 'e'
                        """
                    )
                )
            )
            .scalars()
            .all()
        )
        expected_enums = {name for name, _ in PG_ENUM_DEFINITIONS}
        assert expected_enums.issubset(enums)

        # Verify employee_id_seq exists
        seq_exists = (
            await session.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM pg_sequences
                        WHERE schemaname = 'public' AND sequencename = 'employee_id_seq'
                    )
                    """
                )
            )
        ).scalar()
        assert seq_exists is True


@pytest.mark.asyncio
async def test_materialized_view_and_concurrent_refresh(
    migrated_pg_server: PostgresTestServer,
    owner_db_manager: DatabaseManager,
) -> None:
    """Verify attendance_summary materialized view supports CONCURRENTLY refresh."""
    async with owner_db_manager.session_factory() as session:
        matview_exists = (
            await session.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM pg_matviews
                        WHERE schemaname = 'public' AND matviewname = 'attendance_summary'
                    )
                    """
                )
            )
        ).scalar()
        assert matview_exists is True

        unique_idx = (
            await session.execute(
                text(
                    """
                    SELECT indexdef FROM pg_indexes
                    WHERE schemaname = 'public'
                      AND tablename = 'attendance_summary'
                      AND indexname = 'uq_attendance_summary_tenant_user_date'
                    """
                )
            )
        ).scalar()
        assert unique_idx is not None
        assert "UNIQUE INDEX" in unique_idx

        await session.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY attendance_summary"))
        await session.commit()


@pytest.mark.asyncio
async def test_all_tenant_tables_have_forced_rls_and_policies(
    migrated_pg_server: PostgresTestServer,
    owner_db_manager: DatabaseManager,
) -> None:
    """Every tenant-scoped table must have ENABLE + FORCE RLS and a tenant isolation policy."""
    async with owner_db_manager.session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relkind = 'r'
                    """
                )
            )
        ).all()
        rls_map = {relname: (rls, force_rls) for relname, rls, force_rls in rows}

        policies = set(
            (
                await session.execute(
                    text(
                        """
                        SELECT tablename || ':' || policyname
                        FROM pg_policies
                        WHERE schemaname = 'public'
                        """
                    )
                )
            )
            .scalars()
            .all()
        )

        for table in TENANT_SCOPED_TABLES:
            assert rls_map.get(table) == (True, True), (
                f"Table {table!r} must have ENABLE + FORCE ROW LEVEL SECURITY"
            )
            assert f"{table}:tenant_isolation_{table}" in policies, (
                f"Table {table!r} missing tenant_isolation_{table} RLS policy"
            )


def test_neon_and_pooler_engine_config_auto_detection() -> None:
    """Verify Neon Serverless SSL and PgBouncer pooler connect_args auto-detection."""
    neon_pooler_settings = Settings(
        database_url=(
            "postgres://neondb_owner:secret@ep-cool-pine-123456-pooler.us-east-2.aws.neon.tech"
            "/neondb?sslmode=require&channel_binding=require"
        ),
        database_app_url=None,
        database_migration_url=None,
    )
    clean_url, connect_args = neon_pooler_settings.build_asyncpg_engine_config()
    assert clean_url.startswith("postgresql+asyncpg://")
    assert "sslmode=" not in clean_url
    assert "channel_binding=" not in clean_url
    assert connect_args["ssl"] == "require"
    assert connect_args["statement_cache_size"] == 0
    assert connect_args["prepared_statement_cache_size"] == 0

    local_settings = Settings(
        database_url="postgresql://user:pass@localhost:5432/eas",
        database_app_url=None,
        database_migration_url=None,
        database_ssl_mode="disable",
        database_use_pooler=False,
    )
    local_url, local_args = local_settings.build_asyncpg_engine_config()
    assert local_url == "postgresql+asyncpg://user:pass@localhost:5432/eas"
    assert local_args["ssl"] is False
    assert "statement_cache_size" not in local_args
