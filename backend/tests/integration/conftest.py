"""Shared real PostgreSQL fixtures for all integration test suites.

Resolution order for PostgreSQL:
1. External ``TEST_DATABASE_URL`` environment variable (CI Postgres service / manual).
2. Ephemeral isolated local PostgreSQL cluster via ``initdb`` + ``pg_ctl`` (fast, zero-root).
3. ``testcontainers.postgres.PostgresContainer`` when Docker is available.
"""

from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import AsyncGenerator, Generator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
import pytest_asyncio
from app.infrastructure.config.settings import Settings, normalize_asyncpg_url
from app.infrastructure.db.session import DatabaseManager, create_db_engine
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI_PATH = BACKEND_ROOT / "alembic.ini"


@dataclass(frozen=True)
class PostgresTestServer:
    owner_url: str
    app_url: str
    app_role: str


def _find_pg_bin(binary: str) -> str | None:
    found = shutil.which(binary)
    if found:
        return found
    candidates = sorted(glob.glob(f"/usr/lib/postgresql/*/bin/{binary}"), reverse=True)
    for candidate in candidates:
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _replace_url_credentials(url: str, username: str, password: str) -> str:
    clean_url, _ = normalize_asyncpg_url(url)
    parts = urlsplit(clean_url)
    host = parts.hostname or "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{username}:{password}@{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def run_alembic(alembic_cmd: str, revision: str, db_url: str) -> None:
    """Invoke the real Alembic CLI against ``db_url`` in a clean subprocess."""
    if alembic_cmd not in {"upgrade", "downgrade"}:
        raise ValueError(f"Unsupported Alembic command: {alembic_cmd}")
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env.pop("DATABASE_MIGRATION_URL", None)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_INI_PATH),
            "-x",
            f"db_url={db_url}",
            alembic_cmd,
            revision,
        ],
        cwd=str(BACKEND_ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _start_local_ephemeral_postgres() -> Generator[PostgresTestServer]:
    initdb = _find_pg_bin("initdb")
    pg_ctl = _find_pg_bin("pg_ctl")
    psql = _find_pg_bin("psql")
    if not (initdb and pg_ctl and psql):
        raise RuntimeError("Local PostgreSQL binaries (initdb/pg_ctl/psql) not found")

    tmp_dir = Path(tempfile.mkdtemp(prefix="eas_pg_test_"))
    data_dir = tmp_dir / "data"
    socket_dir = tmp_dir / "run"
    log_file = tmp_dir / "postgres.log"
    socket_dir.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()

    try:
        subprocess.run(
            [
                initdb,
                "-D",
                str(data_dir),
                "-U",
                "eas_owner",
                "-A",
                "trust",
                "--encoding=UTF8",
                "--locale=C",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(
            [
                pg_ctl,
                "-D",
                str(data_dir),
                "-l",
                str(log_file),
                "-o",
                f"-h 127.0.0.1 -p {port} -k {socket_dir} -F",
                "start",
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        subprocess.run(
            [
                psql,
                "-h",
                "127.0.0.1",
                "-p",
                str(port),
                "-U",
                "eas_owner",
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                "CREATE DATABASE eas_test OWNER eas_owner;",
                "-c",
                (
                    "CREATE ROLE eas_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOBYPASSRLS PASSWORD 'eas_app_pass';"
                ),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

        owner_url = f"postgresql+asyncpg://eas_owner@127.0.0.1:{port}/eas_test"
        app_url = f"postgresql+asyncpg://eas_app:eas_app_pass@127.0.0.1:{port}/eas_test"
        yield PostgresTestServer(owner_url=owner_url, app_url=app_url, app_role="eas_app")
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data_dir), "-m", "immediate", "stop"],
            check=False,
            capture_output=True,
            text=True,
        )
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def pg_server() -> Generator[PostgresTestServer]:
    """Session-scoped real PostgreSQL server with owner and non-BYPASSRLS ``eas_app`` roles."""
    external_url = os.environ.get("TEST_DATABASE_URL")
    if external_url:
        owner_url, _ = normalize_asyncpg_url(external_url)
        app_url = os.environ.get("TEST_APP_DATABASE_URL") or _replace_url_credentials(
            owner_url, "eas_app", "eas_app_pass"
        )
        yield PostgresTestServer(owner_url=owner_url, app_url=app_url, app_role="eas_app")
        return

    if _find_pg_bin("initdb") and _find_pg_bin("pg_ctl") and _find_pg_bin("psql"):
        yield from _start_local_ephemeral_postgres()
        return

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine") as container:
        raw_url = container.get_connection_url()
        owner_url, _ = normalize_asyncpg_url(raw_url)
        app_url = _replace_url_credentials(owner_url, "eas_app", "eas_app_pass")
        yield PostgresTestServer(owner_url=owner_url, app_url=app_url, app_role="eas_app")


@pytest_asyncio.fixture(scope="session")
async def migrated_pg_server(pg_server: PostgresTestServer) -> PostgresTestServer:
    """Ensure ``eas_app`` exists and Alembic ``upgrade head`` has run."""
    owner_settings = Settings(
        database_url=pg_server.owner_url,
        database_app_url=None,
        database_migration_url=None,
        database_ssl_mode="disable",
    )
    engine: AsyncEngine = create_db_engine(owner_settings, use_null_pool=True)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eas_app') THEN
                            CREATE ROLE eas_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                                NOBYPASSRLS PASSWORD 'eas_app_pass';
                        END IF;
                    END
                    $$;
                    """
                )
            )
    finally:
        await engine.dispose()

    run_alembic("upgrade", "head", pg_server.owner_url)
    return pg_server


@pytest_asyncio.fixture
async def owner_db_manager(
    migrated_pg_server: PostgresTestServer,
) -> AsyncGenerator[DatabaseManager]:
    """DatabaseManager connected as the schema owner (for setup/teardown/admin ops)."""
    settings = Settings(
        database_url=migrated_pg_server.owner_url,
        database_app_url=None,
        database_migration_url=None,
        database_ssl_mode="disable",
    )
    mgr = DatabaseManager(settings)
    mgr.init(use_null_pool=True)
    try:
        yield mgr
    finally:
        await mgr.dispose()


@pytest_asyncio.fixture
async def app_db_manager(
    migrated_pg_server: PostgresTestServer,
) -> AsyncGenerator[DatabaseManager]:
    """DatabaseManager connected as the least-privilege non-BYPASSRLS ``eas_app`` role."""
    settings = Settings(
        database_url=migrated_pg_server.app_url,
        database_app_url=migrated_pg_server.app_url,
        database_migration_url=None,
        database_ssl_mode="disable",
    )
    mgr = DatabaseManager(settings)
    mgr.init(use_null_pool=True)
    try:
        yield mgr
    finally:
        await mgr.dispose()
