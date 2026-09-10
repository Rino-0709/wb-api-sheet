"""Scheduled finance detailed sync helpers.

New request strategy for Basic-token compatible clients:
- every nightly client update fetches only ``daily`` for yesterday
- every Wednesday evening fetch ``weekly`` for the last 7 completed days
- weekly finance sync then rebuilds sheets that depend on realization data
- sheet rebuilds use only PostgreSQL finance data; finance API is not called
  directly from sheet builders during nightly runs
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import UserSheet
from database.session import get_session
from services.sheets.master_builder import MasterSheetBuilder
from services.storage.finance_db import FinanceDbService
from services.storage.finance_detailed_sync import sync_finance_detailed_period_to_db
from utils.encryption import decrypt_key


_MSK = timezone(timedelta(hours=3))


def _yesterday_msk() -> date:
    return (datetime.now(_MSK) - timedelta(days=1)).date()


def _recent_completed_week_range(now_msk: datetime | None = None) -> tuple[date, date]:
    current = now_msk or datetime.now(_MSK)
    week_end = current.date() - timedelta(days=1)
    week_start = week_end - timedelta(days=6)
    return week_start, week_end


async def _refresh_finance_dependent_sheets(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    target_date: date,
) -> None:
    builder = MasterSheetBuilder()
    await builder.daily_update(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        target_date=target_date,
    )


async def sync_daily_finance_if_needed(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    target_date: date,
) -> int:
    finance_db = FinanceDbService()
    if await finance_db.has_completed_request(
        spreadsheet_id,
        date_from=target_date,
        date_to=target_date,
        request_kinds=("daily",),
    ):
        logger.info(
            f"Finance daily skipped for {spreadsheet_id}: already synced for {target_date.isoformat()}"
        )
        return 0

    logger.info(
        f"Finance daily sync for {spreadsheet_id}: {target_date.isoformat()}..{target_date.isoformat()}"
    )
    return await sync_finance_detailed_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=target_date,
        date_to=target_date,
        period="daily",
        max_retry_wait_seconds=120,
    )


async def sync_weekly_finance_if_needed(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    week_start: date,
    week_end: date,
) -> int:
    finance_db = FinanceDbService()
    if await finance_db.has_completed_request(
        spreadsheet_id,
        date_from=week_start,
        date_to=week_end,
        request_kinds=("weekly",),
    ):
        logger.info(
            f"Finance weekly skipped for {spreadsheet_id}: already synced for "
            f"{week_start.isoformat()}..{week_end.isoformat()}"
        )
        return 0

    logger.info(
        f"Finance weekly sync for {spreadsheet_id}: {week_start.isoformat()}..{week_end.isoformat()}"
    )
    return await sync_finance_detailed_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=week_start,
        date_to=week_end,
        period="weekly",
        max_retry_wait_seconds=120,
    )


async def run_weekly_finance_for_user(telegram_id: int) -> None:
    logger.info(f"=== Starting weekly finance sync for telegram_id={telegram_id} ===")
    async with get_session() as session:
        user_sheet = (
            await session.execute(
                select(UserSheet).where(UserSheet.telegram_id == telegram_id)
            )
        ).scalar_one_or_none()
        if (
            user_sheet is None
            or not user_sheet.is_active
            or not user_sheet.spreadsheet_id
            or not user_sheet.wb_api_key_encrypted
        ):
            logger.info(f"Weekly finance skipped for telegram_id={telegram_id}: no active sheet/key")
            return
        wb_api_key = decrypt_key(user_sheet.wb_api_key_encrypted)
        spreadsheet_id = str(user_sheet.spreadsheet_id)

    week_start, week_end = _recent_completed_week_range()
    await sync_weekly_finance_if_needed(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        week_start=week_start,
        week_end=week_end,
    )
    await _refresh_finance_dependent_sheets(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        target_date=week_end,
    )


async def run_weekly_finance_for_test_client() -> None:
    if not settings.enable_test_client_nightly_update:
        logger.info("Test client weekly finance skipped: ENABLE_TEST_CLIENT_NIGHTLY_UPDATE is false")
        return

    spreadsheet_id = (settings.wb_test_spreadsheet_id or "").strip()
    wb_api_key = (settings.wb_test_api_key or "").strip()
    if not spreadsheet_id or not wb_api_key:
        logger.info("Test client weekly finance skipped: wb_test_spreadsheet_id or wb_test_api_key is empty")
        return

    week_start, week_end = _recent_completed_week_range()
    await sync_weekly_finance_if_needed(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        week_start=week_start,
        week_end=week_end,
    )
    await _refresh_finance_dependent_sheets(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        target_date=week_end,
    )
