"""Sync WB finance detailed report to PostgreSQL.

Usage:
    python -m scripts.sync_finance_to_db
    python -m scripts.sync_finance_to_db --date-from 2026-04-01 --date-to 2026-05-05
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import date, timedelta

from loguru import logger

from config import settings
from services.storage.finance_detailed_sync import sync_finance_detailed_period_to_db
from utils.date_utils import msk_yesterday


async def main(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
) -> None:
    if not wb_api_key:
        raise RuntimeError("WB_TEST_API_KEY is not set in .env")
    if not spreadsheet_id:
        raise RuntimeError("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")

    logger.info(f"Finance sync: {date_from}..{date_to} for {spreadsheet_id}")
    saved = await sync_finance_detailed_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=date_from,
        date_to=date_to,
        period="daily",
        max_retry_wait_seconds=120,
    )
    if saved <= 0:
        logger.warning("No finance rows returned or sync was blocked by the shared limit.")
        return
    logger.success(f"Finance sync done: {saved} rows saved to DB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync WB finance detailed to DB")
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    parser.add_argument("--date-from", default=None)
    parser.add_argument("--date-to", default=None)
    args = parser.parse_args()

    date_to = date.fromisoformat(args.date_to) if args.date_to else msk_yesterday()
    date_from = date.fromisoformat(args.date_from) if args.date_from else date_to - timedelta(days=30)

    asyncio.run(
        main(
            spreadsheet_id=args.spreadsheet_id,
            wb_api_key=settings.wb_test_api_key or "",
            date_from=date_from,
            date_to=date_to,
        )
    )
