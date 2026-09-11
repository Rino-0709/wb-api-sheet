from datetime import date
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("cost, expected", [(0, 0), (None, None), (100, 500)])
async def test_store_stock_cost_preserves_zero_and_missing(monkeypatch, cost, expected):
    from services.storage import rnp_store_metrics as module

    day = date(2026, 1, 1)
    monkeypatch.setattr(module.FunnelDbService, "get_rows_upto", AsyncMock(return_value=[]))
    monkeypatch.setattr(module.AdCampaignsDbService, "get_rows", AsyncMock(return_value=[]))
    monkeypatch.setattr(module.AdCampaignsDbService, "get_successful_dates", AsyncMock(return_value=[]))
    monkeypatch.setattr(module.WarehousesDbService, "get_rows", AsyncMock(return_value=[{
        "reportDate": day.isoformat(), "nmId": 1,
        "warehouseName": module.TOTAL_WAREHOUSE_NAME, "quantity": 5,
    }]))
    result = await module.RnpStoreMetricsService().build_funnel_metrics(
        "sheet", day, day, cost_by_nm_day={} if cost is None else {(1, day): cost},
    )
    assert result[day.isoformat()].capital_in_stock_cost == expected


@pytest.mark.asyncio
async def test_polling_refreshes_for_zero_and_for_cleared_cost(monkeypatch):
    from api.endpoints import sheets as api
    from services import selector_polling as polling

    service = Mock()
    def response(values):
        return {"valueRanges": [{} for _ in range(6)] + [{"values": values}]}
    service.spreadsheets.return_value.values.return_value.batchGet.return_value.execute.side_effect = [
        response([[100]]), response([[0]]), response([]),
    ]
    monkeypatch.setattr(polling, "get_sheets_service", lambda: service)
    monkeypatch.setattr(polling, "_STATE_CACHE", {})
    refreshes = []
    for suffix in ("rnp_store", "rnp_sku", "rnp_cluster", "planning", "plan_fact"):
        refresh = AsyncMock()
        monkeypatch.setattr(api, f"refresh_{suffix}_sheet_for_spreadsheet", refresh)
        refreshes.append(refresh)
    for _ in range(3):
        await polling._poll_spreadsheet("sheet")
    assert all(refresh.await_count == 2 for refresh in refreshes)
    ranges = service.spreadsheets.return_value.values.return_value.batchGet.call_args.kwargs["ranges"]
    assert "'Мои товары'!O4:O" in ranges
