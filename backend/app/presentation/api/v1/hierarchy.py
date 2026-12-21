"""Employee reporting hierarchy REST endpoints (with ancestor cycle detection)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from app.application.dto.organization import (
    _UNSET,
    CreateHierarchyCommand,
    HierarchyDTO,
    UpdateHierarchyCommand,
)
from app.application.services.organization_service import HierarchyService
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.organization import get_hierarchy_service

router = APIRouter(prefix="/employee-hierarchy", tags=["employee-hierarchy"])


class _StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateHierarchyRequest(_StrictSchema):
    employee_id: int = Field(ge=1)
    supervisor_id: int = Field(ge=1)
    level: int = Field(default=1, ge=1, le=10)
    effective_from: date | None = None
    effective_to: date | None = None


class UpdateHierarchyRequest(_StrictSchema):
    supervisor_id: int | None = Field(default=None, ge=1)
    level: int | None = Field(default=None, ge=1, le=10)
    effective_to: date | None = None


class HierarchyResponse(BaseModel):
    hierarchy_id: int
    tenant_id: UUID
    employee_id: int
    supervisor_id: int
    level: int
    effective_from: date
    effective_to: date | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


def _to_hierarchy_response(dto: HierarchyDTO) -> HierarchyResponse:
    return HierarchyResponse(
        hierarchy_id=dto.hierarchy_id,
        tenant_id=dto.tenant_id,
        employee_id=dto.employee_id,
        supervisor_id=dto.supervisor_id,
        level=dto.level,
        effective_from=dto.effective_from,
        effective_to=dto.effective_to,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


@router.post("", response_model=HierarchyResponse, status_code=status.HTTP_201_CREATED)
async def create_hierarchy(
    body: CreateHierarchyRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    hierarchy_service: HierarchyService = Depends(get_hierarchy_service),
) -> HierarchyResponse:
    dto = await hierarchy_service.create_hierarchy(
        actor,
        CreateHierarchyCommand(
            employee_id=body.employee_id,
            supervisor_id=body.supervisor_id,
            level=body.level,
            effective_from=body.effective_from,
            effective_to=body.effective_to,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_hierarchy_response(dto)


@router.get("", response_model=list[HierarchyResponse], status_code=status.HTTP_200_OK)
async def list_hierarchy(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    hierarchy_service: HierarchyService = Depends(get_hierarchy_service),
) -> list[HierarchyResponse]:
    rows = await hierarchy_service.list_hierarchy(actor, limit=limit, offset=offset)
    return [_to_hierarchy_response(r) for r in rows]


@router.get("/{hierarchy_id}", response_model=HierarchyResponse, status_code=status.HTTP_200_OK)
async def get_hierarchy(
    hierarchy_id: int,
    actor: ActorContext = Depends(get_current_actor),
    hierarchy_service: HierarchyService = Depends(get_hierarchy_service),
) -> HierarchyResponse:
    dto = await hierarchy_service.get_hierarchy(actor, hierarchy_id)
    return _to_hierarchy_response(dto)


@router.patch("/{hierarchy_id}", response_model=HierarchyResponse, status_code=status.HTTP_200_OK)
async def update_hierarchy(
    hierarchy_id: int,
    body: UpdateHierarchyRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    hierarchy_service: HierarchyService = Depends(get_hierarchy_service),
) -> HierarchyResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "supervisor_id": body.supervisor_id if "supervisor_id" in fields else None,
        "level": body.level if "level" in fields else None,
        "effective_to": body.effective_to if "effective_to" in fields else _UNSET,
    }
    dto = await hierarchy_service.update_hierarchy(
        actor,
        hierarchy_id,
        UpdateHierarchyCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_hierarchy_response(dto)


@router.delete("/{hierarchy_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_hierarchy(
    hierarchy_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    hierarchy_service: HierarchyService = Depends(get_hierarchy_service),
) -> Response:
    await hierarchy_service.delete_hierarchy(
        actor,
        hierarchy_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
