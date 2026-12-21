"""Phase 4 SECURITY DEFINER helper for CONCURRENTLY refreshing attendance_summary as eas_app.

Revision ID: 0004_phase4_workforce_helpers
Revises: 0003_phase3_onboarding_org
Create Date: 2026-12-21 23:12:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_phase4_workforce_helpers"
down_revision: str | None = "0003_phase3_onboarding_org"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION refresh_attendance_summary(p_concurrently BOOLEAN DEFAULT TRUE)
        RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            IF p_concurrently THEN
                REFRESH MATERIALIZED VIEW CONCURRENTLY attendance_summary;
            ELSE
                REFRESH MATERIALIZED VIEW attendance_summary;
            END IF;
        END;
        $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eas_app') THEN
                GRANT EXECUTE ON FUNCTION refresh_attendance_summary(BOOLEAN) TO eas_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS refresh_attendance_summary(BOOLEAN);")
