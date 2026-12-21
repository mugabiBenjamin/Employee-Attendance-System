"""Overtime record submission, holiday/cap validation, and approval service."""

from __future__ import annotations

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal

from app.application.dto.workforce import (
    _UNSET,
    ApproveOvertimeCommand,
    CreateOvertimeCommand,
    OvertimeRecordDTO,
    UpdateOvertimeCommand,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import OvertimeRecord
from app.domain.enums import OvertimeStatus, SystemAction
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    NotFoundError,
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

_TWO_DP = Decimal("0.01")


class OvertimeService:
    """Overtime claims with attendance cap, holiday check, and segregation of duties."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        check_holidays_on_overtime: bool = True,
        prevent_delete_approved_overtime: bool = True,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._check_holidays = check_holidays_on_overtime
        self._prevent_delete_approved = prevent_delete_approved_overtime

    async def create_overtime(
        self,
        actor: ActorContext,
        command: CreateOvertimeCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> OvertimeRecordDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            attendance = await uow.attendance_records.get_by_id(
                actor.tenant_id, command.attendance_id
            )
            if attendance is None or not attendance.is_active:
                raise NotFoundError(resource="AttendanceRecord", identifier=command.attendance_id)

            target_uid = command.user_id if command.user_id is not None else attendance.user_id
            if target_uid != attendance.user_id:
                raise BusinessRuleViolationError(
                    "Overtime user_id must match the referenced attendance record owner"
                )

            self._policy.authorize(
                actor,
                PolicyAction.CREATE,
                PolicyResource.OVERTIME,
                target_user_id=target_uid,
                target_tenant_id=actor.tenant_id,
            )

            if self._check_holidays:
                user = await uow.users.get_by_id(actor.tenant_id, target_uid)
                dept_id = user.department_id if user is not None else None
                holidays = await uow.holidays.list_in_range(
                    actor.tenant_id, attendance.date, attendance.date, department_id=dept_id
                )
                if any(h.applies_to_department(dept_id) for h in holidays):
                    raise BusinessRuleViolationError(
                        f"Overtime cannot be claimed on holiday {attendance.date.isoformat()}"
                    )

            existing_claims = [
                r
                for r in await uow.overtime_records.list_for_attendance(
                    actor.tenant_id, command.attendance_id
                )
                if r.is_active
                and r.status not in {OvertimeStatus.REJECTED, OvertimeStatus.CANCELLED}
            ]
            claimed_so_far = sum((r.overtime_hours for r in existing_claims), Decimal("0.00"))
            if claimed_so_far + command.overtime_hours > attendance.overtime_hours:
                raise BusinessRuleViolationError(
                    f"Claimed overtime ({claimed_so_far + command.overtime_hours}h) exceeds "
                    f"recorded attendance overtime ({attendance.overtime_hours}h)"
                )

            record = await uow.overtime_records.create(
                OvertimeRecord(
                    tenant_id=actor.tenant_id,
                    attendance_id=command.attendance_id,
                    user_id=target_uid,
                    date=attendance.date,
                    overtime_hours=command.overtime_hours,
                    overtime_rate=command.overtime_rate,
                    description=command.description,
                    status=OvertimeStatus.PENDING,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert record.overtime_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_OVERTIME_RECORD,
                table_affected="overtime_records",
                record_id=record.overtime_id,
                new_values={
                    "user_id": record.user_id,
                    "overtime_hours": record.overtime_hours,
                    "overtime_amount": record.overtime_amount,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(record)

    async def get_overtime(self, actor: ActorContext, overtime_id: int) -> OvertimeRecordDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.overtime_records.get_by_id(actor.tenant_id, overtime_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="OvertimeRecord", identifier=overtime_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.OVERTIME,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_dto(row)

    async def list_overtime(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        status: OvertimeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OvertimeRecordDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.OVERTIME)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list overtime records")

        user_ids: list[int] | None
        if scope == AccessScope.ALL:
            user_ids = [user_id] if user_id is not None else None
        elif scope == AccessScope.TEAM:
            allowed = actor.subordinate_ids | {actor.user_id}
            if user_id is not None:
                if user_id not in allowed:
                    raise AuthorizationError("Cannot view overtime records outside your team")
                user_ids = [user_id]
            else:
                user_ids = sorted(allowed)
        else:
            if user_id is not None and user_id != actor.user_id:
                raise AuthorizationError("Cannot view another user's overtime records")
            user_ids = [actor.user_id]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.overtime_records.list_records(
                actor.tenant_id,
                user_ids=user_ids,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_dto(r) for r in rows if r.is_active]

    async def list_team_overtime(
        self,
        actor: ActorContext,
        *,
        status: OvertimeStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OvertimeRecordDTO]:
        """List overtime claims for direct subordinates (or all tenant users for HR/Admin)."""
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.OVERTIME)
        if scope not in {AccessScope.TEAM, AccessScope.ALL}:
            raise AuthorizationError("Requires team or organization overtime view permission")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                user_ids = None
            else:
                if not actor.subordinate_ids:
                    return []
                user_ids = sorted(actor.subordinate_ids)
            rows = await uow.overtime_records.list_records(
                actor.tenant_id,
                user_ids=user_ids,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_dto(r) for r in rows if r.is_active]

    async def update_overtime(
        self,
        actor: ActorContext,
        overtime_id: int,
        command: UpdateOvertimeCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> OvertimeRecordDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.overtime_records.get_by_id(actor.tenant_id, overtime_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="OvertimeRecord", identifier=overtime_id)

            self._policy.authorize(
                actor,
                PolicyAction.UPDATE,
                PolicyResource.OVERTIME,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            if row.status != OvertimeStatus.PENDING:
                raise BusinessRuleViolationError(
                    f"Cannot update overtime record in status {row.status.value!r}"
                )

            new_hours = (
                command.overtime_hours if command.overtime_hours is not None else row.overtime_hours
            )
            new_rate = (
                command.overtime_rate if command.overtime_rate is not None else row.overtime_rate
            )

            attendance = await uow.attendance_records.get_by_id(actor.tenant_id, row.attendance_id)
            if attendance is None or not attendance.is_active:
                raise NotFoundError(resource="AttendanceRecord", identifier=row.attendance_id)
            other_claims = [
                r
                for r in await uow.overtime_records.list_for_attendance(
                    actor.tenant_id, row.attendance_id
                )
                if r.is_active
                and r.overtime_id != overtime_id
                and r.status not in {OvertimeStatus.REJECTED, OvertimeStatus.CANCELLED}
            ]
            other_hours = sum((r.overtime_hours for r in other_claims), Decimal("0.00"))
            if other_hours + new_hours > attendance.overtime_hours:
                raise BusinessRuleViolationError(
                    "Updated overtime hours exceed recorded attendance overtime"
                )

            row.overtime_hours = new_hours
            row.overtime_rate = new_rate
            row.overtime_amount = (new_hours * new_rate).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
            if command.description is not _UNSET:
                row.description = command.description
            row.updated_at = now
            saved = await uow.overtime_records.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_OVERTIME_RECORD,
                table_affected="overtime_records",
                record_id=overtime_id,
                new_values={
                    "overtime_hours": saved.overtime_hours,
                    "overtime_amount": saved.overtime_amount,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def approve_or_reject(
        self,
        actor: ActorContext,
        overtime_id: int,
        command: ApproveOvertimeCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> OvertimeRecordDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.overtime_records.get_by_id(actor.tenant_id, overtime_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="OvertimeRecord", identifier=overtime_id)

            action = PolicyAction.APPROVE if command.approved else PolicyAction.REJECT
            self._policy.authorize(
                actor,
                action,
                PolicyResource.OVERTIME,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )

            if command.approved:
                row.approve(actor.user_id, now, comments=command.comments)
                audit_action = SystemAction.APPROVE_OVERTIME_RECORD
            else:
                row.reject(actor.user_id, now, comments=command.comments)
                audit_action = SystemAction.REJECT_OVERTIME_RECORD

            saved = await uow.overtime_records.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=audit_action,
                table_affected="overtime_records",
                record_id=overtime_id,
                new_values={"status": saved.status.value, "approved_by": actor.user_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_dto(saved)

    async def delete_overtime(
        self,
        actor: ActorContext,
        overtime_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.overtime_records.get_by_id(actor.tenant_id, overtime_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="OvertimeRecord", identifier=overtime_id)

            self._policy.authorize(
                actor,
                PolicyAction.DELETE,
                PolicyResource.OVERTIME,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            if self._prevent_delete_approved and row.status == OvertimeStatus.APPROVED:
                raise BusinessRuleViolationError("Cannot delete an approved overtime record")

            row.is_active = False
            row.deleted_at = now
            row.updated_at = now
            await uow.overtime_records.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_OVERTIME_RECORD,
                table_affected="overtime_records",
                record_id=overtime_id,
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _to_dto(r: OvertimeRecord) -> OvertimeRecordDTO:
        assert r.overtime_id is not None
        return OvertimeRecordDTO(
            overtime_id=r.overtime_id,
            tenant_id=r.tenant_id,
            attendance_id=r.attendance_id,
            user_id=r.user_id,
            date=r.date,
            overtime_hours=r.overtime_hours,
            overtime_rate=r.overtime_rate,
            overtime_amount=r.overtime_amount,
            description=r.description,
            status=r.status,
            comments=r.comments,
            approved_by=r.approved_by,
            approved_at=r.approved_at,
            is_active=r.is_active,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
