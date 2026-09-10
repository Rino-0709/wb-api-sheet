"""
Build or UPDATE the 13-sheet WB Statistics master Google Spreadsheet.

Usage:
    python scripts/build_master_sheet.py [options]

Options:
    --date-from YYYY-MM-DD   Override start date (ignores 'Дата'!B2)
    --date-to   YYYY-MM-DD   Override end date   (ignores 'Дата'!B3)

All WB keys fall back to .env values when not passed as positional args.

Behaviour:
  • If MASTER_TEMPLATE_SPREADSHEET_ID is set in .env → UPDATE the existing
    spreadsheet in place (preserves 'Дата' sheet user edits, adds missing sheets).
  • If MASTER_TEMPLATE_SPREADSHEET_ID is empty → CREATE a new spreadsheet and
    print the ID so you can copy it into .env.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import os
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.sheets.master_builder import MasterSheetBuilder


async def main(
    wb_api_key:       str,
    wb_analytics_key: str = "",
    wb_advert_key:    str = "",
    date_from_override: date | None = None,
    date_to_override:   date | None = None,
) -> None:
    if not wb_api_key:
        logger.error(
            "No WB API key. Pass as argument or set WB_TEST_API_KEY in .env"
        )
        sys.exit(1)

    existing_id = settings.master_template_spreadsheet_id or ""

    if existing_id:
        logger.info(f"Updating existing spreadsheet: {existing_id}")
    else:
        logger.info("No existing spreadsheet ID — creating a new one…")

    builder = MasterSheetBuilder()
    sid = await builder.build(
        wb_api_key          = wb_api_key,
        wb_analytics_key    = wb_analytics_key,
        wb_advert_key       = wb_advert_key,
        spreadsheet_id      = existing_id,
        date_from_override  = date_from_override,
        date_to_override    = date_to_override,
    )

    url = f"https://docs.google.com/spreadsheets/d/{sid}/edit"
    print()
    print("=" * 62)
    if existing_id:
        print("Master spreadsheet updated!")
    else:
        print("Master spreadsheet created!")
    print(f"    ID  : {sid}")
    print(f"    URL : {url}")
    if not existing_id:
        print()
        print("Add to your .env:")
        print(f"    MASTER_TEMPLATE_SPREADSHEET_ID={sid}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build/update WB Statistics spreadsheet")
    parser.add_argument("--date-from", metavar="YYYY-MM-DD", help="Override start date")
    parser.add_argument("--date-to",   metavar="YYYY-MM-DD", help="Override end date")
    parser.add_argument("wb_api_key",       nargs="?", default=None)
    parser.add_argument("wb_analytics_key", nargs="?", default=None)
    parser.add_argument("wb_advert_key",    nargs="?", default=None)
    args = parser.parse_args()

    def _parse_date(s: str | None) -> date | None:
        if not s:
            return None
        return date.fromisoformat(s)

    asyncio.run(main(
        wb_api_key          = args.wb_api_key or settings.wb_test_api_key,
        wb_analytics_key    = args.wb_analytics_key or "",
        wb_advert_key       = args.wb_advert_key or "",
        date_from_override  = _parse_date(args.date_from),
        date_to_override    = _parse_date(args.date_to),
    ))
