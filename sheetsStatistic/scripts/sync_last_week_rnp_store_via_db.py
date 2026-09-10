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
from services.storage.funnel_sync import sync_funnel_period_to_db
from utils.date_utils import msk_yesterday


async def main(
    date_from: date | None = None,
    date_to: date | None = None,
) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    wb_api_key = settings.wb_test_api_key or ""

    if not spreadsheet_id:
        raise RuntimeError("MASTER_TEMPLATE_SPREADSHEET_ID is not set")
    if not wb_api_key:
        raise RuntimeError("WB_TEST_API_KEY is not set")

    target_to = date_to or msk_yesterday()
    target_from = date_from or (target_to - timedelta(days=6))

    logger.info(
        f"PostgreSQL sync for РНП по кабинету: "
        f"{target_from.isoformat()} → {target_to.isoformat()}"
    )

    await sync_funnel_period_to_db(
        spreadsheet_id=spreadsheet_id,
        wb_api_key=wb_api_key,
        date_from=target_from,
        date_to=target_to,
    )

    builder = MasterSheetBuilder()
    original_read = builder._read_date_config

    async def _patched_read(sid: str):
        _sheet_from, _sheet_to = await original_read(sid)
        return target_from, target_to

    builder._read_date_config = _patched_read
    await builder.refresh_sheet(
        spreadsheet_id=spreadsheet_id,
        sheet_name="РНП по кабинету",
        wb_api_key=wb_api_key,
    )

    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"
    print()
    print("=" * 72)
    print("PostgreSQL -> Воронка продаж -> РНП по кабинету sync complete!")
    print(f"Period : {target_from.isoformat()} -> {target_to.isoformat()}")
    print(f"URL    : {url}")
    print("=" * 72)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Sync last-week funnel to PostgreSQL and rebuild РНП по кабинету"
    )
    parser.add_argument("--date-from", metavar="YYYY-MM-DD")
    parser.add_argument("--date-to", metavar="YYYY-MM-DD")
    args = parser.parse_args()

    def _parse(value: str | None) -> date | None:
        return date.fromisoformat(value) if value else None

    asyncio.run(main(date_from=_parse(args.date_from), date_to=_parse(args.date_to)))
