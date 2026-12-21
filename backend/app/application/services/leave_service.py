"""Leave policies, optimistic-locked balances, requests, and multi-level approval workflows."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.dto.workforce import (
    _UNSET,
    ApproveLeaveRequestCommand,
    CreateLeavePolicyCommand,
    CreateLeaveRequestCommand,
    DefineWorkflowStepsCommand,
    LeaveApprovalWorkflowDTO,
    LeaveBalanceDTO,
    LeavePolicyDTO,
    LeaveRequestDTO,
    UpdateLeaveBalanceCommand,
    UpdateLeavePolicyCommand,
    UpdateLeaveRequestCommand,
    UpdateWorkflowStepCommand,
    WorkflowDecisionCommand,
)
from app.application.services._cache_helpers import (
    DEFAULT_READ_CACHE_TTL_SECONDS,
    invalidate_cache_prefix,
    read_cached_json,
    write_cached_dtos,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import (
    LeaveApprovalWorkflow,
    LeaveBalance,
    LeavePolicy,
    LeaveRequest,
)
from app.domain.enums import (
    EmployeeType,
    LeaveRequestStatus,
    LeaveType,
    SystemAction,
)
from app.domain.exceptions import (
    AuthorizationError,
    BusinessRuleViolationError,
    ConflictError,
    NotFoundError,
    OptimisticLockError,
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
from app.domain.value_objects import AuditContext, DateRange


class LeaveService:
    """Comprehensive leave management and multi-level sequential approval workflow service."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], WorkforceUnitOfWork],
        clock: ClockPort,
        audit_service: AuditService,
        policy: CentralAuthorizationPolicy | None = None,
        check_holidays_on_leave: bool = True,
        cache: CachePort | None = None,
        cache_ttl_seconds: int = DEFAULT_READ_CACHE_TTL_SECONDS,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._audit = audit_service
        self._policy = policy or CentralAuthorizationPolicy()
        self._check_holidays = check_holidays_on_leave
        self._cache = cache
        self._cache_ttl = cache_ttl_seconds

    # ==================================================================
    # 1. Leave Policies (with automatic balance provisioning)
    # ==================================================================

    async def create_policy(
        self,
        actor: ActorContext,
        command: CreateLeavePolicyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeavePolicyDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.LEAVE_POLICY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        current_year = self._clock.today().year

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            existing = await uow.leave_policies.list_active(actor.tenant_id)
            if any(
                p.employee_type == command.employee_type
                and p.leave_type == command.leave_type
                and p.effective_from == command.effective_from
                for p in existing
            ):
                raise ConflictError(
                    "An active leave policy already exists for this employee_type, "
                    "leave_type, and effective_from date"
                )

            policy = await uow.leave_policies.create(
                LeavePolicy(
                    tenant_id=actor.tenant_id,
                    employee_type=command.employee_type,
                    leave_type=command.leave_type,
                    annual_allocation=command.annual_allocation,
                    carry_forward_limit=command.carry_forward_limit,
                    max_consecutive_days=command.max_consecutive_days,
                    requires_approval=command.requires_approval,
                    approval_levels=command.approval_levels,
                    accrual_rate=command.accrual_rate,
                    effective_from=command.effective_from,
                    effective_to=command.effective_to,
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            assert policy.policy_id is not None

            await self._sync_balances_for_policy(uow, policy=policy, year=current_year, now=now)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_LEAVE_POLICY,
                table_affected="leave_policies",
                record_id=policy.policy_id,
                new_values={
                    "employee_type": policy.employee_type.value,
                    "leave_type": policy.leave_type.value,
                    "annual_allocation": policy.annual_allocation,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:leave_policies:")
            return self._to_policy_dto(policy)

    async def get_policy(self, actor: ActorContext, policy_id: int) -> LeavePolicyDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.LEAVE_POLICY,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.leave_policies.get_by_id(actor.tenant_id, policy_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="LeavePolicy", identifier=policy_id)
            return self._to_policy_dto(row)

    async def list_policies(self, actor: ActorContext) -> list[LeavePolicyDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.LIST,
            PolicyResource.LEAVE_POLICY,
            target_tenant_id=actor.tenant_id,
        )
        cache_key = f"t:{actor.tenant_id}:leave_policies:list"
        cached = await read_cached_json(self._cache, cache_key)
        if cached is not None:
            return [self._policy_dto_from_dict(item) for item in cached]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.leave_policies.list_active(actor.tenant_id)
            result = [self._to_policy_dto(r) for r in rows if r.is_active]
        await write_cached_dtos(self._cache, cache_key, result, ttl_seconds=self._cache_ttl)
        return result

    async def update_policy(
        self,
        actor: ActorContext,
        policy_id: int,
        command: UpdateLeavePolicyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeavePolicyDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.LEAVE_POLICY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        current_year = self._clock.today().year

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.leave_policies.get_by_id(actor.tenant_id, policy_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="LeavePolicy", identifier=policy_id)
            if row.version != command.version:
                raise OptimisticLockError(
                    expected_version=command.version, actual_version=row.version
                )

            if command.annual_allocation is not None:
                if command.annual_allocation < 0:
                    raise ValidationError("annual_allocation cannot be negative")
                row.annual_allocation = command.annual_allocation
            if command.carry_forward_limit is not None:
                if command.carry_forward_limit < 0:
                    raise ValidationError("carry_forward_limit cannot be negative")
                row.carry_forward_limit = command.carry_forward_limit
            if command.max_consecutive_days is not _UNSET:
                if command.max_consecutive_days is not None and command.max_consecutive_days <= 0:
                    raise ValidationError("max_consecutive_days must be positive")
                row.max_consecutive_days = command.max_consecutive_days
            if command.requires_approval is not None:
                row.requires_approval = command.requires_approval
            if command.approval_levels is not None:
                if not (1 <= command.approval_levels <= 5):
                    raise ValidationError("approval_levels must be 1-5")
                row.approval_levels = command.approval_levels
            if command.accrual_rate is not None:
                row.accrual_rate = command.accrual_rate
            if command.effective_to is not _UNSET:
                if command.effective_to is not None and command.effective_to < row.effective_from:
                    raise ValidationError("effective_to must be >= effective_from")
                row.effective_to = command.effective_to

            row.version += 1
            row.updated_at = now
            saved = await uow.leave_policies.update_with_version(row, command.version)

            if command.annual_allocation is not None:
                await self._sync_balances_for_policy(uow, policy=saved, year=current_year, now=now)

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_LEAVE_POLICY,
                table_affected="leave_policies",
                record_id=policy_id,
                new_values={
                    "annual_allocation": saved.annual_allocation,
                    "version": saved.version,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:leave_policies:")
            return self._to_policy_dto(saved)

    async def delete_policy(
        self,
        actor: ActorContext,
        policy_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.LEAVE_POLICY,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            row = await uow.leave_policies.get_by_id(actor.tenant_id, policy_id)
            if row is None or not row.is_active:
                raise NotFoundError(resource="LeavePolicy", identifier=policy_id)

            row.is_active = False
            row.deleted_at = now
            row.updated_at = now
            await uow.leave_policies.update(row)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_LEAVE_POLICY,
                table_affected="leave_policies",
                record_id=policy_id,
                audit_context=audit_context,
            )
            await uow.commit()
            await invalidate_cache_prefix(self._cache, f"t:{actor.tenant_id}:leave_policies:")

    # ==================================================================
    # 2. Leave Balances (with live pending_days & optimistic locking)
    # ==================================================================

    async def get_user_balances(
        self,
        actor: ActorContext,
        user_id: int,
        *,
        year: int | None = None,
    ) -> list[LeaveBalanceDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.LEAVE_BALANCE,
            target_user_id=user_id,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            balances = await uow.leave_balances.list_for_user(actor.tenant_id, user_id, year=year)
            pending_reqs = await uow.leave_requests.list_for_user(
                actor.tenant_id,
                user_id,
                status=LeaveRequestStatus.UNDER_REVIEW,
                limit=500,
                offset=0,
            )
            pending_by_key: dict[tuple[LeaveType, int], Decimal] = {}
            for req in pending_reqs:
                if req.is_active:
                    k = (req.leave_type, req.start_date.year)
                    pending_by_key[k] = pending_by_key.get(k, Decimal("0.00")) + Decimal(
                        req.days_requested
                    )

            return [
                self._to_balance_dto(
                    b,
                    pending_days=pending_by_key.get((b.leave_type, b.year), Decimal("0.00")),
                )
                for b in balances
                if b.is_active
            ]

    async def update_balance(
        self,
        actor: ActorContext,
        user_id: int,
        leave_type: LeaveType,
        command: UpdateLeaveBalanceCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveBalanceDTO:
        self._policy.authorize(
            actor,
            PolicyAction.UPDATE,
            PolicyResource.LEAVE_BALANCE,
            target_user_id=user_id,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        target_year = command.year or self._clock.today().year

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            bal = await uow.leave_balances.get_for_user_type_year(
                actor.tenant_id, user_id, leave_type, target_year
            )
            if bal is None or not bal.is_active:
                raise NotFoundError(
                    resource="LeaveBalance",
                    identifier=f"{user_id}:{leave_type.value}:{target_year}",
                )
            if bal.version != command.version:
                raise OptimisticLockError(
                    expected_version=command.version, actual_version=bal.version
                )

            if command.allocated_days is not None:
                bal.allocated_days = command.allocated_days
            if command.used_days is not None:
                bal.used_days = command.used_days
            if command.carried_forward is not None:
                bal.carried_forward = command.carried_forward
            bal.version += 1
            bal.updated_at = now

            saved = await uow.leave_balances.update_with_version(bal, command.version)
            assert saved.balance_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_LEAVE_BALANCE,
                table_affected="leave_balances",
                record_id=saved.balance_id,
                new_values={
                    "allocated_days": saved.allocated_days,
                    "used_days": saved.used_days,
                    "carried_forward": saved.carried_forward,
                    "version": saved.version,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_balance_dto(saved, pending_days=Decimal("0.00"))

    # ==================================================================
    # 3. Leave Requests
    # ==================================================================

    async def create_request(
        self,
        actor: ActorContext,
        command: CreateLeaveRequestCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveRequestDTO:
        target_uid = command.user_id if command.user_id is not None else actor.user_id
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.LEAVE_REQUEST,
            target_user_id=target_uid,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        days_requested = DateRange(command.start_date, command.end_date).inclusive_days

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, target_uid)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=target_uid)

            await self._validate_leave_request_rules(
                uow,
                user_id=target_uid,
                employee_type=user.employee_type,
                department_id=user.department_id,
                tenant_id=actor.tenant_id,
                leave_type=command.leave_type,
                start_date=command.start_date,
                end_date=command.end_date,
                days_requested=days_requested,
            )

            req = await uow.leave_requests.create(
                LeaveRequest(
                    tenant_id=actor.tenant_id,
                    user_id=target_uid,
                    leave_type=command.leave_type,
                    start_date=command.start_date,
                    end_date=command.end_date,
                    days_requested=days_requested,
                    reason=command.reason,
                    attachment_url=command.attachment_url,
                    status=(
                        LeaveRequestStatus.UNDER_REVIEW
                        if command.submit
                        else LeaveRequestStatus.DRAFT
                    ),
                    created_at=now,
                    updated_at=now,
                )
            )
            assert req.leave_id is not None
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.CREATE_LEAVE_REQUEST,
                table_affected="leave_requests",
                record_id=req.leave_id,
                new_values={
                    "user_id": req.user_id,
                    "leave_type": req.leave_type.value,
                    "days_requested": req.days_requested,
                    "status": req.status.value,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_request_dto(req)

    async def get_request(self, actor: ActorContext, leave_id: int) -> LeaveRequestDTO:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=leave_id)
            self._policy.authorize(
                actor,
                PolicyAction.READ,
                PolicyResource.LEAVE_REQUEST,
                target_user_id=req.user_id,
                target_tenant_id=actor.tenant_id,
            )
            return self._to_request_dto(req)

    async def list_requests(
        self,
        actor: ActorContext,
        *,
        user_id: int | None = None,
        status: LeaveRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LeaveRequestDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.LEAVE_REQUEST)
        if scope == AccessScope.NONE:
            raise AuthorizationError("Not authorized to list leave requests")

        user_ids: list[int] | None
        if scope == AccessScope.ALL:
            user_ids = [user_id] if user_id is not None else None
        elif scope == AccessScope.TEAM:
            allowed = actor.subordinate_ids | {actor.user_id}
            if user_id is not None:
                if user_id not in allowed:
                    raise AuthorizationError("Cannot view leave requests outside your team")
                user_ids = [user_id]
            else:
                user_ids = sorted(allowed)
        else:
            if user_id is not None and user_id != actor.user_id:
                raise AuthorizationError("Cannot view another user's leave requests")
            user_ids = [actor.user_id]

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            rows = await uow.leave_requests.list_requests(
                actor.tenant_id,
                user_ids=user_ids,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_request_dto(r) for r in rows if r.is_active]

    async def list_team_requests(
        self,
        actor: ActorContext,
        *,
        status: LeaveRequestStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[LeaveRequestDTO]:
        scope = self._policy.resolve_scope(actor, PolicyAction.LIST, PolicyResource.LEAVE_REQUEST)
        if scope not in {AccessScope.TEAM, AccessScope.ALL}:
            raise AuthorizationError("Requires team or organization leave request view permission")

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            if scope == AccessScope.ALL:
                user_ids = None
            else:
                if not actor.subordinate_ids:
                    return []
                user_ids = sorted(actor.subordinate_ids)
            rows = await uow.leave_requests.list_requests(
                actor.tenant_id,
                user_ids=user_ids,
                status=status,
                limit=limit,
                offset=offset,
            )
            return [self._to_request_dto(r) for r in rows if r.is_active]

    async def update_request(
        self,
        actor: ActorContext,
        leave_id: int,
        command: UpdateLeaveRequestCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveRequestDTO:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=leave_id)

            self._policy.authorize(
                actor,
                PolicyAction.UPDATE,
                PolicyResource.LEAVE_REQUEST,
                target_user_id=req.user_id,
                target_tenant_id=actor.tenant_id,
            )
            if req.status not in {LeaveRequestStatus.DRAFT, LeaveRequestStatus.UNDER_REVIEW}:
                raise BusinessRuleViolationError(
                    f"Cannot update leave request in status {req.status.value!r}"
                )

            new_start = command.start_date if command.start_date is not None else req.start_date
            new_end = command.end_date if command.end_date is not None else req.end_date
            days_requested = DateRange(new_start, new_end).inclusive_days

            user = await uow.users.get_by_id(actor.tenant_id, req.user_id)
            if user is None or not user.is_active:
                raise NotFoundError(resource="User", identifier=req.user_id)

            await self._validate_leave_request_rules(
                uow,
                user_id=req.user_id,
                employee_type=user.employee_type,
                department_id=user.department_id,
                tenant_id=actor.tenant_id,
                leave_type=req.leave_type,
                start_date=new_start,
                end_date=new_end,
                days_requested=days_requested,
                exclude_leave_id=leave_id,
            )

            req.start_date = new_start
            req.end_date = new_end
            req.days_requested = days_requested
            if command.reason is not _UNSET:
                req.reason = command.reason
            if command.attachment_url is not _UNSET:
                req.attachment_url = command.attachment_url
            req.updated_at = now
            saved = await uow.leave_requests.update(req)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_LEAVE_REQUEST,
                table_affected="leave_requests",
                record_id=leave_id,
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_request_dto(saved)

    async def approve_or_reject_request(
        self,
        actor: ActorContext,
        leave_id: int,
        command: ApproveLeaveRequestCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveRequestDTO:
        """Direct single-step approval or rejection with balance deduction on approval."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=leave_id)

            action = PolicyAction.APPROVE if command.approved else PolicyAction.REJECT
            self._policy.authorize(
                actor,
                action,
                PolicyResource.LEAVE_REQUEST,
                target_user_id=req.user_id,
                target_tenant_id=actor.tenant_id,
            )

            if command.approved:
                req.approve(actor.user_id, now, comments=command.comments)
                await self._deduct_leave_balance(uow, req=req, now=now)
                audit_action = SystemAction.APPROVE_LEAVE_REQUEST
            else:
                req.reject(actor.user_id, now, comments=command.comments)
                audit_action = SystemAction.REJECT_LEAVE

            saved = await uow.leave_requests.update(req)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=audit_action,
                table_affected="leave_requests",
                record_id=leave_id,
                new_values={"status": saved.status.value, "approved_by": actor.user_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_request_dto(saved)

    async def delete_request(
        self,
        actor: ActorContext,
        leave_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=leave_id)

            self._policy.authorize(
                actor,
                PolicyAction.DELETE,
                PolicyResource.LEAVE_REQUEST,
                target_user_id=req.user_id,
                target_tenant_id=actor.tenant_id,
            )
            if req.status == LeaveRequestStatus.APPROVED:
                raise BusinessRuleViolationError("Cannot delete an already approved leave request")

            req.cancel(now)
            req.is_active = False
            req.deleted_at = now
            await uow.leave_requests.update(req)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_LEAVE_REQUEST,
                table_affected="leave_requests",
                record_id=leave_id,
                audit_context=audit_context,
            )
            await uow.commit()

    # ==================================================================
    # 4. Multi-Level Leave Approval Workflow
    # ==================================================================

    async def define_workflow_steps(
        self,
        actor: ActorContext,
        command: DefineWorkflowStepsCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> list[LeaveApprovalWorkflowDTO]:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.LEAVE_WORKFLOW,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()

        levels = sorted(s.level for s in command.steps)
        if levels != list(range(1, len(levels) + 1)):
            raise ValidationError(
                "Workflow levels must be contiguous starting at 1 (e.g., 1, 2, ...)",
                field="steps",
            )

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, command.leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=command.leave_id)
            if req.status != LeaveRequestStatus.UNDER_REVIEW:
                raise BusinessRuleViolationError(
                    f"Cannot define workflow for leave request in status {req.status.value!r}"
                )

            existing = [
                w
                for w in await uow.leave_approval_workflows.list_for_leave(
                    actor.tenant_id, command.leave_id
                )
                if w.is_active
            ]
            if existing:
                raise ConflictError("Approval workflow steps are already defined for this request")

            created: list[LeaveApprovalWorkflow] = []
            for step_in in sorted(command.steps, key=lambda s: s.level):
                if step_in.approver_id == req.user_id:
                    raise BusinessRuleViolationError(
                        "Leave requester cannot be assigned as an approver in their own workflow"
                    )
                approver = await uow.users.get_by_id(actor.tenant_id, step_in.approver_id)
                if approver is None or not approver.is_active:
                    raise NotFoundError(resource="Approver", identifier=step_in.approver_id)

                wf = await uow.leave_approval_workflows.create(
                    LeaveApprovalWorkflow(
                        tenant_id=actor.tenant_id,
                        leave_id=command.leave_id,
                        approver_id=step_in.approver_id,
                        level=step_in.level,
                        status=LeaveRequestStatus.UNDER_REVIEW,
                        created_at=now,
                        updated_at=now,
                    )
                )
                created.append(wf)

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DEFINE_WORKFLOW,
                table_affected="leave_approval_workflow",
                record_id=command.leave_id,
                new_values={"levels": len(created)},
                audit_context=audit_context,
            )
            await uow.commit()
            return [self._to_workflow_dto(w) for w in created]

    async def list_workflow_steps(
        self, actor: ActorContext, leave_id: int
    ) -> list[LeaveApprovalWorkflowDTO]:
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=leave_id)
            if req.user_id != actor.user_id:
                self._policy.authorize(
                    actor,
                    PolicyAction.READ,
                    PolicyResource.LEAVE_WORKFLOW,
                    target_user_id=req.user_id,
                    target_tenant_id=actor.tenant_id,
                )
            rows = await uow.leave_approval_workflows.list_for_leave(actor.tenant_id, leave_id)
            return [
                self._to_workflow_dto(w) for w in sorted(rows, key=lambda s: s.level) if w.is_active
            ]

    async def get_workflow_step(
        self, actor: ActorContext, workflow_id: int
    ) -> LeaveApprovalWorkflowDTO:
        self._policy.authorize(
            actor,
            PolicyAction.READ,
            PolicyResource.LEAVE_WORKFLOW,
            target_tenant_id=actor.tenant_id,
        )
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            step = await uow.leave_approval_workflows.get_by_id(actor.tenant_id, workflow_id)
            if step is None or not step.is_active:
                raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=workflow_id)
            return self._to_workflow_dto(step)

    async def update_workflow_step(
        self,
        actor: ActorContext,
        workflow_id: int,
        command: UpdateWorkflowStepCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveApprovalWorkflowDTO:
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.LEAVE_WORKFLOW,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            step = await uow.leave_approval_workflows.get_by_id(actor.tenant_id, workflow_id)
            if step is None or not step.is_active:
                raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=workflow_id)
            if step.status != LeaveRequestStatus.UNDER_REVIEW:
                raise BusinessRuleViolationError("Cannot modify a completed workflow step")

            if command.approver_id is not None:
                req = await uow.leave_requests.get_by_id(actor.tenant_id, step.leave_id)
                if req is not None and command.approver_id == req.user_id:
                    raise BusinessRuleViolationError("Leave requester cannot be their own approver")
                approver = await uow.users.get_by_id(actor.tenant_id, command.approver_id)
                if approver is None or not approver.is_active:
                    raise NotFoundError(resource="Approver", identifier=command.approver_id)
                step.approver_id = command.approver_id
            if command.comments is not _UNSET:
                step.comments = command.comments
            step.updated_at = now
            saved = await uow.leave_approval_workflows.update(step)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.UPDATE_LEAVE_APPROVAL,
                table_affected="leave_approval_workflow",
                record_id=workflow_id,
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_workflow_dto(saved)

    async def delete_workflow_step(
        self,
        actor: ActorContext,
        workflow_id: int,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        self._policy.authorize(
            actor,
            PolicyAction.DELETE,
            PolicyResource.LEAVE_WORKFLOW,
            target_tenant_id=actor.tenant_id,
        )
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            step = await uow.leave_approval_workflows.get_by_id(actor.tenant_id, workflow_id)
            if step is None or not step.is_active:
                raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=workflow_id)
            step.is_active = False
            step.deleted_at = now
            step.updated_at = now
            await uow.leave_approval_workflows.update(step)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.DELETE_LEAVE_APPROVAL,
                table_affected="leave_approval_workflow",
                record_id=workflow_id,
                audit_context=audit_context,
            )
            await uow.commit()

    async def decide_workflow_step(
        self,
        actor: ActorContext,
        command: WorkflowDecisionCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> LeaveApprovalWorkflowDTO:
        """Process sequential multi-level approval/rejection and finalize leave request."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            req = await uow.leave_requests.get_by_id(actor.tenant_id, command.leave_id)
            if req is None or not req.is_active:
                raise NotFoundError(resource="LeaveRequest", identifier=command.leave_id)
            if req.status != LeaveRequestStatus.UNDER_REVIEW:
                raise BusinessRuleViolationError(
                    f"Leave request is not under review ({req.status.value!r})"
                )

            action = PolicyAction.APPROVE if command.approved else PolicyAction.REJECT
            self._policy.authorize(
                actor,
                action,
                PolicyResource.LEAVE_WORKFLOW,
                target_user_id=req.user_id,
                target_tenant_id=actor.tenant_id,
            )

            steps = sorted(
                [
                    w
                    for w in await uow.leave_approval_workflows.list_for_leave(
                        actor.tenant_id, command.leave_id
                    )
                    if w.is_active
                ],
                key=lambda s: s.level,
            )
            if not steps:
                raise NotFoundError(resource="LeaveApprovalWorkflow", identifier=command.leave_id)

            # Locate the actor's pending step
            actor_step = next(
                (
                    s
                    for s in steps
                    if s.approver_id == actor.user_id
                    and s.status == LeaveRequestStatus.UNDER_REVIEW
                ),
                None,
            )
            if actor_step is None:
                raise AuthorizationError(
                    "Actor is not a pending approver for this leave request workflow"
                )

            # Enforce sequential level progression (all lower levels must already be APPROVED)
            self._validate_workflow_progression(steps, actor_step)

            if command.approved:
                actor_step.approve(now, comments=command.comments)
                await uow.leave_approval_workflows.update(actor_step)

                if all(s.status == LeaveRequestStatus.APPROVED for s in steps):
                    req.approve(actor.user_id, now, comments=command.comments)
                    await self._deduct_leave_balance(uow, req=req, now=now)
                    await uow.leave_requests.update(req)
                audit_action = SystemAction.APPROVE_LEAVE
            else:
                actor_step.reject(now, comments=command.comments)
                await uow.leave_approval_workflows.update(actor_step)
                req.reject(actor.user_id, now, comments=command.comments)
                await uow.leave_requests.update(req)
                audit_action = SystemAction.REJECT_LEAVE

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=audit_action,
                table_affected="leave_approval_workflow",
                record_id=actor_step.workflow_id,
                new_values={
                    "leave_id": command.leave_id,
                    "level": actor_step.level,
                    "step_status": actor_step.status.value,
                    "request_status": req.status.value,
                },
                audit_context=audit_context,
            )
            await uow.commit()
            return self._to_workflow_dto(actor_step)

    # ==================================================================
    # Internal Helpers
    # ==================================================================

    @staticmethod
    def _validate_workflow_progression(
        steps: list[LeaveApprovalWorkflow],
        current_step: LeaveApprovalWorkflow,
    ) -> None:
        """Ensure all lower workflow levels are APPROVED before deciding ``current_step``."""
        for prior in steps:
            if prior.level < current_step.level and prior.status != LeaveRequestStatus.APPROVED:
                raise BusinessRuleViolationError(
                    f"Cannot decide level {current_step.level} while level {prior.level} "
                    f"is still {prior.status.value!r}"
                )

    async def _sync_balances_for_policy(
        self,
        uow: WorkforceUnitOfWork,
        *,
        policy: LeavePolicy,
        year: int,
        now: datetime,
    ) -> None:
        users = await uow.users.list_active(policy.tenant_id, limit=1000, offset=0)
        for user in users:
            if user.user_id is None:
                continue
            if policy.employee_type not in {EmployeeType.ALL, user.employee_type}:
                continue
            existing = await uow.leave_balances.get_for_user_type_year(
                policy.tenant_id, user.user_id, policy.leave_type, year
            )
            if existing is None:
                await uow.leave_balances.create(
                    LeaveBalance(
                        tenant_id=policy.tenant_id,
                        user_id=user.user_id,
                        leave_type=policy.leave_type,
                        year=year,
                        allocated_days=Decimal(policy.annual_allocation),
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                prev_version = existing.version
                existing.allocated_days = Decimal(policy.annual_allocation)
                existing.version += 1
                existing.updated_at = now
                await uow.leave_balances.update_with_version(existing, prev_version)

    async def _validate_leave_request_rules(
        self,
        uow: WorkforceUnitOfWork,
        *,
        user_id: int,
        employee_type: EmployeeType,
        department_id: int | None,
        tenant_id: object,
        leave_type: LeaveType,
        start_date: object,
        end_date: object,
        days_requested: int,
        exclude_leave_id: int | None = None,
    ) -> None:
        from datetime import date
        from uuid import UUID

        assert isinstance(tenant_id, UUID)
        assert isinstance(start_date, date)
        assert isinstance(end_date, date)

        if await uow.leave_requests.has_overlapping_request(
            tenant_id,
            user_id,
            start_date,
            end_date,
            exclude_leave_id=exclude_leave_id,
        ):
            raise ConflictError("Leave request overlaps an existing leave request")

        if self._check_holidays:
            holidays = await uow.holidays.list_in_range(
                tenant_id, start_date, end_date, department_id=department_id
            )
            if any(h.applies_to_department(department_id) for h in holidays):
                raise BusinessRuleViolationError(
                    "Leave request date range includes an active company/department holiday"
                )

        policy = await uow.leave_policies.get_effective_policy(
            tenant_id, employee_type, leave_type, start_date
        )
        if policy is not None:
            policy.validate_consecutive_days(days_requested)

        bal = await uow.leave_balances.get_for_user_type_year(
            tenant_id, user_id, leave_type, start_date.year
        )
        if bal is None:
            if leave_type != LeaveType.UNPAID:
                raise BusinessRuleViolationError(
                    f"No {leave_type.value} leave balance provisioned for {start_date.year}"
                )
        elif Decimal(days_requested) > bal.available_days:
            raise BusinessRuleViolationError(
                f"Insufficient {leave_type.value} leave balance: "
                f"requested {days_requested}, available {bal.available_days}"
            )

    async def _deduct_leave_balance(
        self,
        uow: WorkforceUnitOfWork,
        *,
        req: LeaveRequest,
        now: datetime,
    ) -> None:
        bal = await uow.leave_balances.get_for_user_type_year(
            req.tenant_id, req.user_id, req.leave_type, req.start_date.year
        )
        if bal is None:
            if req.leave_type == LeaveType.UNPAID:
                return
            raise BusinessRuleViolationError(
                f"No {req.leave_type.value} leave balance found for {req.start_date.year}"
            )
        prev_version = bal.version
        bal.deduct(Decimal(req.days_requested), expected_version=prev_version, now=now)
        await uow.leave_balances.update_with_version(bal, prev_version)

    @staticmethod
    def _policy_dto_from_dict(raw: dict[str, Any]) -> LeavePolicyDTO:
        return LeavePolicyDTO(
            policy_id=int(raw["policy_id"]),
            tenant_id=UUID(raw["tenant_id"]),
            employee_type=EmployeeType(raw["employee_type"]),
            leave_type=LeaveType(raw["leave_type"]),
            annual_allocation=int(raw["annual_allocation"]),
            carry_forward_limit=int(raw["carry_forward_limit"]),
            max_consecutive_days=raw["max_consecutive_days"],
            requires_approval=bool(raw["requires_approval"]),
            approval_levels=int(raw["approval_levels"]),
            accrual_rate=Decimal(raw["accrual_rate"]),
            effective_from=date.fromisoformat(raw["effective_from"]),
            effective_to=(date.fromisoformat(raw["effective_to"]) if raw["effective_to"] else None),
            version=int(raw["version"]),
            is_active=bool(raw["is_active"]),
            created_at=datetime.fromisoformat(raw["created_at"]) if raw["created_at"] else None,
            updated_at=datetime.fromisoformat(raw["updated_at"]) if raw["updated_at"] else None,
        )

    @staticmethod
    def _to_policy_dto(p: LeavePolicy) -> LeavePolicyDTO:
        assert p.policy_id is not None
        return LeavePolicyDTO(
            policy_id=p.policy_id,
            tenant_id=p.tenant_id,
            employee_type=p.employee_type,
            leave_type=p.leave_type,
            annual_allocation=p.annual_allocation,
            carry_forward_limit=p.carry_forward_limit,
            max_consecutive_days=p.max_consecutive_days,
            requires_approval=p.requires_approval,
            approval_levels=p.approval_levels,
            accrual_rate=p.accrual_rate,
            effective_from=p.effective_from,
            effective_to=p.effective_to,
            version=p.version,
            is_active=p.is_active,
            created_at=p.created_at,
            updated_at=p.updated_at,
        )

    @staticmethod
    def _to_balance_dto(b: LeaveBalance, *, pending_days: Decimal) -> LeaveBalanceDTO:
        assert b.balance_id is not None
        return LeaveBalanceDTO(
            balance_id=b.balance_id,
            tenant_id=b.tenant_id,
            user_id=b.user_id,
            leave_type=b.leave_type,
            year=b.year,
            allocated_days=b.allocated_days,
            used_days=b.used_days,
            carried_forward=b.carried_forward,
            pending_days=pending_days,
            available_days=b.available_days,
            version=b.version,
            is_active=b.is_active,
            created_at=b.created_at,
            updated_at=b.updated_at,
        )

    @staticmethod
    def _to_request_dto(r: LeaveRequest) -> LeaveRequestDTO:
        assert r.leave_id is not None
        return LeaveRequestDTO(
            leave_id=r.leave_id,
            tenant_id=r.tenant_id,
            user_id=r.user_id,
            leave_type=r.leave_type,
            start_date=r.start_date,
            end_date=r.end_date,
            days_requested=r.days_requested,
            reason=r.reason,
            status=r.status,
            approved_by=r.approved_by,
            approved_at=r.approved_at,
            comments=r.comments,
            attachment_url=r.attachment_url,
            is_active=r.is_active,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _to_workflow_dto(w: LeaveApprovalWorkflow) -> LeaveApprovalWorkflowDTO:
        assert w.workflow_id is not None
        return LeaveApprovalWorkflowDTO(
            workflow_id=w.workflow_id,
            tenant_id=w.tenant_id,
            leave_id=w.leave_id,
            approver_id=w.approver_id,
            level=w.level,
            status=w.status,
            comments=w.comments,
            action_taken_at=w.action_taken_at,
            is_active=w.is_active,
            created_at=w.created_at,
            updated_at=w.updated_at,
        )
