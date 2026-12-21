"""Shift pattern and employee shift assignment use-case service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.dto.workforce import (
    _UNSET,
    CreateShiftAssignmentCommand,
    CreateShiftPatternCommand,
    ShiftAssignmentDTO,
    ShiftPatternDTO,
    UpdateShiftAssignmentCommand,
    UpdateShiftPatternCommand,
)
from app.application.services._cache_helpers import (
    DEFAULT_READ_CACHE_TTL_SECONDS,
    invalidate_cache_prefix,
    read_cached_json,
    write_cached_dtos,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import ShiftAssignment, ShiftPattern
from app.domain.enums import ShiftType, SystemAction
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
from app.domain.ports import CachePort, ClockPort, WorkforceUnitOfWork
from app.domain.value_objects import AuditContext, ShiftWindow


class ShiftService:
    """Manages reusable shift patterns and non-overlapping employee shift assignments."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        require_active_shift_assignment: bool = False,
        cache: CachePort | None = None,
        cache_ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._require_active_shift_assignment = require_active_shift_assignment
        self._cache = cache
        self._cache_ttl = cache_ttl_seconds

    # ------------------------------------------------------------------
    # Shift Patterns
    # ------------------------------------------------------------------

    async def create_pattern(
        self,
        actor: ActorContext,
        command: CreateShiftPatternCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> ShiftPatternDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.SHIFT_PATTERN,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            dup = await uow.shift_patterns.get_by_name(actor.tenant_id, command.pattern_name)
            if dup is not None and dup.is_active:
                raise ConflictError(f"Shift pattern {command.pattern_name!r} already exists")

            pattern = await uow.shift_patterns.create(
                ShiftPattern(
                    tenant_id=actor.tenant_id,
                    pattern_name=command.pattern_name,
                    shift_type=command.shift_type,
                    start_time=command.start_time,
                    end_time=command.end_time,
                    break_duration=command.break_duration,
                    is_overnight=command.is_overnight,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert pattern.pattern_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_SHIFT_PATTERN,
                table_affected="shift_patterns",
                record_id=pattern.pattern_id,
                new_values={
                    "pattern_name": pattern.pattern_name,
                    "shift_type": pattern.shift_type.value,
                    "is_overnight": pattern.is_overnight,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:shift_patterns:")
            return self._to_pattern_dto(pattern)

    async def get_pattern(self, actor: ActorContext, pattern_id: int) -> ShiftPatternDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.SHIFT_PATTERN,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, pattern_id)
            if pattern is None or not pattern.is_active:
                raise NotFoundError(resource="ShiftPattern", identifier=pattern_id)
            return self._to_pattern_dto(pattern)

    async def list_patterns(
        self,
        actor: ActorContext,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ShiftPatternDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.LIST,
            PolicyResource.SHIFT_PATTERN,
            target_tenant_id=actor.tenant_id,
        )
        cache_key = f"t:{actor.tenant_id}:shift_patterns:list:{limit}:{offset}"
        cached = await read_cached_json(self._cache, cache_key)
        if cached is not None:
            return [self._pattern_dto_from_dict(item) for item in cached]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.shift_patterns.list_active(actor.tenant_id, limit=limit, offset=offset)
            result = [self._to_pattern_dto(r) for r in rows]
        await write_cached_dtos(self._cache, cache_key, result, ttl_seconds=self._cache_ttl)
        return result

    async def update_pattern(
        self,
        actor: ActorContext,
        pattern_id: int,
        command: UpdateShiftPatternCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> ShiftPatternDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.SHIFT_PATTERN,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, pattern_id)
            if pattern is None or not pattern.is_active:
                raise NotFoundError(resource="ShiftPattern", identifier=pattern_id)

            new_name = (
                command.pattern_name.strip()
                if command.pattern_name is not None
                else pattern.pattern_name
            )
            if new_name != pattern.pattern_name:
                dup = await uow.shift_patterns.get_by_name(actor.tenant_id, new_name)
                if dup is not None and dup.is_active:
                    raise ConflictError(f"Shift pattern {new_name!r} already exists")

            new_start = command.start_time if command.start_time is not None else pattern.start_time
            new_end = command.end_time if command.end_time is not None else pattern.end_time
            new_break = (
                command.break_duration
                if command.break_duration is not None
                else pattern.break_duration
            )
            new_overnight = (
                command.is_overnight if command.is_overnight is not None else pattern.is_overnight
            )
            # Re-validate window invariants
            _ = ShiftWindow(
                start_time=new_start,
                end_time=new_end,
                is_overnight=new_overnight,
                break_duration_minutes=new_break,
            )

            pattern.pattern_name = new_name
            if command.shift_type is not None:
                pattern.shift_type = command.shift_type
            pattern.start_time = new_start
            pattern.end_time = new_end
            pattern.break_duration = new_break
            pattern.is_overnight = new_overnight
            pattern.updated_at = now

            saved = await uow.shift_patterns.update(pattern)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_SHIFT_PATTERN,
                table_affected="shift_patterns",
                record_id=pattern_id,
                new_values={"pattern_name": saved.pattern_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:shift_patterns:")
            return self._to_pattern_dto(saved)

    async def delete_pattern(
        self,
        actor: ActorContext,
        pattern_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.SHIFT_PATTERN,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, pattern_id)
            if pattern is None or not pattern.is_active:
                raise NotFoundError(resource="ShiftPattern", identifier=pattern_id)

            active_assignments = [
                a
                for a in await uow.shift_assignments.list_for_pattern(actor.tenant_id, pattern_id)
                if a.is_active
            ]
            if active_assignments:
                raise BusinessRuleViolationError(
                    "Cannot delete shift pattern with active employee assignments"
                )

            pattern.is_active = False
            pattern.deleted_at = now
            pattern.updated_at = now
            await uow.shift_patterns.update(pattern)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_SHIFT_PATTERN,
                table_affected="shift_patterns",
                record_id=pattern_id,
                old_values={"pattern_name": pattern.pattern_name},
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:shift_patterns:")

    # ------------------------------------------------------------------
    # Shift Assignments
    # ------------------------------------------------------------------

    async def create_assignment(
        self,
        actor: ActorContext,
        command: CreateShiftAssignmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> ShiftAssignmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.SHIFT_ASSIGNMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, command.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=command.user_id)
            pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, command.pattern_id)
            if pattern is None or not pattern.is_active:
                raise NotFoundError(resource="ShiftPattern", identifier=command.pattern_id)

            candidate = ShiftAssignment(
                tenant_id=actor.tenant_id,
                user_id=command.user_id,
                pattern_id=command.pattern_id,
                effective_from=command.effective_from,
                effective_to=command.effective_to,
                created_at=now,
                updated_at=now,
            )
            existing = await uow.shift_assignments.list_for_user(actor.tenant_id, command.user_id)
            if any(a.is_active and candidate.overlaps_with(a) for a in existing):
                raise ConflictError("Shift assignment overlaps an existing active shift assignment")

            saved = await uow.shift_assignments.create(candidate)
            assert saved.assignment_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_SHIFT_ASSIGNMENT,
                table_affected="shift_assignments",
                record_id=saved.assignment_id,
                new_values={
                    "user_id": saved.user_id,
                    "pattern_id": saved.pattern_id,
                    "effective_from": saved.effective_from,
                    "effective_to": saved.effective_to,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_assignment_dto(saved)

    async def get_assignment(self, actor: ActorContext, assignment_id: int) -> ShiftAssignmentDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.shift_assignments.get_by_id(actor.tenant_id, assignment_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="ShiftAssignment", identifier=assignment_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.SHIFT_ASSIGNMENT,
                target_user_id=row.user_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_assignment_dto(row)

    async def list_my_shifts(self, actor: ActorContext) -> list[ShiftAssignmentDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.SHIFT_ASSIGNMENT,
            target_user_id=actor.user_id,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.shift_assignments.list_for_user(actor.tenant_id, actor.user_id)
            return [self._to_assignment_dto(r) for r in rows if r.is_active]

    async def list_assignments(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        pattern_id: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ShiftAssignmentDTO]:
        scope = self._policy.resolve_scope(
            actor, PolicyAction.LIST, PolicyResource.SHIFT_ASSIGNMENT
        )
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list shift assignments")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                rows = await uow.shift_assignments.list_active(
                    actor.tenant_id,
                    user_id=user_id,
                    pattern_id=pattern_id,
                    limit=limit,
                    offset=offset,
                )
            elif scope == AccessScope.TEAM:
                allowed = actor.subordinate_ids | {actor.user_id}
                if user_id is not None and user_id not in allowed:
                    raise AuthorizationError("Cannot view shift assignments outside your team")
                all_rows = await uow.shift_assignments.list_active(
                    actor.tenant_id, user_id=user_id, pattern_id=pattern_id, limit=500, offset=0
                )
                rows = [r for r in all_rows if r.user_id in allowed][offset : offset + limit]
            else:
                if user_id is not None and user_id != actor.user_id:
                    raise AuthorizationError("Cannot view another user's shift assignments")
                own_rows = await uow.shift_assignments.list_for_user(actor.tenant_id, actor.user_id)
                rows = [r for r in own_rows if pattern_id is None or r.pattern_id == pattern_id][
                    offset : offset + limit
                ]
            return [self._to_assignment_dto(r) for r in rows if r.is_active]

    async def update_assignment(
        self,
        actor: ActorContext,
        assignment_id: int,
        command: UpdateShiftAssignmentCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> ShiftAssignmentDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.SHIFT_ASSIGNMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.shift_assignments.get_by_id(actor.tenant_id, assignment_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="ShiftAssignment", identifier=assignment_id)

            new_pattern_id = (
                command.pattern_id if command.pattern_id is not None else row.pattern_id
            )
            if new_pattern_id != row.pattern_id:
                pattern = await uow.shift_patterns.get_by_id(actor.tenant_id, new_pattern_id)
                if pattern is None or not pattern.is_active:
                    raise NotFoundError(resource="ShiftPattern", identifier=new_pattern_id)

            new_from = (
                command.effective_from if command.effective_from is not None else row.effective_from
            )
            new_to = (
                command.effective_to if command.effective_to is not _UNSET else row.effective_to
            )
            if new_to is not None and new_to < new_from:
                raise ValidationError(
                    "effective_to must be on or after effective_from", field="effective_to"
                )

            probe = ShiftAssignment(
                tenant_id=row.tenant_id,
                assignment_id=row.assignment_id,
                user_id=row.user_id,
                pattern_id=new_pattern_id,
                effective_from=new_from,
                effective_to=new_to,
            )
            others = [
                a
                for a in await uow.shift_assignments.list_for_user(actor.tenant_id, row.user_id)
                if a.is_active and a.assignment_id != assignment_id
            ]
            if any(probe.overlaps_with(a) for a in others):
                raise ConflictError("Updated shift assignment overlaps another active assignment")

            row.pattern_id = new_pattern_id
            row.effective_from = new_from
            row.effective_to = new_to
            row.updated_at = now
            saved = await uow.shift_assignments.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_SHIFT_ASSIGNMENT,
                table_affected="shift_assignments",
                record_id=assignment_id,
                new_values={"pattern_id": saved.pattern_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_assignment_dto(saved)

    async def delete_assignment(
        self,
        actor: ActorContext,
        assignment_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.SHIFT_ASSIGNMENT,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.shift_assignments.get_by_id(actor.tenant_id, assignment_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="ShiftAssignment", identifier=assignment_id)

            if self._require_active_shift_assignment:
                active = [
                    a
                    for a in await uow.shift_assignments.list_for_user(actor.tenant_id, row.user_id)
                    if a.is_active
                ]
                if len(active) <= 1:
                    raise BusinessRuleViolationError(
                        "Cannot delete employee's sole active shift assignment"
                    )

            row.is_active = False
            row.deleted_at = now
            row.updated_at = now
            await uow.shift_assignments.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_SHIFT_ASSIGNMENT,
                table_affected="shift_assignments",
                record_id=assignment_id,
                old_values={"user_id": row.user_id, "pattern_id": row.pattern_id},
                audit_context=audit_context,
            )
            await uow.commit()

    @staticmethod
    def _pattern_dto_from_dict(raw: dict[str, Any]) -> ShiftPatternDTO:
        return ShiftPatternDTO(
            pattern_id=int(raw["pattern_id"]),
            tenant_id=UUID(raw["tenant_id"]),
            pattern_name=str(raw["pattern_name"]),
            shift_type=ShiftType(raw["shift_type"]),
            start_time=time.fromisoformat(raw["start_time"]),
            end_time=time.fromisoformat(raw["end_time"]),
            break_duration=int(raw["break_duration"]),
            is_overnight=bool(raw["is_overnight"]),
            expected_hours=Decimal(raw["expected_hours"]),
            is_active=bool(raw["is_active"]),
            created_at=datetime.fromisoformat(raw["created_at"]) if raw["created_at"] else None,
            updated_at=datetime.fromisoformat(raw["updated_at"]) if raw["updated_at"] else None,
        )

    @staticmethod
    def _to_pattern_dto(p: ShiftPattern) -> ShiftPatternDTO:
        assert p.pattern_id is not None
        return ShiftPatternDTO(
            pattern_id=p.pattern_id,
            tenant_id=p.tenant_id,
            pattern_name=p.pattern_name,
            shift_type=p.shift_type,
            start_time=p.start_time,
            end_time=p.end_time,
            break_duration=p.break_duration,
            is_overnight=p.is_overnight,
            expected_hours=p.expected_hours,
            is_active=p.is_active,
            created_at=p.created_at,
            updated_at=p.updated_at,
        )

    @staticmethod
    def _to_assignment_dto(a: ShiftAssignment) -> ShiftAssignmentDTO:
        assert a.assignment_id is not None
        return ShiftAssignmentDTO(
            assignment_id=a.assignment_id,
            tenant_id=a.tenant_id,
            user_id=a.user_id,
            pattern_id=a.pattern_id,
            effective_from=a.effective_from,
            effective_to=a.effective_to,
            is_active=a.is_active,
            created_at=a.created_at,
            updated_at=a.updated_at,
        )
