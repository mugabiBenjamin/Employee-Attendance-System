"""Leave management ORM models (policies, balances, requests, approval workflow)."""

from __future__ import annotations

from datetime import date, datetime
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
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import EmployeeType, LeaveRequestStatus, LeaveType
from app.infrastructure.db.base import (
    PG_ENUMS,
    Base,
    SoftDeleteMixin,
    TenantScopedMixin,
    TimestampMixin,
    soft_delete_check_sql,
)


class LeavePolicyModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Tenant leave accrual and approval rules per employee type and leave category."""

    __tablename__ = "leave_policies"

    policy_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_type: Mapped[EmployeeType] = mapped_column(PG_ENUMS["employee_type"], nullable=False)
    leave_type: Mapped[LeaveType] = mapped_column(PG_ENUMS["leave_type"], nullable=False)
    annual_allocation: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    carry_forward_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    max_consecutive_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requires_approval: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    approval_levels: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    accrual_rate: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0"),
    )
    effective_from: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=func.current_date(),
    )
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    __table_args__ = (
        CheckConstraint("annual_allocation >= 0", name="allocation_valid"),
        CheckConstraint("carry_forward_limit >= 0", name="carry_forward_valid"),
        CheckConstraint(
            "max_consecutive_days IS NULL OR max_consecutive_days > 0",
            name="max_days_valid",
        ),
        CheckConstraint(
            "approval_levels >= 1 AND approval_levels <= 5",
            name="approval_levels_valid",
        ),
        CheckConstraint("accrual_rate >= 0", name="accrual_rate_valid"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="policy_dates_valid",
        ),
        CheckConstraint("version >= 1", name="version_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_leave_policies_tenant_type_eff_active",
            "tenant_id",
            "employee_type",
            "leave_type",
            "effective_from",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class LeaveBalanceModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Per-user annual leave balance with optimistic locking ``version``."""

    __tablename__ = "leave_balances"

    balance_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    leave_type: Mapped[LeaveType] = mapped_column(PG_ENUMS["leave_type"], nullable=False)
    allocated_days: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0"),
    )
    used_days: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0"),
    )
    carried_forward: Mapped[Decimal] = mapped_column(
        Numeric(10, 2),
        nullable=False,
        default=Decimal("0.00"),
        server_default=text("0"),
    )
    year: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("EXTRACT(YEAR FROM CURRENT_DATE)::integer"),
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    __table_args__ = (
        CheckConstraint("allocated_days >= 0", name="allocated_days_valid"),
        CheckConstraint("used_days >= 0", name="used_days_valid"),
        CheckConstraint("carried_forward >= 0", name="carried_forward_valid"),
        CheckConstraint("year >= 2020 AND year <= 2099", name="year_valid"),
        CheckConstraint("version >= 1", name="version_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_leave_balances_tenant_user_type_year_active",
            "tenant_id",
            "user_id",
            "leave_type",
            "year",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_leave_balances_tenant_year_user",
            "tenant_id",
            "year",
            "user_id",
        ),
    )


class LeaveRequestModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Employee leave request with composite indexes aligned to approval and overlap queries."""

    __tablename__ = "leave_requests"

    leave_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    leave_type: Mapped[LeaveType] = mapped_column(PG_ENUMS["leave_type"], nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    days_requested: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[LeaveRequestStatus] = mapped_column(
        PG_ENUMS["leave_request_status"],
        nullable=False,
        default=LeaveRequestStatus.DRAFT,
        server_default=text("'draft'::leave_request_status"),
    )
    approved_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachment_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="leave_dates_valid"),
        CheckConstraint("days_requested > 0", name="days_requested_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "idx_leave_requests_tenant_status_start",
            "tenant_id",
            "status",
            "start_date",
        ),
        Index(
            "idx_leave_requests_tenant_user_dates",
            "tenant_id",
            "user_id",
            text("start_date DESC"),
            "end_date",
        ),
        Index(
            "idx_leave_requests_pending",
            "tenant_id",
            "user_id",
            "leave_id",
            postgresql_where=text("status = 'under_review' AND deleted_at IS NULL"),
        ),
    )


class LeaveApprovalWorkflowModel(TenantScopedMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Multi-level approval step for a leave request."""

    __tablename__ = "leave_approval_workflow"

    workflow_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    leave_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leave_requests.leave_id", ondelete="CASCADE"),
        nullable=False,
    )
    approver_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[LeaveRequestStatus] = mapped_column(
        PG_ENUMS["leave_request_status"],
        nullable=False,
        default=LeaveRequestStatus.UNDER_REVIEW,
        server_default=text("'under_review'::leave_request_status"),
    )
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("level >= 1 AND level <= 5", name="level_valid"),
        CheckConstraint(soft_delete_check_sql(), name="soft_delete_check"),
        Index(
            "uq_leave_workflow_tenant_leave_approver_level_active",
            "tenant_id",
            "leave_id",
            "approver_id",
            "level",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "idx_leave_workflow_tenant_approver_status",
            "tenant_id",
            "approver_id",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )
