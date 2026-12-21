"""In-process async background job runner replacing Celery for Render deployment.

Pure Python standard library + domain ports only (zero framework imports).
"""

from __future__ import annotations

import asyncio
import contextlib
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from app.domain.exceptions import NotFoundError

JobHandler = Callable[[dict[str, Any]], Awaitable[Any]]


class JobStatus(StrEnum):
    """Execution lifecycle status of an in-process background job."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(slots=True)
class JobRecord:
    """In-memory status snapshot of a dispatched background job."""

    job_id: str
    job_name: str
    payload: dict[str, Any]
    status: JobStatus
    attempts: int
    max_attempts: int
    enqueued_at: datetime
    result: Any = None
    error: str | None = None
    completed_at: datetime | None = None


class InProcessJobRunner:
    """Bounded-concurrency async job runner with jittered retry/backoff & graceful drain.

    Implements :class:`app.domain.ports.JobQueuePort`.
    """

    def __init__(
        self,
        *,
        max_concurrency: int = 8,
        default_max_attempts: int = 3,
        base_backoff_seconds: float = 0.05,
        max_backoff_seconds: float = 5.0,
        max_history: int = 500,
    ) -> None:
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._default_max_attempts = max(1, default_max_attempts)
        self._base_backoff = max(0.0, base_backoff_seconds)
        self._max_backoff = max(self._base_backoff, max_backoff_seconds)
        self._max_history = max(10, max_history)

        self._handlers: dict[str, JobHandler] = {}
        self._jobs: dict[str, JobRecord] = {}
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._periodic_tasks: dict[str, asyncio.Task[Any]] = {}
        self._shutting_down = False

    def register(self, job_name: str, handler: JobHandler) -> None:
        """Register an async handler coroutine for ``job_name``."""
        self._handlers[job_name] = handler

    def registered_jobs(self) -> tuple[str, ...]:
        """Return all registered job handler names."""
        return tuple(sorted(self._handlers))

    async def enqueue(
        self,
        job_name: str,
        payload: dict[str, Any],
        *,
        delay_seconds: float = 0.0,
        max_attempts: int | None = None,
    ) -> str:
        """Enqueue a job for bounded async execution and return its ``job_id``."""
        if job_name not in self._handlers:
            raise NotFoundError(resource="JobHandler", identifier=job_name)
        if self._shutting_down:
            raise RuntimeError("Job runner is shutting down; cannot enqueue new jobs")

        job_id = str(uuid4())
        record = JobRecord(
            job_id=job_id,
            job_name=job_name,
            payload=dict(payload),
            status=JobStatus.PENDING,
            attempts=0,
            max_attempts=max(1, max_attempts or self._default_max_attempts),
            enqueued_at=datetime.now(UTC),
        )
        self._store_record(record)

        task = asyncio.create_task(
            self._run_job(record, delay_seconds=max(0.0, delay_seconds)),
            name=f"job:{job_name}:{job_id[:8]}",
        )
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)
        return job_id

    def schedule_periodic(
        self,
        name: str,
        *,
        interval_seconds: float,
        job_name: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Schedule a recurring background job (e.g., periodic materialized view refresh)."""
        if job_name not in self._handlers:
            raise NotFoundError(resource="JobHandler", identifier=job_name)
        if name in self._periodic_tasks and not self._periodic_tasks[name].done():
            self._periodic_tasks[name].cancel()

        async def _loop() -> None:
            while not self._shutting_down:
                await asyncio.sleep(max(0.01, interval_seconds))
                if self._shutting_down:
                    break
                with contextlib.suppress(Exception):
                    await self.enqueue(job_name, dict(payload or {}))

        self._periodic_tasks[name] = asyncio.create_task(_loop(), name=f"periodic:{name}")

    def get_job(self, job_id: str) -> JobRecord | None:
        """Return the current :class:`JobRecord` for ``job_id`` if retained."""
        return self._jobs.get(job_id)

    def stats(self) -> dict[str, int]:
        """Return aggregate job counts by status and active task count."""
        counts = {status.value: 0 for status in JobStatus}
        for rec in self._jobs.values():
            counts[rec.status.value] += 1
        counts["in_flight"] = len(self._active_tasks)
        counts["periodic_schedules"] = len(self._periodic_tasks)
        return counts

    async def drain(self, *, timeout_seconds: float = 10.0) -> None:
        """Wait for all currently queued/running jobs to finish within ``timeout_seconds``."""
        tasks = list(self._active_tasks)
        if not tasks:
            return
        async with asyncio.timeout(timeout_seconds):
            await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self, *, timeout_seconds: float = 10.0) -> None:
        """Stop periodic schedules and gracefully drain in-flight jobs."""
        self._shutting_down = True
        for periodic in self._periodic_tasks.values():
            periodic.cancel()
        if self._periodic_tasks:
            await asyncio.gather(*self._periodic_tasks.values(), return_exceptions=True)
            self._periodic_tasks.clear()

        if self._active_tasks:
            try:
                await self.drain(timeout_seconds=timeout_seconds)
            except TimeoutError:
                for task in list(self._active_tasks):
                    task.cancel()
                await asyncio.gather(*list(self._active_tasks), return_exceptions=True)
                self._active_tasks.clear()

    async def _run_job(self, record: JobRecord, *, delay_seconds: float) -> None:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)

        handler = self._handlers[record.job_name]
        async with self._semaphore:
            record.status = JobStatus.RUNNING
            last_exc: Exception | None = None
            for attempt in range(1, record.max_attempts + 1):
                record.attempts = attempt
                try:
                    record.result = await handler(dict(record.payload))
                    record.status = JobStatus.SUCCEEDED
                    record.error = None
                    record.completed_at = datetime.now(UTC)
                    return
                except asyncio.CancelledError:
                    record.status = JobStatus.FAILED
                    record.error = "Job cancelled during shutdown"
                    record.completed_at = datetime.now(UTC)
                    raise
                except Exception as exc:
                    last_exc = exc
                    if attempt < record.max_attempts and not self._shutting_down:
                        cap = min(self._max_backoff, self._base_backoff * (2 ** (attempt - 1)))
                        backoff = random.uniform(0.0, cap)
                        await asyncio.sleep(backoff)

            record.status = JobStatus.FAILED
            record.error = str(last_exc) if last_exc is not None else "Unknown job failure"
            record.completed_at = datetime.now(UTC)

    def _store_record(self, record: JobRecord) -> None:
        self._jobs[record.job_id] = record
        while len(self._jobs) > self._max_history:
            oldest_key = next(iter(self._jobs))
            self._jobs.pop(oldest_key, None)
