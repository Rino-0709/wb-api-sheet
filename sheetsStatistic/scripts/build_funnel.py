"""
Refresh ONLY the 'Воронка продаж' sheet without rebuilding the whole table.

Usage:
    python scripts/build_funnel.py [--date-from YYYY-MM-DD]

If --date-from is omitted, reads the start date from 'Дата'!B2 in the spreadsheet.
Requires MASTER_TEMPLATE_SPREADSHEET_ID and WB analytics key to be set in .env.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.master_builder import MasterSheetBuilder


async def main(date_from_override: date | None = None) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Run build_master_sheet.py first to create the spreadsheet."
        )
        sys.exit(1)

    analytics_key = settings.wb_test_api_key or ""
    if not analytics_key:
        logger.error("No WB API key found in .env (WB_TEST_API_KEY).")
        sys.exit(1)

    logger.info(f"Refreshing 'Воронка продаж' in spreadsheet {spreadsheet_id}")

    builder = MasterSheetBuilder()

    if date_from_override:
        original_read = builder._read_date_config

        async def _patched_read(sid: str):
            d_from, d_to = await original_read(sid)
            return date_from_override, d_to

        builder._read_date_config = _patched_read

    await builder.refresh_sheet(
        spreadsheet_id   = spreadsheet_id,
        sheet_name       = "Воронка продаж",
        wb_api_key       = settings.wb_test_api_key or "",
        wb_analytics_key = analytics_key,
        wb_advert_key    = "",
    )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print("'Воронка продаж' refreshed!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Refresh only the 'Воронка продаж' sheet"
    )
    parser.add_argument("--date-from", metavar="YYYY-MM-DD", help="Override start date")
    args = parser.parse_args()

    def _parse_date(s: str | None) -> date | None:
        return date.fromisoformat(s) if s else None

    asyncio.run(main(date_from_override=_parse_date(args.date_from)))
