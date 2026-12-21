"""Phase 3 system_logs soft-delete columns and RLS-safe invitation tenant lookup function.

Revision ID: 0003_phase3_onboarding_org
Revises: 0002_phase2_auth_passkey_columns
Create Date: 2026-12-21 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_phase3_onboarding_org"
down_revision: str | None = "0002_phase2_auth_passkey_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "system_logs",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "system_logs",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_system_logs_soft_delete_check",
        "system_logs",
        "deleted_at IS NULL OR is_active = FALSE",
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_tenant_for_invitation(p_token_hash TEXT)
        RETURNS UUID
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM employee_invitations
            WHERE token_hash = p_token_hash
            LIMIT 1;
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eas_app') THEN
                GRANT EXECUTE ON FUNCTION resolve_tenant_for_invitation(TEXT) TO eas_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_tenant_for_invitation(TEXT);")
    op.drop_constraint("ck_system_logs_soft_delete_check", "system_logs", type_="check")
    op.drop_column("system_logs", "deleted_at")
    op.drop_column("system_logs", "is_active")
