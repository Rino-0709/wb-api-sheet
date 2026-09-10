from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from services.storage.paid_storage_db import PaidStorageDbService
from services.wildberries.client import WBRetryLaterError
from services.wildberries.paid_storage import PaidStorageService


async def main(
    task_id: str,
    *,
    max_retry_wait: float,
    download_to_db: bool,
    date_from: date | None,
    date_to: date | None,
) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        raise SystemExit("ERROR: MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
    if not settings.wb_test_api_key:
        raise SystemExit("ERROR: WB_TEST_API_KEY is not set in .env")

    service = PaidStorageService(
        settings.wb_test_api_key,
        max_retry_wait_seconds=max_retry_wait,
    )

    try:
        status = await service.get_task_status(task_id)
    except WBRetryLaterError as exc:
        print()
        print("=" * 62)
        print("Paid storage task check stopped early")
        print(f"task_id:          {task_id}")
        print(f"wb_status:        {exc.status}")
        print(f"retry_after_sec:  {exc.retry_after_seconds:.0f}")
        print("reason:           WB asked to wait too long, command stopped early")
        print("=" * 62)
        raise SystemExit(2)

    print()
    print("=" * 62)
    print("Paid storage task status")
    print(f"task_id:          {task_id}")
    print(f"status:           {status or '<empty>'}")
    print("=" * 62)

    if not download_to_db or status != "done":
        return

    rows = await service.download_task(task_id)
    if date_from is None or date_to is None:
        raise SystemExit("ERROR: --date-from and --date-to are required with --download-to-db")
    db = PaidStorageDbService()
    await db.ensure_tables()
    saved = await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
    )

    print()
    print("=" * 62)
    print("Paid storage task downloaded to PostgreSQL")
    print(f"task_id:          {task_id}")
    print(f"rows_saved:       {saved}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check a WB paid storage task")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--max-retry-wait", type=float, default=10.0)
    parser.add_argument("--download-to-db", action="store_true")
    parser.add_argument("--date-from")
    parser.add_argument("--date-to")
    args = parser.parse_args()

    asyncio.run(
        main(
            args.task_id,
            max_retry_wait=args.max_retry_wait,
            download_to_db=args.download_to_db,
            date_from=date.fromisoformat(args.date_from) if args.date_from else None,
            date_to=date.fromisoformat(args.date_to) if args.date_to else None,
        )
    )
