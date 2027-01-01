"""Ensamblador central del router versionado /api/v1/ (AGENTS.md §20)."""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.routers.auth import router as auth_router
from app.api.v1.routers.billing import router as billing_router
from app.api.v1.routers.compat import router as compat_router
from app.api.v1.routers.health import router as health_router
from app.api.v1.routers.picks import router as picks_router
from app.api.v1.routers.stream import router as stream_router
from app.api.v1.routers.telemetry import router as telemetry_router
from app.api.v1.routers.tickets import router as tickets_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(billing_router)
api_v1_router.include_router(picks_router)
api_v1_router.include_router(tickets_router)
api_v1_router.include_router(stream_router)
api_v1_router.include_router(telemetry_router)
api_v1_router.include_router(compat_router)
