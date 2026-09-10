from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger

from config import settings
from services.storage.feedbacks_sync import sync_feedbacks_chunk_to_db
from services.wildberries.client import WBRetryLaterError


async def main(offset: int, limit: int, latest_per_nm: int, max_retry_wait: float) -> None:
    spreadsheet_id = settings.master_template_spreadsheet_id or ""
    if not spreadsheet_id:
        logger.error("MASTER_TEMPLATE_SPREADSHEET_ID is not set in .env")
        sys.exit(1)
    if not settings.wb_test_api_key:
        logger.error("WB_TEST_API_KEY is not set in .env")
        sys.exit(1)

    logger.info(
        f"Syncing feedbacks chunk to PostgreSQL: offset={offset}, limit={limit}, latest_per_nm={latest_per_nm}"
    )
    try:
        stats = await sync_feedbacks_chunk_to_db(
            spreadsheet_id=spreadsheet_id,
            wb_api_key=settings.wb_test_api_key,
            offset=offset,
            limit=limit,
            latest_per_nm=latest_per_nm,
            max_retry_wait_seconds=max_retry_wait,
        )
    except WBRetryLaterError as exc:
        print()
        print('=' * 62)
        print('Feedbacks chunk was not started fully')
        print(f'wb_status:        {exc.status}')
        print(f'retry_after_sec:  {exc.retry_after_seconds:.0f}')
        print('reason:           WB asked to wait too long, command stopped early')
        print('=' * 62)
        raise SystemExit(2)
    print()
    print("=" * 62)
    print("Feedbacks chunk synced to PostgreSQL")
    print(f"processed_nm_ids: {stats['processed_nm_ids']}")
    print(f"rows:             {stats['rows']}")
    print(f"total_nm_ids:     {stats['total_nm_ids']}")
    print("=" * 62)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync a small feedbacks chunk to PostgreSQL")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--latest-per-nm", type=int, default=10)
    parser.add_argument("--max-retry-wait", type=float, default=10.0)
    args = parser.parse_args()
    asyncio.run(main(args.offset, args.limit, args.latest_per_nm, args.max_retry_wait))
