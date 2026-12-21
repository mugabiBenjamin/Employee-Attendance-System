"""Observability adapters: structlog JSON logging, Prometheus RED metrics, and OTel tracing."""

from __future__ import annotations

from app.infrastructure.observability.logging import (
    bind_log_context,
    clear_log_context,
    configure_logging,
    get_logger,
)
from app.infrastructure.observability.metrics import MetricsRegistry, default_metrics
from app.infrastructure.observability.tracing import (
    configure_tracing,
    get_tracer,
    instrument_fastapi_app,
    instrument_sqlalchemy_engine,
)

__all__ = [
    "MetricsRegistry",
    "bind_log_context",
    "clear_log_context",
    "configure_logging",
    "configure_tracing",
    "default_metrics",
    "get_logger",
    "get_tracer",
    "instrument_fastapi_app",
    "instrument_sqlalchemy_engine",
]
