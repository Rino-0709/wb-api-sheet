from __future__ import annotations

import asyncio

import pytest

from api.endpoints.sheets import _spreadsheet_data_tables
from services.client_tasks import cancel_client_tasks, track_client_task


def test_account_deletion_covers_all_spreadsheet_data_tables() -> None:
    table_names = {table.name for table in _spreadsheet_data_tables()}

    assert {
        "funnel_daily",
        "ad_campaign_daily",
        "ad_campaign_fetch_day",
        "warehouse_snapshot",
        "paid_storage_daily",
        "finance_detailed_daily",
        "finance_fetch_log",
        "feedback_latest",
        "supplier_order_raw",
        "supplier_sale_raw",
        "manual_input_value",
        "fbs_stock_daily",
        "nm_cost_history",
    } <= table_names
    assert "user_sheets" not in table_names
    assert "client_spreadsheet" not in table_names


@pytest.mark.asyncio
async def test_cancel_client_tasks_stops_tracked_background_work() -> None:
    started = asyncio.Event()

    async def worker() -> None:
        async with track_client_task(12345):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(worker())
    await started.wait()

    canceled = await cancel_client_tasks(12345)

    assert canceled == 1
    assert task.cancelled()
