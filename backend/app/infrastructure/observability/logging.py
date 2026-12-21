"""Structured JSON logging powered by structlog with request/tenant/user contextvars."""

from __future__ import annotations

import logging
import sys
from typing import Any, TextIO

import structlog

_CONFIGURED = False


def configure_logging(
    *,
    log_level: str = "INFO",
    json_output: bool = True,
    stream: TextIO | None = None,
    force: bool = False,
) -> None:
    """Configure stdlib + structlog structured JSON logging bound to contextvars."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    level = getattr(logging, log_level.upper(), logging.INFO)
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if json_output
        else structlog.dev.ConsoleRenderer()
    )

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=not force,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)
    _CONFIGURED = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a structlog BoundLogger."""
    return structlog.stdlib.get_logger(name)


def bind_log_context(
    *,
    request_id: str | None = None,
    tenant_id: str | None = None,
    user_id: int | str | None = None,
    **extra: Any,
) -> None:
    """Bind request_id, tenant_id, user_id, and optional fields into structlog contextvars."""
    payload: dict[str, Any] = {}
    if request_id is not None:
        payload["request_id"] = request_id
    if tenant_id is not None:
        payload["tenant_id"] = str(tenant_id)
    if user_id is not None:
        payload["user_id"] = str(user_id)
    payload.update({k: v for k, v in extra.items() if v is not None})
    if payload:
        structlog.contextvars.bind_contextvars(**payload)


def clear_log_context() -> None:
    """Clear all structlog contextvars at request boundaries."""
    structlog.contextvars.clear_contextvars()
