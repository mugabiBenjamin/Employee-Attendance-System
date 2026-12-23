"""Attendance records, materialized summary, time corrections, and overtime REST endpoints.

All static paths (/clock, /history, /refresh, /team, /user/{user_id}) are declared BEFORE
dynamic /{id} path parameters so zero route shadowing occurs.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.application.dto.workforce import (
    _UNSET,
    ApproveOvertimeCommand,
    ApproveTimeCorrectionCommand,
    AttendanceRecordDTO,
    AttendanceSummaryDTO,
    ClockCommand,
    CreateOvertimeCommand,
    CreateTimeCorrectionCommand,
    OvertimeRecordDTO,
    TimeCorrectionDTO,
    UpdateOvertimeCommand,
    UpdateTimeCorrectionCommand,
)
from app.application.services.attendance_service import AttendanceService
from app.application.services.overtime_service import OvertimeService
from app.application.services.time_correction_service import TimeCorrectionService
from app.domain.enums import CorrectionStatus, OvertimeStatus
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.workforce import (
    get_attendance_service,
    get_overtime_service,
    get_time_correction_service,
)
from app.presentation.validation import (
    MultilineText,
    OptionalMultilineText,
    OptionalPlainText,
    StrictSchema,
)

attendance_records_router = APIRouter(prefix="/attendance-records", tags=["attendance-records"])
attendance_summary_router = APIRouter(prefix="/attendance-summary", tags=["attendance-summary"])
time_corrections_router = APIRouter(prefix="/time-corrections", tags=["time-corrections"])
overtime_records_router = APIRouter(prefix="/overtime-records", tags=["overtime-records"])


class ClockRequest(StrictSchema):
    action: Literal["clock_in", "clock_out"]
    location: OptionalPlainText = Field(default=None, max_length=255)
    break_duration: int | None = Field(default=None, ge=0)
    target_user_id: int | None = Field(default=None, ge=1)


class CreateTimeCorrectionRequest(StrictSchema):
    attendance_id: int = Field(ge=1)
    reason: MultilineText = Field(min_length=1, max_length=2000)
    corrected_clock_in: datetime | None = None
    corrected_clock_out: datetime | None = None
    submit: bool = True


class UpdateTimeCorrectionRequest(StrictSchema):
    reason: MultilineText | None = Field(default=None, min_length=1, max_length=2000)
    corrected_clock_in: datetime | None = None
    corrected_clock_out: datetime | None = None


class ApproveTimeCorrectionRequest(StrictSchema):
    approved: bool = True


class CreateOvertimeRequest(StrictSchema):
    attendance_id: int = Field(ge=1)
    overtime_hours: Decimal = Field(gt=0)
    overtime_rate: Decimal = Field(default=Decimal("1.50"), gt=0)
    description: OptionalMultilineText = Field(default=None, max_length=255)
    user_id: int | None = Field(default=None, ge=1)


class UpdateOvertimeRequest(StrictSchema):
    overtime_hours: Decimal | None = Field(default=None, gt=0)
    overtime_rate: Decimal | None = Field(default=None, gt=0)
    description: OptionalMultilineText = Field(default=None, max_length=255)


class ApproveOvertimeRequest(StrictSchema):
    approved: bool = True
    comments: OptionalMultilineText = Field(default=None, max_length=255)


class AttendanceRecordResponse(BaseModel):
    attendance_id: int
    tenant_id: UUID
    user_id: int
    date: date
    clock_in_time: datetime
    clock_out_time: datetime | None
    break_duration: int
    total_hours: Decimal | None
    overtime_hours: Decimal
    status: str
    ip_address: str | None
    location: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class AttendanceSummaryResponse(BaseModel):
    tenant_id: UUID
    user_id: int
    attendance_summary_date: date
    employee_id: str | None
    full_name: str | None
    department_name: str | None
    status: str | None
    total_hours: Decimal | None
    overtime_hours: Decimal | None
    clock_in_time: datetime | None
    clock_out_time: datetime | None
    supervisor_id: int | None
    supervisor_name: str | None


class TimeCorrectionResponse(BaseModel):
    correction_id: int
    tenant_id: UUID
    attendance_id: int
    user_id: int
    original_clock_in: datetime | None
    original_clock_out: datetime | None
    corrected_clock_in: datetime | None
    corrected_clock_out: datetime | None
    reason: str
    status: str
    approved_by: int | None
    approved_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class OvertimeRecordResponse(BaseModel):
    overtime_id: int
    tenant_id: UUID
    attendance_id: int
    user_id: int
    date: date
    overtime_hours: Decimal
    overtime_rate: Decimal
    overtime_amount: Decimal | None
    description: str | None
    status: str
    comments: str | None
    approved_by: int | None
    approved_at: datetime | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_attendance_response(dto: AttendanceRecordDTO) -> AttendanceRecordResponse:
    return AttendanceRecordResponse(
        attendance_id=dto.attendance_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        date=dto.date,
        clock_in_time=dto.clock_in_time,
        clock_out_time=dto.clock_out_time,
        break_duration=dto.break_duration,
        total_hours=dto.total_hours,
        overtime_hours=dto.overtime_hours,
        status=dto.status.value,
        ip_address=dto.ip_address,
        location=dto.location,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_summary_response(dto: AttendanceSummaryDTO) -> AttendanceSummaryResponse:
    return AttendanceSummaryResponse(
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        attendance_summary_date=dto.attendance_summary_date,
        employee_id=dto.employee_id,
        full_name=dto.full_name,
        department_name=dto.department_name,
        status=dto.status.value if dto.status is not None else None,
        total_hours=dto.total_hours,
        overtime_hours=dto.overtime_hours,
        clock_in_time=dto.clock_in_time,
        clock_out_time=dto.clock_out_time,
        supervisor_id=dto.supervisor_id,
        supervisor_name=dto.supervisor_name,
    )


def _to_correction_response(dto: TimeCorrectionDTO) -> TimeCorrectionResponse:
    return TimeCorrectionResponse(
        correction_id=dto.correction_id,
        tenant_id=dto.tenant_id,
        attendance_id=dto.attendance_id,
        user_id=dto.user_id,
        original_clock_in=dto.original_clock_in,
        original_clock_out=dto.original_clock_out,
        corrected_clock_in=dto.corrected_clock_in,
        corrected_clock_out=dto.corrected_clock_out,
        reason=dto.reason,
        status=dto.status.value,
        approved_by=dto.approved_by,
        approved_at=dto.approved_at,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_overtime_response(dto: OvertimeRecordDTO) -> OvertimeRecordResponse:
    return OvertimeRecordResponse(
        overtime_id=dto.overtime_id,
        tenant_id=dto.tenant_id,
        attendance_id=dto.attendance_id,
        user_id=dto.user_id,
        date=dto.date,
        overtime_hours=dto.overtime_hours,
        overtime_rate=dto.overtime_rate,
        overtime_amount=dto.overtime_amount,
        description=dto.description,
        status=dto.status.value,
        comments=dto.comments,
        approved_by=dto.approved_by,
        approved_at=dto.approved_at,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


# --- /attendance-records ---


@attendance_records_router.post(
    "/clock", response_model=AttendanceRecordResponse, status_code=status.HTTP_200_OK
)
async def clock_action(
    body: ClockRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    attendance_service: AttendanceService = Depends(get_attendance_service),
) -> AttendanceRecordResponse:
    dto = await attendance_service.clock(
        actor,
        ClockCommand(
            action=body.action,
            location=body.location,
            break_duration=body.break_duration,
            target_user_id=body.target_user_id,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_attendance_response(dto)


@attendance_records_router.get(
    "/history", response_model=list[AttendanceRecordResponse], status_code=status.HTTP_200_OK
)
async def get_attendance_history(
    user_id: int | None = Query(default=None, ge=1),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    attendance_service: AttendanceService = Depends(get_attendance_service),
) -> list[AttendanceRecordResponse]:
    rows = await attendance_service.get_history(
        actor,
        user_id=user_id,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    return [_to_attendance_response(r) for r in rows]


# --- /attendance-summary (static /refresh BEFORE /{user_id}) ---


@attendance_summary_router.post("/refresh", status_code=status.HTTP_200_OK)
async def refresh_attendance_summary(
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    attendance_service: AttendanceService = Depends(get_attendance_service),
) -> dict[str, str]:
    await attendance_service.refresh_summary(
        actor,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return {"status": "refreshed"}


@attendance_summary_router.get(
    "", response_model=list[AttendanceSummaryResponse], status_code=status.HTTP_200_OK
)
async def list_attendance_summaries(
    user_id: int | None = Query(default=None, ge=1),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    attendance_service: AttendanceService = Depends(get_attendance_service),
) -> list[AttendanceSummaryResponse]:
    rows = await attendance_service.list_summaries(
        actor,
        user_id=user_id,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    return [_to_summary_response(r) for r in rows]


@attendance_summary_router.get(
    "/{user_id}", response_model=list[AttendanceSummaryResponse], status_code=status.HTTP_200_OK
)
async def get_user_attendance_summary(
    user_id: int,
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    attendance_service: AttendanceService = Depends(get_attendance_service),
) -> list[AttendanceSummaryResponse]:
    rows = await attendance_service.list_summaries(
        actor,
        user_id=user_id,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    return [_to_summary_response(r) for r in rows]


# --- /time-corrections ---


@time_corrections_router.post(
    "", response_model=TimeCorrectionResponse, status_code=status.HTTP_201_CREATED
)
async def create_time_correction(
    body: CreateTimeCorrectionRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> TimeCorrectionResponse:
    dto = await correction_service.create_correction(
        actor,
        CreateTimeCorrectionCommand(
            attendance_id=body.attendance_id,
            reason=body.reason,
            corrected_clock_in=body.corrected_clock_in,
            corrected_clock_out=body.corrected_clock_out,
            submit=body.submit,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_correction_response(dto)


@time_corrections_router.get(
    "", response_model=list[TimeCorrectionResponse], status_code=status.HTTP_200_OK
)
async def list_time_corrections(
    user_id: int | None = Query(default=None, ge=1),
    status_filter: CorrectionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> list[TimeCorrectionResponse]:
    rows = await correction_service.list_corrections(
        actor,
        user_id=user_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_correction_response(r) for r in rows]


@time_corrections_router.get(
    "/{correction_id}", response_model=TimeCorrectionResponse, status_code=status.HTTP_200_OK
)
async def get_time_correction(
    correction_id: int,
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> TimeCorrectionResponse:
    dto = await correction_service.get_correction(actor, correction_id)
    return _to_correction_response(dto)


@time_corrections_router.patch(
    "/{correction_id}", response_model=TimeCorrectionResponse, status_code=status.HTTP_200_OK
)
async def update_time_correction(
    correction_id: int,
    body: UpdateTimeCorrectionRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> TimeCorrectionResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "reason": body.reason if "reason" in fields else None,
        "corrected_clock_in": (
            body.corrected_clock_in if "corrected_clock_in" in fields else _UNSET
        ),
        "corrected_clock_out": (
            body.corrected_clock_out if "corrected_clock_out" in fields else _UNSET
        ),
    }
    dto = await correction_service.update_correction(
        actor,
        correction_id,
        UpdateTimeCorrectionCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_correction_response(dto)


@time_corrections_router.put(
    "/{correction_id}/approve",
    response_model=TimeCorrectionResponse,
    status_code=status.HTTP_200_OK,
)
async def approve_time_correction(
    correction_id: int,
    body: ApproveTimeCorrectionRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> TimeCorrectionResponse:
    dto = await correction_service.approve_or_reject(
        actor,
        correction_id,
        ApproveTimeCorrectionCommand(approved=body.approved),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_correction_response(dto)


@time_corrections_router.delete("/{correction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_time_correction(
    correction_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    correction_service: TimeCorrectionService = Depends(get_time_correction_service),
) -> Response:
    await correction_service.delete_correction(
        actor,
        correction_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /overtime-records (static /team & /user/{user_id} BEFORE /{overtime_id}) ---


@overtime_records_router.get(
    "/team", response_model=list[OvertimeRecordResponse], status_code=status.HTTP_200_OK
)
async def list_team_overtime(
    status_filter: OvertimeStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> list[OvertimeRecordResponse]:
    rows = await overtime_service.list_team_overtime(
        actor,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_overtime_response(r) for r in rows]


@overtime_records_router.get(
    "/user/{user_id}", response_model=list[OvertimeRecordResponse], status_code=status.HTTP_200_OK
)
async def list_user_overtime(
    user_id: int,
    status_filter: OvertimeStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> list[OvertimeRecordResponse]:
    rows = await overtime_service.list_overtime(
        actor,
        user_id=user_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_overtime_response(r) for r in rows]


@overtime_records_router.post(
    "", response_model=OvertimeRecordResponse, status_code=status.HTTP_201_CREATED
)
async def create_overtime_record(
    body: CreateOvertimeRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> OvertimeRecordResponse:
    dto = await overtime_service.create_overtime(
        actor,
        CreateOvertimeCommand(
            attendance_id=body.attendance_id,
            overtime_hours=body.overtime_hours,
            overtime_rate=body.overtime_rate,
            description=body.description,
            user_id=body.user_id,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_overtime_response(dto)


@overtime_records_router.get(
    "", response_model=list[OvertimeRecordResponse], status_code=status.HTTP_200_OK
)
async def list_overtime_records(
    user_id: int | None = Query(default=None, ge=1),
    status_filter: OvertimeStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> list[OvertimeRecordResponse]:
    rows = await overtime_service.list_overtime(
        actor,
        user_id=user_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return [_to_overtime_response(r) for r in rows]


@overtime_records_router.get(
    "/{overtime_id}", response_model=OvertimeRecordResponse, status_code=status.HTTP_200_OK
)
async def get_overtime_record(
    overtime_id: int,
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> OvertimeRecordResponse:
    dto = await overtime_service.get_overtime(actor, overtime_id)
    return _to_overtime_response(dto)


@overtime_records_router.patch(
    "/{overtime_id}", response_model=OvertimeRecordResponse, status_code=status.HTTP_200_OK
)
async def update_overtime_record(
    overtime_id: int,
    body: UpdateOvertimeRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> OvertimeRecordResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "overtime_hours": body.overtime_hours if "overtime_hours" in fields else None,
        "overtime_rate": body.overtime_rate if "overtime_rate" in fields else None,
        "description": body.description if "description" in fields else _UNSET,
    }
    dto = await overtime_service.update_overtime(
        actor,
        overtime_id,
        UpdateOvertimeCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_overtime_response(dto)


@overtime_records_router.put(
    "/{overtime_id}/approve",
    response_model=OvertimeRecordResponse,
    status_code=status.HTTP_200_OK,
)
async def approve_overtime_record(
    overtime_id: int,
    body: ApproveOvertimeRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> OvertimeRecordResponse:
    dto = await overtime_service.approve_or_reject(
        actor,
        overtime_id,
        ApproveOvertimeCommand(approved=body.approved, comments=body.comments),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_overtime_response(dto)


@overtime_records_router.delete("/{overtime_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_overtime_record(
    overtime_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    overtime_service: OvertimeService = Depends(get_overtime_service),
) -> Response:
    await overtime_service.delete_overtime(
        actor,
        overtime_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
