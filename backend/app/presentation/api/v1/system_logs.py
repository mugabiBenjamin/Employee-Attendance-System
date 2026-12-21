"""System audit logs REST endpoints (static /summary before /{log_id}, immutable audit)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel

from app.application.dto.organization import SystemLogActionSummaryDTO, SystemLogDTO
from app.application.services.organization_service import SystemLogService
from app.domain.enums import SystemAction
from app.domain.policies import ActorContext
from app.presentation.dependencies.auth import get_current_actor
from app.presentation.dependencies.organization import get_system_log_service

router = APIRouter(prefix="/system-logs", tags=["system-logs"])


class SystemLogResponse(BaseModel):
    log_id: int
    tenant_id: UUID
    user_id: int | None
    action: str
    table_affected: str | None
    record_id: str | None
    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None
    ip_address: str | None
    user_agent: str | None
    request_id: str | None
    timestamp: datetime | None


class SystemLogSummaryResponse(BaseModel):
    counts: dict[str, int]
    total: int


def _to_log_response(dto: SystemLogDTO) -> SystemLogResponse:
    return SystemLogResponse(
        log_id=dto.log_id,
        tenant_id=dto.tenant_id,
        user_id=dto.user_id,
        action=dto.action.value,
        table_affected=dto.table_affected,
        record_id=dto.record_id,
        old_values=dto.old_values,
        new_values=dto.new_values,
        ip_address=dto.ip_address,
        user_agent=dto.user_agent,
        request_id=dto.request_id,
        timestamp=dto.timestamp,
    )


def _to_summary_response(dto: SystemLogActionSummaryDTO) -> SystemLogSummaryResponse:
    return SystemLogSummaryResponse(counts=dict(dto.counts), total=dto.total)


# Static /summary MUST precede /{log_id} to prevent route shadowing.


@router.get("/summary", response_model=SystemLogSummaryResponse, status_code=status.HTTP_200_OK)
async def get_log_summary(
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    actor: ActorContext = Depends(get_current_actor),
    log_service: SystemLogService = Depends(get_system_log_service),
) -> SystemLogSummaryResponse:
    dto = await log_service.get_action_summary(
        actor,
        start_time=start_time,
        end_time=end_time,
    )
    return _to_summary_response(dto)


@router.get("", response_model=list[SystemLogResponse], status_code=status.HTTP_200_OK)
async def list_logs(
    user_id: int | None = Query(default=None, ge=1),
    action: SystemAction | None = Query(default=None),
    start_time: datetime | None = Query(default=None),
    end_time: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(get_current_actor),
    log_service: SystemLogService = Depends(get_system_log_service),
) -> list[SystemLogResponse]:
    rows = await log_service.list_logs(
        actor,
        user_id=user_id,
        action=action,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    return [_to_log_response(r) for r in rows]


@router.get("/{log_id}", response_model=SystemLogResponse, status_code=status.HTTP_200_OK)
async def get_log(
    log_id: int,
    actor: ActorContext = Depends(get_current_actor),
    log_service: SystemLogService = Depends(get_system_log_service),
) -> SystemLogResponse:
    dto = await log_service.get_log(actor, log_id)
    return _to_log_response(dto)


@router.delete("/{log_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_log(
    log_id: int,
    actor: ActorContext = Depends(get_current_actor),
    log_service: SystemLogService = Depends(get_system_log_service),
) -> Response:
    await log_service.delete_log(actor, log_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
