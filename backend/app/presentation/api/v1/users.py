"""Users & self-service profile REST endpoints (static /me/profile before /{user_id})."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.application.dto.organization import (
    _UNSET,
    CreateUserCommand,
    UpdateOwnProfileCommand,
    UpdateUserCommand,
    UserDTO,
)
from app.application.services.organization_service import UserService
from app.domain.enums import EmployeeType
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.organization import get_user_service
from app.presentation.validation import (
    OptionalPhoneText,
    OptionalPlainText,
    PlainText,
    StrictSchema,
)

router = APIRouter(prefix="/users", tags=["users"])


class CreateUserRequest(StrictSchema):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    first_name: PlainText = Field(min_length=1, max_length=100)
    last_name: PlainText = Field(min_length=1, max_length=100)
    hire_date: date | None = None
    employee_type: EmployeeType = EmployeeType.FULL_TIME
    phone: OptionalPhoneText = Field(default=None, max_length=25)
    job_title: OptionalPlainText = Field(default=None, max_length=100)
    salary: Decimal | None = Field(default=None, ge=0)
    supervisor_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)


class UpdateUserRequest(StrictSchema):
    first_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    last_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    phone: OptionalPhoneText = Field(default=None, max_length=25)
    job_title: OptionalPlainText = Field(default=None, max_length=100)
    employee_type: EmployeeType | None = None
    salary: Decimal | None = Field(default=None, ge=0)
    supervisor_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)


class UpdateOwnProfileRequest(StrictSchema):
    first_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    last_name: PlainText | None = Field(default=None, min_length=1, max_length=100)
    phone: OptionalPhoneText = Field(default=None, max_length=25)
    job_title: OptionalPlainText = Field(default=None, max_length=100)


class UserResponse(BaseModel):
    user_id: int
    tenant_id: UUID
    employee_id: str | None
    email: str
    first_name: str
    last_name: str
    full_name: str
    hire_date: date
    employee_type: str
    phone: str | None
    job_title: str | None
    salary: Decimal | None
    supervisor_id: int | None
    department_id: int | None
    is_active: bool
    last_login: datetime | None
    created_at: datetime | None
    updated_at: datetime | None


def _to_user_response(dto: UserDTO) -> UserResponse:
    return UserResponse(
        user_id=dto.user_id,
        tenant_id=dto.tenant_id,
        employee_id=dto.employee_id,
        email=dto.email,
        first_name=dto.first_name,
        last_name=dto.last_name,
        full_name=dto.full_name,
        hire_date=dto.hire_date,
        employee_type=dto.employee_type.value,
        phone=dto.phone,
        job_title=dto.job_title,
        salary=dto.salary,
        supervisor_id=dto.supervisor_id,
        department_id=dto.department_id,
        is_active=dto.is_active,
        last_login=dto.last_login,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


# Static /me/profile routes MUST precede /{user_id} to prevent route shadowing.


@router.get("/me/profile", response_model=UserResponse, status_code=status.HTTP_200_OK)
async def get_own_profile(
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    dto = await user_service.get_own_profile(actor)
    return _to_user_response(dto)


@router.patch("/me/profile", response_model=UserResponse, status_code=status.HTTP_200_OK)
async def update_own_profile(
    body: UpdateOwnProfileRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "first_name": body.first_name if "first_name" in fields else None,
        "last_name": body.last_name if "last_name" in fields else None,
        "phone": body.phone if "phone" in fields else _UNSET,
        "job_title": body.job_title if "job_title" in fields else _UNSET,
    }
    dto = await user_service.update_own_profile(
        actor,
        UpdateOwnProfileCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_response(dto)


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: CreateUserRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    dto = await user_service.create_user(
        actor,
        CreateUserCommand(
            email=str(body.email),
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
            hire_date=body.hire_date,
            employee_type=body.employee_type,
            phone=body.phone,
            job_title=body.job_title,
            salary=body.salary,
            supervisor_id=body.supervisor_id,
            department_id=body.department_id,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_response(dto)


@router.get("", response_model=list[UserResponse], status_code=status.HTTP_200_OK)
async def list_users(
    department_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> list[UserResponse]:
    rows = await user_service.list_users(
        actor,
        limit=limit,
        offset=offset,
        department_id=department_id,
    )
    return [_to_user_response(r) for r in rows]


@router.get("/{user_id}", response_model=UserResponse, status_code=status.HTTP_200_OK)
async def get_user(
    user_id: int,
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    dto = await user_service.get_user(actor, user_id)
    return _to_user_response(dto)


@router.patch("/{user_id}", response_model=UserResponse, status_code=status.HTTP_200_OK)
async def update_user(
    user_id: int,
    body: UpdateUserRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> UserResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "first_name": body.first_name if "first_name" in fields else None,
        "last_name": body.last_name if "last_name" in fields else None,
        "phone": body.phone if "phone" in fields else _UNSET,
        "job_title": body.job_title if "job_title" in fields else _UNSET,
        "employee_type": body.employee_type if "employee_type" in fields else None,
        "salary": body.salary if "salary" in fields else _UNSET,
        "supervisor_id": body.supervisor_id if "supervisor_id" in fields else _UNSET,
        "department_id": body.department_id if "department_id" in fields else _UNSET,
    }
    dto = await user_service.update_user(
        actor,
        user_id,
        UpdateUserCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_response(dto)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    user_service: UserService = Depends(get_user_service),
) -> Response:
    await user_service.delete_user(
        actor,
        user_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
