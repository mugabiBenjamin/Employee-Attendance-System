"""Phase 2 auth & passkey columns plus RLS-safe tenant lookup functions for bootstrap auth tokens.

Revision ID: 0002_phase2_auth_passkey_columns
Revises: 0001_initial_multi_tenant_schema
Create Date: 2026-12-21 22:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2_auth_passkey_columns"
down_revision: str | None = "0001_initial_multi_tenant_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Align password_reset_tokens and webauthn_credentials with Phase 2 domain entities
    op.add_column(
        "password_reset_tokens",
        sa.Column("ip_address", postgresql.INET(), nullable=True),
    )
    op.add_column(
        "webauthn_credentials",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "webauthn_credentials",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_webauthn_credentials_revoked_inactive_check",
        "webauthn_credentials",
        "revoked_at IS NULL OR is_active = FALSE",
    )

    # 2. SECURITY DEFINER tenant-id resolvers for exact cryptographic token/credential hashes.
    #    These return ONLY the tenant_id for an exact high-entropy lookup so the app can
    #    immediately call SET LOCAL app.current_tenant_id without ever bypassing RLS on tables.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_tenant_for_refresh_token(p_token_hash TEXT)
        RETURNS UUID
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM refresh_tokens
            WHERE token_hash = p_token_hash
            LIMIT 1;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_tenant_for_password_reset(p_token_hash TEXT)
        RETURNS UUID
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM password_reset_tokens
            WHERE token_hash = p_token_hash
            LIMIT 1;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_tenant_for_webauthn_credential(p_credential_id BYTEA)
        RETURNS UUID
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM webauthn_credentials
            WHERE credential_id = p_credential_id
            LIMIT 1;
        $$;
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eas_app') THEN
                GRANT EXECUTE ON FUNCTION resolve_tenant_for_refresh_token(TEXT) TO eas_app;
                GRANT EXECUTE ON FUNCTION resolve_tenant_for_password_reset(TEXT) TO eas_app;
                GRANT EXECUTE ON FUNCTION resolve_tenant_for_webauthn_credential(BYTEA) TO eas_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_tenant_for_webauthn_credential(BYTEA);")
    op.execute("DROP FUNCTION IF EXISTS resolve_tenant_for_password_reset(TEXT);")
    op.execute("DROP FUNCTION IF EXISTS resolve_tenant_for_refresh_token(TEXT);")

    op.drop_constraint(
        "ck_webauthn_credentials_revoked_inactive_check",
        "webauthn_credentials",
        type_="check",
    )
    op.drop_column("webauthn_credentials", "revoked_at")
    op.drop_column("webauthn_credentials", "is_active")
    op.drop_column("password_reset_tokens", "ip_address")
