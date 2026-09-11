from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from services.sheets.rnp_sku_builder import RnpSkuBuilder


@pytest.mark.asyncio
@pytest.mark.parametrize("costs, expected", [([0], 0), ([0, 200, ""], 100), ([""], None)])
async def test_sku_loader_uses_current_cost_for_all_days(costs, expected):
    rows = []
    for cost in costs:
        row = [""] * 16
        row[7], row[12], row[14], row[15] = 1, "SKU", cost, False
        rows.append(row)
    builder = RnpSkuBuilder()
    builder._run_sync = AsyncMock(return_value={"values": rows})
    day = date(2026, 1, 1)
    end = day + timedelta(days=1)
    result = await builder._load_unit_cost_by_day_for_vendor("sheet", 1, "SKU", day, end)
    assert result == ({} if expected is None else {day: expected, end: expected})
