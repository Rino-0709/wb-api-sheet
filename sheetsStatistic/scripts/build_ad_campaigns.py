"""
Refresh ONLY the 'Рекламные компании' sheet without rebuilding the whole table.

Usage:
    python scripts/build_ad_campaigns.py [--date-from YYYY-MM-DD] [--date-to YYYY-MM-DD]

If dates are omitted, reads the range from 'Дата'!B2:B3 in the spreadsheet.
Requires MASTER_TEMPLATE_SPREADSHEET_ID to be set in .env.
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


async def main(
    date_from_override: date | None = None,
    date_to_override:   date | None = None,
) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error(
            "MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env. "
            "Run build_master_sheet.py first to create the spreadsheet."
        )
        sys.exit(1)

    wb_advert_key = settings.wb_test_api_key or ""
    if not wb_advert_key:
        logger.error("No WB API key. Set WB_TEST_API_KEY in .env")
        sys.exit(1)

    logger.info(f"Refreshing 'Рекламные компании' in spreadsheet {spreadsheet_id}")

    builder = MasterSheetBuilder()

    # If date overrides are given, patch them onto the builder before calling refresh.
    # refresh_sheet reads dates from 'Дата'!B2:B3 internally, so we monkey-patch
    # _read_date_config to return our overrides when provided.
    if date_from_override or date_to_override:
        original_read = builder._read_date_config

        async def _patched_read(sid: str):
            d_from, d_to = await original_read(sid)
            return (
                date_from_override if date_from_override else d_from,
                date_to_override   if date_to_override   else d_to,
            )

        builder._read_date_config = _patched_read

    await builder.refresh_sheet(
        spreadsheet_id   = spreadsheet_id,
        sheet_name       = "Рекламные компании",
        wb_api_key       = wb_advert_key,
        wb_analytics_key = "",
        wb_advert_key    = wb_advert_key,
    )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 62)
    print("'Рекламные компании' refreshed!")
    print(f"    URL : {url}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Refresh only the 'Рекламные компании' sheet"
    )
    parser.add_argument("--date-from", metavar="YYYY-MM-DD", help="Override start date")
    parser.add_argument("--date-to",   metavar="YYYY-MM-DD", help="Override end date")
    args = parser.parse_args()

    def _parse_date(s: str | None) -> date | None:
        if not s:
            return None
        return date.fromisoformat(s)

    asyncio.run(main(
        date_from_override = _parse_date(args.date_from),
        date_to_override   = _parse_date(args.date_to),
    ))
