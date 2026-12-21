"""Attendance, shift, holiday, time correction, overtime, and summary view ORM models."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import (
    AttendanceStatus,
    CorrectionStatus,
    OvertimeStatus,
    ShiftType,
)
from app.infrastructure.db.base import (
    PG_ENUMS,
    Base,
    ReadModelBase,
    SoftDeleteMixin,
    TenantScopedMixin,
    TimestampMixin,
    soft_delete_check_sql,
)


class ShiftPatternModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Reusable work shift schedule template."""

    __tablename__ = "shift_patterns"

    pattern_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pattern_name: Mapped[str] = mapped_column(String(100), nullable=False)
    shift_type: Mapped[ShiftType] = mapped_column(PG_ENUMS["shift_type"], nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    break_duration: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    is_overnight: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    __table_args__ = (
        CheckConstraint("break_duration >= 0", name="break_duration_valid"),
        CheckConstraint("is_overnight = TRUE OR start_time < end_time", name="shift_time_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_shift_patterns_tenant_name_active",
            "tenant_id",
            "pattern_name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class ShiftAssignmentModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Time-bounded assignment of an employee to a shift pattern."""

    __tablename__ = "shift_assignments"

    assignment_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    pattern_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("shift_patterns.pattern_id", ondelete="CASCADE"),
        nullable=False,
    )
    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=func.current_date(),
    )
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="assignment_dates_valid",
        ),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_shift_assignments_tenant_user_dates",
            "tenant_id",
            "user_id",
            text("effective_from DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_shift_assignments_tenant_pattern",
            "tenant_id",
            "pattern_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class HolidayCalendarModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Tenant-wide or department-specific holiday entry."""

    __tablename__ = "holiday_calendar"

    holiday_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    holiday_name: Mapped[str] = mapped_column(String(100), nullable=False)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_recurring: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    applies_to_all: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    department_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("departments.department_id", ondelete="CASCADE"),
        nullable=True,
    )
    year: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("EXTRACT(YEAR FROM CURRENT_DATE)::integer"),
    )

    __table_args__ = (
        CheckConstraint("year >= 2020 AND year <= 2099", name="year_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_holiday_tenant_date_dept_active",
            "tenant_id",
            "holiday_date",
            "department_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_holiday_tenant_year_date",
            "tenant_id",
            "year",
            "holiday_date",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class AttendanceRecordModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Daily employee clock-in / clock-out attendance record."""

    __tablename__ = "attendance_records"

    attendance_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    clock_in_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    clock_out_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    break_duration: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    total_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    overtime_hours: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0"),
    )
    date: Mapped[date] = mapped_column(Date, nullable=False, server_default=func.current_date())
    status: Mapped[AttendanceStatus] = mapped_column(
        PG_ENUMS["attendance_status"],
        nullable=False,
        default=AttendanceStatus.PRESENT,
        server_default=text("'present'::attendance_status"),
    )
    ip_address: Mapped[str | None] = mapped_column(INET, nullable=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "clock_out_time IS NULL OR clock_out_time > clock_in_time",
            name="clock_times_valid",
        ),
        CheckConstraint("break_duration >= 0", name="break_duration_valid"),
        CheckConstraint("total_hours IS NULL OR total_hours >= 0", name="total_hours_valid"),
        CheckConstraint("overtime_hours >= 0", name="overtime_hours_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_attendance_tenant_user_date_active",
            "tenant_id",
            "user_id",
            "date",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_attendance_tenant_user_date_desc",
            "tenant_id",
            "user_id",
            text("date DESC"),
        ),
        Index(
            "idx_attendance_tenant_date_status",
            "tenant_id",
            text("date DESC"),
            "status",
        ),
    )


class TimeCorrectionModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Employee request to amend a recorded clock-in or clock-out timestamp."""

    __tablename__ = "time_corrections"

    correction_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("attendance_records.attendance_id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    original_clock_in: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    original_clock_out: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    corrected_clock_in: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    corrected_clock_out: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[CorrectionStatus] = mapped_column(
        PG_ENUMS["correction_status"],
        nullable=False,
        default=CorrectionStatus.DRAFT,
        server_default=text("'draft'::correction_status"),
    )
    approved_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "corrected_clock_in IS NOT NULL OR corrected_clock_out IS NOT NULL",
            name="correction_required",
        ),
        CheckConstraint(
            "corrected_clock_out IS NULL OR corrected_clock_in IS NULL "
            "OR corrected_clock_out > corrected_clock_in",
            name="corrected_times_valid",
        ),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_time_corrections_tenant_user_status",
            "tenant_id",
            "user_id",
            "status",
        ),
        Index(
            "idx_time_corrections_tenant_attendance",
            "tenant_id",
            "attendance_id",
        ),
    )


class OvertimeRecordModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Overtime hours claim tied to an attendance record."""

    __tablename__ = "overtime_records"

    overtime_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("attendance_records.attendance_id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    overtime_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    overtime_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("1.50"),
        server_default=text("1.50"),
    )
    overtime_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[OvertimeStatus] = mapped_column(
        PG_ENUMS["overtime_status"],
        nullable=False,
        default=OvertimeStatus.PENDING,
        server_default=text("'pending'::overtime_status"),
    )
    comments: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("overtime_hours > 0", name="overtime_hours_valid"),
        CheckConstraint("overtime_rate > 0", name="overtime_rate_valid"),
        CheckConstraint(
            "overtime_amount IS NULL OR overtime_amount >= 0",
            name="overtime_amount_valid",
        ),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_overtime_tenant_user_date_desc",
            "tenant_id",
            "user_id",
            text("date DESC"),
        ),
        Index(
            "idx_overtime_tenant_status_date",
            "tenant_id",
            "status",
            text("date DESC"),
        ),
        Index("idx_overtime_tenant_attendance", "tenant_id", "attendance_id"),
    )


class AttendanceSummaryView(ReadModelBase):
    """Read-only SQLAlchemy mapping for the ``attendance_summary`` materialized view.

    Refreshed asynchronously via ``REFRESH MATERIALIZED VIEW CONCURRENTLY attendance_summary``
    using the unique index ``(tenant_id, user_id, attendance_summary_date)``.
    """

    __tablename__ = "attendance_summary"
    __table_args__ = ({"info": {"is_view": True}},)

    tenant_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attendance_summary_date: Mapped[date] = mapped_column(Date, primary_key=True)
    employee_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    full_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    department_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[AttendanceStatus | None] = mapped_column(
        PG_ENUMS["attendance_status"],
        nullable=True,
    )
    total_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    overtime_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    clock_in_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clock_out_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supervisor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supervisor_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
