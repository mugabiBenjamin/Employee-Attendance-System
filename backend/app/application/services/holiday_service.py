"""Holiday calendar management use-case service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from uuid import UUID

from app.application.dto.workforce import (
    _UNSET,
    CreateHolidayCommand,
    HolidayDTO,
    UpdateHolidayCommand,
)
from app.application.services._cache_helpers import (
    DEFAULT_READ_CACHE_TTL_SECONDS,
    invalidate_cache_prefix,
    read_cached_json,
    write_cached_dtos,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import Holiday
from app.domain.enums import SystemAction
from app.domain.exceptions import ConflictError, NotFoundError, ValidationError
from app.domain.policies import (
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import CachePort, ClockPort, WorkforceUnitOfWork
from app.domain.value_objects import AuditContext


class HolidayService:
    """Tenant-wide and department-scoped holiday calendar management."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        cache: CachePort | None = None,
        cache_ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._cache = cache
        self._cache_ttl = cache_ttl_seconds

    async def create_holiday(
        self,
        actor: ActorContext,
        command: CreateHolidayCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> HolidayDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.HOLIDAY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        dept_id = None if command.applies_to_all else command.department_id

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if dept_id is not None:
                dept = await uow.departments.get_by_id(actor.tenant_id, dept_id)
                if dept is None or not dept.is_active:
                    raise NotFoundError(resource="Department", identifier=dept_id)

            same_day = await uow.holidays.list_in_range(
                actor.tenant_id,
                command.holiday_date,
                command.holiday_date,
                department_id=dept_id,
            )
            if any(h.is_active and h.department_id == dept_id for h in same_day):
                raise ConflictError(
                    f"Holiday already exists on {command.holiday_date.isoformat()} for this scope"
                )

            holiday = await uow.holidays.create(
                Holiday(
                    tenant_id=actor.tenant_id,
                    holiday_name=command.holiday_name,
                    holiday_date=command.holiday_date,
                    year=command.holiday_date.year,
                    description=command.description,
                    is_recurring=command.is_recurring,
                    applies_to_all=command.applies_to_all,
                    department_id=dept_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert holiday.holiday_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_HOLIDAY,
                table_affected="holiday_calendar",
                record_id=holiday.holiday_id,
                new_values={
                    "holiday_name": holiday.holiday_name,
                    "holiday_date": holiday.holiday_date,
                    "applies_to_all": holiday.applies_to_all,
                    "department_id": holiday.department_id,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:holidays:")
            return self._to_dto(holiday)

    async def get_holiday(self, actor: ActorContext, holiday_id: int) -> HolidayDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.HOLIDAY,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.holidays.get_by_id(actor.tenant_id, holiday_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="Holiday", identifier=holiday_id)
            return self._to_dto(row)

    async def list_holidays(
        self,
        actor: ActorContext,
        *,
        year: int | None = None,
        department_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[HolidayDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.LIST,
            PolicyResource.HOLIDAY,
            target_tenant_id=actor.tenant_id,
        )
        cache_key = f"t:{actor.tenant_id}:holidays:list:{year}:{department_id}:{limit}:{offset}"
        cached = await read_cached_json(self._cache, cache_key)
        if cached is not None:
            return [self._dto_from_dict(item) for item in cached]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.holidays.list_active(
                actor.tenant_id,
                year=year,
                department_id=department_id,
                limit=limit,
                offset=offset,
            )
            result = [self._to_dto(r) for r in rows if r.is_active]
        await write_cached_dtos(self._cache, cache_key, result, ttl_seconds=self._cache_ttl)
        return result

    async def update_holiday(
        self,
        actor: ActorContext,
        holiday_id: int,
        command: UpdateHolidayCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> HolidayDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.HOLIDAY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.holidays.get_by_id(actor.tenant_id, holiday_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="Holiday", identifier=holiday_id)

            new_name = (
                command.holiday_name.strip()
                if command.holiday_name is not None
                else row.holiday_name
            )
            new_date = (
                command.holiday_date if command.holiday_date is not None else row.holiday_date
            )
            new_applies_to_all = (
                command.applies_to_all if command.applies_to_all is not None else row.applies_to_all
            )
            new_dept_id = (
                None
                if new_applies_to_all
                else (
                    command.department_id
                    if command.department_id is not _UNSET
                    else row.department_id
                )
            )
            if not new_applies_to_all and new_dept_id is None:
                raise ValidationError(
                    "department_id is required when applies_to_all is False",
                    field="department_id",
                )
            if new_dept_id is not None:
                dept = await uow.departments.get_by_id(actor.tenant_id, new_dept_id)
                if dept is None or not dept.is_active:
                    raise NotFoundError(resource="Department", identifier=new_dept_id)

            same_day = await uow.holidays.list_in_range(
                actor.tenant_id, new_date, new_date, department_id=new_dept_id
            )
            if any(
                h.is_active and h.holiday_id != holiday_id and h.department_id == new_dept_id
                for h in same_day
            ):
                raise ConflictError(
                    f"Holiday already exists on {new_date.isoformat()} for this scope"
                )

            row.holiday_name = new_name
            row.holiday_date = new_date
            row.year = new_date.year
            row.applies_to_all = new_applies_to_all
            row.department_id = new_dept_id
            if command.description is not _UNSET:
                row.description = command.description
            if command.is_recurring is not None:
                row.is_recurring = command.is_recurring
            row.updated_at = now

            saved = await uow.holidays.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_HOLIDAY,
                table_affected="holiday_calendar",
                record_id=holiday_id,
                new_values={"holiday_name": saved.holiday_name, "holiday_date": saved.holiday_date},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:holidays:")
            return self._to_dto(saved)

    async def delete_holiday(
        self,
        actor: ActorContext,
        holiday_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.HOLIDAY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.holidays.get_by_id(actor.tenant_id, holiday_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="Holiday", identifier=holiday_id)

            row.is_active = False
            row.deleted_at = now
            row.updated_at = now
            await uow.holidays.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_HOLIDAY,
                table_affected="holiday_calendar",
                record_id=holiday_id,
                old_values={"holiday_name": row.holiday_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:holidays:")

    @staticmethod
    def _dto_from_dict(raw: dict[str, Any]) -> HolidayDTO:
        return HolidayDTO(
            holiday_id=int(raw["holiday_id"]),
            tenant_id=UUID(raw["tenant_id"]),
            holiday_name=str(raw["holiday_name"]),
            holiday_date=date.fromisoformat(raw["holiday_date"]),
            year=int(raw["year"]),
            description=raw["description"],
            is_recurring=bool(raw["is_recurring"]),
            applies_to_all=bool(raw["applies_to_all"]),
            department_id=raw["department_id"],
            is_active=bool(raw["is_active"]),
            created_at=datetime.fromisoformat(raw["created_at"]) if raw["created_at"] else None,
            updated_at=datetime.fromisoformat(raw["updated_at"]) if raw["updated_at"] else None,
        )

    @staticmethod
    def _to_dto(h: Holiday) -> HolidayDTO:
        assert h.holiday_id is not None
        return HolidayDTO(
            holiday_id=h.holiday_id,
            tenant_id=h.tenant_id,
            holiday_name=h.holiday_name,
            holiday_date=h.holiday_date,
            year=h.year,
            description=h.description,
            is_recurring=h.is_recurring,
            applies_to_all=h.applies_to_all,
            department_id=h.department_id,
            is_active=h.is_active,
            created_at=h.created_at,
            updated_at=h.updated_at,
        )
