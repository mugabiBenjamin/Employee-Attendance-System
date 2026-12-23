"""Leave Policies, Balances, Requests, and Multi-Level Approval Workflow routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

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
    WorkflowStepInput,
)
from app.application.services.leave_service import LeaveService
from app.domain.enums import EmployeeType, LeaveRequestStatus, LeaveType
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.workforce import get_leave_service
from app.presentation.validation import OptionalHttpUrlText, OptionalMultilineText, StrictSchema

leave_policies_router = APIRouter(prefix="/leave-policies", tags=["leave-policies"])
leave_balances_router = APIRouter(prefix="/leave-balances", tags=["leave-balances"])
leave_requests_router = APIRouter(prefix="/leave-requests", tags=["leave-requests"])
leave_workflow_router = APIRouter(
    prefix="/leave-approval-workflow", tags=["leave-approval-workflow"]
)


class CreateLeavePolicyRequest(StrictSchema):
    employee_type: EmployeeType
    leave_type: LeaveType
    annual_allocation: int = Field(ge=0)
    effective_from: date
    carry_forward_limit: int = Field(default=0, ge=0)
    max_consecutive_days: int | None = Field(default=None, ge=1)
    requires_approval: bool = True
    approval_levels: int = Field(default=1, ge=1, le=5)
    accrual_rate: Decimal = Field(default=Decimal("0.00"), ge=0)
    effective_to: date | None = None


class UpdateLeavePolicyRequest(StrictSchema):
    version: int = Field(ge=1)
    annual_allocation: int | None = Field(default=None, ge=0)
    carry_forward_limit: int | None = Field(default=None, ge=0)
    max_consecutive_days: int | None = Field(default=None, ge=1)
    requires_approval: bool | None = None
    approval_levels: int | None = Field(default=None, ge=1, le=5)
    accrual_rate: Decimal | None = Field(default=None, ge=0)
    effective_to: date | None = None


class UpdateLeaveBalanceRequest(StrictSchema):
    version: int = Field(ge=1)
    year: int | None = Field(default=None, ge=2020, le=2050)
    allocated_days: Decimal | None = Field(default=None, ge=0)
    used_days: Decimal | None = Field(default=None, ge=0)
    carried_forward: Decimal | None = Field(default=None, ge=0)


class CreateLeaveRequestBody(StrictSchema):
    leave_type: LeaveType
    start_date: date
    end_date: date
    reason: OptionalMultilineText = Field(default=None, max_length=2000)
    attachment_url: OptionalHttpUrlText = Field(default=None, max_length=500)
    user_id: int | None = Field(default=None, ge=1)
    submit: bool = True


class UpdateLeaveRequestBody(StrictSchema):
    start_date: date | None = None
    end_date: date | None = None
    reason: OptionalMultilineText = Field(default=None, max_length=2000)
    attachment_url: OptionalHttpUrlText = Field(default=None, max_length=500)


class ApproveLeaveRequestBody(StrictSchema):
    approved: bool = True
    comments: OptionalMultilineText = Field(default=None, max_length=2000)


class WorkflowStepBody(StrictSchema):
    approver_id: int = Field(ge=1)
    level: int = Field(ge=1, le=5)


class DefineWorkflowStepsRequest(StrictSchema):
    leave_id: int = Field(ge=1)
    steps: list[WorkflowStepBody] = Field(min_length=1, max_length=5)


class WorkflowApproveRequest(StrictSchema):
    leave_id: int = Field(ge=1)
    approved: bool = True
    comments: OptionalMultilineText = Field(default=None, max_length=2000)


class UpdateWorkflowStepRequest(StrictSchema):
    approver_id: int | None = Field(default=None, ge=1)
    comments: OptionalMultilineText = Field(default=None, max_length=2000)


class LeavePolicyResponse(BaseModel):
    policy_id: int
    tenant_id: UUID
    employee_type: str
    leave_type: str
    annual_allocation: int
    carry_forward_limit: int
    max_consecutive_days: int | None
    requires_approval: bool
    approval_levels: int
    accrual_rate: Decimal
    effective_from: date
    effective_to: date | None
    version: int
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class LeaveBalanceResponse(BaseModel):
    balance_id: int
    tenant_id: UUID
    user_id: int
    leave_type: str
    year: int
    allocated_days: Decimal
    used_days: Decimal
    carried_forward: Decimal
    pending_days: Decimal
    available_days: Decimal
    version: int
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class LeaveRequestResponse(BaseModel):
    leave_id: int
    tenant_id: UUID
    user_id: int
    leave_type: str
    start_date: date
    end_date: date
    days_requested: int
    reason: str | None
    status: str
    approved_by: int | None
    approved_at: datetime | None
    comments: str | None
    attachment_url: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class LeaveWorkflowResponse(BaseModel):
    workflow_id: int
    tenant_id: UUID
    leave_id: int
    approver_id: int
    level: int
    status: str
    comments: str | None
    action_taken_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_policy_response(dto: LeavePolicyDTO) -> LeavePolicyResponse:
    return LeavePolicyResponse(
        policy_id=dto.policy_id,
        tenant_id=dto.tenant_id,
        employee_type=dto.employee_type.value,
        leave_type=dto.leave_type.value,
        annual_allocation=dto.annual_allocation,
        carry_forward_limit=dto.carry_forward_limit,
        max_consecutive_days=dto.max_consecutive_days,
        requires_approval=dto.requires_approval,
        approval_levels=dto.approval_levels,
        accrual_rate=dto.accrual_rate,
        effective_from=dto.effective_from,
        effective_to=dto.effective_to,
        version=dto.version,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_balance_response(dto: LeaveBalanceDTO) -> LeaveBalanceResponse:
    return LeaveBalanceResponse(
        balance_id=dto.balance_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        leave_type=dto.leave_type.value,
        year=dto.year,
        allocated_days=dto.allocated_days,
        used_days=dto.used_days,
        carried_forward=dto.carried_forward,
        pending_days=dto.pending_days,
        available_days=dto.available_days,
        version=dto.version,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_request_response(dto: LeaveRequestDTO) -> LeaveRequestResponse:
    return LeaveRequestResponse(
        leave_id=dto.leave_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        leave_type=dto.leave_type.value,
        start_date=dto.start_date,
        end_date=dto.end_date,
        days_requested=dto.days_requested,
        reason=dto.reason,
        status=dto.status.value,
        approved_by=dto.approved_by,
        approved_at=dto.approved_at,
        comments=dto.comments,
        attachment_url=dto.attachment_url,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_workflow_response(dto: LeaveApprovalWorkflowDTO) -> LeaveWorkflowResponse:
    return LeaveWorkflowResponse(
        workflow_id=dto.workflow_id,
        tenant_id=dto.tenant_id,
        leave_id=dto.leave_id,
        approver_id=dto.approver_id,
        level=dto.level,
        status=dto.status.value,
        comments=dto.comments,
        action_taken_at=dto.action_taken_at,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


# --- /leave-policies ---


@leave_policies_router.post(
    "", response_model=LeavePolicyResponse, status_code=status.HTTP_201_CREATED
)
async def create_leave_policy(
    body: CreateLeavePolicyRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeavePolicyResponse:
    dto = await leave_service.create_policy(
        actor,
        CreateLeavePolicyCommand(
            employee_type=body.employee_type,
            leave_type=body.leave_type,
            annual_allocation=body.annual_allocation,
            effective_from=body.effective_from,
            carry_forward_limit=body.carry_forward_limit,
            max_consecutive_days=body.max_consecutive_days,
            requires_approval=body.requires_approval,
            approval_levels=body.approval_levels,
            accrual_rate=body.accrual_rate,
            effective_to=body.effective_to,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_policy_response(dto)


@leave_policies_router.get(
    "", response_model=list[LeavePolicyResponse], status_code=status.HTTP_200_OK
)
async def list_leave_policies(
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeavePolicyResponse]:
    rows = await leave_service.list_policies(actor)
    return [_to_policy_response(r) for r in rows]


@leave_policies_router.get(
    "/{policy_id}", response_model=LeavePolicyResponse, status_code=status.HTTP_200_OK
)
async def get_leave_policy(
    policy_id: int,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeavePolicyResponse:
    dto = await leave_service.get_policy(actor, policy_id)
    return _to_policy_response(dto)


@leave_policies_router.patch(
    "/{policy_id}", response_model=LeavePolicyResponse, status_code=status.HTTP_200_OK
)
async def update_leave_policy(
    policy_id: int,
    body: UpdateLeavePolicyRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeavePolicyResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "version": body.version,
        "annual_allocation": (
            body.annual_allocation if "annual_allocation" in fields else None
        ),
        "carry_forward_limit": (
            body.carry_forward_limit if "carry_forward_limit" in fields else None
        ),
        "max_consecutive_days": (
            body.max_consecutive_days if "max_consecutive_days" in fields else _UNSET
        ),
        "requires_approval": (
            body.requires_approval if "requires_approval" in fields else None
        ),
        "approval_levels": body.approval_levels if "approval_levels" in fields else None,
        "accrual_rate": body.accrual_rate if "accrual_rate" in fields else None,
        "effective_to": body.effective_to if "effective_to" in fields else _UNSET,
    }
    dto = await leave_service.update_policy(
        actor,
        policy_id,
        UpdateLeavePolicyCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_policy_response(dto)


@leave_policies_router.delete("/{policy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_leave_policy(
    policy_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> Response:
    await leave_service.delete_policy(
        actor,
        policy_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /leave-balances ---


@leave_balances_router.get(
    "/{user_id}", response_model=list[LeaveBalanceResponse], status_code=status.HTTP_200_OK
)
async def get_user_leave_balances(
    user_id: int,
    year: int | None = Query(default=None, ge=2020, le=2050),
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeaveBalanceResponse]:
    rows = await leave_service.get_user_balances(actor, user_id, year=year)
    return [_to_balance_response(r) for r in rows]


@leave_balances_router.put(
    "/{user_id}/{leave_type}",
    response_model=LeaveBalanceResponse,
    status_code=status.HTTP_200_OK,
)
async def update_user_leave_balance(
    user_id: int,
    leave_type: LeaveType,
    body: UpdateLeaveBalanceRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveBalanceResponse:
    dto = await leave_service.update_balance(
        actor,
        user_id,
        leave_type,
        UpdateLeaveBalanceCommand(
            version=body.version,
            year=body.year,
            allocated_days=body.allocated_days,
            used_days=body.used_days,
            carried_forward=body.carried_forward,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_balance_response(dto)


# --- /leave-requests (static /team BEFORE /{leave_id}) ---


@leave_requests_router.get(
    "/team", response_model=list[LeaveRequestResponse], status_code=status.HTTP_200_OK
)
async def list_team_leave_requests(
    status_filter: LeaveRequestStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeaveRequestResponse]:
    rows = await leave_service.list_team_requests(
        actor,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_request_response(r) for r in rows]


@leave_requests_router.post(
    "", response_model=LeaveRequestResponse, status_code=status.HTTP_201_CREATED
)
async def create_leave_request(
    body: CreateLeaveRequestBody,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveRequestResponse:
    dto = await leave_service.create_request(
        actor,
        CreateLeaveRequestCommand(
            leave_type=body.leave_type,
            start_date=body.start_date,
            end_date=body.end_date,
            reason=body.reason,
            attachment_url=body.attachment_url,
            user_id=body.user_id,
            submit=body.submit,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_request_response(dto)


@leave_requests_router.get(
    "", response_model=list[LeaveRequestResponse], status_code=status.HTTP_200_OK
)
async def list_leave_requests(
    user_id: int | None = Query(default=None, ge=1),
    status_filter: LeaveRequestStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeaveRequestResponse]:
    rows = await leave_service.list_requests(
        actor,
        user_id=user_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_request_response(r) for r in rows]


@leave_requests_router.get(
    "/{leave_id}", response_model=LeaveRequestResponse, status_code=status.HTTP_200_OK
)
async def get_leave_request(
    leave_id: int,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveRequestResponse:
    dto = await leave_service.get_request(actor, leave_id)
    return _to_request_response(dto)


@leave_requests_router.patch(
    "/{leave_id}", response_model=LeaveRequestResponse, status_code=status.HTTP_200_OK
)
async def update_leave_request(
    leave_id: int,
    body: UpdateLeaveRequestBody,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveRequestResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "start_date": body.start_date if "start_date" in fields else None,
        "end_date": body.end_date if "end_date" in fields else None,
        "reason": body.reason if "reason" in fields else _UNSET,
        "attachment_url": body.attachment_url if "attachment_url" in fields else _UNSET,
    }
    dto = await leave_service.update_request(
        actor,
        leave_id,
        UpdateLeaveRequestCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_request_response(dto)


@leave_requests_router.put(
    "/{leave_id}/approve", response_model=LeaveRequestResponse, status_code=status.HTTP_200_OK
)
async def approve_leave_request(
    leave_id: int,
    body: ApproveLeaveRequestBody,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveRequestResponse:
    dto = await leave_service.approve_or_reject_request(
        actor,
        leave_id,
        ApproveLeaveRequestCommand(approved=body.approved, comments=body.comments),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_request_response(dto)


@leave_requests_router.delete("/{leave_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_leave_request(
    leave_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> Response:
    await leave_service.delete_request(
        actor,
        leave_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /leave-approval-workflow (static routes BEFORE /{workflow_id}) ---


@leave_workflow_router.post(
    "/steps", response_model=list[LeaveWorkflowResponse], status_code=status.HTTP_201_CREATED
)
async def define_workflow_steps(
    body: DefineWorkflowStepsRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeaveWorkflowResponse]:
    steps = await leave_service.define_workflow_steps(
        actor,
        DefineWorkflowStepsCommand(
            leave_id=body.leave_id,
            steps=tuple(
                WorkflowStepInput(approver_id=s.approver_id, level=s.level) for s in body.steps
            ),
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return [_to_workflow_response(s) for s in steps]


@leave_workflow_router.get(
    "/request/{leave_id}",
    response_model=list[LeaveWorkflowResponse],
    status_code=status.HTTP_200_OK,
)
async def list_workflow_steps_for_request(
    leave_id: int,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> list[LeaveWorkflowResponse]:
    steps = await leave_service.list_workflow_steps(actor, leave_id)
    return [_to_workflow_response(s) for s in steps]


@leave_workflow_router.post(
    "/approve", response_model=LeaveWorkflowResponse, status_code=status.HTTP_200_OK
)
async def decide_workflow_step(
    body: WorkflowApproveRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveWorkflowResponse:
    dto = await leave_service.decide_workflow_step(
        actor,
        WorkflowDecisionCommand(
            leave_id=body.leave_id,
            approved=body.approved,
            comments=body.comments,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_workflow_response(dto)


@leave_workflow_router.get(
    "/{workflow_id}", response_model=LeaveWorkflowResponse, status_code=status.HTTP_200_OK
)
async def get_workflow_step(
    workflow_id: int,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveWorkflowResponse:
    dto = await leave_service.get_workflow_step(actor, workflow_id)
    return _to_workflow_response(dto)


@leave_workflow_router.put(
    "/{workflow_id}", response_model=LeaveWorkflowResponse, status_code=status.HTTP_200_OK
)
async def update_workflow_step(
    workflow_id: int,
    body: UpdateWorkflowStepRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> LeaveWorkflowResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "approver_id": body.approver_id if "approver_id" in fields else None,
        "comments": body.comments if "comments" in fields else _UNSET,
    }
    dto = await leave_service.update_workflow_step(
        actor,
        workflow_id,
        UpdateWorkflowStepCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_workflow_response(dto)


@leave_workflow_router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow_step(
    workflow_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    leave_service: LeaveService = Depends(get_leave_service),
) -> Response:
    await leave_service.delete_workflow_step(
        actor,
        workflow_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
