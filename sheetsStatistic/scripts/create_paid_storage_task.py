from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from services.wildberries.client import WBRetryLaterError
from services.wildberries.paid_storage import PaidStorageService
from utils.date_utils import msk_yesterday


async def main(*, date_from: date, date_to: date, max_retry_wait: float) -> None:
    if not settings.wb_test_api_key:
        raise SystemExit("ERROR: WB_TEST_API_KEY is not set in .env")

    service = PaidStorageService(
        settings.wb_test_api_key,
        max_retry_wait_seconds=max_retry_wait,
    )

    try:
        task_id = await service.create_task(date_from=date_from, date_to=date_to)
    except WBRetryLaterError as exc:
        print()
        print("=" * 62)
        print("Paid storage task creation stopped early")
        print(f"wb_status:        {exc.status}")
        print(f"retry_after_sec:  {exc.retry_after_seconds:.0f}")
        print(f"path:             {exc.path}")
        print("reason:           WB asked to wait too long, command stopped early")
        print("=" * 62)
        raise SystemExit(2)

    print()
    print("=" * 62)
    print("Paid storage task created")
    print(f"period:           {date_from.isoformat()} -> {date_to.isoformat()}")
    print(f"task_id:          {task_id}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a WB paid storage report task")
    parser.add_argument("--date-from")
    parser.add_argument("--date-to")
    parser.add_argument("--days", type=int, default=8)
    parser.add_argument("--max-retry-wait", type=float, default=10.0)
    args = parser.parse_args()

    date_to = date.fromisoformat(args.date_to) if args.date_to else msk_yesterday()
    date_from = date.fromisoformat(args.date_from) if args.date_from else (date_to - timedelta(days=args.days - 1))
    if (date_to - date_from).days + 1 > 8:
        raise SystemExit("ERROR: paid storage report can cover at most 8 days")

    asyncio.run(main(date_from=date_from, date_to=date_to, max_retry_wait=args.max_retry_wait))
