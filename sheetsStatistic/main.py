"""
sheetsStatistic — FastAPI entry point.

Startup sequence:
  1. Configure logging (loguru)
  2. Create DB tables (idempotent)
  3. Start APScheduler and load all user jobs
  4. Start aiohttp server (via uvicorn)

Shutdown sequence:
  1. Stop scheduler
  2. Close DB engine pool
"""

from __future__ import annotations

import sys
import time

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from config import settings
from database.engine import create_tables, engine
from api.router import api_router
from services.metrics import (
    HTTP_REQUEST_DURATION,
    HTTP_REQUESTS,
    HTTP_REQUESTS_IN_PROGRESS,
)
from services.scheduler import add_backfill_tick_job, load_all_user_jobs, start_scheduler, stop_scheduler
from services.selector_polling import start_selector_polling, stop_selector_polling


def create_app() -> FastAPI:
    app = FastAPI(
        title="WB Statistic — sheetsStatistic",
        description=(
            "Backend service that fetches Wildberries statistics and "
            "writes them to individual Google Sheets for each seller.\n\n"
            "## Paths\n"
            "- **Bot API** (`/api/v1/sheets/*`) — called by Telegram bot, requires X-API-Key\n"
            "- **Admin API** (`/api/v1/admin/*`) — manual control, requires X-API-Key\n"
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS (allow only the telegramBot host in production)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.debug else [],
        allow_methods=["GET", "POST"],
        allow_headers=["X-API-Key", "Content-Type"],
    )

    app.include_router(api_router)

    @app.middleware("http")
    async def prometheus_http_metrics(request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)

        started_at = time.perf_counter()
        HTTP_REQUESTS_IN_PROGRESS.inc()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            route_path = getattr(route, "path", request.url.path)
            HTTP_REQUESTS.labels(request.method, route_path, str(status_code)).inc()
            HTTP_REQUEST_DURATION.labels(request.method, route_path).observe(
                time.perf_counter() - started_at
            )
            HTTP_REQUESTS_IN_PROGRESS.dec()

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # ── Lifecycle hooks ───────────────────────────────────────────────────────

    @app.on_event("startup")
    async def on_startup() -> None:
        logger.info("sheetsStatistic starting up…")
        await create_tables()
        logger.info("Database tables ready")
        if settings.enable_scheduler:
            start_scheduler()
            await load_all_user_jobs()
            logger.info("Scheduler enabled")
        elif settings.reduced_service_mode:
            start_scheduler()
            add_backfill_tick_job()
            logger.info("Nightly scheduler disabled; background backfill tick enabled")
        else:
            logger.info("Scheduler disabled by config")
        if settings.reduced_service_mode and settings.reduced_selector_polling_enabled:
            start_selector_polling()
        logger.info("sheetsStatistic ready ✓")

    @app.on_event("shutdown")
    async def on_shutdown() -> None:
        logger.info("sheetsStatistic shutting down…")
        if settings.enable_scheduler:
            stop_scheduler()
        await stop_selector_polling()
        await engine.dispose()
        logger.info("sheetsStatistic stopped")

    return app


def _configure_logging() -> None:
    logger.remove()
    logger.add(
        sys.stdout,
        level=settings.log_level,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{line}</cyan> — "
            "<level>{message}</level>"
        ),
        colorize=True,
    )
    logger.add(
        "logs/sheets.log",
        level="DEBUG",
        rotation="20 MB",
        retention="30 days",
        compression="zip",
        enqueue=True,
    )


_configure_logging()
app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
    )
