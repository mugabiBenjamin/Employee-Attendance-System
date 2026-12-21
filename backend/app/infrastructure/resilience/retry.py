"""Async bounded retry with exponential backoff, full jitter, and per-call timeout."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay: float = 0.1,
    max_delay: float = 5.0,
    jitter: bool = True,
    random_fn: Callable[[], float] | None = None,
) -> float:
    """Compute bounded exponential backoff delay with optional AWS-style full jitter."""
    exp = min(max_delay, base_delay * (2 ** max(0, attempt - 1)))
    if not jitter:
        return max(0.0, exp)
    rand = random_fn or random.random
    return max(0.0, rand() * exp)


async def retry_with_backoff[T](
    operation: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.1,
    max_delay: float = 5.0,
    timeout_seconds: float | None = None,
    retryable_exceptions: tuple[type[BaseException], ...] = (
        TimeoutError,
        ConnectionError,
        OSError,
    ),
    should_retry: Callable[[BaseException], bool] | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    random_fn: Callable[[], float] | None = None,
    operation_name: str = "remote_call",
) -> T:
    """Execute ``operation`` with bounded retries, exponential full-jitter backoff, and timeout."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")

    sleeper = sleep_fn or asyncio.sleep
    last_exc: BaseException | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            coro = operation()
            if timeout_seconds is not None:
                return await asyncio.wait_for(coro, timeout=timeout_seconds)
            return await coro
        except BaseException as exc:
            is_retryable = isinstance(exc, retryable_exceptions)
            if should_retry is not None:
                is_retryable = is_retryable or should_retry(exc)
            if not is_retryable or attempt >= max_attempts:
                raise
            last_exc = exc
            delay = compute_backoff_delay(
                attempt,
                base_delay=base_delay,
                max_delay=max_delay,
                jitter=True,
                random_fn=random_fn,
            )
            logger.warning(
                "Retrying %s after transient failure (attempt %d/%d, delay=%.3fs): %s",
                operation_name,
                attempt,
                max_attempts,
                delay,
                exc,
            )
            await sleeper(delay)

    assert last_exc is not None
    raise last_exc
