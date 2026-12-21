"""Prometheus RED, cache, circuit-breaker, and rate-limit metrics registry."""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

CIRCUIT_STATE_VALUES: dict[str, int] = {
    "closed": 0,
    "half_open": 1,
    "open": 2,
}


class MetricsRegistry:
    """Encapsulated Prometheus metrics collector for HTTP RED, cache, breaker, and rate-limits."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry(auto_describe=True)

        self.http_requests_total = Counter(
            "http_requests_total",
            "Total HTTP requests handled",
            labelnames=("method", "route", "status_code"),
            registry=self.registry,
        )
        self.http_request_errors_total = Counter(
            "http_request_errors_total",
            "Total HTTP error responses (4xx and 5xx)",
            labelnames=("method", "route", "status_code"),
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=("method", "route"),
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=self.registry,
        )
        self.cache_operations_total = Counter(
            "cache_operations_total",
            "Cache-aside operations by namespace and outcome",
            labelnames=("namespace", "outcome"),
            registry=self.registry,
        )
        self.circuit_breaker_state = Gauge(
            "circuit_breaker_state",
            "Circuit breaker state (0=closed, 1=half_open, 2=open)",
            labelnames=("name",),
            registry=self.registry,
        )
        self.rate_limit_rejections_total = Counter(
            "rate_limit_rejections_total",
            "Total requests rejected by token-bucket rate limiter",
            labelnames=("layer", "route"),
            registry=self.registry,
        )

    def record_http_request(
        self,
        *,
        method: str,
        route: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        code = str(status_code)
        self.http_requests_total.labels(method=method, route=route, status_code=code).inc()
        self.http_request_duration_seconds.labels(method=method, route=route).observe(
            max(0.0, duration_seconds)
        )
        if status_code >= 400:
            self.http_request_errors_total.labels(
                method=method, route=route, status_code=code
            ).inc()

    def record_cache_operation(self, *, namespace: str, outcome: str) -> None:
        self.cache_operations_total.labels(namespace=namespace, outcome=outcome).inc()

    def set_circuit_breaker_state(self, *, name: str, state: str) -> None:
        self.circuit_breaker_state.labels(name=name).set(
            CIRCUIT_STATE_VALUES.get(state.lower(), 0)
        )

    def record_rate_limit_rejection(self, *, layer: str, route: str) -> None:
        self.rate_limit_rejections_total.labels(layer=layer, route=route).inc()

    def render_prometheus(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST


default_metrics = MetricsRegistry()
