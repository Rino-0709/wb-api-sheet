"""
Fetches warehouse remains report from Wildberries Seller Analytics API.

Flow
----
1. GET /api/v1/warehouse_remains
   -> returns taskId
2. Poll GET /api/v1/warehouse_remains/tasks/{taskId}/status
   until status == "done"
3. GET /api/v1/warehouse_remains/tasks/{taskId}/download
   -> returns report rows
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.token_tier import WB_TOKEN_BASIC
from services.wildberries.access import effective_token_tier


class WarehouseRemainsService:
    """Fetch warehouse remains report via WB async task API."""

    _CREATE_PATH = "/api/v1/warehouse_remains"
    _STATUS_PATH = "/api/v1/warehouse_remains/tasks/{task_id}/status"
    _DOWNLOAD_PATH = "/api/v1/warehouse_remains/tasks/{task_id}/download"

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
        locale: str = "ru",
        group_by_nm: bool = True,
        group_by_brand: bool = False,
        group_by_subject: bool = False,
        group_by_sa: bool = False,
        group_by_barcode: bool = False,
        group_by_size: bool = False,
        filter_pics: int = 0,
        filter_volume: int = 0,
        poll_interval_seconds: float | None = None,
        max_polls: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Create the report task, wait for completion, then download rows.
        """
        if poll_interval_seconds is None or max_polls is None:
            if effective_token_tier(self._api_key) == WB_TOKEN_BASIC:
                poll_interval_seconds = 15.0 * 60.0 if poll_interval_seconds is None else poll_interval_seconds
                max_polls = 5 if max_polls is None else max_polls
            else:
                poll_interval_seconds = 5.0 if poll_interval_seconds is None else poll_interval_seconds
                max_polls = 120 if max_polls is None else max_polls

        params = {
            "locale": locale,
            "groupByNm": str(group_by_nm).lower(),
            "groupByBrand": str(group_by_brand).lower(),
            "groupBySubject": str(group_by_subject).lower(),
            "groupBySa": str(group_by_sa).lower(),
            "groupByBarcode": str(group_by_barcode).lower(),
            "groupBySize": str(group_by_size).lower(),
            "filterPics": filter_pics,
            "filterVolume": filter_volume,
        }

        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            task_id = await self._create_task(client, params)
            await self._wait_until_done(
                client,
                task_id=task_id,
                poll_interval_seconds=poll_interval_seconds,
                max_polls=max_polls,
            )
            rows = await self._download(client, task_id)

        logger.info(f"Warehouse remains: fetched {len(rows)} rows")
        return rows

    async def get_task_status(self, task_id: str) -> str:
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._get_status(client, task_id)

    async def create_task(
        self,
        *,
        locale: str = "ru",
        group_by_nm: bool = True,
        group_by_brand: bool = False,
        group_by_subject: bool = False,
        group_by_sa: bool = False,
        group_by_barcode: bool = False,
        group_by_size: bool = False,
        filter_pics: int = 0,
        filter_volume: int = 0,
    ) -> str:
        params = {
            "locale": locale,
            "groupByNm": str(group_by_nm).lower(),
            "groupByBrand": str(group_by_brand).lower(),
            "groupBySubject": str(group_by_subject).lower(),
            "groupBySa": str(group_by_sa).lower(),
            "groupByBarcode": str(group_by_barcode).lower(),
            "groupBySize": str(group_by_size).lower(),
            "filterPics": filter_pics,
            "filterVolume": filter_volume,
        }
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._create_task(client, params)

    async def download_task(self, task_id: str) -> list[dict[str, Any]]:
        async with WBClient(
            self._api_key,
            settings.wb_analytics_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return await self._download(client, task_id)

    async def _create_task(self, client: WBClient, params: dict[str, Any]) -> str:
        resp = await client.get(self._CREATE_PATH, params=params)
        task_id = str((resp or {}).get("data", {}).get("taskId", "")).strip()
        if not task_id:
            raise RuntimeError(f"warehouse_remains: taskId missing in response: {resp}")
        logger.info(f"Warehouse remains: task created {task_id}")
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
                f"Warehouse remains: task {task_id} status={status or '<empty>'} "
                f"({attempt}/{max_polls})"
            )
            if status == "done":
                return
            if status in {"purged", "canceled"}:
                raise RuntimeError(f"warehouse_remains: task {task_id} ended with status={status}")
            await asyncio.sleep(poll_interval_seconds)
        raise TimeoutError(
            f"warehouse_remains: task {task_id} not done after {max_polls} polls "
            f"(last_status={last_status or 'unknown'})"
        )

    async def _get_status(self, client: WBClient, task_id: str) -> str:
        status_path = self._STATUS_PATH.format(task_id=task_id)
        resp = await client.get(status_path)
        return str((resp or {}).get("data", {}).get("status", "")).strip().lower()

    async def _download(self, client: WBClient, task_id: str) -> list[dict[str, Any]]:
        resp = await client.get(self._DOWNLOAD_PATH.format(task_id=task_id))
        if isinstance(resp, list):
            return [row for row in resp if isinstance(row, dict)]
        if isinstance(resp, dict):
            data = resp.get("data")
            if isinstance(data, list):
                return [row for row in data if isinstance(row, dict)]
        raise RuntimeError(f"warehouse_remains: unexpected download response type {type(resp)}")


def flatten_report_rows(rows: list[dict[str, Any]]) -> tuple[list[str], list[list[Any]]]:
    """
    Flatten WB report rows into a rectangular table suitable for Sheets.

    The download schema may evolve, so we preserve all fields and order
    known columns first for readability.
    """
    preferred = [
        "nmId",
        "vendorCode",
        "barcode",
        "brandName",
        "subjectName",
        "warehouseName",
        "quantity",
        "volume",
        "size",
        "techSize",
        "sa",
    ]

    flat_rows = _expand_warehouses(rows)

    headers: list[str] = []
    seen: set[str] = set()
    for key in preferred:
        if any(key in row for row in flat_rows):
            headers.append(key)
            seen.add(key)
    for row in flat_rows:
        for key in row:
            if key not in seen:
                headers.append(key)
                seen.add(key)

    values: list[list[Any]] = []
    for row in flat_rows:
        values.append([row.get(key, "") for key in headers])
    return headers, values


def _flatten_dict(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten_dict(value, full_key))
        elif isinstance(value, list):
            flat[full_key] = _normalize_list(value)
        else:
            flat[full_key] = value
    return flat


def _normalize_list(values: Iterable[Any]) -> str:
    normalized: list[Any] = []
    for item in values:
        if isinstance(item, dict):
            normalized.append(item)
        else:
            normalized.append(item)
    return json.dumps(normalized, ensure_ascii=False)


def _expand_warehouses(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Expand rows with a `warehouses` array into one row per warehouse.

    Example input:
      {"nmId": 1, "volume": 2.8, "warehouses": [{"warehouseName": "...", "quantity": 10}]}

    Example output:
      {"nmId": 1, "volume": 2.8, "warehouseName": "...", "quantity": 10}
    """
    expanded: list[dict[str, Any]] = []
    for row in rows:
        warehouses = row.get("warehouses")
        if isinstance(warehouses, list) and warehouses:
            base = {k: v for k, v in row.items() if k != "warehouses"}
            for warehouse in warehouses:
                if isinstance(warehouse, dict):
                    expanded.append(_flatten_dict({**base, **warehouse}))
                else:
                    expanded.append(_flatten_dict({**base, "warehouse": warehouse}))
        else:
            expanded.append(_flatten_dict(row))
    return expanded
