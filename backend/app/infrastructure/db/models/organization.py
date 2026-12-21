"""Organization & identity ORM models (users, roles, departments, hierarchy, invitations)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Sequence,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import EmployeeType, InvitationStatus, RoleName
from app.infrastructure.db.base import (
    PG_ENUMS,
    Base,
    SoftDeleteMixin,
    TenantScopedMixin,
    TimestampMixin,
    soft_delete_check_sql,
)

employee_id_seq = Sequence("employee_id_seq", start=1, increment=1, metadata=Base.metadata)


class UserModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Multi-tenant employee/user account."""

    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'EMP' || LPAD(nextval('employee_id_seq')::TEXT, 6, '0')"),
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(25), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    hire_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=func.current_date(),
    )
    employee_type: Mapped[EmployeeType] = mapped_column(
        PG_ENUMS["employee_type"],
        nullable=False,
        default=EmployeeType.FULL_TIME,
        server_default=text("'full_time'::employee_type"),
    )
    salary: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    supervisor_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    department_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("departments.department_id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    is_email_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user_roles: Mapped[list[UserRoleModel]] = relationship(
        "UserRoleModel",
        back_populates="user",
        foreign_keys="[UserRoleModel.user_id]",
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint(r"email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'", name="email_format"),
        CheckConstraint(
            r"phone IS NULL OR phone ~ '^[\+]?[0-9\s\-\(\)]{1,25}$'",
            name="phone_format",
        ),
        CheckConstraint("hire_date <= CURRENT_DATE", name="hire_date_valid"),
        CheckConstraint("salary IS NULL OR salary >= 0", name="salary_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_users_tenant_email_active",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_users_tenant_employee_id_active",
            "tenant_id",
            "employee_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_users_tenant_department",
            "tenant_id",
            "department_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_users_tenant_supervisor",
            "tenant_id",
            "supervisor_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class RoleModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Tenant-scoped RBAC role definition."""

    __tablename__ = "roles"

    role_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role_name: Mapped[RoleName] = mapped_column(PG_ENUMS["role_name"], nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    permissions: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    user_roles: Mapped[list[UserRoleModel]] = relationship(
        "UserRoleModel",
        back_populates="role",
        foreign_keys="[UserRoleModel.role_id]",
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint("jsonb_typeof(permissions) = 'object'", name="permissions_is_object"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_roles_tenant_name_active",
            "tenant_id",
            "role_name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class UserRoleModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Many-to-many assignment of roles to users within a tenant."""

    __tablename__ = "user_roles"

    user_role_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.role_id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    assigned_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )

    user: Mapped[UserModel] = relationship(
        "UserModel",
        back_populates="user_roles",
        foreign_keys=[user_id],
    )
    role: Mapped[RoleModel] = relationship(
        "RoleModel",
        back_populates="user_roles",
        foreign_keys=[role_id],
    )

    __table_args__ = (
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_user_roles_tenant_user_role_active",
            "tenant_id",
            "user_id",
            "role_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("idx_user_roles_tenant_role", "tenant_id", "role_id"),
    )


class DepartmentModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Tenant-scoped organizational department."""

    __tablename__ = "departments"

    department_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    department_name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    supervisor_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    budget: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        CheckConstraint("budget IS NULL OR budget >= 0", name="budget_valid"),
        CheckConstraint("length(trim(department_name)) > 0", name="department_name_not_empty"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_departments_tenant_name_active",
            "tenant_id",
            "department_name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_departments_tenant_supervisor",
            "tenant_id",
            "supervisor_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class UserDepartmentModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Authoritative user-to-department membership (with single primary department invariant)."""

    __tablename__ = "user_departments"

    user_department_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    department_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("departments.department_id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    assigned_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    __table_args__ = (
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_user_departments_tenant_user_dept_active",
            "tenant_id",
            "user_id",
            "department_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_user_departments_one_primary",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("is_primary = true AND deleted_at IS NULL"),
        ),
        Index(
            "idx_user_departments_tenant_dept",
            "tenant_id",
            "department_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class EmployeeHierarchyModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Directed reporting relationship between employee and supervisor."""

    __tablename__ = "employee_hierarchy"

    hierarchy_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    supervisor_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=func.current_date(),
    )
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint("level >= 1 AND level <= 10", name="level_valid"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="hierarchy_dates_valid",
        ),
        CheckConstraint("employee_id != supervisor_id", name="no_self_reporting"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_hierarchy_tenant_employee",
            "tenant_id",
            "employee_id",
            text("effective_from DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_hierarchy_tenant_supervisor",
            "tenant_id",
            "supervisor_id",
            "employee_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class EmployeeEmergencyContactModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Employee emergency contact details."""

    __tablename__ = "employee_emergency_contacts"

    contact_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    contact_name: Mapped[str] = mapped_column(String(255), nullable=False)
    relationship_type: Mapped[str] = mapped_column("relationship", String(100), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    alternate_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_primary: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    __table_args__ = (
        CheckConstraint(r"phone ~ '^[\+]?[0-9\s\-\(\)]{7,20}$'", name="phone_format"),
        CheckConstraint(
            r"alternate_phone IS NULL OR alternate_phone ~ '^[\+]?[0-9\s\-\(\)]{7,20}$'",
            name="alternate_phone_format",
        ),
        CheckConstraint(
            r"email IS NULL OR email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'",
            name="email_format",
        ),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_emergency_contacts_tenant_user",
            "tenant_id",
            "user_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class EmployeeInvitationModel(TenantScopedMixin, TimestampMixin, Base):
    """Single-use hashed employee invitation for multi-tenant onboarding."""

    __tablename__ = "employee_invitations"

    invitation_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    invited_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.role_id", ondelete="RESTRICT"),
        nullable=False,
    )
    department_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("departments.department_id", ondelete="SET NULL"),
        nullable=True,
    )
    supervisor_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    shift_pattern_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("shift_patterns.pattern_id", ondelete="SET NULL"),
        nullable=True,
    )
    employee_type: Mapped[EmployeeType] = mapped_column(
        PG_ENUMS["employee_type"],
        nullable=False,
        default=EmployeeType.FULL_TIME,
        server_default=text("'full_time'::employee_type"),
    )
    job_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[InvitationStatus] = mapped_column(
        PG_ENUMS["invitation_status"],
        nullable=False,
        default=InvitationStatus.PENDING,
        server_default=text("'pending'::invitation_status"),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(r"email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'", name="email_format"),
        Index("uq_invitations_token_hash", "token_hash", unique=True),
        Index("idx_invitations_tenant_email_status", "tenant_id", "email", "status"),
        Index("idx_invitations_tenant_status_expires", "tenant_id", "status", "expires_at"),
    )
