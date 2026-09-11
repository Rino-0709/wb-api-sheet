"""
Admin endpoints — manual control via HTTP.

Meant for the developer / admin to interact with the service directly
without going through the Telegram bot.  All endpoints require X-API-Key.

Endpoints
---------
GET  /api/v1/admin/users              — list all registered users
GET  /api/v1/admin/users/{telegram_id} — single user details
POST /api/v1/admin/trigger/{telegram_id} — trigger immediate update
POST /api/v1/admin/build-debug        — run MasterSheetBuilder (dev tool)
GET  /api/v1/admin/stats              — service-level statistics
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import func, select

from api.deps import verify_admin_api_key
from api.endpoints.sheets import _owned_cabinet
from config import settings
from database.models import UpdateLog, UpdateStatus, UserSheet
from database.session import get_session
from services.scheduler import add_user_job, remove_user_job
from services.sheets.master_builder import MasterSheetBuilder
from tasks.update_job import run_update_for_user
from utils.date_utils import utc_now

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Admin"],
    dependencies=[Depends(verify_admin_api_key)],
)


# ── Response models ──────────────────────────────────────────────────────────


class UserSummary(BaseModel):
    cabinet_id: int
    cabinet_name: str | None = None
    telegram_id: int
    spreadsheet_id: Optional[str]
    is_active: bool
    last_status: Optional[str]
    last_update: Optional[str]


class UserDetail(BaseModel):
    cabinet_id: int
    cabinet_name: str | None = None
    telegram_id: int
    spreadsheet_id: Optional[str]
    spreadsheet_url: Optional[str]
    is_active: bool
    created_at: Optional[str]
    update_offset_minutes: int
    total_updates: int
    last_status: Optional[str]
    last_update: Optional[str]
    last_error: Optional[str]


class ServiceStats(BaseModel):
    total_users: int
    active_users: int
    total_updates_today: int
    successful_today: int
    failed_today: int


class BuildDebugRequest(BaseModel):
    wb_api_key: Optional[str] = None
    date_from: Optional[str] = None        # YYYY-MM-DD
    date_to: Optional[str] = None          # YYYY-MM-DD
    spreadsheet_id: Optional[str] = None   # update existing or create new


class BuildDebugResponse(BaseModel):
    spreadsheet_id: str
    url: str
    status: str


class TriggerResponse(BaseModel):
    accepted: bool
    message: str


class ToggleResponse(BaseModel):
    telegram_id: int
    is_active: bool
    message: str


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/users", response_model=list[UserSummary])
async def list_users(
    active_only: bool = Query(False, description="Show only active users"),
) -> list[UserSummary]:
    """List all registered users with last update status."""
    async with get_session() as session:
        stmt = select(UserSheet)
        if active_only:
            stmt = stmt.where(UserSheet.is_active == True)
        stmt = stmt.order_by(UserSheet.created_at.desc())
        result = await session.execute(stmt)
        users = result.scalars().all()

        summaries = []
        for u in users:
            # Get last log
            log_stmt = (
                select(UpdateLog)
                .where(UpdateLog.user_sheet_id == u.id)
                .order_by(UpdateLog.started_at.desc())
                .limit(1)
            )
            log_result = await session.execute(log_stmt)
            last_log = log_result.scalar_one_or_none()

            summaries.append(UserSummary(
                cabinet_id=u.id, cabinet_name=u.cabinet_name,
                telegram_id=u.telegram_id,
                spreadsheet_id=u.spreadsheet_id,
                is_active=u.is_active,
                last_status=last_log.status.value if last_log else None,
                last_update=str(last_log.finished_at) if last_log and last_log.finished_at else None,
            ))

    return summaries


@router.get("/users/{telegram_id}", response_model=UserDetail)
async def get_user(telegram_id: int, cabinet_id: int | None = None) -> UserDetail:
    """Get detailed info for a single user."""
    async with get_session() as session:
        u = await _owned_cabinet(session, telegram_id, cabinet_id)

        if u is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {telegram_id} not found")

        # Count total updates
        count_stmt = select(func.count()).where(UpdateLog.user_sheet_id == u.id)
        total = (await session.execute(count_stmt)).scalar() or 0

        # Last log
        log_stmt = (
            select(UpdateLog)
            .where(UpdateLog.user_sheet_id == u.id)
            .order_by(UpdateLog.started_at.desc())
            .limit(1)
        )
        last_log = (await session.execute(log_stmt)).scalar_one_or_none()

    return UserDetail(
        cabinet_id=u.id, cabinet_name=u.cabinet_name,
        telegram_id=u.telegram_id,
        spreadsheet_id=u.spreadsheet_id,
        spreadsheet_url=u.spreadsheet_url,
        is_active=u.is_active,
        created_at=str(u.created_at) if u.created_at else None,
        update_offset_minutes=u.update_offset_minutes or 0,
        total_updates=total,
        last_status=last_log.status.value if last_log else None,
        last_update=str(last_log.finished_at) if last_log and last_log.finished_at else None,
        last_error=last_log.error_message if last_log else None,
    )


@router.post("/trigger/{telegram_id}", response_model=TriggerResponse)
async def trigger_update(telegram_id: int, cabinet_id: int | None = None, client_id: int | None = None) -> TriggerResponse:
    """Trigger immediate data update for a selected cabinet."""
    async with get_session() as session:
        if client_id is not None:
            cabinet_id = (await session.execute(
                select(UserSheet.id).where(UserSheet.telegram_id == telegram_id, UserSheet.client_id == client_id)
            )).scalar_one_or_none()
            if cabinet_id is None:
                raise HTTPException(404, "Cabinet not found")
        user_sheet = await _owned_cabinet(session, telegram_id, cabinet_id)

    if user_sheet is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {telegram_id} not found")

    asyncio.create_task(run_update_for_user(user_sheet.id))
    logger.info(f"Admin triggered update for telegram_id={telegram_id}")
    return TriggerResponse(accepted=True, message=f"Update started for {telegram_id}")


@router.post("/build-debug", response_model=BuildDebugResponse)
async def build_debug(body: BuildDebugRequest) -> BuildDebugResponse:
    """
    Run MasterSheetBuilder — same as `scripts/build_master_sheet.py`.

    Runs in the background (fire-and-forget) so the HTTP connection
    is not held open for the full build duration (~10 min for 30 days).
    The target spreadsheet is written while this endpoint returns immediately.

    Check the sheet directly or call GET /stats to monitor progress.
    """
    wb_key = body.wb_api_key or settings.wb_test_api_key
    if not wb_key:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No WB API key: pass wb_api_key in body or set WB_TEST_API_KEY in .env",
        )

    date_from = date.fromisoformat(body.date_from) if body.date_from else None
    date_to = date.fromisoformat(body.date_to) if body.date_to else None
    spreadsheet_id = body.spreadsheet_id or settings.master_template_spreadsheet_id or ""

    async def _run() -> None:
        builder = MasterSheetBuilder()
        try:
            await builder.build(
                wb_api_key=wb_key,
                wb_analytics_key=wb_key,
                wb_advert_key=wb_key,
                spreadsheet_id=spreadsheet_id,
                date_from_override=date_from,
                date_to_override=date_to,
            )
            logger.info(f"build-debug finished for spreadsheet={spreadsheet_id or 'new'}")
        except Exception as exc:
            logger.exception(f"build-debug failed: {exc}")

    asyncio.create_task(_run())

    sid = spreadsheet_id or settings.master_template_spreadsheet_id or "(new)"
    url = f"https://docs.google.com/spreadsheets/d/{sid}/edit" if sid != "(new)" else ""
    return BuildDebugResponse(spreadsheet_id=sid, url=url, status="started")


@router.post("/users/{telegram_id}/deactivate", response_model=ToggleResponse)
async def deactivate_user(telegram_id: int, cabinet_id: int | None = None) -> ToggleResponse:
    """
    Mark a user inactive and remove their scheduled job.
    Admin equivalent of POST /api/v1/sheets/deactivate.
    """
    async with get_session() as session:
        u = await _owned_cabinet(session, telegram_id, cabinet_id)

        if u is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {telegram_id} not found")

        u.is_active = False

    remove_user_job(u.id)
    logger.info(f"Admin deactivated user {telegram_id}")
    return ToggleResponse(
        telegram_id=telegram_id, is_active=False,
        message=f"User {telegram_id} deactivated — scheduled updates stopped",
    )


@router.post("/users/{telegram_id}/activate", response_model=ToggleResponse)
async def activate_user(telegram_id: int, cabinet_id: int | None = None) -> ToggleResponse:
    """
    Re-activate a user and restore their scheduled job.
    Use after re-subscription or manual reinstatement.
    """
    async with get_session() as session:
        u = await _owned_cabinet(session, telegram_id, cabinet_id)

        if u is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"User {telegram_id} not found")

        if not u.spreadsheet_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"User {telegram_id} has no spreadsheet — create one first",
            )

        u.is_active = True

    await add_user_job(u.id)
    logger.info(f"Admin activated user {telegram_id}")
    return ToggleResponse(
        telegram_id=telegram_id, is_active=True,
        message=f"User {telegram_id} activated — daily updates resumed",
    )


@router.get("/stats", response_model=ServiceStats)
async def service_stats() -> ServiceStats:
    """Service-level statistics: user counts, today's update results."""
    today_start = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)

    async with get_session() as session:
        total = (await session.execute(
            select(func.count()).select_from(UserSheet)
        )).scalar() or 0

        active = (await session.execute(
            select(func.count()).select_from(UserSheet).where(UserSheet.is_active == True)
        )).scalar() or 0

        today_logs = (await session.execute(
            select(func.count()).where(UpdateLog.started_at >= today_start)
        )).scalar() or 0

        ok_today = (await session.execute(
            select(func.count()).where(
                UpdateLog.started_at >= today_start,
                UpdateLog.status == UpdateStatus.SUCCESS,
            )
        )).scalar() or 0

        fail_today = (await session.execute(
            select(func.count()).where(
                UpdateLog.started_at >= today_start,
                UpdateLog.status == UpdateStatus.FAILED,
            )
        )).scalar() or 0

    return ServiceStats(
        total_users=total,
        active_users=active,
        total_updates_today=today_logs,
        successful_today=ok_today,
        failed_today=fail_today,
    )
