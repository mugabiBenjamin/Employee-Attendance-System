"""Concrete async SQLAlchemy repositories for Phase 4 attendance, leave, shifts & holidays."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import (
    AttendanceRecord,
    AttendanceSummary,
    Holiday,
    LeaveApprovalWorkflow,
    LeaveRequest,
    OvertimeRecord,
    TimeCorrection,
)
from app.domain.enums import CorrectionStatus, LeaveRequestStatus, OvertimeStatus
from app.domain.exceptions import NotFoundError
from app.infrastructure.db.models import (
    AttendanceRecordModel,
    AttendanceSummaryView,
    HolidayCalendarModel,
    LeaveApprovalWorkflowModel,
    LeaveRequestModel,
    OvertimeRecordModel,
    TimeCorrectionModel,
)


def _to_holiday(row: HolidayCalendarModel) -> Holiday:
    return Holiday(
        tenant_id=row.tenant_id,
        holiday_id=row.holiday_id,
        holiday_name=row.holiday_name,
        holiday_date=row.holiday_date,
        year=row.year,
        description=row.description,
        is_recurring=row.is_recurring,
        applies_to_all=row.applies_to_all,
        department_id=row.department_id,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_attendance_record(row: AttendanceRecordModel) -> AttendanceRecord:
    return AttendanceRecord(
        tenant_id=row.tenant_id,
        attendance_id=row.attendance_id,
        user_id=row.user_id,
        date=row.date,
        clock_in_time=row.clock_in_time,
        clock_out_time=row.clock_out_time,
        break_duration=row.break_duration,
        total_hours=row.total_hours,
        overtime_hours=row.overtime_hours,
        status=row.status,
        ip_address=str(row.ip_address) if row.ip_address is not None else None,
        location=row.location,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_attendance_summary(row: AttendanceSummaryView) -> AttendanceSummary:
    return AttendanceSummary(
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        attendance_summary_date=row.attendance_summary_date,
        employee_id=row.employee_id,
        full_name=row.full_name,
        department_name=row.department_name,
        status=row.status,
        total_hours=row.total_hours,
        overtime_hours=row.overtime_hours,
        clock_in_time=row.clock_in_time,
        clock_out_time=row.clock_out_time,
        supervisor_id=row.supervisor_id,
        supervisor_name=row.supervisor_name,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_time_correction(row: TimeCorrectionModel) -> TimeCorrection:
    return TimeCorrection(
        tenant_id=row.tenant_id,
        correction_id=row.correction_id,
        attendance_id=row.attendance_id,
        user_id=row.user_id,
        original_clock_in=row.original_clock_in,
        original_clock_out=row.original_clock_out,
        corrected_clock_in=row.corrected_clock_in,
        corrected_clock_out=row.corrected_clock_out,
        reason=row.reason,
        status=row.status,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_overtime_record(row: OvertimeRecordModel) -> OvertimeRecord:
    return OvertimeRecord(
        tenant_id=row.tenant_id,
        overtime_id=row.overtime_id,
        attendance_id=row.attendance_id,
        user_id=row.user_id,
        date=row.date,
        overtime_hours=row.overtime_hours,
        overtime_rate=row.overtime_rate,
        overtime_amount=row.overtime_amount,
        description=row.description,
        status=row.status,
        comments=row.comments,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_leave_request(row: LeaveRequestModel) -> LeaveRequest:
    return LeaveRequest(
        tenant_id=row.tenant_id,
        leave_id=row.leave_id,
        user_id=row.user_id,
        leave_type=row.leave_type,
        start_date=row.start_date,
        end_date=row.end_date,
        days_requested=int(row.days_requested),
        reason=row.reason,
        status=row.status,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        comments=row.comments,
        attachment_url=row.attachment_url,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _to_leave_workflow(row: LeaveApprovalWorkflowModel) -> LeaveApprovalWorkflow:
    return LeaveApprovalWorkflow(
        tenant_id=row.tenant_id,
        workflow_id=row.workflow_id,
        leave_id=row.leave_id,
        approver_id=row.approver_id,
        level=row.level,
        status=row.status,
        comments=row.comments,
        action_taken_at=row.action_taken_at,
        is_active=row.is_active,
        deleted_at=row.deleted_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlAlchemyHolidayRepository:
    """Async SQLAlchemy implementation of ``HolidayRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, holiday_id: int) -> Holiday | None:
        stmt = select(HolidayCalendarModel).where(
            HolidayCalendarModel.tenant_id == tenant_id,
            HolidayCalendarModel.holiday_id == holiday_id,
            HolidayCalendarModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_holiday(row) if row is not None else None

    async def list_in_range(
        self,
        tenant_id: UUID,
        start_date: date,
        end_date: date,
        *,
        department_id: int | None = None,
    ) -> Sequence[Holiday]:
        conditions = [
            HolidayCalendarModel.tenant_id == tenant_id,
            HolidayCalendarModel.is_active.is_(True),
            HolidayCalendarModel.deleted_at.is_(None),
            HolidayCalendarModel.holiday_date >= start_date,
            HolidayCalendarModel.holiday_date <= end_date,
        ]
        if department_id is not None:
            conditions.append(
                or_(
                    HolidayCalendarModel.applies_to_all.is_(True),
                    HolidayCalendarModel.department_id == department_id,
                )
            )
        stmt = (
            select(HolidayCalendarModel)
            .where(and_(*conditions))
            .order_by(HolidayCalendarModel.holiday_date.asc(), HolidayCalendarModel.holiday_id)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_holiday(r) for r in rows]

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        year: int | None = None,
        department_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[Holiday]:
        conditions = [
            HolidayCalendarModel.tenant_id == tenant_id,
            HolidayCalendarModel.is_active.is_(True),
            HolidayCalendarModel.deleted_at.is_(None),
        ]
        if year is not None:
            conditions.append(HolidayCalendarModel.year == year)
        if department_id is not None:
            conditions.append(
                or_(
                    HolidayCalendarModel.applies_to_all.is_(True),
                    HolidayCalendarModel.department_id == department_id,
                )
            )
        stmt = (
            select(HolidayCalendarModel)
            .where(and_(*conditions))
            .order_by(HolidayCalendarModel.holiday_date.asc(), HolidayCalendarModel.holiday_id)
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_holiday(r) for r in rows]

    async def create(self, holiday: Holiday) -> Holiday:
        model = HolidayCalendarModel(
            tenant_id=holiday.tenant_id,
            holiday_name=holiday.holiday_name,
            holiday_date=holiday.holiday_date,
            description=holiday.description,
            is_recurring=holiday.is_recurring,
            applies_to_all=holiday.applies_to_all,
            department_id=holiday.department_id,
            year=holiday.year,
            is_active=holiday.is_active,
            deleted_at=holiday.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_holiday(model)

    async def update(self, holiday: Holiday) -> Holiday:
        if holiday.holiday_id is None:
            raise NotFoundError(resource="Holiday", identifier=None)
        stmt = select(HolidayCalendarModel).where(
            HolidayCalendarModel.tenant_id == holiday.tenant_id,
            HolidayCalendarModel.holiday_id == holiday.holiday_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="Holiday", identifier=holiday.holiday_id)
        model.holiday_name = holiday.holiday_name
        model.holiday_date = holiday.holiday_date
        model.description = holiday.description
        model.is_recurring = holiday.is_recurring
        model.applies_to_all = holiday.applies_to_all
        model.department_id = holiday.department_id
        model.year = holiday.year
        model.is_active = holiday.is_active
        model.deleted_at = holiday.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_holiday(model)


class SqlAlchemyAttendanceRecordRepository:
    """Async SQLAlchemy implementation of ``AttendanceRecordRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, attendance_id: int) -> AttendanceRecord | None:
        stmt = select(AttendanceRecordModel).where(
            AttendanceRecordModel.tenant_id == tenant_id,
            AttendanceRecordModel.attendance_id == attendance_id,
            AttendanceRecordModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_attendance_record(row) if row is not None else None

    async def get_for_user_on_date(
        self,
        tenant_id: UUID,
        user_id: int,
        target_date: date,
    ) -> AttendanceRecord | None:
        stmt = select(AttendanceRecordModel).where(
            AttendanceRecordModel.tenant_id == tenant_id,
            AttendanceRecordModel.user_id == user_id,
            AttendanceRecordModel.date == target_date,
            AttendanceRecordModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_attendance_record(row) if row is not None else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]:
        conditions = [
            AttendanceRecordModel.tenant_id == tenant_id,
            AttendanceRecordModel.user_id == user_id,
            AttendanceRecordModel.is_active.is_(True),
            AttendanceRecordModel.deleted_at.is_(None),
        ]
        if start_date is not None:
            conditions.append(AttendanceRecordModel.date >= start_date)
        if end_date is not None:
            conditions.append(AttendanceRecordModel.date <= end_date)
        stmt = (
            select(AttendanceRecordModel)
            .where(and_(*conditions))
            .order_by(AttendanceRecordModel.date.desc(), AttendanceRecordModel.attendance_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_attendance_record(r) for r in rows]

    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceRecord]:
        conditions = [
            AttendanceRecordModel.tenant_id == tenant_id,
            AttendanceRecordModel.is_active.is_(True),
            AttendanceRecordModel.deleted_at.is_(None),
        ]
        if user_ids is not None:
            if not user_ids:
                return []
            conditions.append(AttendanceRecordModel.user_id.in_(list(user_ids)))
        if start_date is not None:
            conditions.append(AttendanceRecordModel.date >= start_date)
        if end_date is not None:
            conditions.append(AttendanceRecordModel.date <= end_date)
        stmt = (
            select(AttendanceRecordModel)
            .where(and_(*conditions))
            .order_by(AttendanceRecordModel.date.desc(), AttendanceRecordModel.attendance_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_attendance_record(r) for r in rows]

    async def create(self, record: AttendanceRecord) -> AttendanceRecord:
        model = AttendanceRecordModel(
            tenant_id=record.tenant_id,
            user_id=record.user_id,
            clock_in_time=record.clock_in_time,
            clock_out_time=record.clock_out_time,
            break_duration=record.break_duration,
            total_hours=record.total_hours,
            overtime_hours=record.overtime_hours,
            date=record.date,
            status=record.status,
            ip_address=record.ip_address,
            location=record.location,
            is_active=record.is_active,
            deleted_at=record.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_attendance_record(model)

    async def update(self, record: AttendanceRecord) -> AttendanceRecord:
        if record.attendance_id is None:
            raise NotFoundError(resource="AttendanceRecord", identifier=None)
        stmt = select(AttendanceRecordModel).where(
            AttendanceRecordModel.tenant_id == record.tenant_id,
            AttendanceRecordModel.attendance_id == record.attendance_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="AttendanceRecord", identifier=record.attendance_id)
        model.clock_in_time = record.clock_in_time
        model.clock_out_time = record.clock_out_time
        model.break_duration = record.break_duration
        model.total_hours = record.total_hours
        model.overtime_hours = record.overtime_hours
        model.status = record.status
        model.location = record.location
        model.is_active = record.is_active
        model.deleted_at = record.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_attendance_record(model)


class SqlAlchemyAttendanceSummaryRepository:
    """Read-only repository querying the ``attendance_summary`` materialized view."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_summaries(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[AttendanceSummary]:
        conditions = [AttendanceSummaryView.tenant_id == tenant_id]
        if user_ids is not None:
            if not user_ids:
                return []
            conditions.append(AttendanceSummaryView.user_id.in_(list(user_ids)))
        if start_date is not None:
            conditions.append(AttendanceSummaryView.attendance_summary_date >= start_date)
        if end_date is not None:
            conditions.append(AttendanceSummaryView.attendance_summary_date <= end_date)
        stmt = (
            select(AttendanceSummaryView)
            .where(and_(*conditions))
            .order_by(
                AttendanceSummaryView.attendance_summary_date.desc(),
                AttendanceSummaryView.user_id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_attendance_summary(r) for r in rows]

    async def refresh_materialized_view(self, *, concurrently: bool = True) -> None:
        """Refresh ``attendance_summary`` via RLS-safe SECURITY DEFINER helper."""
        await self._session.execute(
            text("SELECT refresh_attendance_summary(:concurrently)"),
            {"concurrently": concurrently},
        )


class SqlAlchemyTimeCorrectionRepository:
    """Async SQLAlchemy implementation of ``TimeCorrectionRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, correction_id: int) -> TimeCorrection | None:
        stmt = select(TimeCorrectionModel).where(
            TimeCorrectionModel.tenant_id == tenant_id,
            TimeCorrectionModel.correction_id == correction_id,
            TimeCorrectionModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_time_correction(row) if row is not None else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: CorrectionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]:
        conditions = [
            TimeCorrectionModel.tenant_id == tenant_id,
            TimeCorrectionModel.user_id == user_id,
            TimeCorrectionModel.is_active.is_(True),
            TimeCorrectionModel.deleted_at.is_(None),
        ]
        if status is not None:
            conditions.append(TimeCorrectionModel.status == status)
        stmt = (
            select(TimeCorrectionModel)
            .where(and_(*conditions))
            .order_by(
                TimeCorrectionModel.created_at.desc(),
                TimeCorrectionModel.correction_id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_time_correction(r) for r in rows]

    async def list_corrections(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: CorrectionStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[TimeCorrection]:
        conditions = [
            TimeCorrectionModel.tenant_id == tenant_id,
            TimeCorrectionModel.is_active.is_(True),
            TimeCorrectionModel.deleted_at.is_(None),
        ]
        if user_ids is not None:
            if not user_ids:
                return []
            conditions.append(TimeCorrectionModel.user_id.in_(list(user_ids)))
        if status is not None:
            conditions.append(TimeCorrectionModel.status == status)
        stmt = (
            select(TimeCorrectionModel)
            .where(and_(*conditions))
            .order_by(
                TimeCorrectionModel.created_at.desc(),
                TimeCorrectionModel.correction_id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_time_correction(r) for r in rows]

    async def create(self, correction: TimeCorrection) -> TimeCorrection:
        model = TimeCorrectionModel(
            tenant_id=correction.tenant_id,
            attendance_id=correction.attendance_id,
            user_id=correction.user_id,
            original_clock_in=correction.original_clock_in,
            original_clock_out=correction.original_clock_out,
            corrected_clock_in=correction.corrected_clock_in,
            corrected_clock_out=correction.corrected_clock_out,
            reason=correction.reason,
            status=correction.status,
            approved_by=correction.approved_by,
            approved_at=correction.approved_at,
            is_active=correction.is_active,
            deleted_at=correction.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_time_correction(model)

    async def update(self, correction: TimeCorrection) -> TimeCorrection:
        if correction.correction_id is None:
            raise NotFoundError(resource="TimeCorrection", identifier=None)
        stmt = select(TimeCorrectionModel).where(
            TimeCorrectionModel.tenant_id == correction.tenant_id,
            TimeCorrectionModel.correction_id == correction.correction_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="TimeCorrection", identifier=correction.correction_id)
        model.corrected_clock_in = correction.corrected_clock_in
        model.corrected_clock_out = correction.corrected_clock_out
        model.reason = correction.reason
        model.status = correction.status
        model.approved_by = correction.approved_by
        model.approved_at = correction.approved_at
        model.is_active = correction.is_active
        model.deleted_at = correction.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_time_correction(model)


class SqlAlchemyOvertimeRecordRepository:
    """Async SQLAlchemy implementation of ``OvertimeRecordRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, overtime_id: int) -> OvertimeRecord | None:
        stmt = select(OvertimeRecordModel).where(
            OvertimeRecordModel.tenant_id == tenant_id,
            OvertimeRecordModel.overtime_id == overtime_id,
            OvertimeRecordModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_overtime_record(row) if row is not None else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: OvertimeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]:
        conditions = [
            OvertimeRecordModel.tenant_id == tenant_id,
            OvertimeRecordModel.user_id == user_id,
            OvertimeRecordModel.is_active.is_(True),
            OvertimeRecordModel.deleted_at.is_(None),
        ]
        if status is not None:
            conditions.append(OvertimeRecordModel.status == status)
        stmt = (
            select(OvertimeRecordModel)
            .where(and_(*conditions))
            .order_by(OvertimeRecordModel.date.desc(), OvertimeRecordModel.overtime_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_overtime_record(r) for r in rows]

    async def list_records(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: OvertimeStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[OvertimeRecord]:
        conditions = [
            OvertimeRecordModel.tenant_id == tenant_id,
            OvertimeRecordModel.is_active.is_(True),
            OvertimeRecordModel.deleted_at.is_(None),
        ]
        if user_ids is not None:
            if not user_ids:
                return []
            conditions.append(OvertimeRecordModel.user_id.in_(list(user_ids)))
        if status is not None:
            conditions.append(OvertimeRecordModel.status == status)
        stmt = (
            select(OvertimeRecordModel)
            .where(and_(*conditions))
            .order_by(OvertimeRecordModel.date.desc(), OvertimeRecordModel.overtime_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_overtime_record(r) for r in rows]

    async def list_for_attendance(
        self, tenant_id: UUID, attendance_id: int
    ) -> Sequence[OvertimeRecord]:
        stmt = select(OvertimeRecordModel).where(
            OvertimeRecordModel.tenant_id == tenant_id,
            OvertimeRecordModel.attendance_id == attendance_id,
            OvertimeRecordModel.is_active.is_(True),
            OvertimeRecordModel.deleted_at.is_(None),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_overtime_record(r) for r in rows]

    async def create(self, record: OvertimeRecord) -> OvertimeRecord:
        model = OvertimeRecordModel(
            tenant_id=record.tenant_id,
            attendance_id=record.attendance_id,
            user_id=record.user_id,
            date=record.date,
            overtime_hours=record.overtime_hours,
            overtime_rate=record.overtime_rate,
            overtime_amount=record.overtime_amount,
            description=record.description,
            status=record.status,
            comments=record.comments,
            approved_by=record.approved_by,
            approved_at=record.approved_at,
            is_active=record.is_active,
            deleted_at=record.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_overtime_record(model)

    async def update(self, record: OvertimeRecord) -> OvertimeRecord:
        if record.overtime_id is None:
            raise NotFoundError(resource="OvertimeRecord", identifier=None)
        stmt = select(OvertimeRecordModel).where(
            OvertimeRecordModel.tenant_id == record.tenant_id,
            OvertimeRecordModel.overtime_id == record.overtime_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="OvertimeRecord", identifier=record.overtime_id)
        model.overtime_hours = record.overtime_hours
        model.overtime_rate = record.overtime_rate
        model.overtime_amount = record.overtime_amount
        model.description = record.description
        model.status = record.status
        model.comments = record.comments
        model.approved_by = record.approved_by
        model.approved_at = record.approved_at
        model.is_active = record.is_active
        model.deleted_at = record.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_overtime_record(model)


class SqlAlchemyLeaveRequestRepository:
    """Async SQLAlchemy implementation of ``LeaveRequestRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, tenant_id: UUID, leave_id: int) -> LeaveRequest | None:
        stmt = select(LeaveRequestModel).where(
            LeaveRequestModel.tenant_id == tenant_id,
            LeaveRequestModel.leave_id == leave_id,
            LeaveRequestModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_leave_request(row) if row is not None else None

    async def list_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
        *,
        status: LeaveRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]:
        conditions = [
            LeaveRequestModel.tenant_id == tenant_id,
            LeaveRequestModel.user_id == user_id,
            LeaveRequestModel.is_active.is_(True),
            LeaveRequestModel.deleted_at.is_(None),
        ]
        if status is not None:
            conditions.append(LeaveRequestModel.status == status)
        stmt = (
            select(LeaveRequestModel)
            .where(and_(*conditions))
            .order_by(LeaveRequestModel.start_date.desc(), LeaveRequestModel.leave_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_leave_request(r) for r in rows]

    async def list_requests(
        self,
        tenant_id: UUID,
        *,
        user_ids: Sequence[int] | None = None,
        status: LeaveRequestStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[LeaveRequest]:
        conditions = [
            LeaveRequestModel.tenant_id == tenant_id,
            LeaveRequestModel.is_active.is_(True),
            LeaveRequestModel.deleted_at.is_(None),
        ]
        if user_ids is not None:
            if not user_ids:
                return []
            conditions.append(LeaveRequestModel.user_id.in_(list(user_ids)))
        if status is not None:
            conditions.append(LeaveRequestModel.status == status)
        stmt = (
            select(LeaveRequestModel)
            .where(and_(*conditions))
            .order_by(LeaveRequestModel.start_date.desc(), LeaveRequestModel.leave_id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_leave_request(r) for r in rows]

    async def has_overlapping_request(
        self,
        tenant_id: UUID,
        user_id: int,
        start_date: date,
        end_date: date,
        *,
        exclude_leave_id: int | None = None,
    ) -> bool:
        active_statuses = (
            LeaveRequestStatus.DRAFT,
            LeaveRequestStatus.UNDER_REVIEW,
            LeaveRequestStatus.APPROVED,
        )
        conditions = [
            LeaveRequestModel.tenant_id == tenant_id,
            LeaveRequestModel.user_id == user_id,
            LeaveRequestModel.is_active.is_(True),
            LeaveRequestModel.deleted_at.is_(None),
            LeaveRequestModel.status.in_(active_statuses),
            LeaveRequestModel.start_date <= end_date,
            LeaveRequestModel.end_date >= start_date,
        ]
        if exclude_leave_id is not None:
            conditions.append(LeaveRequestModel.leave_id != exclude_leave_id)
        stmt = select(LeaveRequestModel.leave_id).where(and_(*conditions)).limit(1)
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def create(self, request: LeaveRequest) -> LeaveRequest:
        model = LeaveRequestModel(
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            leave_type=request.leave_type,
            start_date=request.start_date,
            end_date=request.end_date,
            days_requested=Decimal(request.days_requested),
            reason=request.reason,
            status=request.status,
            approved_by=request.approved_by,
            approved_at=request.approved_at,
            comments=request.comments,
            attachment_url=request.attachment_url,
            is_active=request.is_active,
            deleted_at=request.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_request(model)

    async def update(self, request: LeaveRequest) -> LeaveRequest:
        if request.leave_id is None:
            raise NotFoundError(resource="LeaveRequest", identifier=None)
        stmt = select(LeaveRequestModel).where(
            LeaveRequestModel.tenant_id == request.tenant_id,
            LeaveRequestModel.leave_id == request.leave_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="LeaveRequest", identifier=request.leave_id)
        model.leave_type = request.leave_type
        model.start_date = request.start_date
        model.end_date = request.end_date
        model.days_requested = Decimal(request.days_requested)
        model.reason = request.reason
        model.status = request.status
        model.approved_by = request.approved_by
        model.approved_at = request.approved_at
        model.comments = request.comments
        model.attachment_url = request.attachment_url
        model.is_active = request.is_active
        model.deleted_at = request.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_request(model)


class SqlAlchemyLeaveApprovalWorkflowRepository:
    """Async SQLAlchemy implementation of ``LeaveApprovalWorkflowRepository``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(
        self, tenant_id: UUID, workflow_id: int
    ) -> LeaveApprovalWorkflow | None:
        stmt = select(LeaveApprovalWorkflowModel).where(
            LeaveApprovalWorkflowModel.tenant_id == tenant_id,
            LeaveApprovalWorkflowModel.workflow_id == workflow_id,
            LeaveApprovalWorkflowModel.deleted_at.is_(None),
        )
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return _to_leave_workflow(row) if row is not None else None

    async def list_for_leave(
        self, tenant_id: UUID, leave_id: int
    ) -> Sequence[LeaveApprovalWorkflow]:
        stmt = (
            select(LeaveApprovalWorkflowModel)
            .where(
                LeaveApprovalWorkflowModel.tenant_id == tenant_id,
                LeaveApprovalWorkflowModel.leave_id == leave_id,
                LeaveApprovalWorkflowModel.is_active.is_(True),
                LeaveApprovalWorkflowModel.deleted_at.is_(None),
            )
            .order_by(
                LeaveApprovalWorkflowModel.level.asc(),
                LeaveApprovalWorkflowModel.workflow_id.asc(),
            )
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_leave_workflow(r) for r in rows]

    async def create(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow:
        model = LeaveApprovalWorkflowModel(
            tenant_id=step.tenant_id,
            leave_id=step.leave_id,
            approver_id=step.approver_id,
            level=step.level,
            status=step.status,
            comments=step.comments,
            action_taken_at=step.action_taken_at,
            is_active=step.is_active,
            deleted_at=step.deleted_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_workflow(model)

    async def update(self, step: LeaveApprovalWorkflow) -> LeaveApprovalWorkflow:
        if step.workflow_id is None:
            raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=None)
        stmt = select(LeaveApprovalWorkflowModel).where(
            LeaveApprovalWorkflowModel.tenant_id == step.tenant_id,
            LeaveApprovalWorkflowModel.workflow_id == step.workflow_id,
        )
        model = (await self._session.execute(stmt)).scalar_one_or_none()
        if model is None:
            raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=step.workflow_id)
        model.approver_id = step.approver_id
        model.level = step.level
        model.status = step.status
        model.comments = step.comments
        model.action_taken_at = step.action_taken_at
        model.is_active = step.is_active
        model.deleted_at = step.deleted_at
        await self._session.flush()
        await self._session.refresh(model)
        return _to_leave_workflow(model)
