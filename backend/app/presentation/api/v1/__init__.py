"""Version 1 REST API routers."""

from fastapi import APIRouter

from app.presentation.api.v1.attendance import (
    attendance_records_router,
    attendance_summary_router,
    overtime_records_router,
    time_corrections_router,
)
from app.presentation.api.v1.auth import router as auth_router
from app.presentation.api.v1.departments import departments_router, user_departments_router
from app.presentation.api.v1.emergency_contacts import router as emergency_contacts_router
from app.presentation.api.v1.enums import router as enums_router
from app.presentation.api.v1.hierarchy import router as hierarchy_router
from app.presentation.api.v1.holidays import router as holidays_router
from app.presentation.api.v1.leave import (
    leave_balances_router,
    leave_policies_router,
    leave_requests_router,
    leave_workflow_router,
)
from app.presentation.api.v1.onboarding import router as onboarding_router
from app.presentation.api.v1.roles import roles_router, user_roles_router
from app.presentation.api.v1.shifts import shift_assignments_router, shift_patterns_router
from app.presentation.api.v1.system_logs import router as system_logs_router
from app.presentation.api.v1.users import router as users_router

v1_router = APIRouter()
v1_router.include_router(auth_router)
v1_router.include_router(onboarding_router)
v1_router.include_router(users_router)
v1_router.include_router(roles_router)
v1_router.include_router(user_roles_router)
v1_router.include_router(departments_router)
v1_router.include_router(user_departments_router)
v1_router.include_router(hierarchy_router)
v1_router.include_router(emergency_contacts_router)
v1_router.include_router(system_logs_router)
v1_router.include_router(enums_router)
v1_router.include_router(shift_patterns_router)
v1_router.include_router(shift_assignments_router)
v1_router.include_router(holidays_router)
v1_router.include_router(attendance_records_router)
v1_router.include_router(attendance_summary_router)
v1_router.include_router(time_corrections_router)
v1_router.include_router(overtime_records_router)
v1_router.include_router(leave_policies_router)
v1_router.include_router(leave_balances_router)
v1_router.include_router(leave_requests_router)
v1_router.include_router(leave_workflow_router)

__all__ = ["v1_router"]
