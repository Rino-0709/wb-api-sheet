"""
Simulate a daily DB-first update: refresh one completed day in PostgreSQL,
then rebuild the analytical sheets from cached data.

Use this script to debug the nightly update logic WITHOUT rebuilding the
entire spreadsheet from scratch.

Usage:
    python scripts/simulate_next_day.py
        → fetches yesterday (date.today() - 1), same as the production job

    python scripts/simulate_next_day.py --date 2026-04-10
        → pretend today is 2026-04-11 and fetch 2026-04-10 as the "new" day

When deployed to a server the scheduler calls daily_update() directly.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.master_builder import MasterSheetBuilder
from utils.date_utils import msk_yesterday


async def main(target_date: date | None = None) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Run build_master_sheet.py first to create the spreadsheet."
        )
        sys.exit(1)

    api_key = settings.wb_test_api_key or ""
    if not api_key:
        logger.error("No WB API key found in .env (WB_TEST_API_KEY).")
        sys.exit(1)

    if target_date is None:
        target_date = msk_yesterday()

    logger.info(f"Simulating daily update for {target_date} in {spreadsheet_id}")

    builder = MasterSheetBuilder()
    await builder.daily_update(
        spreadsheet_id   = spreadsheet_id,
        wb_api_key       = api_key,
        wb_analytics_key = api_key,
        wb_advert_key    = api_key,
        target_date      = target_date,
    )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print(f"Daily update complete for {target_date}!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Simulate nightly update for one day"
    )
    parser.add_argument(
        "--date", metavar="YYYY-MM-DD",
        help="Target date to fetch (default: yesterday)",
    )
    args = parser.parse_args()

    target = date.fromisoformat(args.date) if args.date else None
    asyncio.run(main(target_date=target))
