"""Holiday Calendar REST endpoints (global and department-scoped holidays)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.application.dto.workforce import (
    _UNSET,
    CreateHolidayCommand,
    HolidayDTO,
    UpdateHolidayCommand,
)
from app.application.services.holiday_service import HolidayService
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.workforce import get_holiday_service
from app.presentation.validation import OptionalMultilineText, PlainText, StrictSchema

router = APIRouter(prefix="/holidays", tags=["holidays"])


class CreateHolidayRequest(StrictSchema):
    holiday_name: PlainText = Field(min_length=1, max_length=100)
    holiday_date: date
    description: OptionalMultilineText = Field(default=None, max_length=255)
    is_recurring: bool = False
    applies_to_all: bool = True
    department_id: int | None = Field(default=None, ge=1)


class UpdateHolidayRequest(StrictSchema):
    holiday_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    holiday_date: date | None = None
    description: OptionalMultilineText = Field(default=None, max_length=255)
    is_recurring: bool | None = None
    applies_to_all: bool | None = None
    department_id: int | None = Field(default=None, ge=1)


class HolidayResponse(BaseModel):
    holiday_id: int
    tenant_id: UUID
    holiday_name: str
    holiday_date: date
    year: int
    description: str | None
    is_recurring: bool
    applies_to_all: bool
    department_id: int | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_holiday_response(dto: HolidayDTO) -> HolidayResponse:
    return HolidayResponse(
        holiday_id=dto.holiday_id,
        tenant_id=dto.tenant_id,
        holiday_name=dto.holiday_name,
        holiday_date=dto.holiday_date,
        year=dto.year,
        description=dto.description,
        is_recurring=dto.is_recurring,
        applies_to_all=dto.applies_to_all,
        department_id=dto.department_id,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


@router.post("", response_model=HolidayResponse, status_code=status.HTTP_201_CREATED)
async def create_holiday(
    body: CreateHolidayRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    holiday_service: HolidayService = Depends(get_holiday_service),
) -> HolidayResponse:
    dto = await holiday_service.create_holiday(
        actor,
        CreateHolidayCommand(
            holiday_name=body.holiday_name,
            holiday_date=body.holiday_date,
            description=body.description,
            is_recurring=body.is_recurring,
            applies_to_all=body.applies_to_all,
            department_id=body.department_id,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_holiday_response(dto)


@router.get("", response_model=list[HolidayResponse], status_code=status.HTTP_200_OK)
async def list_holidays(
    year: int | None = Query(default=None, ge=2020, le=2050),
    department_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    holiday_service: HolidayService = Depends(get_holiday_service),
) -> list[HolidayResponse]:
    rows = await holiday_service.list_holidays(
        actor,
        year=year,
        department_id=department_id,
        limit=limit,
        offset=offset,
    )
    return [_to_holiday_response(r) for r in rows]


@router.get("/{holiday_id}", response_model=HolidayResponse, status_code=status.HTTP_200_OK)
async def get_holiday(
    holiday_id: int,
    actor: ActorContext = Depends(get_current_actor),
    holiday_service: HolidayService = Depends(get_holiday_service),
) -> HolidayResponse:
    dto = await holiday_service.get_holiday(actor, holiday_id)
    return _to_holiday_response(dto)


@router.patch("/{holiday_id}", response_model=HolidayResponse, status_code=status.HTTP_200_OK)
async def update_holiday(
    holiday_id: int,
    body: UpdateHolidayRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    holiday_service: HolidayService = Depends(get_holiday_service),
) -> HolidayResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "holiday_name": body.holiday_name if "holiday_name" in fields else None,
        "holiday_date": body.holiday_date if "holiday_date" in fields else None,
        "description": body.description if "description" in fields else _UNSET,
        "is_recurring": body.is_recurring if "is_recurring" in fields else None,
        "applies_to_all": body.applies_to_all if "applies_to_all" in fields else None,
        "department_id": body.department_id if "department_id" in fields else _UNSET,
    }
    dto = await holiday_service.update_holiday(
        actor,
        holiday_id,
        UpdateHolidayCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_holiday_response(dto)


@router.delete("/{holiday_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_holiday(
    holiday_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    holiday_service: HolidayService = Depends(get_holiday_service),
) -> Response:
    await holiday_service.delete_holiday(
        actor,
        holiday_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
