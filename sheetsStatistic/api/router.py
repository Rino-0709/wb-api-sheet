"""Main API router — aggregates all endpoint routers."""

from fastapi import APIRouter

from api.endpoints import admin, health, manual_inputs, sheets

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(sheets.router)
api_router.include_router(manual_inputs.router)
api_router.include_router(admin.router)
