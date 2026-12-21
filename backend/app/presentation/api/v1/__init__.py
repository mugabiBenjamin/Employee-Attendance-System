"""Version 1 REST API routers."""

from fastapi import APIRouter

from app.presentation.api.v1.auth import router as auth_router

v1_router = APIRouter()
v1_router.include_router(auth_router)

__all__ = ["v1_router"]
