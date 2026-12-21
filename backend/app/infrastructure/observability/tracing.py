"""OpenTelemetry TracerProvider, exporter wiring, and FastAPI/SQLAlchemy instrumentation."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)


def configure_tracing(
    *,
    service_name: str,
    enabled: bool = False,
    otlp_endpoint: str | None = None,
    span_exporter: SpanExporter | None = None,
    console_export: bool = False,
) -> TracerProvider | None:
    """Create and configure an OpenTelemetry TracerProvider when tracing is enabled.

    When ``span_exporter`` is provided (for example an ``InMemorySpanExporter`` in tests),
    it is attached with a synchronous ``SimpleSpanProcessor`` so spans are immediately readable.
    """
    if not enabled and span_exporter is None:
        return None

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))

    if span_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    elif otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint))
            )
        except ImportError:
            logger.warning(
                "OTLP exporter package unavailable; falling back to console span exporter"
            )
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    elif console_export:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    trace.set_tracer_provider(provider)
    return provider


def instrument_fastapi_app(app: FastAPI, *, tracer_provider: TracerProvider | None) -> None:
    """Instrument FastAPI routes with OpenTelemetry when a tracer provider is active."""
    if tracer_provider is None:
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, tracer_provider=tracer_provider)
    except Exception:
        logger.exception("Failed to instrument FastAPI application with OpenTelemetry")


def instrument_sqlalchemy_engine(
    engine: AsyncEngine | None,
    *,
    tracer_provider: TracerProvider | None,
) -> None:
    """Instrument an async SQLAlchemy engine's sync_engine with OpenTelemetry."""
    if tracer_provider is None or engine is None:
        return
    try:
        from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

        SQLAlchemyInstrumentor().instrument(
            engine=engine.sync_engine,
            tracer_provider=tracer_provider,
        )
    except Exception:
        logger.exception("Failed to instrument SQLAlchemy engine with OpenTelemetry")


def get_tracer(name: str = "eas.backend", provider: TracerProvider | None = None) -> Any:
    """Return an OpenTelemetry tracer bound to the provided or global TracerProvider."""
    if provider is not None:
        return provider.get_tracer(name)
    return trace.get_tracer(name)
