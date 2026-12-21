"""Attendance clock-in/clock-out, history, and materialized-view summary service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from app.application.dto.workforce import (
    AttendanceRecordDTO,
    AttendanceSummaryDTO,
    ClockCommand,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import AttendanceRecord, AttendanceSummary
from app.domain.enums import AttendanceStatus, SystemAction
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.domain.policies import (
    AccessScope,
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import ClockPort, WorkforceUnitOfWork
from app.domain.value_objects import AuditContext

DEFAULT_STANDARD_HOURS = Decimal("8.00")
DEFAULT_MIN_SHIFT_HOURS = Decimal("4.00")


class AttendanceService:
    """Clock-in/out orchestration, attendance history queries, and summary view refresh."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        require_location: bool = False,
        default_standard_hours: Decimal = DEFAULT_STANDARD_HOURS,
        min_shift_duration: Decimal = DEFAULT_MIN_SHIFT_HOURS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._require_location = require_location
        self._default_standard_hours = default_standard_hours
        self._min_shift_duration = min_shift_duration

    async def clock(
        self,
        actor: ActorContext,
        command: ClockCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> AttendanceRecordDTO:
        """Handle unified clock_in and clock_out actions."""
        target_uid = command.target_user_id if command.target_user_id is not None else actor.user_id
        action = PolicyAction.CLOCK_IN if command.action == "clock_in" else PolicyAction.CLOCK_OUT
        self._policy.authorize(
            actor,
            action,
            PolicyResource.ATTENDANCE,
            target_user_id=target_uid,
            target_tenant_id=actor.tenant_id,
        )

        if command.action == "clock_in":
            return await self._clock_in(
                actor, target_uid=target_uid, command=command, audit_context=audit_context
            )
        return await self._clock_out(
            actor, target_uid=target_uid, command=command, audit_context=audit_context
        )

    async def _clock_in(
        self,
        actor: ActorContext,
        *,
        target_uid: int,
        command: ClockCommand,
        audit_context: AuditContext | None,
    ) -> AttendanceRecordDTO:
        if self._require_location and not command.location:
            raise ValidationError("Location is required to clock in", field="location")

        now = self._clock.now()
        today = self._clock.today()

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            existing = await uow.attendance_records.get_for_user_on_date(
                actor.tenant_id, target_uid, today
            )
            if existing is not None and existing.is_active:
                raise ConflictError(
                    f"Attendance record already exists for user {target_uid} on {today.isoformat()}"
                )

            # Determine initial break duration from active shift if assigned
            default_break = command.break_duration if command.break_duration is not None else 0
            if command.break_duration is None:
                assignment = await uow.shift_assignments.get_active_for_user_on_date(
                    actor.tenant_id, target_uid, today
                )
                if assignment is not None:
                    pattern = await uow.shift_patterns.get_by_id(
                        actor.tenant_id, assignment.pattern_id
                    )
                    if pattern is not None and pattern.is_active:
                        default_break = pattern.break_duration

            record = await uow.attendance_records.create(
                AttendanceRecord(
                    tenant_id=actor.tenant_id,
                    user_id=target_uid,
                    date=today,
                    clock_in_time=now,
                    break_duration=default_break,
                    status=AttendanceStatus.PRESENT,
                    ip_address=audit_context.ip_address if audit_context is not None else None,
                    location=command.location,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert record.attendance_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CLOCK_IN,
                table_affected="attendance_records",
                record_id=record.attendance_id,
                new_values={
                    "user_id": target_uid,
                    "date": today,
                    "clock_in_time": now,
                    "location": command.location,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_record_dto(record)

    async def _clock_out(
        self,
        actor: ActorContext,
        *,
        target_uid: int,
        command: ClockCommand,
        audit_context: AuditContext | None,
    ) -> AttendanceRecordDTO:
        now = self._clock.now()
        today = self._clock.today()

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            record = await uow.attendance_records.get_for_user_on_date(
                actor.tenant_id, target_uid, today
            )
            if record is None or not record.is_active:
                raise NotFoundError(
                    f"No active clock-in record found for user {target_uid} on {today.isoformat()}"
                )
            if record.is_clocked_out:
                raise BusinessRuleViolationError("Attendance record is already clocked out")

            standard_hours = self._default_standard_hours
            break_minutes = (
                command.break_duration
                if command.break_duration is not None
                else record.break_duration
            )
            assignment = await uow.shift_assignments.get_active_for_user_on_date(
                actor.tenant_id, target_uid, record.date
            )
            if assignment is not None:
                pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, assignment.pattern_id)
                if pattern is not None and pattern.is_active:
                    standard_hours = pattern.expected_hours
                    if command.break_duration is None and record.break_duration == 0:
                        break_minutes = pattern.break_duration

            record.clock_out(
                now,
                break_minutes=break_minutes,
                standard_hours=standard_hours,
                min_shift_hours=self._min_shift_duration,
            )
            saved = await uow.attendance_records.update(record)
            assert saved.attendance_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CLOCK_OUT,
                table_affected="attendance_records",
                record_id=saved.attendance_id,
                new_values={
                    "clock_out_time": saved.clock_out_time,
                    "total_hours": saved.total_hours,
                    "overtime_hours": saved.overtime_hours,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_record_dto(saved)

    async def get_history(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AttendanceRecordDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.ATTENDANCE)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to view attendance history")

        user_ids: list[int] | None
        if scope == AccessScope.ALL:
            user_ids = [user_id] if user_id is not None else None
        elif scope == AccessScope.TEAM:
            allowed = actor.subordinate_ids | {actor.user_id}
            if user_id is not None:
                if user_id not in allowed:
                    raise AuthorizationError("Cannot view attendance outside your team")
                user_ids = [user_id]
            else:
                user_ids = sorted(allowed)
        else:
            if user_id is not None and user_id != actor.user_id:
                raise AuthorizationError("Cannot view another user's attendance")
            user_ids = [actor.user_id]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.attendance_records.list_records(
                actor.tenant_id,
                user_ids=user_ids,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                offset=offset,
            )
            return [self._to_record_dto(r) for r in rows if r.is_active]

    async def list_summaries(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AttendanceSummaryDTO]:
        scope = self._policy.resolve_scope(
            actor, PolicyAction.LIST, PolicyResource.ATTENDANCE_SUMMARY
        )
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to view attendance summaries")

        user_ids: list[int] | None
        if scope == AccessScope.ALL:
            user_ids = [user_id] if user_id is not None else None
        elif scope == AccessScope.TEAM:
            allowed = actor.subordinate_ids | {actor.user_id}
            if user_id is not None:
                if user_id not in allowed:
                    raise AuthorizationError("Cannot view attendance summary outside your team")
                user_ids = [user_id]
            else:
                user_ids = sorted(allowed)
        else:
            if user_id is not None and user_id != actor.user_id:
                raise AuthorizationError("Cannot view another user's attendance summary")
            user_ids = [actor.user_id]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.attendance_summaries.list_summaries(
                actor.tenant_id,
                user_ids=user_ids,
                start_date=start_date,
                end_date=end_date,
                limit=limit,
                offset=offset,
            )
            return [self._to_summary_dto(r) for r in rows]

    async def refresh_summary(
        self,
        actor: ActorContext,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.REFRESH,
            PolicyResource.ATTENDANCE_SUMMARY,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            await uow.attendance_summaries.refresh_materialized_view(concurrently=True)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.REFRESH_ATTENDANCE_SUMMARY,
                table_affected="attendance_summary",
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _to_record_dto(r: AttendanceRecord) -> AttendanceRecordDTO:
        assert r.attendance_id is not None
        return AttendanceRecordDTO(
            attendance_id=r.attendance_id,
            tenant_id=r.tenant_id,
            user_id=r.user_id,
            date=r.date,
            clock_in_time=r.clock_in_time,
            clock_out_time=r.clock_out_time,
            break_duration=r.break_duration,
            total_hours=r.total_hours,
            overtime_hours=r.overtime_hours,
            status=r.status,
            ip_address=r.ip_address,
            location=r.location,
            is_active=r.is_active,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_summary_dto(s: AttendanceSummary) -> AttendanceSummaryDTO:
        return AttendanceSummaryDTO(
            tenant_id=s.tenant_id,
            user_id=s.user_id,
            attendance_summary_date=s.attendance_summary_date,
            employee_id=s.employee_id,
            full_name=s.full_name,
            department_name=s.department_name,
            status=s.status,
            total_hours=s.total_hours,
            overtime_hours=s.overtime_hours,
            clock_in_time=s.clock_in_time,
            clock_out_time=s.clock_out_time,
            supervisor_id=s.supervisor_id,
            supervisor_name=s.supervisor_name,
        )
