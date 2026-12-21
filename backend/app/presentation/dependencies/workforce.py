"""FastAPI dependency providers for Phase 4 workforce services."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends

from app.application.services.attendance_service import AttendanceService
from app.application.services.audit_service import AuditService
from app.application.services.holiday_service import HolidayService
from app.application.services.leave_service import LeaveService
from app.application.services.overtime_service import OvertimeService
from app.application.services.shift_service import ShiftService
from app.application.services.time_correction_service import TimeCorrectionService
from app.domain.policies import CentralAuthorizationPolicy
from app.domain.ports import CachePort, ClockPort
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.presentation.dependencies.auth import (
    get_audit_service,
    get_cache_service,
    get_clock,
    get_db_manager,
    get_policy,
)


def _make_uow_factory(db_mgr: DatabaseManager) -> Callable[[], SqlAlchemyUnitOfWork]:
    def _factory() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(db_mgr.session_factory)

    return _factory


def get_shift_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
    cache: CachePort | None = Depends(get_cache_service),
) -> ShiftService:
    return ShiftService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
        cache=cache,
    )


def get_holiday_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
    cache: CachePort | None = Depends(get_cache_service),
) -> HolidayService:
    return HolidayService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
        cache=cache,
    )


def get_attendance_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> AttendanceService:
    return AttendanceService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_time_correction_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> TimeCorrectionService:
    return TimeCorrectionService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_overtime_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
) -> OvertimeService:
    return OvertimeService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
    )


def get_leave_service(
    db_mgr: DatabaseManager = Depends(get_db_manager),
    clock: ClockPort = Depends(get_clock),
    audit_service: AuditService = Depends(get_audit_service),
    policy: CentralAuthorizationPolicy = Depends(get_policy),
    cache: CachePort | None = Depends(get_cache_service),
) -> LeaveService:
    return LeaveService(
        uow_factory=_make_uow_factory(db_mgr),
        clock=clock,
        audit_service=audit_service,
        policy=policy,
        cache=cache,
    )
