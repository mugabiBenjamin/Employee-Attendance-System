"""Integration tests proving strict PostgreSQL Row-Level Security tenant isolation."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from app.domain.enums import (
    AttendanceStatus,
    EmployeeType,
    LeaveRequestStatus,
    LeaveType,
    TenantPlan,
)
from app.domain.ports import UnitOfWork
from app.infrastructure.db.models import (
    AttendanceRecordModel,
    AttendanceSummaryView,
    DepartmentModel,
    LeaveRequestModel,
    TenantModel,
    UserModel,
)
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError


@pytest.mark.asyncio
async def test_app_role_is_non_superuser_and_nobypassrls(
    app_db_manager: DatabaseManager,
) -> None:
    """Confirm the runtime role used in RLS tests cannot bypass RLS."""
    async with app_db_manager.session_factory() as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT current_user, rolsuper, rolbypassrls
                    FROM pg_roles
                    WHERE rolname = current_user
                    """
                )
            )
        ).one()
        role_name, is_super, can_bypass = row
        assert role_name == "eas_app"
        assert is_super is False
        assert can_bypass is False


@pytest.mark.asyncio
async def test_rls_strict_cross_tenant_isolation(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Prove SET LOCAL app.current_tenant_id strictly isolates reads and writes across tenants."""
    tenant_a_id = uuid.uuid4()
    tenant_b_id = uuid.uuid4()
    suffix = tenant_a_id.hex[:8]

    # 1. Seed two tenants (tenants table is the root directory)
    async with SqlAlchemyUnitOfWork(owner_db_manager.session_factory) as uow:
        assert isinstance(uow, UnitOfWork)
        uow.session.add_all(
            [
                TenantModel(
                    tenant_id=tenant_a_id,
                    slug=f"acme-{suffix}",
                    name="Acme Corp",
                    plan=TenantPlan.PRO,
                ),
                TenantModel(
                    tenant_id=tenant_b_id,
                    slug=f"globex-{suffix}",
                    name="Globex Corp",
                    plan=TenantPlan.ENTERPRISE,
                ),
            ]
        )
        await uow.commit()

    # 2. Insert Tenant A data as non-BYPASSRLS `eas_app` under Tenant A RLS context
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=tenant_a_id,
    ) as uow:
        dept_a = DepartmentModel(tenant_id=tenant_a_id, department_name=f"Engineering-{suffix}")
        uow.session.add(dept_a)
        await uow.flush()

        user_a = UserModel(
            tenant_id=tenant_a_id,
            email=f"alice-{suffix}@acme.example",
            password_hash="argon2id$stub",
            first_name="Alice",
            last_name="Anderson",
            hire_date=date(2025, 1, 15),
            employee_type=EmployeeType.FULL_TIME,
            department_id=dept_a.department_id,
        )
        uow.session.add(user_a)
        await uow.flush()

        att_a = AttendanceRecordModel(
            tenant_id=tenant_a_id,
            user_id=user_a.user_id,
            clock_in_time=datetime(2026, 6, 1, 9, 0, tzinfo=UTC),
            clock_out_time=datetime(2026, 6, 1, 17, 30, tzinfo=UTC),
            total_hours=Decimal("8.50"),
            date=date(2026, 6, 1),
            status=AttendanceStatus.PRESENT,
        )
        leave_a = LeaveRequestModel(
            tenant_id=tenant_a_id,
            user_id=user_a.user_id,
            leave_type=LeaveType.ANNUAL,
            start_date=date(2026, 7, 1),
            end_date=date(2026, 7, 3),
            days_requested=Decimal("3.00"),
            status=LeaveRequestStatus.UNDER_REVIEW,
        )
        uow.session.add_all([att_a, leave_a])
        await uow.commit()
        user_a_id = user_a.user_id

    # 3. Insert Tenant B data under Tenant B RLS context
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=tenant_b_id,
    ) as uow:
        dept_b = DepartmentModel(tenant_id=tenant_b_id, department_name=f"Finance-{suffix}")
        uow.session.add(dept_b)
        await uow.flush()

        user_b = UserModel(
            tenant_id=tenant_b_id,
            email=f"bob-{suffix}@globex.example",
            password_hash="argon2id$stub",
            first_name="Bob",
            last_name="Brown",
            hire_date=date(2025, 2, 1),
            employee_type=EmployeeType.FULL_TIME,
            department_id=dept_b.department_id,
        )
        uow.session.add(user_b)
        await uow.flush()

        att_b = AttendanceRecordModel(
            tenant_id=tenant_b_id,
            user_id=user_b.user_id,
            clock_in_time=datetime(2026, 6, 1, 8, 30, tzinfo=UTC),
            clock_out_time=datetime(2026, 6, 1, 17, 0, tzinfo=UTC),
            total_hours=Decimal("8.50"),
            date=date(2026, 6, 1),
            status=AttendanceStatus.PRESENT,
        )
        leave_b = LeaveRequestModel(
            tenant_id=tenant_b_id,
            user_id=user_b.user_id,
            leave_type=LeaveType.SICK,
            start_date=date(2026, 7, 10),
            end_date=date(2026, 7, 11),
            days_requested=Decimal("2.00"),
            status=LeaveRequestStatus.APPROVED,
        )
        uow.session.add_all([att_b, leave_b])
        await uow.commit()
        user_b_id = user_b.user_id

    # 4. Querying WITHOUT tenant context must fail closed (0 rows visible)
    async with SqlAlchemyUnitOfWork(app_db_manager.session_factory) as uow:
        no_ctx_users = (await uow.session.execute(select(UserModel))).scalars().all()
        no_ctx_att = (await uow.session.execute(select(AttendanceRecordModel))).scalars().all()
        assert no_ctx_users == []
        assert no_ctx_att == []

    # 5. Querying under Tenant A context sees ONLY Tenant A rows
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=tenant_a_id,
        user_id=user_a_id,
    ) as uow:
        users_a = (await uow.session.execute(select(UserModel))).scalars().all()
        depts_a = (await uow.session.execute(select(DepartmentModel))).scalars().all()
        atts_a = (await uow.session.execute(select(AttendanceRecordModel))).scalars().all()
        leaves_a = (await uow.session.execute(select(LeaveRequestModel))).scalars().all()

        assert [u.user_id for u in users_a] == [user_a_id]
        assert all(u.tenant_id == tenant_a_id for u in users_a)
        assert len(depts_a) == 1 and depts_a[0].tenant_id == tenant_a_id
        assert len(atts_a) == 1 and atts_a[0].tenant_id == tenant_a_id
        assert len(leaves_a) == 1 and leaves_a[0].tenant_id == tenant_a_id

        # Explicit query by Tenant B's user_id still returns nothing!
        cross_user = (
            await uow.session.execute(select(UserModel).where(UserModel.user_id == user_b_id))
        ).scalar_one_or_none()
        assert cross_user is None

        # Cross-tenant UPDATE and DELETE affect 0 rows
        upd_result = await uow.session.execute(
            update(UserModel).where(UserModel.user_id == user_b_id).values(first_name="Hacked")
        )
        assert upd_result.rowcount == 0

        del_result = await uow.session.execute(
            delete(UserModel).where(UserModel.user_id == user_b_id)
        )
        assert del_result.rowcount == 0

    # 6. Querying under Tenant B context sees ONLY Tenant B rows (unmodified)
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=tenant_b_id,
        user_id=user_b_id,
    ) as uow:
        users_b = (await uow.session.execute(select(UserModel))).scalars().all()
        assert len(users_b) == 1
        assert users_b[0].user_id == user_b_id
        assert users_b[0].first_name == "Bob"

    # 7. Cross-tenant INSERT under Tenant A context is blocked by WITH CHECK RLS policy
    with pytest.raises(DBAPIError):
        async with SqlAlchemyUnitOfWork(
            app_db_manager.session_factory,
            tenant_id=tenant_a_id,
        ) as uow:
            uow.session.add(
                DepartmentModel(
                    tenant_id=tenant_b_id,
                    department_name=f"CrossTenantInject-{suffix}",
                )
            )
            await uow.flush()

    # 8. Refresh materialized view CONCURRENTLY and verify tenant-filtered read model
    async with owner_db_manager.session_factory() as session:
        await session.execute(text("REFRESH MATERIALIZED VIEW CONCURRENTLY attendance_summary"))
        await session.commit()

        summary_a = (
            await session.execute(
                select(AttendanceSummaryView).where(
                    AttendanceSummaryView.tenant_id == tenant_a_id
                )
            )
        ).scalars().all()
        assert len(summary_a) == 1
        assert summary_a[0].full_name == "Alice Anderson"
        assert summary_a[0].department_name == f"Engineering-{suffix}"
