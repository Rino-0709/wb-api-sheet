"""Main API router — aggregates all endpoint routers."""

from fastapi import APIRouter

from api.endpoints import admin, daily_digest, health, manual_inputs, sheets

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(sheets.router)
api_router.include_router(manual_inputs.router)
api_router.include_router(admin.router)
api_router.include_router(daily_digest.router)
