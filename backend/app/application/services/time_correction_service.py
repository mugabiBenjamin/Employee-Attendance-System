"""Attendance time-correction submission, shift-window validation, and approval service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.application.dto.workforce import (
    _UNSET,
    ApproveTimeCorrectionCommand,
    CreateTimeCorrectionCommand,
    TimeCorrectionDTO,
    UpdateTimeCorrectionCommand,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import AttendanceRecord, ShiftPattern, TimeCorrection
from app.domain.enums import CorrectionStatus, SystemAction
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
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

DEFAULT_MAX_CORRECTION_HOURS = Decimal("12.00")
DEFAULT_STANDARD_HOURS = Decimal("8.00")
_TWO_DP = Decimal("0.01")


class TimeCorrectionService:
    """Manages time correction requests and applies approved adjustments to attendance."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        max_correction_hours: Decimal = DEFAULT_MAX_CORRECTION_HOURS,
        default_standard_hours: Decimal = DEFAULT_STANDARD_HOURS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._max_correction_hours = max_correction_hours
        self._default_standard_hours = default_standard_hours

    async def create_correction(
        self,
        actor: ActorContext,
        command: CreateTimeCorrectionCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> TimeCorrectionDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            attendance = await uow.attendance_records.get_by_id(
                actor.tenant_id, command.attendance_id
            )
            if attendance is None or not attendance.is_active:
                raise NotFoundError(resource="AttendanceRecord", identifier=command.attendance_id)

            self._policy.authorize(
                actor,
                PolicyAction.CREATE,
                PolicyResource.TIME_CORRECTION,
                target_user_id=attendance.user_id,
                target_tenant_id=actor.tenant_id,
            )

            pattern = await self._load_shift_pattern(uow, attendance)
            self._validate_correction_window(
                attendance=attendance,
                corrected_in=command.corrected_clock_in,
                corrected_out=command.corrected_clock_out,
                pattern=pattern,
            )

            correction = TimeCorrection(
                tenant_id=actor.tenant_id,
                attendance_id=attendance.attendance_id or command.attendance_id,
                user_id=attendance.user_id,
                original_clock_in=attendance.clock_in_time,
                original_clock_out=attendance.clock_out_time,
                corrected_clock_in=command.corrected_clock_in,
                corrected_clock_out=command.corrected_clock_out,
                reason=command.reason,
                status=(
                    CorrectionStatus.UNDER_REVIEW if command.submit else CorrectionStatus.DRAFT
                ),
                created_at=now,
                updated_at=now,
            )
            saved = await uow.time_corrections.create(correction)
            assert saved.correction_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_TIME_CORRECTION,
                table_affected="time_corrections",
                record_id=saved.correction_id,
                new_values={
                    "attendance_id": saved.attendance_id,
                    "status": saved.status.value,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def get_correction(self, actor: ActorContext, correction_id: int) -> TimeCorrectionDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.time_corrections.get_by_id(actor.tenant_id, correction_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="TimeCorrection", identifier=correction_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.TIME_CORRECTION,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_dto(row)

    async def list_corrections(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        status: CorrectionStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TimeCorrectionDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.TIME_CORRECTION)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list time corrections")

        user_ids: list[int] | None
        if scope == AccessScope.ALL:
            user_ids = [user_id] if user_id is not None else None
        elif scope == AccessScope.TEAM:
            allowed = actor.subordinate_ids | {actor.user_id}
            if user_id is not None:
                if user_id not in allowed:
                    raise AuthorizationError("Cannot view time corrections outside your team")
                user_ids = [user_id]
            else:
                user_ids = sorted(allowed)
        else:
            if user_id is not None and user_id != actor.user_id:
                raise AuthorizationError("Cannot view another user's time corrections")
            user_ids = [actor.user_id]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.time_corrections.list_corrections(
                actor.tenant_id,
                user_ids=user_ids,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_dto(r) for r in rows if r.is_active]

    async def update_correction(
        self,
        actor: ActorContext,
        correction_id: int,
        command: UpdateTimeCorrectionCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> TimeCorrectionDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.time_corrections.get_by_id(actor.tenant_id, correction_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="TimeCorrection", identifier=correction_id)

            self._policy.authorize(
                actor,
                PolicyAction.UPDATE,
                PolicyResource.TIME_CORRECTION,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            if row.status not in {CorrectionStatus.DRAFT, CorrectionStatus.UNDER_REVIEW}:
                raise BusinessRuleViolationError(
                    f"Cannot edit time correction in status {row.status.value!r}"
                )

            attendance = await uow.attendance_records.get_by_id(actor.tenant_id, row.attendance_id)
            if attendance is None or not attendance.is_active:
                raise NotFoundError(resource="AttendanceRecord", identifier=row.attendance_id)

            new_in = (
                command.corrected_clock_in
                if command.corrected_clock_in is not _UNSET
                else row.corrected_clock_in
            )
            new_out = (
                command.corrected_clock_out
                if command.corrected_clock_out is not _UNSET
                else row.corrected_clock_out
            )
            if new_in is None and new_out is None:
                raise ValidationError(
                    "At least one of corrected_clock_in or corrected_clock_out is required"
                )
            if new_in is not None and new_out is not None and new_out <= new_in:
                raise ValidationError(
                    "corrected_clock_out must be after corrected_clock_in",
                    field="corrected_clock_out",
                )

            pattern = await self._load_shift_pattern(uow, attendance)
            self._validate_correction_window(
                attendance=attendance,
                corrected_in=new_in,
                corrected_out=new_out,
                pattern=pattern,
            )

            if command.reason is not None:
                cleaned = command.reason.strip()
                if not cleaned:
                    raise ValidationError("reason cannot be empty", field="reason")
                row.reason = cleaned
            row.corrected_clock_in = new_in
            row.corrected_clock_out = new_out
            row.updated_at = now
            saved = await uow.time_corrections.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_TIME_CORRECTION,
                table_affected="time_corrections",
                record_id=correction_id,
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def approve_or_reject(
        self,
        actor: ActorContext,
        correction_id: int,
        command: ApproveTimeCorrectionCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> TimeCorrectionDTO:
        """Approve or reject a time correction, updating attendance hours on approval."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.time_corrections.get_by_id(actor.tenant_id, correction_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="TimeCorrection", identifier=correction_id)

            action = PolicyAction.APPROVE if command.approved else PolicyAction.REJECT
            self._policy.authorize(
                actor,
                action,
                PolicyResource.TIME_CORRECTION,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )

            if command.approved:
                attendance = await uow.attendance_records.get_by_id(
                    actor.tenant_id, row.attendance_id
                )
                if attendance is None or not attendance.is_active:
                    raise NotFoundError(resource="AttendanceRecord", identifier=row.attendance_id)

                row.approve(actor.user_id, now)
                pattern = await self._load_shift_pattern(uow, attendance)
                self._apply_correction_to_attendance(attendance, row, pattern, now)
                await uow.attendance_records.update(attendance)
                audit_action = SystemAction.APPROVE_TIME_CORRECTION
            else:
                row.reject(actor.user_id, now)
                audit_action = SystemAction.REJECT_TIME_CORRECTION

            saved = await uow.time_corrections.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=audit_action,
                table_affected="time_corrections",
                record_id=correction_id,
                new_values={"status": saved.status.value, "approved_by": actor.user_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def delete_correction(
        self,
        actor: ActorContext,
        correction_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.time_corrections.get_by_id(actor.tenant_id, correction_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="TimeCorrection", identifier=correction_id)

            self._policy.authorize(
                actor,
                PolicyAction.DELETE,
                PolicyResource.TIME_CORRECTION,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            row.is_active = False
            row.deleted_at = now
            row.updated_at = now
            await uow.time_corrections.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_TIME_CORRECTION,
                table_affected="time_corrections",
                record_id=correction_id,
                audit_context=audit_context,
            )
            await uow.commit()

    # ------------------------------------------------------------------
    # Internal Validation & Recalculation (uses ShiftPattern.start_time/end_time)
    # ------------------------------------------------------------------

    async def _load_shift_pattern(
        self,
        uow: WorkforceUnitOfWork,
        attendance: AttendanceRecord,
    ) -> ShiftPattern | None:
        assignment = await uow.shift_assignments.get_active_for_user_on_date(
            attendance.tenant_id, attendance.user_id, attendance.date
        )
        if assignment is None:
            return None
        pattern = await uow.shift_patterns.get_by_id(attendance.tenant_id, assignment.pattern_id)
        return pattern if pattern is not None and pattern.is_active else None

    def _validate_correction_window(
        self,
        *,
        attendance: AttendanceRecord,
        corrected_in: datetime | None,
        corrected_out: datetime | None,
        pattern: ShiftPattern | None,
    ) -> None:
        effective_in = corrected_in or attendance.clock_in_time
        effective_out = corrected_out or attendance.clock_out_time

        if effective_out is not None and effective_out <= effective_in:
            raise ValidationError(
                "Effective clock-out time must be strictly after clock-in time",
                field="corrected_clock_out",
            )

        max_delta = timedelta(hours=float(self._max_correction_hours))
        if corrected_in is not None and abs(corrected_in - attendance.clock_in_time) > max_delta:
            raise BusinessRuleViolationError(
                f"Clock-in correction exceeds maximum allowed delta of "
                f"{self._max_correction_hours} hours"
            )
        if (
            corrected_out is not None
            and attendance.clock_out_time is not None
            and abs(corrected_out - attendance.clock_out_time) > max_delta
        ):
            raise BusinessRuleViolationError(
                f"Clock-out correction exceeds maximum allowed delta of "
                f"{self._max_correction_hours} hours"
            )

        # Validate against ShiftPattern.start_time / end_time (actual `time`, never `date`)
        if pattern is not None:
            tz = effective_in.tzinfo
            shift_start = datetime.combine(attendance.date, pattern.start_time, tzinfo=tz)
            end_date = (
                attendance.date + timedelta(days=1) if pattern.is_overnight else attendance.date
            )
            shift_end = datetime.combine(end_date, pattern.end_time, tzinfo=tz)
            if abs(effective_in - shift_start) > max_delta:
                raise BusinessRuleViolationError(
                    "Corrected clock-in deviates too far from assigned shift start time"
                )
            if effective_out is not None and abs(effective_out - shift_end) > max_delta:
                raise BusinessRuleViolationError(
                    "Corrected clock-out deviates too far from assigned shift end time"
                )

    def _apply_correction_to_attendance(
        self,
        attendance: AttendanceRecord,
        correction: TimeCorrection,
        pattern: ShiftPattern | None,
        now: datetime,
    ) -> None:
        if correction.corrected_clock_in is not None:
            attendance.clock_in_time = correction.corrected_clock_in
        if correction.corrected_clock_out is not None:
            attendance.clock_out_time = correction.corrected_clock_out

        if attendance.clock_out_time is not None:
            if attendance.clock_out_time <= attendance.clock_in_time:
                raise ValidationError(
                    "Corrected clock_out_time must be strictly after clock_in_time"
                )
            elapsed_seconds = Decimal(
                str((attendance.clock_out_time - attendance.clock_in_time).total_seconds())
            )
            net_seconds = max(
                Decimal("0"), elapsed_seconds - Decimal(attendance.break_duration * 60)
            )
            total_hours = (net_seconds / Decimal("3600")).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
            standard_hours = (
                pattern.expected_hours if pattern is not None else self._default_standard_hours
            )
            overtime_hours = max(Decimal("0.00"), total_hours - standard_hours).quantize(
                _TWO_DP, rounding=ROUND_HALF_UP
            )
            attendance.total_hours = total_hours
            attendance.overtime_hours = overtime_hours
        attendance.updated_at = now

    @staticmethod
    def _to_dto(c: TimeCorrection) -> TimeCorrectionDTO:
        assert c.correction_id is not None
        return TimeCorrectionDTO(
            correction_id=c.correction_id,
            tenant_id=c.tenant_id,
            attendance_id=c.attendance_id,
            user_id=c.user_id,
            original_clock_in=c.original_clock_in,
            original_clock_out=c.original_clock_out,
            corrected_clock_in=c.corrected_clock_in,
            corrected_clock_out=c.corrected_clock_out,
            reason=c.reason,
            status=c.status,
            approved_by=c.approved_by,
            approved_at=c.approved_at,
            is_active=c.is_active,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
