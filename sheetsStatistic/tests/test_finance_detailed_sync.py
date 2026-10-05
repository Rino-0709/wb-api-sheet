from __future__ import annotations

import os
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

os.environ["DEBUG"] = "false"

from services.storage.finance_detailed_sync import (
    FinanceDetailedSyncResult,
    sync_finance_detailed_period_to_db,
)
from services.wildberries.finance import FinanceFetchResult


@pytest.mark.asyncio
async def test_partial_page_is_appended_and_returned_for_later_continuation():
    rows = [{"rrdId": 102, "rrDate": "2026-06-10", "nmId": 123}]
    db = AsyncMock()
    db.replace_period.return_value = 1
    log_db = AsyncMock()
    log_db.recent_call_times.return_value = []
    log_db.last_success_at.return_value = None
    log_db.last_retry_after.return_value = (None, None)
    log_db.log_start.return_value = 7
    service = AsyncMock()
    service.fetch.return_value = FinanceFetchResult(
        rows=rows,
        pages=1,
        last_rrd_id=102,
        completed=False,
        stopped_reason="basic-pagination",
    )

    with (
        patch(
            "services.storage.finance_detailed_sync.FinanceDetailedDbService",
            return_value=db,
        ),
        patch(
            "services.storage.finance_detailed_sync.FinanceDbService",
            return_value=log_db,
        ),
        patch(
            "services.storage.finance_detailed_sync.FinanceDetailedService",
            return_value=service,
        ),
        patch(
            "services.storage.finance_detailed_sync.resolve_telegram_id_by_spreadsheet",
            new=AsyncMock(return_value=55),
        ),
    ):
        result = await sync_finance_detailed_period_to_db(
            spreadsheet_id="sheet-1",
            wb_api_key="basic-token",
            date_from=date(2026, 6, 5),
            date_to=date(2026, 6, 11),
            start_rrd_id=101,
            return_result=True,
            single_page=True,
        )

    assert isinstance(result, FinanceDetailedSyncResult)
    assert result.rows_written == 1
    assert result.completed is False
    assert result.last_rrd_id == 102
    db.replace_period.assert_awaited_once_with(
        spreadsheet_id="sheet-1",
        date_from=date(2026, 6, 5),
        date_to=date(2026, 6, 11),
        rows=rows,
        telegram_id=55,
        replace_existing=False,
    )
