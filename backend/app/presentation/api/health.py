"""Liveness and readiness probe endpoints for Kubernetes, Render, and keep-warm cron."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from app.infrastructure.config.settings import Settings
from app.infrastructure.db.session import DatabaseManager
from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics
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


@router.get("/metrics", status_code=status.HTTP_200_OK, include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    """Expose Prometheus RED, cache, rate-limit, and circuit-breaker metrics."""
    settings: Settings = request.app.state.settings
    if not settings.metrics_enabled:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    metrics: MetricsRegistry = getattr(request.app.state, "metrics", None) or default_metrics
    payload, content_type = metrics.render_prometheus()
    return Response(content=payload, media_type=content_type)
