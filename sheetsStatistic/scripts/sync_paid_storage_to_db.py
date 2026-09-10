from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from services.storage.paid_storage_sync import sync_paid_storage_period_to_db
from services.wildberries.client import WBRetryLaterError
from utils.date_utils import msk_yesterday


async def main(
    *,
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    max_retry_wait: float,
) -> None:
    try:
        _, rows_saved = await sync_paid_storage_period_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=wb_api_key,
            date_from=date_from,
            date_to=date_to,
            max_retry_wait_seconds=max_retry_wait,
        )
    except WBRetryLaterError as exc:
        print()
        print("=" * 62)
        print("Paid storage sync stopped early")
        print(f"wb_status:        {exc.status}")
        print(f"retry_after_sec:  {exc.retry_after_seconds:.0f}")
        print(f"path:             {exc.path}")
        print("reason:           WB asked to wait too long, command stopped early")
        print("=" * 62)
        raise SystemExit(2)

    print()
    print("=" * 62)
    print("Paid storage synced to PostgreSQL")
    print(f"spreadsheet_id:   {spreadsheet_id}")
    print(f"period:           {date_from.isoformat()} -> {date_to.isoformat()}")
    print(f"rows_saved:       {rows_saved}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync WB paid storage report into PostgreSQL")
    parser.add_argument("--spreadsheet-id", default=settings.master_template_spreadsheet_id or "")
    parser.add_argument("--date-from")
    parser.add_argument("--date-to")
    parser.add_argument("--days", type=int, default=8)
    parser.add_argument("--max-retry-wait", type=float, default=70.0)
    args = parser.parse_args()

    if not args.spreadsheet_id:
        raise SystemExit("ERROR: pass --spreadsheet-id or set MASTER_TEMPLATE_SPREADSHEET_ID")
    if not settings.wb_test_api_key:
        raise SystemExit("ERROR: WB_TEST_API_KEY is not set in .env")

    date_to = date.fromisoformat(args.date_to) if args.date_to else msk_yesterday()
    date_from = date.fromisoformat(args.date_from) if args.date_from else (date_to - timedelta(days=args.days - 1))
    if (date_to - date_from).days + 1 > 8:
        raise SystemExit("ERROR: paid storage report can cover at most 8 days")

    asyncio.run(
        main(
            spreadsheet_id=args.spreadsheet_id,
            wb_api_key=settings.wb_test_api_key,
            date_from=date_from,
            date_to=date_to,
            max_retry_wait=args.max_retry_wait,
        )
    )
