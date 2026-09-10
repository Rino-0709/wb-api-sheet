from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from services.wildberries.client import WBRetryLaterError
from services.wildberries.warehouse_remains import WarehouseRemainsService


async def main(*, max_retry_wait: float) -> None:
    if not settings.wb_test_api_key:
        raise SystemExit("ERROR: WB_TEST_API_KEY is not set in .env")

    service = WarehouseRemainsService(
        settings.wb_test_api_key,
        max_retry_wait_seconds=max_retry_wait,
    )

    params = {
        "locale": "ru",
        "groupByNm": "true",
        "groupByBrand": "true",
        "groupBySubject": "true",
        "groupBySa": "true",
        "groupByBarcode": "true",
        "groupBySize": "true",
        "filterPics": 0,
        "filterVolume": 0,
    }

    try:
        async with service_client(service) as client:
            task_id = await service._create_task(client, params)
    except WBRetryLaterError as exc:
        print()
        print("=" * 62)
        print("Warehouse task creation stopped early")
        print(f"wb_status:        {exc.status}")
        print(f"retry_after_sec:  {exc.retry_after_seconds:.0f}")
        print(f"path:             {exc.path}")
        print("reason:           WB asked to wait too long, command stopped early")
        print("=" * 62)
        raise SystemExit(2)

    print()
    print("=" * 62)
    print("Warehouse task created")
    print(f"task_id:          {task_id}")
    print("=" * 62)


class service_client:
    def __init__(self, service: WarehouseRemainsService) -> None:
        self._service = service
        self._client = None

    async def __aenter__(self):
        from services.wildberries.client import WBClient

        self._client = WBClient(
            self._service._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._service._max_retry_wait_seconds,
        )
        return await self._client.__aenter__()

    async def __aexit__(self, exc_type, exc, tb):
        if self._client is not None:
            await self._client.__aexit__(exc_type, exc, tb)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a WB warehouse remains report task")
    parser.add_argument("--max-retry-wait", type=float, default=10.0)
    args = parser.parse_args()
    asyncio.run(main(max_retry_wait=args.max_retry_wait))
