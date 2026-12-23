"""Roles and User-Roles REST endpoints (zero recursion bug, non-shadowed static paths)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, Field

from app.application.dto.organization import (
    _UNSET,
    AssignUserRoleCommand,
    CreateRoleCommand,
    RoleDTO,
    UpdateRoleCommand,
    UserPermissionsDTO,
    UserRoleDTO,
)
from app.application.services.organization_service import RoleService
from app.domain.enums import RoleName
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import extract_audit_context, get_current_actor
from app.presentation.dependencies.organization import get_role_service
from app.presentation.validation import OptionalMultilineText, StrictSchema

roles_router = APIRouter(prefix="/roles", tags=["roles"])
user_roles_router = APIRouter(prefix="/user-roles", tags=["user-roles"])


class CreateRoleRequest(StrictSchema):
    role_name: RoleName
    description: OptionalMultilineText = Field(default=None, max_length=1000)
    permissions: dict[str, bool] = Field(default_factory=dict)


class UpdateRoleRequest(StrictSchema):
    description: OptionalMultilineText = Field(default=None, max_length=1000)
    permissions: dict[str, bool] | None = None


class AssignUserRoleRequest(StrictSchema):
    user_id: int = Field(ge=1)
    role_id: int = Field(ge=1)


class RoleResponse(BaseModel):
    role_id: int
    tenant_id: UUID
    role_name: str
    description: str | None
    permissions: dict[str, bool]
    is_active: bool
    created_at: datetime | None
    updated_at: datetime | None


class UserRoleResponse(BaseModel):
    user_role_id: int
    tenant_id: UUID
    user_id: int
    role_id: int
    assigned_by: int | None
    assigned_at: datetime | None
    is_active: bool


class UserPermissionsResponse(BaseModel):
    user_id: int
    tenant_id: UUID
    roles: list[str]
    permissions: list[str]


def _to_role_response(dto: RoleDTO) -> RoleResponse:
    return RoleResponse(
        role_id=dto.role_id,
        tenant_id=dto.tenant_id,
        role_name=dto.role_name.value,
        description=dto.description,
        permissions=dict(dto.permissions),
        is_active=dto.is_active,
        created_at=dto.created_at,
        updated_at=dto.updated_at,
    )


def _to_user_role_response(dto: UserRoleDTO) -> UserRoleResponse:
    return UserRoleResponse(
        user_role_id=dto.user_role_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        role_id=dto.role_id,
        assigned_by=dto.assigned_by,
        assigned_at=dto.assigned_at,
        is_active=dto.is_active,
    )


def _to_user_permissions_response(dto: UserPermissionsDTO) -> UserPermissionsResponse:
    return UserPermissionsResponse(
        user_id=dto.user_id,
        tenant_id=dto.tenant_id,
        roles=[r.value for r in dto.roles],
        permissions=[p.value for p in dto.permissions],
    )


# --- /roles ---


@roles_router.post("", response_model=RoleResponse, status_code=status.HTTP_201_CREATED)
async def create_role(
    body: CreateRoleRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> RoleResponse:
    dto = await role_service.create_role(
        actor,
        CreateRoleCommand(
            role_name=body.role_name,
            description=body.description,
            permissions=body.permissions,
        ),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_role_response(dto)


@roles_router.get("", response_model=list[RoleResponse], status_code=status.HTTP_200_OK)
async def list_roles(
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> list[RoleResponse]:
    rows = await role_service.list_roles(actor)
    return [_to_role_response(r) for r in rows]


@roles_router.get("/{role_id}", response_model=RoleResponse, status_code=status.HTTP_200_OK)
async def get_role(
    role_id: int,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> RoleResponse:
    dto = await role_service.get_role(actor, role_id)
    return _to_role_response(dto)


@roles_router.patch("/{role_id}", response_model=RoleResponse, status_code=status.HTTP_200_OK)
async def update_role(
    role_id: int,
    body: UpdateRoleRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> RoleResponse:
    fields = body.model_fields_set
    kwargs: dict[str, Any] = {
        "description": body.description if "description" in fields else _UNSET,
        "permissions": body.permissions if "permissions" in fields else None,
    }
    dto = await role_service.update_role(
        actor,
        role_id,
        UpdateRoleCommand(**kwargs),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_role_response(dto)


@roles_router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    role_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> Response:
    await role_service.delete_role(
        actor,
        role_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- /user-roles (static /user/... routes BEFORE /{user_role_id}) ---


@user_roles_router.get(
    "/user/{user_id}/roles",
    response_model=list[UserRoleResponse],
    status_code=status.HTTP_200_OK,
)
async def list_user_roles(
    user_id: int,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> list[UserRoleResponse]:
    rows = await role_service.list_user_roles(actor, user_id)
    return [_to_user_role_response(r) for r in rows]


@user_roles_router.get(
    "/user/{user_id}/permissions",
    response_model=UserPermissionsResponse,
    status_code=status.HTTP_200_OK,
)
async def get_user_permissions(
    user_id: int,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> UserPermissionsResponse:
    dto = await role_service.get_user_permissions(actor, user_id)
    return _to_user_permissions_response(dto)


@user_roles_router.post("", response_model=UserRoleResponse, status_code=status.HTTP_201_CREATED)
async def assign_user_role(
    body: AssignUserRoleRequest,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> UserRoleResponse:
    dto = await role_service.assign_user_role(
        actor,
        AssignUserRoleCommand(user_id=body.user_id, role_id=body.role_id),
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return _to_user_role_response(dto)


@user_roles_router.delete("/{user_role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_user_role(
    user_role_id: int,
    request: Request,
    actor: ActorContext = Depends(get_current_actor),
    role_service: RoleService = Depends(get_role_service),
) -> Response:
    await role_service.revoke_user_role(
        actor,
        user_role_id,
        audit_context=extract_audit_context(request, user_id=actor.user_id),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
