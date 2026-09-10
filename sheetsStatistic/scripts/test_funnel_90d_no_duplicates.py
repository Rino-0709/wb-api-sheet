"""
Fetch the last 90 completed days of funnel data and verify that PostgreSQL
does not duplicate rows when the same period is written twice.

This test intentionally focuses on the funnel endpoint itself. SPP enrichment
is orthogonal to duplicate prevention and would only make the test much slower.

Usage:
    python scripts/test_funnel_90d_no_duplicates.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import text

from config import settings
from database.engine import engine
from services.storage.funnel_db import FunnelDbService
from services.storage.funnel_sync import resolve_telegram_id_by_spreadsheet
from services.wildberries.funnel import FunnelService
from utils.date_utils import fmt_date, msk_yesterday


async def _read_stats(spreadsheet_id: str, date_from: date, date_to: date) -> dict[str, int]:
    total_query = text(
        """
        select count(*) as total_rows
        from funnel_daily
        where spreadsheet_id = :spreadsheet_id
          and report_date between :date_from and :date_to
        """
    )
    unique_query = text(
        """
        select count(*) as unique_rows
        from (
            select report_date, nm_id
            from funnel_daily
            where spreadsheet_id = :spreadsheet_id
              and report_date between :date_from and :date_to
            group by report_date, nm_id
        ) s
        """
    )
    duplicate_groups_query = text(
        """
        select count(*) as duplicate_groups
        from (
            select report_date, nm_id
            from funnel_daily
            where spreadsheet_id = :spreadsheet_id
              and report_date between :date_from and :date_to
            group by report_date, nm_id
            having count(*) > 1
        ) s
        """
    )

    params = {
        "spreadsheet_id": spreadsheet_id,
        "date_from": date_from,
        "date_to": date_to,
    }
    async with engine.connect() as conn:
        total_rows = int((await conn.execute(total_query, params)).scalar_one())
        unique_rows = int((await conn.execute(unique_query, params)).scalar_one())
        duplicate_groups = int((await conn.execute(duplicate_groups_query, params)).scalar_one())

    return {
        "total_rows": total_rows,
        "unique_rows": unique_rows,
        "duplicate_groups": duplicate_groups,
    }


async def main() -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
        sys.exit(1)
    if not settings.wb_test_api_key:
        logger.error("WB_TEST_API_KEY is not set in .env")
        sys.exit(1)

    date_to = msk_yesterday()
    date_from = date_to - timedelta(days=89)

    logger.info(
        f"Testing funnel duplicate safety for {spreadsheet_id}: "
        f"{fmt_date(date_from)} -> {fmt_date(date_to)}"
    )

    db = FunnelDbService()
    await db.ensure_tables()

    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    funnel_rows = await FunnelService(settings.wb_test_api_key).fetch(date_from, date_to)
    logger.info(f"Fetched {len(funnel_rows)} funnel rows for the 90-day test period")

    await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=funnel_rows,
        telegram_id=telegram_id,
    )
    stats_after_first = await _read_stats(spreadsheet_id, date_from, date_to)
    logger.info(f"After first replace_period: {stats_after_first}")

    await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=funnel_rows,
        telegram_id=telegram_id,
    )
    stats_after_second = await _read_stats(spreadsheet_id, date_from, date_to)
    logger.info(f"After second replace_period: {stats_after_second}")

    if stats_after_first != stats_after_second:
        raise RuntimeError(
            "Duplicate test failed: row stats changed after writing the same period twice"
        )
    if stats_after_second["duplicate_groups"] != 0:
        raise RuntimeError(
            f"Duplicate test failed: found {stats_after_second['duplicate_groups']} duplicate group(s)"
        )

    print()
    print("=" * 72)
    print("90-day funnel duplicate test passed")
    print(f"Spreadsheet : {spreadsheet_id}")
    print(f"Period      : {fmt_date(date_from)} -> {fmt_date(date_to)}")
    print(f"Rows fetched : {len(funnel_rows)}")
    print(f"Rows in DB   : {stats_after_second['total_rows']}")
    print("=" * 72)


if __name__ == "__main__":
    asyncio.run(main())
