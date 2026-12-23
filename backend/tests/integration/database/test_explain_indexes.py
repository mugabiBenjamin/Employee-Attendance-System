"""Integration tests verifying EXPLAIN (FORMAT JSON) index plans on hot queries."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from app.domain.enums import (
    AttendanceStatus,
    EmployeeType,
    LeaveRequestStatus,
    LeaveType,
    SystemAction,
    TenantPlan,
)
from app.infrastructure.db.models import (
    AttendanceRecordModel,
    LeaveRequestModel,
    SystemLogModel,
    TenantModel,
    UserModel,
)
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from sqlalchemy import text


def _collect_plan_nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Recursively collect all plan nodes from a PostgreSQL EXPLAIN (FORMAT JSON) tree."""
    nodes = [plan]
    for subplan in plan.get("Plans", []):
        nodes.extend(_collect_plan_nodes(subplan))
    return nodes


def _assert_uses_index(
    explain_json: list[dict[str, Any]],
    *,
    expected_indexes: set[str],
    table_name: str,
) -> None:
    root_plan = explain_json[0]["Plan"]
    nodes = _collect_plan_nodes(root_plan)
    scan_types = [n["Node Type"] for n in nodes if n.get("Relation Name") == table_name]
    used_indexes = {n.get("Index Name") for n in nodes if n.get("Index Name")}

    assert "Seq Scan" not in scan_types, (
        f"Unexpected Seq Scan on {table_name}; plan nodes={nodes}"
    )
    assert any(
        node_type in {"Index Scan", "Index Only Scan", "Bitmap Index Scan"}
        for node_type in [n["Node Type"] for n in nodes]
    ), f"No index scan found for {table_name}; plan={root_plan}"
    assert used_indexes & expected_indexes, (
        f"Expected one of {expected_indexes} for {table_name}, got {used_indexes}"
    )


@pytest.mark.asyncio
async def test_hot_queries_use_composite_btree_indexes(
    owner_db_manager: DatabaseManager,
) -> None:
    """Seed realistic multi-tenant volume and verify EXPLAIN (FORMAT JSON) picks our indexes."""
    tenant_ids = [uuid.uuid4() for _ in range(5)]
    target_tenant = tenant_ids[0]
    suffix = target_tenant.hex[:8]

    async with SqlAlchemyUnitOfWork(owner_db_manager.session_factory) as uow:
        for i, tid in enumerate(tenant_ids):
            uow.session.add(
                TenantModel(
                    tenant_id=tid,
                    slug=f"idx-tenant-{i}-{suffix}",
                    name=f"Index Tenant {i}",
                    plan=TenantPlan.PRO,
                )
            )
        await uow.flush()

        target_user_id: int | None = None
        target_email = f"target-{suffix}@example.com"

        for t_idx, tid in enumerate(tenant_ids):
            for u_idx in range(15):
                email = (
                    target_email
                    if (t_idx == 0 and u_idx == 0)
                    else f"user-{t_idx}-{u_idx}-{suffix}@example.com"
                )
                user = UserModel(
                    tenant_id=tid,
                    email=email,
                    password_hash="argon2id$stub",
                    first_name=f"First{u_idx}",
                    last_name=f"Last{t_idx}",
                    hire_date=date(2024, 1, 1),
                    employee_type=EmployeeType.FULL_TIME,
                )
                uow.session.add(user)
                await uow.flush()
                if t_idx == 0 and u_idx == 0:
                    target_user_id = user.user_id

                # Insert 10 attendance records & 10 leave requests & 10 logs per user
                # -> 750 rows per table across 5 tenants (realistic selectivity)
                base_day = date(2026, 1, 1)
                for d_offset in range(10):
                    day = base_day + timedelta(days=d_offset)
                    uow.session.add(
                        AttendanceRecordModel(
                            tenant_id=tid,
                            user_id=user.user_id,
                            clock_in_time=datetime(
                                day.year, day.month, day.day, 9, 0, tzinfo=UTC
                            ),
                            clock_out_time=datetime(
                                day.year, day.month, day.day, 17, 0, tzinfo=UTC
                            ),
                            total_hours=Decimal("8.00"),
                            date=day,
                            status=AttendanceStatus.PRESENT,
                        )
                    )
                    uow.session.add(
                        LeaveRequestModel(
                            tenant_id=tid,
                            user_id=user.user_id,
                            leave_type=LeaveType.ANNUAL,
                            start_date=day,
                            end_date=day + timedelta(days=1),
                            days_requested=Decimal("2.00"),
                            status=(
                                LeaveRequestStatus.UNDER_REVIEW
                                if d_offset == 0
                                else LeaveRequestStatus.APPROVED
                            ),
                        )
                    )
                    uow.session.add(
                        SystemLogModel(
                            tenant_id=tid,
                            user_id=user.user_id,
                            action=SystemAction.CLOCK_IN,
                            table_affected="attendance_records",
                            record_id=str(d_offset),
                        )
                    )
        # Bulk-seed 500 additional users so the `users` table spans multiple heap pages
        # and the PostgreSQL planner naturally chooses the partial unique B-tree index.
        await uow.session.execute(
            text(
                """
                INSERT INTO users (
                    tenant_id, email, password_hash, first_name, last_name,
                    hire_date, employee_type
                )
                SELECT
                    CAST(:tid AS uuid),
                    'bulk-' || g || '-' || :suffix || '@example.com',
                    'argon2id$stub',
                    'Bulk' || g,
                    'Employee',
                    DATE '2024-01-01',
                    'full_time'::employee_type
                FROM generate_series(1, 500) AS g
                """
            ),
            {"tid": str(tenant_ids[1]), "suffix": suffix},
        )
        await uow.commit()

    assert target_user_id is not None

    async with owner_db_manager.session_factory() as session:
        # Update PostgreSQL planner statistics
        await session.execute(text("ANALYZE users"))
        await session.execute(text("ANALYZE attendance_records"))
        await session.execute(text("ANALYZE leave_requests"))
        await session.execute(text("ANALYZE system_logs"))

        # 1. Hot query: attendance_records by (tenant_id, user_id, date DESC)
        att_plan = (
            await session.execute(
                text(
                    """
                    EXPLAIN (FORMAT JSON)
                    SELECT attendance_id, date, status, total_hours
                    FROM attendance_records
                    WHERE tenant_id = :tid AND user_id = :uid
                    ORDER BY date DESC
                    LIMIT 10
                    """
                ),
                {"tid": str(target_tenant), "uid": target_user_id},
            )
        ).scalar_one()
        _assert_uses_index(
            att_plan,
            expected_indexes={
                "idx_attendance_tenant_user_date_desc",
                "uq_attendance_tenant_user_date_active",
            },
            table_name="attendance_records",
        )

        # 2. Hot query: leave_requests by (tenant_id, status, start_date)
        leave_plan = (
            await session.execute(
                text(
                    """
                    EXPLAIN (FORMAT JSON)
                    SELECT leave_id, user_id, start_date, status
                    FROM leave_requests
                    WHERE tenant_id = :tid
                      AND status = 'under_review'::leave_request_status
                      AND start_date >= :start_dt
                    ORDER BY start_date ASC
                    LIMIT 10
                    """
                ),
                {"tid": str(target_tenant), "start_dt": date(2026, 1, 1)},
            )
        ).scalar_one()
        _assert_uses_index(
            leave_plan,
            expected_indexes={
                "idx_leave_requests_tenant_status_start",
                "idx_leave_requests_pending",
            },
            table_name="leave_requests",
        )

        # 3. Hot query: users login lookup by (tenant_id, email) WHERE deleted_at IS NULL
        user_plan = (
            await session.execute(
                text(
                    """
                    EXPLAIN (FORMAT JSON)
                    SELECT user_id, password_hash
                    FROM users
                    WHERE tenant_id = :tid
                      AND email = :email
                      AND deleted_at IS NULL
                    """
                ),
                {"tid": str(target_tenant), "email": target_email},
            )
        ).scalar_one()
        _assert_uses_index(
            user_plan,
            expected_indexes={"uq_users_tenant_email_active"},
            table_name="users",
        )

        # 4. Hot query: system_logs audit stream by (tenant_id, timestamp DESC)
        log_plan = (
            await session.execute(
                text(
                    """
                    EXPLAIN (FORMAT JSON)
                    SELECT log_id, action, timestamp
                    FROM system_logs
                    WHERE tenant_id = :tid
                    ORDER BY timestamp DESC
                    LIMIT 20
                    """
                ),
                {"tid": str(target_tenant)},
            )
        ).scalar_one()
        _assert_uses_index(
            log_plan,
            expected_indexes={"idx_system_logs_tenant_timestamp_desc"},
            table_name="system_logs",
        )
