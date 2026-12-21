"""Initial multi-tenant schema, composite B-tree indexes, attendance_summary view, and RLS policies.

Revision ID: 0001_initial_multi_tenant_schema
Revises:
Create Date: 2026-12-21 22:15:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_multi_tenant_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TENANT_SCOPED_TABLES: tuple[str, ...] = (
    "users",
    "roles",
    "user_roles",
    "departments",
    "user_departments",
    "employee_hierarchy",
    "employee_emergency_contacts",
    "employee_invitations",
    "shift_patterns",
    "shift_assignments",
    "holiday_calendar",
    "attendance_records",
    "time_corrections",
    "overtime_records",
    "leave_policies",
    "leave_balances",
    "leave_requests",
    "leave_approval_workflow",
    "system_logs",
    "refresh_tokens",
    "password_reset_tokens",
    "webauthn_credentials",
    "idempotency_keys",
)

ENUM_DEFINITIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tenant_plan", ("free", "starter", "pro", "enterprise")),
    ("invitation_status", ("pending", "accepted", "expired", "revoked")),
    (
        "attendance_status",
        ("present", "absent", "late", "early_departure", "on_leave", "half_day", "sick"),
    ),
    (
        "leave_request_status",
        ("draft", "under_review", "approved", "rejected", "cancelled", "completed"),
    ),
    (
        "leave_type",
        (
            "annual",
            "sick",
            "maternity",
            "paternity",
            "emergency",
            "unpaid",
            "casual",
            "compensatory",
            "bereavement",
            "leave_of_absence",
            "public_holiday",
        ),
    ),
    (
        "correction_status",
        ("draft", "under_review", "approved", "rejected", "cancelled", "completed"),
    ),
    (
        "overtime_status",
        ("pending", "approved", "rejected", "cancelled", "completed"),
    ),
    (
        "employee_type",
        ("full_time", "part_time", "contract", "intern", "temporary", "all"),
    ),
    ("shift_type", ("morning", "afternoon", "night", "flexible", "split")),
    (
        "system_action",
        (
            "INSERT",
            "UPDATE",
            "DELETE",
            "LOGIN",
            "LOGOUT",
            "TOKEN_REFRESH",
            "TOKEN_REVOKE",
            "PASSWORD_CHANGE",
            "PASSWORD_RESET_REQUEST",
            "PASSWORD_RESET_COMPLETE",
            "PASSKEY_REGISTER",
            "PASSKEY_LOGIN",
            "PASSKEY_REVOKE",
            "PROFILE_UPDATE",
            "TENANT_REGISTER",
            "TENANT_UPDATE",
            "INVITATION_CREATE",
            "INVITATION_ACCEPT",
            "INVITATION_REVOKE",
            "DATA_EXPORT",
            "DATA_IMPORT",
            "VIEW_REPORT",
            "GENERATE_REPORT",
            "REFRESH_ATTENDANCE_SUMMARY",
            "CREATE_USER",
            "UPDATE_USER",
            "DELETE_USER",
            "ASSIGN_ROLE",
            "REVOKE_ROLE",
            "CREATE_ROLE",
            "UPDATE_ROLE",
            "DELETE_ROLE",
            "CREATE_DEPARTMENT",
            "UPDATE_DEPARTMENT",
            "DELETE_DEPARTMENT",
            "CREATE_USER_DEPARTMENT",
            "UPDATE_USER_DEPARTMENT",
            "DELETE_USER_DEPARTMENT",
            "CREATE_HIERARCHY",
            "UPDATE_HIERARCHY",
            "DELETE_HIERARCHY",
            "CREATE_EMERGENCY_CONTACT",
            "UPDATE_EMERGENCY_CONTACT",
            "DELETE_EMERGENCY_CONTACT",
            "CLOCK_IN",
            "CLOCK_OUT",
            "CREATE_SHIFT_PATTERN",
            "UPDATE_SHIFT_PATTERN",
            "DELETE_SHIFT_PATTERN",
            "CREATE_SHIFT_ASSIGNMENT",
            "UPDATE_SHIFT_ASSIGNMENT",
            "DELETE_SHIFT_ASSIGNMENT",
            "CREATE_TIME_CORRECTION",
            "UPDATE_TIME_CORRECTION",
            "APPROVE_TIME_CORRECTION",
            "REJECT_TIME_CORRECTION",
            "DELETE_TIME_CORRECTION",
            "CREATE_OVERTIME_RECORD",
            "UPDATE_OVERTIME_RECORD",
            "APPROVE_OVERTIME_RECORD",
            "REJECT_OVERTIME_RECORD",
            "DELETE_OVERTIME_RECORD",
            "CREATE_HOLIDAY",
            "UPDATE_HOLIDAY",
            "DELETE_HOLIDAY",
            "CREATE_LEAVE_POLICY",
            "UPDATE_LEAVE_POLICY",
            "DELETE_LEAVE_POLICY",
            "UPDATE_LEAVE_BALANCE",
            "CREATE_LEAVE_REQUEST",
            "UPDATE_LEAVE_REQUEST",
            "CANCEL_LEAVE_REQUEST",
            "DELETE_LEAVE_REQUEST",
            "APPROVE_LEAVE",
            "REJECT_LEAVE",
            "APPROVE_LEAVE_REQUEST",
            "DEFINE_WORKFLOW",
            "UPDATE_LEAVE_APPROVAL",
            "DELETE_LEAVE_APPROVAL",
            "DELETE_SYSTEM_LOG",
        ),
    ),
    ("role_name", ("employee", "manager", "hr", "admin", "super_admin")),
)


def _pg_enum(name: str) -> postgresql.ENUM:
    values = dict(ENUM_DEFINITIONS)[name]
    return postgresql.ENUM(*values, name=name, create_type=False)


def upgrade() -> None:
    bind = op.get_bind()

    # 1. PostgreSQL ENUM types
    for enum_name, values in ENUM_DEFINITIONS:
        postgresql.ENUM(*values, name=enum_name).create(bind, checkfirst=True)

    # 2. Employee ID sequence
    op.execute("CREATE SEQUENCE employee_id_seq START WITH 1 INCREMENT BY 1")

    # 3. Root tenants table
    op.create_table(
        "tenants",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("slug", sa.String(100), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("default_timezone", sa.String(64), nullable=False, server_default=sa.text("'UTC'")),
        sa.Column(
            "plan",
            _pg_enum("tenant_plan"),
            nullable=False,
            server_default=sa.text("'free'::tenant_plan"),
        ),
        sa.Column("settings", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("slug ~ '^[a-z0-9]+(?:-[a-z0-9]+)*$'", name="ck_tenants_slug_format"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_tenants_name_not_empty"),
        sa.CheckConstraint("deleted_at IS NULL OR is_active = FALSE", name="ck_tenants_soft_delete_check"),
    )
    op.create_index(
        "uq_tenants_slug_active",
        "tenants",
        ["slug"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 4. users (department_id FK added after departments table)
    op.create_table(
        "users",
        sa.Column("user_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'EMP' || LPAD(nextval('employee_id_seq')::TEXT, 6, '0')"),
        ),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("first_name", sa.String(100), nullable=False),
        sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("phone", sa.String(25), nullable=True),
        sa.Column("job_title", sa.String(100), nullable=True),
        sa.Column("hire_date", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column(
            "employee_type",
            _pg_enum("employee_type"),
            nullable=False,
            server_default=sa.text("'full_time'::employee_type"),
        ),
        sa.Column("salary", sa.Numeric(12, 2), nullable=True),
        sa.Column(
            "supervisor_id",
            sa.Integer(),
            sa.ForeignKey("users.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("department_id", sa.Integer(), nullable=True),
        sa.Column("is_email_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_login", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(r"email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'", name="ck_users_email_format"),
        sa.CheckConstraint(
            r"phone IS NULL OR phone ~ '^[\+]?[0-9\s\-\(\)]{1,25}$'",
            name="ck_users_phone_format",
        ),
        sa.CheckConstraint("hire_date <= CURRENT_DATE", name="ck_users_hire_date_valid"),
        sa.CheckConstraint("salary IS NULL OR salary >= 0", name="ck_users_salary_valid"),
        sa.CheckConstraint("deleted_at IS NULL OR is_active = FALSE", name="ck_users_soft_delete_check"),
    )
    op.create_index(
        "uq_users_tenant_email_active",
        "users",
        ["tenant_id", "email"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_users_tenant_employee_id_active",
        "users",
        ["tenant_id", "employee_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_users_tenant_department",
        "users",
        ["tenant_id", "department_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_users_tenant_supervisor",
        "users",
        ["tenant_id", "supervisor_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 5. departments + circular FK from users.department_id
    op.create_table(
        "departments",
        sa.Column("department_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("department_name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "supervisor_id",
            sa.Integer(),
            sa.ForeignKey("users.user_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("budget", sa.Numeric(15, 2), nullable=True),
        sa.Column("location", sa.String(255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("budget IS NULL OR budget >= 0", name="ck_departments_budget_valid"),
        sa.CheckConstraint(
            "length(trim(department_name)) > 0", name="ck_departments_department_name_not_empty"
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_departments_soft_delete_check"
        ),
    )
    op.create_foreign_key(
        "fk_users_department_id_departments",
        "users",
        "departments",
        ["department_id"],
        ["department_id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "uq_departments_tenant_name_active",
        "departments",
        ["tenant_id", "department_name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_departments_tenant_supervisor",
        "departments",
        ["tenant_id", "supervisor_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 6. roles
    op.create_table(
        "roles",
        sa.Column("role_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role_name", _pg_enum("role_name"), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("permissions", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("jsonb_typeof(permissions) = 'object'", name="ck_roles_permissions_is_object"),
        sa.CheckConstraint("deleted_at IS NULL OR is_active = FALSE", name="ck_roles_soft_delete_check"),
    )
    op.create_index(
        "uq_roles_tenant_name_active",
        "roles",
        ["tenant_id", "role_name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 7. user_roles
    op.create_table(
        "user_roles",
        sa.Column("user_role_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.role_id", ondelete="CASCADE"), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("deleted_at IS NULL OR is_active = FALSE", name="ck_user_roles_soft_delete_check"),
    )
    op.create_index(
        "uq_user_roles_tenant_user_role_active",
        "user_roles",
        ["tenant_id", "user_id", "role_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("idx_user_roles_tenant_role", "user_roles", ["tenant_id", "role_id"])

    # 8. user_departments
    op.create_table(
        "user_departments",
        sa.Column("user_department_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "department_id",
            sa.Integer(),
            sa.ForeignKey("departments.department_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_user_departments_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_user_departments_tenant_user_dept_active",
        "user_departments",
        ["tenant_id", "user_id", "department_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_user_departments_one_primary",
        "user_departments",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_primary = true AND deleted_at IS NULL"),
    )
    op.create_index(
        "idx_user_departments_tenant_dept",
        "user_departments",
        ["tenant_id", "department_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 9. employee_hierarchy
    op.create_table(
        "employee_hierarchy",
        sa.Column("hierarchy_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("supervisor_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("effective_from", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("level >= 1 AND level <= 10", name="ck_employee_hierarchy_level_valid"),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_employee_hierarchy_dates_valid",
        ),
        sa.CheckConstraint("employee_id != supervisor_id", name="ck_employee_hierarchy_no_self_reporting"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_employee_hierarchy_soft_delete_check"
        ),
    )
    op.create_index(
        "idx_hierarchy_tenant_employee",
        "employee_hierarchy",
        ["tenant_id", "employee_id", sa.text("effective_from DESC")],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_hierarchy_tenant_supervisor",
        "employee_hierarchy",
        ["tenant_id", "supervisor_id", "employee_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 10. employee_emergency_contacts
    op.create_table(
        "employee_emergency_contacts",
        sa.Column("contact_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_name", sa.String(255), nullable=False),
        sa.Column("relationship", sa.String(100), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("alternate_phone", sa.String(20), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            r"phone ~ '^[\+]?[0-9\s\-\(\)]{7,20}$'", name="ck_employee_emergency_contacts_phone_format"
        ),
        sa.CheckConstraint(
            r"alternate_phone IS NULL OR alternate_phone ~ '^[\+]?[0-9\s\-\(\)]{7,20}$'",
            name="ck_employee_emergency_contacts_alternate_phone_format",
        ),
        sa.CheckConstraint(
            r"email IS NULL OR email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'",
            name="ck_employee_emergency_contacts_email_format",
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE",
            name="ck_employee_emergency_contacts_soft_delete_check",
        ),
    )
    op.create_index(
        "idx_emergency_contacts_tenant_user",
        "employee_emergency_contacts",
        ["tenant_id", "user_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 11. shift_patterns (created before employee_invitations because invitations reference it)
    op.create_table(
        "shift_patterns",
        sa.Column("pattern_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("pattern_name", sa.String(100), nullable=False),
        sa.Column("shift_type", _pg_enum("shift_type"), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("break_duration", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("is_overnight", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("break_duration >= 0", name="ck_shift_patterns_break_duration_valid"),
        sa.CheckConstraint(
            "is_overnight = TRUE OR start_time < end_time", name="ck_shift_patterns_shift_time_valid"
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_shift_patterns_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_shift_patterns_tenant_name_active",
        "shift_patterns",
        ["tenant_id", "pattern_name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 12. employee_invitations
    op.create_table(
        "employee_invitations",
        sa.Column(
            "invitation_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("invited_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.role_id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "department_id",
            sa.Integer(),
            sa.ForeignKey("departments.department_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("supervisor_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "shift_pattern_id",
            sa.Integer(),
            sa.ForeignKey("shift_patterns.pattern_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "employee_type",
            _pg_enum("employee_type"),
            nullable=False,
            server_default=sa.text("'full_time'::employee_type"),
        ),
        sa.Column("job_title", sa.String(100), nullable=True),
        sa.Column(
            "status",
            _pg_enum("invitation_status"),
            nullable=False,
            server_default=sa.text("'pending'::invitation_status"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "accepted_user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(r"email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'", name="ck_employee_invitations_email_format"),
    )
    op.create_index("uq_invitations_token_hash", "employee_invitations", ["token_hash"], unique=True)
    op.create_index(
        "idx_invitations_tenant_email_status",
        "employee_invitations",
        ["tenant_id", "email", "status"],
    )
    op.create_index(
        "idx_invitations_tenant_status_expires",
        "employee_invitations",
        ["tenant_id", "status", "expires_at"],
    )

    # 13. shift_assignments
    op.create_table(
        "shift_assignments",
        sa.Column("assignment_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "pattern_id",
            sa.Integer(),
            sa.ForeignKey("shift_patterns.pattern_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("effective_from", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_shift_assignments_dates_valid",
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_shift_assignments_soft_delete_check"
        ),
    )
    op.create_index(
        "idx_shift_assignments_tenant_user_dates",
        "shift_assignments",
        ["tenant_id", "user_id", sa.text("effective_from DESC")],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_shift_assignments_tenant_pattern",
        "shift_assignments",
        ["tenant_id", "pattern_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 14. holiday_calendar
    op.create_table(
        "holiday_calendar",
        sa.Column("holiday_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("holiday_name", sa.String(100), nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("is_recurring", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("applies_to_all", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "department_id",
            sa.Integer(),
            sa.ForeignKey("departments.department_id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "year",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("EXTRACT(YEAR FROM CURRENT_DATE)::integer"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("year >= 2020 AND year <= 2099", name="ck_holiday_calendar_year_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_holiday_calendar_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_holiday_tenant_date_dept_active",
        "holiday_calendar",
        ["tenant_id", "holiday_date", "department_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_holiday_tenant_year_date",
        "holiday_calendar",
        ["tenant_id", "year", "holiday_date"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 15. attendance_records
    op.create_table(
        "attendance_records",
        sa.Column("attendance_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("clock_in_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("clock_out_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("break_duration", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total_hours", sa.Numeric(5, 2), nullable=True),
        sa.Column("overtime_hours", sa.Numeric(5, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("date", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column(
            "status",
            _pg_enum("attendance_status"),
            nullable=False,
            server_default=sa.text("'present'::attendance_status"),
        ),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("location", sa.String(255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "clock_out_time IS NULL OR clock_out_time > clock_in_time",
            name="ck_attendance_records_clock_times_valid",
        ),
        sa.CheckConstraint("break_duration >= 0", name="ck_attendance_records_break_duration_valid"),
        sa.CheckConstraint(
            "total_hours IS NULL OR total_hours >= 0", name="ck_attendance_records_total_hours_valid"
        ),
        sa.CheckConstraint("overtime_hours >= 0", name="ck_attendance_records_overtime_hours_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_attendance_records_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_attendance_tenant_user_date_active",
        "attendance_records",
        ["tenant_id", "user_id", "date"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_attendance_tenant_user_date_desc",
        "attendance_records",
        ["tenant_id", "user_id", sa.text("date DESC")],
    )
    op.create_index(
        "idx_attendance_tenant_date_status",
        "attendance_records",
        ["tenant_id", sa.text("date DESC"), "status"],
    )

    # 16. time_corrections
    op.create_table(
        "time_corrections",
        sa.Column("correction_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "attendance_id",
            sa.Integer(),
            sa.ForeignKey("attendance_records.attendance_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("original_clock_in", sa.DateTime(timezone=True), nullable=True),
        sa.Column("original_clock_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("corrected_clock_in", sa.DateTime(timezone=True), nullable=True),
        sa.Column("corrected_clock_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "status",
            _pg_enum("correction_status"),
            nullable=False,
            server_default=sa.text("'draft'::correction_status"),
        ),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "corrected_clock_in IS NOT NULL OR corrected_clock_out IS NOT NULL",
            name="ck_time_corrections_correction_required",
        ),
        sa.CheckConstraint(
            "corrected_clock_out IS NULL OR corrected_clock_in IS NULL "
            "OR corrected_clock_out > corrected_clock_in",
            name="ck_time_corrections_corrected_times_valid",
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_time_corrections_soft_delete_check"
        ),
    )
    op.create_index(
        "idx_time_corrections_tenant_user_status",
        "time_corrections",
        ["tenant_id", "user_id", "status"],
    )
    op.create_index(
        "idx_time_corrections_tenant_attendance",
        "time_corrections",
        ["tenant_id", "attendance_id"],
    )

    # 17. overtime_records
    op.create_table(
        "overtime_records",
        sa.Column("overtime_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "attendance_id",
            sa.Integer(),
            sa.ForeignKey("attendance_records.attendance_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("overtime_hours", sa.Numeric(5, 2), nullable=False),
        sa.Column("overtime_rate", sa.Numeric(5, 2), nullable=False, server_default=sa.text("1.50")),
        sa.Column("overtime_amount", sa.Numeric(10, 2), nullable=True),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column(
            "status",
            _pg_enum("overtime_status"),
            nullable=False,
            server_default=sa.text("'pending'::overtime_status"),
        ),
        sa.Column("comments", sa.String(255), nullable=True),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("overtime_hours > 0", name="ck_overtime_records_hours_valid"),
        sa.CheckConstraint("overtime_rate > 0", name="ck_overtime_records_rate_valid"),
        sa.CheckConstraint(
            "overtime_amount IS NULL OR overtime_amount >= 0", name="ck_overtime_records_amount_valid"
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_overtime_records_soft_delete_check"
        ),
    )
    op.create_index(
        "idx_overtime_tenant_user_date_desc",
        "overtime_records",
        ["tenant_id", "user_id", sa.text("date DESC")],
    )
    op.create_index(
        "idx_overtime_tenant_status_date",
        "overtime_records",
        ["tenant_id", "status", sa.text("date DESC")],
    )
    op.create_index(
        "idx_overtime_tenant_attendance",
        "overtime_records",
        ["tenant_id", "attendance_id"],
    )

    # 18. leave_policies
    op.create_table(
        "leave_policies",
        sa.Column("policy_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("employee_type", _pg_enum("employee_type"), nullable=False),
        sa.Column("leave_type", _pg_enum("leave_type"), nullable=False),
        sa.Column("annual_allocation", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("carry_forward_limit", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_consecutive_days", sa.Integer(), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("approval_levels", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("accrual_rate", sa.Numeric(10, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("effective_from", sa.Date(), nullable=False, server_default=sa.func.current_date()),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("annual_allocation >= 0", name="ck_leave_policies_allocation_valid"),
        sa.CheckConstraint("carry_forward_limit >= 0", name="ck_leave_policies_carry_forward_valid"),
        sa.CheckConstraint(
            "max_consecutive_days IS NULL OR max_consecutive_days > 0",
            name="ck_leave_policies_max_days_valid",
        ),
        sa.CheckConstraint(
            "approval_levels >= 1 AND approval_levels <= 5", name="ck_leave_policies_approval_levels_valid"
        ),
        sa.CheckConstraint("accrual_rate >= 0", name="ck_leave_policies_accrual_rate_valid"),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_leave_policies_dates_valid",
        ),
        sa.CheckConstraint("version >= 1", name="ck_leave_policies_version_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_leave_policies_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_leave_policies_tenant_type_eff_active",
        "leave_policies",
        ["tenant_id", "employee_type", "leave_type", "effective_from"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 19. leave_balances
    op.create_table(
        "leave_balances",
        sa.Column("balance_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("leave_type", _pg_enum("leave_type"), nullable=False),
        sa.Column("allocated_days", sa.Numeric(10, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("used_days", sa.Numeric(10, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("carried_forward", sa.Numeric(10, 2), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "year",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("EXTRACT(YEAR FROM CURRENT_DATE)::integer"),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("allocated_days >= 0", name="ck_leave_balances_allocated_days_valid"),
        sa.CheckConstraint("used_days >= 0", name="ck_leave_balances_used_days_valid"),
        sa.CheckConstraint("carried_forward >= 0", name="ck_leave_balances_carried_forward_valid"),
        sa.CheckConstraint("year >= 2020 AND year <= 2099", name="ck_leave_balances_year_valid"),
        sa.CheckConstraint("version >= 1", name="ck_leave_balances_version_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_leave_balances_soft_delete_check"
        ),
    )
    op.create_index(
        "uq_leave_balances_tenant_user_type_year_active",
        "leave_balances",
        ["tenant_id", "user_id", "leave_type", "year"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_leave_balances_tenant_year_user",
        "leave_balances",
        ["tenant_id", "year", "user_id"],
    )

    # 20. leave_requests
    op.create_table(
        "leave_requests",
        sa.Column("leave_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("leave_type", _pg_enum("leave_type"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("days_requested", sa.Numeric(5, 2), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "status",
            _pg_enum("leave_request_status"),
            nullable=False,
            server_default=sa.text("'draft'::leave_request_status"),
        ),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column("attachment_url", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("end_date >= start_date", name="ck_leave_requests_dates_valid"),
        sa.CheckConstraint("days_requested > 0", name="ck_leave_requests_days_requested_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE", name="ck_leave_requests_soft_delete_check"
        ),
    )
    op.create_index(
        "idx_leave_requests_tenant_status_start",
        "leave_requests",
        ["tenant_id", "status", "start_date"],
    )
    op.create_index(
        "idx_leave_requests_tenant_user_dates",
        "leave_requests",
        ["tenant_id", "user_id", sa.text("start_date DESC"), "end_date"],
    )
    op.create_index(
        "idx_leave_requests_pending",
        "leave_requests",
        ["tenant_id", "user_id", "leave_id"],
        postgresql_where=sa.text("status = 'under_review' AND deleted_at IS NULL"),
    )

    # 21. leave_approval_workflow
    op.create_table(
        "leave_approval_workflow",
        sa.Column("workflow_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "leave_id",
            sa.Integer(),
            sa.ForeignKey("leave_requests.leave_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("approver_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            _pg_enum("leave_request_status"),
            nullable=False,
            server_default=sa.text("'under_review'::leave_request_status"),
        ),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column("action_taken_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("level >= 1 AND level <= 5", name="ck_leave_approval_workflow_level_valid"),
        sa.CheckConstraint(
            "deleted_at IS NULL OR is_active = FALSE",
            name="ck_leave_approval_workflow_soft_delete_check",
        ),
    )
    op.create_index(
        "uq_leave_workflow_tenant_leave_approver_level_active",
        "leave_approval_workflow",
        ["tenant_id", "leave_id", "approver_id", "level"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "idx_leave_workflow_tenant_approver_status",
        "leave_approval_workflow",
        ["tenant_id", "approver_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 22. system_logs
    op.create_table(
        "system_logs",
        sa.Column("log_id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", _pg_enum("system_action"), nullable=False),
        sa.Column("table_affected", sa.String(64), nullable=True),
        sa.Column("record_id", sa.String(64), nullable=True),
        sa.Column("old_values", postgresql.JSONB(), nullable=True),
        sa.Column("new_values", postgresql.JSONB(), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "idx_system_logs_tenant_timestamp_desc",
        "system_logs",
        ["tenant_id", sa.text("timestamp DESC")],
    )
    op.create_index(
        "idx_system_logs_tenant_user_timestamp",
        "system_logs",
        ["tenant_id", "user_id", sa.text("timestamp DESC")],
    )
    op.create_index(
        "idx_system_logs_tenant_action_timestamp",
        "system_logs",
        ["tenant_id", "action", sa.text("timestamp DESC")],
    )

    # 23. refresh_tokens
    op.create_table(
        "refresh_tokens",
        sa.Column(
            "token_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column(
            "family_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "replaced_by_token_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("refresh_tokens.token_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("user_agent", sa.String(512), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("uq_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)
    op.create_index(
        "idx_refresh_tokens_tenant_user_active",
        "refresh_tokens",
        ["tenant_id", "user_id", sa.text("expires_at DESC")],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index("idx_refresh_tokens_tenant_family", "refresh_tokens", ["tenant_id", "family_id"])

    # 24. password_reset_tokens
    op.create_table(
        "password_reset_tokens",
        sa.Column(
            "reset_token_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_password_reset_tokens_hash", "password_reset_tokens", ["token_hash"], unique=True
    )
    op.create_index(
        "idx_password_reset_tenant_user",
        "password_reset_tokens",
        ["tenant_id", "user_id", sa.text("created_at DESC")],
    )

    # 25. webauthn_credentials
    op.create_table(
        "webauthn_credentials",
        sa.Column(
            "credential_pk",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("credential_id", sa.LargeBinary(), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("sign_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("aaguid", sa.String(64), nullable=True),
        sa.Column("device_name", sa.String(128), nullable=True),
        sa.Column("transports", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("backed_up", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("sign_count >= 0", name="ck_webauthn_credentials_sign_count_non_negative"),
    )
    op.create_index("uq_webauthn_credential_id", "webauthn_credentials", ["credential_id"], unique=True)
    op.create_index("idx_webauthn_tenant_user", "webauthn_credentials", ["tenant_id", "user_id"])

    # 26. idempotency_keys
    op.create_table(
        "idempotency_keys",
        sa.Column(
            "idempotency_id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("path", sa.String(255), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        sa.Column("response_headers", postgresql.JSONB(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_idempotency_tenant_key_method_path",
        "idempotency_keys",
        ["tenant_id", "idempotency_key", "method", "path"],
        unique=True,
    )
    op.create_index("idx_idempotency_expires_at", "idempotency_keys", ["expires_at"])

    # 27. attendance_summary Materialized View + unique index for CONCURRENTLY refresh
    op.execute(
        """
        CREATE MATERIALIZED VIEW attendance_summary AS
        SELECT
            ar.tenant_id,
            ar.user_id,
            ar.date AS attendance_summary_date,
            u.employee_id,
            (u.first_name || ' ' || u.last_name) AS full_name,
            d.department_name,
            ar.status,
            ar.total_hours,
            ar.overtime_hours,
            ar.clock_in_time,
            ar.clock_out_time,
            u.supervisor_id,
            CASE
                WHEN sup.user_id IS NOT NULL
                THEN (sup.first_name || ' ' || sup.last_name)
                ELSE NULL
            END AS supervisor_name,
            ar.is_active,
            ar.created_at,
            ar.updated_at
        FROM attendance_records ar
        INNER JOIN users u
            ON u.user_id = ar.user_id AND u.tenant_id = ar.tenant_id
        LEFT JOIN departments d
            ON d.department_id = u.department_id AND d.tenant_id = ar.tenant_id
        LEFT JOIN users sup
            ON sup.user_id = u.supervisor_id AND sup.tenant_id = ar.tenant_id
        WHERE ar.deleted_at IS NULL
        WITH DATA;
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_attendance_summary_tenant_user_date
            ON attendance_summary (tenant_id, user_id, attendance_summary_date);
        """
    )
    op.execute(
        """
        CREATE INDEX idx_attendance_summary_tenant_date
            ON attendance_summary (tenant_id, attendance_summary_date DESC);
        """
    )

    # 28. PostgreSQL Row-Level Security (RLS) on every tenant-scoped table
    for table_name in TENANT_SCOPED_TABLES:
        op.execute(f'ALTER TABLE "{table_name}" ENABLE ROW LEVEL SECURITY;')
        op.execute(f'ALTER TABLE "{table_name}" FORCE ROW LEVEL SECURITY;')
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table_name} ON "{table_name}"
                USING (
                    tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
                )
                WITH CHECK (
                    tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
                );
            """
        )

    # 29. Grant least-privilege runtime permissions to optional non-BYPASSRLS role `eas_app` if present
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eas_app') THEN
                GRANT USAGE ON SCHEMA public TO eas_app;
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO eas_app;
                GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO eas_app;
                GRANT SELECT ON attendance_summary TO eas_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    bind = op.get_bind()

    # 1. Drop RLS policies
    for table_name in reversed(TENANT_SCOPED_TABLES):
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation_{table_name} ON "{table_name}";')
        op.execute(f'ALTER TABLE "{table_name}" NO FORCE ROW LEVEL SECURITY;')
        op.execute(f'ALTER TABLE "{table_name}" DISABLE ROW LEVEL SECURITY;')

    # 2. Drop materialized view
    op.execute("DROP MATERIALIZED VIEW IF EXISTS attendance_summary;")

    # 3. Drop circular FK before dropping tables
    op.drop_constraint("fk_users_department_id_departments", "users", type_="foreignkey")

    # 4. Drop tables in reverse dependency order
    tables_drop_order = (
        "idempotency_keys",
        "webauthn_credentials",
        "password_reset_tokens",
        "refresh_tokens",
        "system_logs",
        "leave_approval_workflow",
        "leave_requests",
        "leave_balances",
        "leave_policies",
        "overtime_records",
        "time_corrections",
        "attendance_records",
        "holiday_calendar",
        "shift_assignments",
        "employee_invitations",
        "shift_patterns",
        "employee_emergency_contacts",
        "employee_hierarchy",
        "user_departments",
        "user_roles",
        "roles",
        "departments",
        "users",
        "tenants",
    )
    for table_name in tables_drop_order:
        op.drop_table(table_name)

    # 5. Drop sequence
    op.execute("DROP SEQUENCE IF EXISTS employee_id_seq;")

    # 6. Drop PostgreSQL ENUM types
    for enum_name, values in reversed(ENUM_DEFINITIONS):
        postgresql.ENUM(*values, name=enum_name).drop(bind, checkfirst=True)
