"""Liveness and readiness probe endpoints for Kubernetes, Render, and keep-warm cron."""

from __future__ import annotations

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.presentation.errors.problem_details import build_problem_response

router = APIRouter(tags=["health"])


@router.get("/health/live", status_code=status.HTTP_200_OK)
async def health_live(request: Request) -> dict[str, str]:
    """Fast process liveness probe (no external I/O)."""
    settings: Settings = request.app.state.settings
    return {
        "status": "alive",
        "service": settings.app_name,
        "version": settings.app_version,
    }


@router.get("/health/ready", status_code=status.HTTP_200_OK)
async def health_ready(request: Request) -> JSONResponse:
    """Readiness probe verifying PostgreSQL connectivity via ``SELECT 1``."""
    settings: Settings = request.app.state.settings
    db_mgr: DatabaseManager = request.app.state.db_manager

    try:
        db_ok = await db_mgr.check_health()
    except Exception:
        db_ok = False

    if not db_ok:
        return build_problem_response(
            request=request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Service Unavailable",
            detail="Database readiness check failed",
            code="readiness_check_failed",
            extensions={"checks": {"database": "error"}},
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "ready",
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.environment,
            "checks": {"database": "ok"},
        },
    )
