"""Shift Patterns and Shift Assignments REST endpoints (/my/shifts before /{assignment_id})."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.application.dto.workforce import (
    _UNSET,
    CreateShiftAssignmentCommand,
    CreateShiftPatternCommand,
    ShiftAssignmentDTO,
    ShiftPatternDTO,
    UpdateShiftAssignmentCommand,
    UpdateShiftPatternCommand,
)
from app.application.services.shift_service import ShiftService
from app.domain.enums import ShiftType
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.workforce import get_shift_service

shift_patterns_router = APIRouter(prefix="/shift-patterns", tags=["shift-patterns"])
shift_assignments_router = APIRouter(prefix="/shift-assignments", tags=["shift-assignments"])


class _StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateShiftPatternRequest(_StrictSchema):
    pattern_name: str = Field(min_length=1, max_length=100)
    shift_type: ShiftType
    start_time: time
    end_time: time
    break_duration: int = Field(default=0, ge=0)
    is_overnight: bool = False


class UpdateShiftPatternRequest(_StrictSchema):
    pattern_name: str | None = Field(default=None, min_length=1, max_length=100)
    shift_type: ShiftType | None = None
    start_time: time | None = None
    end_time: time | None = None
    break_duration: int | None = Field(default=None, ge=0)
    is_overnight: bool | None = None


class CreateShiftAssignmentRequest(_StrictSchema):
    user_id: int = Field(ge=1)
    pattern_id: int = Field(ge=1)
    effective_from: date
    effective_to: date | None = None


class UpdateShiftAssignmentRequest(_StrictSchema):
    pattern_id: int | None = Field(default=None, ge=1)
    effective_from: date | None = None
    effective_to: date | None = None


class ShiftPatternResponse(BaseModel):
    pattern_id: int
    tenant_id: UUID
    pattern_name: str
    shift_type: str
    start_time: time
    end_time: time
    break_duration: int
    is_overnight: bool
    expected_hours: Decimal
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class ShiftAssignmentResponse(BaseModel):
    assignment_id: int
    tenant_id: UUID
    user_id: int
    pattern_id: int
    effective_from: date
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_pattern_response(dto: ShiftPatternDTO) -> ShiftPatternResponse:
    return ShiftPatternResponse(
        pattern_id=dto.pattern_id,
        tenant_id=dto.tenant_id,
        pattern_name=dto.pattern_name,
        shift_type=dto.shift_type.value,
        start_time=dto.start_time,
        end_time=dto.end_time,
        break_duration=dto.break_duration,
        is_overnight=dto.is_overnight,
        expected_hours=dto.expected_hours,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_assignment_response(dto: ShiftAssignmentDTO) -> ShiftAssignmentResponse:
    return ShiftAssignmentResponse(
        assignment_id=dto.assignment_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        pattern_id=dto.pattern_id,
        effective_from=dto.effective_from,
        effective_to=dto.effective_to,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


# --- /shift-patterns ---


@shift_patterns_router.post(
    "", response_model=ShiftPatternResponse, status_code=status.HTTP_201_CREATED
)
async def create_shift_pattern(
    body: CreateShiftPatternRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftPatternResponse:
    dto = await shift_service.create_pattern(
        actor,
        CreateShiftPatternCommand(
            pattern_name=body.pattern_name,
            shift_type=body.shift_type,
            start_time=body.start_time,
            end_time=body.end_time,
            break_duration=body.break_duration,
            is_overnight=body.is_overnight,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_pattern_response(dto)


@shift_patterns_router.get(
    "", response_model=list[ShiftPatternResponse], status_code=status.HTTP_200_OK
)
async def list_shift_patterns(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> list[ShiftPatternResponse]:
    rows = await shift_service.list_patterns(actor, limit=limit, offset=offset)
    return [_to_pattern_response(r) for r in rows]


@shift_patterns_router.get(
    "/{pattern_id}", response_model=ShiftPatternResponse, status_code=status.HTTP_200_OK
)
async def get_shift_pattern(
    pattern_id: int,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftPatternResponse:
    dto = await shift_service.get_pattern(actor, pattern_id)
    return _to_pattern_response(dto)


@shift_patterns_router.patch(
    "/{pattern_id}", response_model=ShiftPatternResponse, status_code=status.HTTP_200_OK
)
async def update_shift_pattern(
    pattern_id: int,
    body: UpdateShiftPatternRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftPatternResponse:
    fields = body.model_fields_set
    dto = await shift_service.update_pattern(
        actor,
        pattern_id,
        UpdateShiftPatternCommand(
            pattern_name=body.pattern_name if "pattern_name" in fields else None,
            shift_type=body.shift_type if "shift_type" in fields else None,
            start_time=body.start_time if "start_time" in fields else None,
            end_time=body.end_time if "end_time" in fields else None,
            break_duration=body.break_duration if "break_duration" in fields else None,
            is_overnight=body.is_overnight if "is_overnight" in fields else None,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_pattern_response(dto)


@shift_patterns_router.delete("/{pattern_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_shift_pattern(
    pattern_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> Response:
    await shift_service.delete_pattern(
        actor,
        pattern_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /shift-assignments (static /my/shifts BEFORE /{assignment_id}) ---


@shift_assignments_router.get(
    "/my/shifts", response_model=list[ShiftAssignmentResponse], status_code=status.HTTP_200_OK
)
async def get_my_shifts(
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> list[ShiftAssignmentResponse]:
    rows = await shift_service.list_my_shifts(actor)
    return [_to_assignment_response(r) for r in rows]


@shift_assignments_router.post(
    "", response_model=ShiftAssignmentResponse, status_code=status.HTTP_201_CREATED
)
async def create_shift_assignment(
    body: CreateShiftAssignmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftAssignmentResponse:
    dto = await shift_service.create_assignment(
        actor,
        CreateShiftAssignmentCommand(
            user_id=body.user_id,
            pattern_id=body.pattern_id,
            effective_from=body.effective_from,
            effective_to=body.effective_to,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_assignment_response(dto)


@shift_assignments_router.get(
    "", response_model=list[ShiftAssignmentResponse], status_code=status.HTTP_200_OK
)
async def list_shift_assignments(
    user_id: int | None = Query(default=None, ge=1),
    pattern_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> list[ShiftAssignmentResponse]:
    rows = await shift_service.list_assignments(
        actor,
        user_id=user_id,
        pattern_id=pattern_id,
        limit=limit,
        offset=offset,
    )
    return [_to_assignment_response(r) for r in rows]


@shift_assignments_router.get(
    "/{assignment_id}",
    response_model=ShiftAssignmentResponse,
    status_code=status.HTTP_200_OK,
)
async def get_shift_assignment(
    assignment_id: int,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftAssignmentResponse:
    dto = await shift_service.get_assignment(actor, assignment_id)
    return _to_assignment_response(dto)


@shift_assignments_router.patch(
    "/{assignment_id}",
    response_model=ShiftAssignmentResponse,
    status_code=status.HTTP_200_OK,
)
async def update_shift_assignment(
    assignment_id: int,
    body: UpdateShiftAssignmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> ShiftAssignmentResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "pattern_id": body.pattern_id if "pattern_id" in fields else None,
        "effective_from": body.effective_from if "effective_from" in fields else None,
        "effective_to": body.effective_to if "effective_to" in fields else _UNSET,
    }
    dto = await shift_service.update_assignment(
        actor,
        assignment_id,
        UpdateShiftAssignmentCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_assignment_response(dto)


@shift_assignments_router.delete("/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_shift_assignment(
    assignment_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    shift_service: ShiftService = Depends(get_shift_service),
) -> Response:
    await shift_service.delete_assignment(
        actor,
        assignment_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
