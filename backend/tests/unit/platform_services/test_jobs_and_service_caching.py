"""Unit tests for InProcessJobRunner, ReportJobHandlers (CSV/PDF), and service caching."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, time
from decimal import Decimal
from uuid import uuid4

import pytest
from app.application.dto.onboarding import RegisterTenantCommand
from app.application.dto.organization import CreateDepartmentCommand
from app.application.dto.workforce import (
    CreateHolidayCommand,
    CreateLeavePolicyCommand,
    CreateShiftPatternCommand,
)
from app.application.jobs import (
    JOB_EXPORT_ATTENDANCE_CSV,
    JOB_EXPORT_ATTENDANCE_PDF,
    JOB_REFRESH_ATTENDANCE_SUMMARY,
    JOB_SEND_EMAIL,
    InProcessJobRunner,
    JobStatus,
    ReportJobHandlers,
)
from app.application.services import (
    AuditService,
    DepartmentService,
    HolidayService,
    LeaveService,
    OnboardingService,
    RoleService,
    ShiftService,
)
from app.domain.entities import AttendanceSummary
from app.domain.enums import (
    AttendanceStatus,
    EmployeeType,
    LeaveType,
    Permission,
    RoleName,
    ShiftType,
)
from app.domain.exceptions import NotFoundError
from app.domain.policies import ActorContext
from app.domain.ports import JobQueuePort
from tests.unit.identity.fakes import FakeClock, FakeMailer, FakePasswordHasher, FakeTokenProvider
from tests.unit.workforce.fakes import InMemoryWorkforceStore, InMemoryWorkforceUnitOfWork


class FakeCachePort:
    """In-memory CachePort double tracking hits, misses, writes, and prefix invalidations."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self.gets: int = 0
        self.sets: int = 0
        self.invalidated_prefixes: list[str] = []

    async def get(self, key: str) -> bytes | None:
        self.gets += 1
        return self.data.get(key)

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        _ = ttl_seconds
        self.sets += 1
        self.data[key] = value

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)

    async def delete_prefix(self, prefix: str) -> int:
        self.invalidated_prefixes.append(prefix)
        keys = [k for k in self.data if k.startswith(prefix)]
        for k in keys:
            self.data.pop(k, None)
        return len(keys)

    async def exists(self, key: str) -> bool:
        return key in self.data

    async def incr(self, key: str, *, ttl_seconds: int | None = None) -> int:
        _ = ttl_seconds
        val = int(self.data.get(key, b"0")) + 1
        self.data[key] = str(val).encode("utf-8")
        return val

    async def ping(self) -> bool:
        return True


async def test_in_process_job_runner_concurrency_retry_and_shutdown() -> None:
    runner = InProcessJobRunner(
        max_concurrency=2,
        default_max_attempts=3,
        base_backoff_seconds=0.005,
        max_backoff_seconds=0.02,
    )
    assert isinstance(runner, JobQueuePort)

    active = 0
    max_seen = 0

    async def slow_handler(payload: dict[str, object]) -> int:
        nonlocal active, max_seen
        active += 1
        max_seen = max(max_seen, active)
        await asyncio.sleep(0.02)
        active -= 1
        return int(str(payload["n"])) * 2

    flaky_calls = 0

    async def flaky_handler(payload: dict[str, object]) -> str:
        nonlocal flaky_calls
        _ = payload
        flaky_calls += 1
        if flaky_calls < 3:
            raise RuntimeError("transient error")
        return "recovered"

    runner.register("slow", slow_handler)
    runner.register("flaky", flaky_handler)

    job_ids = [await runner.enqueue("slow", {"n": i}) for i in range(4)]
    flaky_id = await runner.enqueue("flaky", {})
    await runner.drain(timeout_seconds=5.0)

    assert max_seen <= 2
    for idx, jid in enumerate(job_ids):
        rec = runner.get_job(jid)
        assert rec is not None
        assert rec.status == JobStatus.SUCCEEDED
        assert rec.result == idx * 2

    flaky_rec = runner.get_job(flaky_id)
    assert flaky_rec is not None
    assert flaky_rec.status == JobStatus.SUCCEEDED
    assert flaky_rec.attempts == 3
    assert flaky_rec.result == "recovered"

    with pytest.raises(NotFoundError):
        await runner.enqueue("unregistered", {})

    await runner.shutdown(timeout_seconds=2.0)
    with pytest.raises(RuntimeError):
        await runner.enqueue("slow", {"n": 1})


async def test_report_job_handlers_csv_pdf_summary_refresh_and_email() -> None:
    store = InMemoryWorkforceStore()
    mailer = FakeMailer()
    tid = uuid4()
    store.attendance_summaries.append(
        AttendanceSummary(
            tenant_id=tid,
            user_id=10,
            attendance_summary_date=date(2026, 7, 1),
            employee_id="EMP000010",
            full_name="Alice Anderson",
            department_name="Engineering",
            status=AttendanceStatus.PRESENT,
            total_hours=Decimal("8.50"),
            overtime_hours=Decimal("0.50"),
            clock_in_time=datetime(2026, 7, 1, 9, 0, tzinfo=UTC),
            clock_out_time=datetime(2026, 7, 1, 18, 0, tzinfo=UTC),
            supervisor_id=1,
            supervisor_name="Boss",
        )
    )

    handlers = ReportJobHandlers(
        uow_factory=lambda: InMemoryWorkforceUnitOfWork(store),
        mailer=mailer,
    )
    runner = InProcessJobRunner(max_concurrency=4)
    handlers.register_all(runner)

    csv_job = await runner.enqueue(JOB_EXPORT_ATTENDANCE_CSV, {"tenant_id": str(tid)})
    pdf_job = await runner.enqueue(
        JOB_EXPORT_ATTENDANCE_PDF, {"tenant_id": str(tid), "title": "July Attendance"}
    )
    refresh_job = await runner.enqueue(JOB_REFRESH_ATTENDANCE_SUMMARY, {"concurrently": True})
    mail_job = await runner.enqueue(
        JOB_SEND_EMAIL,
        {
            "to": ["alice@acme.com"],
            "subject": "Report Ready",
            "text_body": "Attached.",
        },
    )
    await runner.drain(timeout_seconds=5.0)

    csv_rec = runner.get_job(csv_job)
    assert csv_rec is not None and csv_rec.status == JobStatus.SUCCEEDED
    csv_text = csv_rec.result.decode("utf-8")
    assert "Employee ID,Full Name" in csv_text
    assert "EMP000010,Alice Anderson,Engineering,present" in csv_text

    pdf_rec = runner.get_job(pdf_job)
    assert pdf_rec is not None and pdf_rec.status == JobStatus.SUCCEEDED
    pdf_bytes: bytes = pdf_rec.result
    assert pdf_bytes.startswith(b"%PDF-1.4\n")
    assert b"%%EOF" in pdf_bytes
    assert b"July Attendance" in pdf_bytes

    refresh_rec = runner.get_job(refresh_job)
    assert refresh_rec is not None and refresh_rec.status == JobStatus.SUCCEEDED
    assert store.summary_refresh_count == 1

    mail_rec = runner.get_job(mail_job)
    assert mail_rec is not None and mail_rec.status == JobStatus.SUCCEEDED
    assert len(mailer.sent) == 1
    assert mailer.sent[0].subject == "Report Ready"

    await runner.shutdown(timeout_seconds=2.0)


async def test_services_read_through_cache_and_write_invalidation() -> None:
    store = InMemoryWorkforceStore()
    clock = FakeClock()
    audit = AuditService(clock)
    cache = FakeCachePort()
    uow_factory = lambda: InMemoryWorkforceUnitOfWork(store)  # noqa: E731

    onboarding = OnboardingService(
        uow_factory=uow_factory,
        password_hasher=FakePasswordHasher(),
        token_provider=FakeTokenProvider(clock),
        clock=clock,
        audit_service=audit,
    )
    reg = await onboarding.register_tenant(
        RegisterTenantCommand(
            tenant_slug="cacheco",
            tenant_name="Cache Co",
            admin_email="admin@cacheco.com",
            admin_password="AdminPassword123!",
            admin_first_name="Admin",
            admin_last_name="One",
        )
    )
    tid = reg.tenant.tenant_id
    admin = ActorContext(
        user_id=reg.session.user.user_id,
        tenant_id=tid,
        roles=frozenset({RoleName.SUPER_ADMIN}),
        permissions=frozenset({Permission.ALL_PERMISSIONS}),
    )

    holidays = HolidayService(
        uow_factory=uow_factory, clock=clock, audit_service=audit, cache=cache
    )
    shifts = ShiftService(uow_factory=uow_factory, clock=clock, audit_service=audit, cache=cache)
    leaves = LeaveService(uow_factory=uow_factory, clock=clock, audit_service=audit, cache=cache)
    roles = RoleService(uow_factory=uow_factory, clock=clock, audit_service=audit, cache=cache)
    depts = DepartmentService(
        uow_factory=uow_factory, clock=clock, audit_service=audit, cache=cache
    )

    # Holidays: miss -> populate -> hit -> write invalidates -> fresh read sees new row
    assert await holidays.list_holidays(admin, year=2026) == []
    assert cache.sets == 1
    assert await holidays.list_holidays(admin, year=2026) == []
    assert cache.sets == 1  # served from cache!

    await holidays.create_holiday(
        admin, CreateHolidayCommand(holiday_name="Founders Day", holiday_date=date(2026, 7, 4))
    )
    assert f"t:{tid}:holidays:" in cache.invalidated_prefixes
    refreshed_holidays = await holidays.list_holidays(admin, year=2026)
    assert len(refreshed_holidays) == 1
    assert refreshed_holidays[0].holiday_name == "Founders Day"

    # Shift patterns cache + invalidation
    assert await shifts.list_patterns(admin) == []
    await shifts.create_pattern(
        admin,
        CreateShiftPatternCommand(
            pattern_name="Morning",
            shift_type=ShiftType.MORNING,
            start_time=time(9, 0),
            end_time=time(17, 0),
        ),
    )
    assert f"t:{tid}:shift_patterns:" in cache.invalidated_prefixes
    assert len(await shifts.list_patterns(admin)) == 1

    # Leave policies cache + invalidation
    initial_policies = await leaves.list_policies(admin)
    assert len(initial_policies) == 2
    await leaves.create_policy(
        admin,
        CreateLeavePolicyCommand(
            employee_type=EmployeeType.FULL_TIME,
            leave_type=LeaveType.CASUAL,
            annual_allocation=5,
            effective_from=date(2026, 1, 1),
        ),
    )
    assert f"t:{tid}:leave_policies:" in cache.invalidated_prefixes
    assert len(await leaves.list_policies(admin)) == 3

    # Roles & Departments cache + invalidation
    assert len(await roles.list_roles(admin)) == 5
    assert len(await depts.list_departments(admin)) == 1
    await depts.create_department(admin, CreateDepartmentCommand(department_name="Product"))
    assert f"t:{tid}:departments:" in cache.invalidated_prefixes
    assert len(await depts.list_departments(admin)) == 2
