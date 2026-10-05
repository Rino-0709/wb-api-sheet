"""
Fetches paid storage report from Wildberries Seller Analytics API.

Flow
----
1. GET /api/v1/paid_storage
   -> returns taskId
2. Poll GET /api/v1/paid_storage/tasks/{taskId}/status
   until status == "done"
3. GET /api/v1/paid_storage/tasks/{taskId}/download
   -> returns report rows
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.token_tier import WB_TOKEN_BASIC
from services.wildberries.access import effective_token_tier


class PaidStorageService:
    """Fetch paid storage report via WB async task API."""

    _CREATE_PATH = "/api/v1/paid_storage"
    _STATUS_PATH = "/api/v1/paid_storage/tasks/{task_id}/status"
    _DOWNLOAD_PATH = "/api/v1/paid_storage/tasks/{task_id}/download"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(
        self,
        *,
        date_from: date,
        date_to: date,
        poll_interval_seconds: float | None = None,
        max_polls: int | None = None,
    ) -> list[dict[str, Any]]:
        if poll_interval_seconds is None or max_polls is None:
            if effective_token_tier(self._api_key) == WB_TOKEN_BASIC:
                poll_interval_seconds = 30.0 * 60.0 if poll_interval_seconds is None else poll_interval_seconds
                max_polls = 4 if max_polls is None else max_polls
            else:
                poll_interval_seconds = 5.0 if poll_interval_seconds is None else poll_interval_seconds
                max_polls = 120 if max_polls is None else max_polls

        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            task_id = await self._create_task(client, date_from=date_from, date_to=date_to)
            await self._wait_until_done(
                client,
                task_id=task_id,
                poll_interval_seconds=poll_interval_seconds,
                max_polls=max_polls,
            )
            rows = await self._download(client, task_id)
        logger.info(f"Paid storage: fetched {len(rows)} rows")
        return rows

    async def create_task(self, *, date_from: date, date_to: date) -> str:
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._create_task(client, date_from=date_from, date_to=date_to)

    async def get_task_status(self, task_id: str) -> str:
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._get_status(client, task_id)

    async def download_task(self, task_id: str) -> list[dict[str, Any]]:
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._download(client, task_id)

    async def _create_task(
        self,
        client: WBClient,
        *,
        date_from: date,
        date_to: date,
    ) -> str:
        resp = await client.get(
            self._CREATE_PATH,
            params={
                "dateFrom": date_from.isoformat(),
                "dateTo": date_to.isoformat(),
            },
        )
        task_id = str((resp or {}).get("data", {}).get("taskId", "")).strip()
        if not task_id:
            raise RuntimeError(f"paid_storage: taskId missing in response: {resp}")
        logger.info(f"Paid storage: task created {task_id}")
        return task_id

    async def _wait_until_done(
        self,
        client: WBClient,
        *,
        task_id: str,
        poll_interval_seconds: float,
        max_polls: int,
    ) -> None:
        last_status = ""
        for attempt in range(1, max_polls + 1):
            status = await self._get_status(client, task_id)
            last_status = status or last_status
            logger.debug(
                f"Paid storage: task {task_id} status={status or '<empty>'} "
                f"({attempt}/{max_polls})"
            )
            if status == "done":
                return
            if status in {"purged", "canceled"}:
                raise RuntimeError(f"paid_storage: task {task_id} ended with status={status}")
            await asyncio.sleep(poll_interval_seconds)
        raise TimeoutError(
            f"paid_storage: task {task_id} not done after {max_polls} polls "
            f"(last_status={last_status or 'unknown'})"
        )

    async def _get_status(self, client: WBClient, task_id: str) -> str:
        resp = await client.get(self._STATUS_PATH.format(task_id=task_id))
        return str((resp or {}).get("data", {}).get("status", "")).strip().lower()

    async def _download(self, client: WBClient, task_id: str) -> list[dict[str, Any]]:
        resp = await client.get(self._DOWNLOAD_PATH.format(task_id=task_id))
        if isinstance(resp, list):
            return [row for row in resp if isinstance(row, dict)]
        if isinstance(resp, dict):
            data = resp.get("data")
            if isinstance(data, list):
                return [row for row in data if isinstance(row, dict)]
        raise RuntimeError(f"paid_storage: unexpected download response type {type(resp)}")
