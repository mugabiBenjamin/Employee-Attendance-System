"""SQLAlchemy 2.0 Declarative Bases, naming conventions, mixins, and PG ENUM helpers."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, MetaData, func, text
from sqlalchemy.dialects.postgresql import ENUM as PG_ENUM
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domain.enums import (
    AttendanceStatus,
    CorrectionStatus,
    EmployeeType,
    InvitationStatus,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    RoleName,
    ShiftType,
    SystemAction,
    TenantPlan,
)

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Primary declarative base for all writable PostgreSQL tables."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ReadModelBase(DeclarativeBase):
    """Separate declarative base for PostgreSQL materialized views / read models.

    Keeping read models off ``Base.metadata`` guarantees ``Base.metadata.create_all`` and
    Alembic autogenerate never attempt to manage materialized views as regular tables.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def make_pg_enum(enum_cls: type[StrEnum], pg_name: str) -> PG_ENUM:
    """Create a PostgreSQL ENUM column type bound to a Python ``StrEnum``."""
    return PG_ENUM(
        enum_cls,
        name=pg_name,
        values_callable=lambda cls: [member.value for member in cls],
        create_type=False,
        validate_strings=True,
    )


# Canonical mapping of PostgreSQL ENUM type names to domain StrEnum classes.
PG_ENUM_DEFINITIONS: tuple[tuple[str, type[StrEnum]], ...] = (
    ("tenant_plan", TenantPlan),
    ("invitation_status", InvitationStatus),
    ("attendance_status", AttendanceStatus),
    ("leave_request_status", LeaveRequestStatus),
    ("leave_type", LeaveType),
    ("correction_status", CorrectionStatus),
    ("overtime_status", OvertimeStatus),
    ("employee_type", EmployeeType),
    ("shift_type", ShiftType),
    ("system_action", SystemAction),
    ("role_name", RoleName),
)

PG_ENUMS: dict[str, PG_ENUM] = {
    pg_name: make_pg_enum(enum_cls, pg_name) for pg_name, enum_cls in PG_ENUM_DEFINITIONS
}


class TenantScopedMixin:
    """Mixin adding mandatory ``tenant_id`` foreign key for PostgreSQL RLS isolation."""

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        nullable=False,
    )


class TimestampMixin:
    """Mixin adding timezone-aware ``created_at`` and ``updated_at`` audit timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SoftDeleteMixin:
    """Mixin adding soft-delete flags (``is_active``, ``deleted_at``)."""

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )


def soft_delete_check_sql() -> Any:
    """Standard SQL CHECK expression ensuring soft-deleted rows are inactive."""
    return "deleted_at IS NULL OR is_active = FALSE"
