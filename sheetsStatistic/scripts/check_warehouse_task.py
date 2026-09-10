from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.storage.warehouses_db import WarehousesDbService
from services.wildberries.client import WBRetryLaterError
from services.wildberries.warehouse_remains import WarehouseRemainsService, _expand_warehouses


async def main(
    task_id: str,
    *,
    max_retry_wait: float,
    download_to_db: bool,
    report_date: date | None,
) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
        raise SystemExit(1)
    if not settings.wb_test_api_key:
        logger.error("WB_TEST_API_KEY is not set in .env")
        raise SystemExit(1)

    service = WarehouseRemainsService(
        settings.wb_test_api_key,
        max_retry_wait_seconds=max_retry_wait,
    )

    try:
        status = await service.get_task_status(task_id)
    except WBRetryLaterError as exc:
        print()
        print("=" * 62)
        print("Warehouse task check stopped early")
        print(f"task_id:          {task_id}")
        print(f"wb_status:        {exc.status}")
        print(f"retry_after_sec:  {exc.retry_after_seconds:.0f}")
        print("reason:           WB asked to wait too long, command stopped early")
        print("=" * 62)
        raise SystemExit(2)

    print()
    print("=" * 62)
    print("Warehouse task status")
    print(f"task_id:          {task_id}")
    print(f"status:           {status or '<empty>'}")
    print("=" * 62)

    if not download_to_db or status != "done":
        return

    rows = await service.download_task(task_id)
    flat_rows = _expand_warehouses(rows)
    db = WarehousesDbService()
    await db.ensure_tables()
    await db.replace_snapshot(
        spreadsheet_id=spreadsheet_id,
        report_date=report_date or date.today(),
        rows=flat_rows,
    )

    print()
    print("=" * 62)
    print("Warehouse task downloaded to PostgreSQL")
    print(f"task_id:          {task_id}")
    print(f"rows_saved:       {len(flat_rows)}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check a WB warehouse remains task")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--max-retry-wait", type=float, default=10.0)
    parser.add_argument("--download-to-db", action="store_true")
    parser.add_argument("--report-date")
    args = parser.parse_args()
    asyncio.run(
        main(
            args.task_id,
            max_retry_wait=args.max_retry_wait,
            download_to_db=args.download_to_db,
            report_date=date.fromisoformat(args.report_date) if args.report_date else None,
        )
    )
