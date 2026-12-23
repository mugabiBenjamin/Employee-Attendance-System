"""Departments and User-Departments REST endpoints (with primary department sync)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.application.dto.organization import (
    _UNSET,
    AssignUserDepartmentCommand,
    CreateDepartmentCommand,
    DepartmentDTO,
    UpdateDepartmentCommand,
    UpdateUserDepartmentCommand,
    UserDepartmentDTO,
)
from app.application.services.organization_service import DepartmentService
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.organization import get_department_service
from app.presentation.validation import (
    OptionalMultilineText,
    OptionalPlainText,
    PlainText,
    StrictSchema,
)

departments_router = APIRouter(prefix="/departments", tags=["departments"])
user_departments_router = APIRouter(prefix="/user-departments", tags=["user-departments"])


class CreateDepartmentRequest(StrictSchema):
    department_name: PlainText = Field(min_length=1, max_length=100)
    description: OptionalMultilineText = Field(default=None, max_length=2000)
    supervisor_id: int | None = Field(default=None, ge=1)
    budget: Decimal | None = Field(default=None, ge=0)
    location: OptionalPlainText = Field(default=None, max_length=255)


class UpdateDepartmentRequest(StrictSchema):
    department_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    description: OptionalMultilineText = Field(default=None, max_length=2000)
    supervisor_id: int | None = Field(default=None, ge=1)
    budget: Decimal | None = Field(default=None, ge=0)
    location: OptionalPlainText = Field(default=None, max_length=255)


class AssignUserDepartmentRequest(StrictSchema):
    user_id: int = Field(ge=1)
    department_id: int = Field(ge=1)
    is_primary: bool = False


class UpdateUserDepartmentRequest(StrictSchema):
    is_primary: bool


class DepartmentResponse(BaseModel):
    department_id: int
    tenant_id: UUID
    department_name: str
    description: str | None
    supervisor_id: int | None
    budget: Decimal | None
    location: str | None
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class UserDepartmentResponse(BaseModel):
    user_department_id: int
    tenant_id: UUID
    user_id: int
    department_id: int
    assigned_by: int | None
    assigned_at: datetime | None
    is_primary: bool
    is_active: bool


def _to_dept_response(dto: DepartmentDTO) -> DepartmentResponse:
    return DepartmentResponse(
        department_id=dto.department_id,
        tenant_id=dto.tenant_id,
        department_name=dto.department_name,
        description=dto.description,
        supervisor_id=dto.supervisor_id,
        budget=dto.budget,
        location=dto.location,
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_user_dept_response(dto: UserDepartmentDTO) -> UserDepartmentResponse:
    return UserDepartmentResponse(
        user_department_id=dto.user_department_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        department_id=dto.department_id,
        assigned_by=dto.assigned_by,
        assigned_at=dto.assigned_at,
        is_primary=dto.is_primary,
        is_active=dto.is_active,
    )


# --- /departments ---


@departments_router.post(
    "", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED
)
async def create_department(
    body: CreateDepartmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> DepartmentResponse:
    dto = await dept_service.create_department(
        actor,
        CreateDepartmentCommand(
            department_name=body.department_name,
            description=body.description,
            supervisor_id=body.supervisor_id,
            budget=body.budget,
            location=body.location,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_dept_response(dto)


@departments_router.get(
    "", response_model=list[DepartmentResponse], status_code=status.HTTP_200_OK
)
async def list_departments(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> list[DepartmentResponse]:
    rows = await dept_service.list_departments(actor, limit=limit, offset=offset)
    return [_to_dept_response(r) for r in rows]


@departments_router.get(
    "/{department_id}", response_model=DepartmentResponse, status_code=status.HTTP_200_OK
)
async def get_department(
    department_id: int,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> DepartmentResponse:
    dto = await dept_service.get_department(actor, department_id)
    return _to_dept_response(dto)


@departments_router.patch(
    "/{department_id}", response_model=DepartmentResponse, status_code=status.HTTP_200_OK
)
async def update_department(
    department_id: int,
    body: UpdateDepartmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> DepartmentResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "department_name": body.department_name if "department_name" in fields else None,
        "description": body.description if "description" in fields else _UNSET,
        "supervisor_id": body.supervisor_id if "supervisor_id" in fields else _UNSET,
        "budget": body.budget if "budget" in fields else _UNSET,
        "location": body.location if "location" in fields else _UNSET,
    }
    dto = await dept_service.update_department(
        actor,
        department_id,
        UpdateDepartmentCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_dept_response(dto)


@departments_router.delete("/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    department_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> Response:
    await dept_service.delete_department(
        actor,
        department_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /user-departments (static /user/... route BEFORE /{user_department_id}) ---


@user_departments_router.get(
    "/user/{user_id}/departments",
    response_model=list[UserDepartmentResponse],
    status_code=status.HTTP_200_OK,
)
async def list_user_departments(
    user_id: int,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> list[UserDepartmentResponse]:
    rows = await dept_service.list_user_departments(actor, user_id)
    return [_to_user_dept_response(r) for r in rows]


@user_departments_router.post(
    "", response_model=UserDepartmentResponse, status_code=status.HTTP_201_CREATED
)
async def assign_user_department(
    body: AssignUserDepartmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> UserDepartmentResponse:
    dto = await dept_service.assign_user_department(
        actor,
        AssignUserDepartmentCommand(
            user_id=body.user_id,
            department_id=body.department_id,
            is_primary=body.is_primary,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_dept_response(dto)


@user_departments_router.patch(
    "/{user_department_id}",
    response_model=UserDepartmentResponse,
    status_code=status.HTTP_200_OK,
)
async def update_user_department(
    user_department_id: int,
    body: UpdateUserDepartmentRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> UserDepartmentResponse:
    dto = await dept_service.update_user_department(
        actor,
        user_department_id,
        UpdateUserDepartmentCommand(is_primary=body.is_primary),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_dept_response(dto)


@user_departments_router.delete("/{user_department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user_department(
    user_department_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    dept_service: DepartmentService = Depends(get_department_service),
) -> Response:
    await dept_service.delete_user_department(
        actor,
        user_department_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
