from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts import build_planning_sheet as planning
from services.sheets.rnp_sku_builder import (
    DATA_FIRST_ROW, DATA_LAST_ROW, HeaderColumn, Period, RnpSkuBuilder,
)
from services.storage.rnp_sku_metrics import RnpSkuDayMetrics


@pytest.mark.asyncio
async def test_sku_reads_resolved_snapshot_and_manual_overrides(monkeypatch):
    key = "123|vendor:vendor|size:"

    def record(kind, field, value):
        return SimpleNamespace(entity_type=kind, entity_key=key, field_key=field, value_json=value)

    snapshots = [record("planning_snapshot_variant", "day_01", "11"),
                 record("planning_snapshot_variant", "day_02", "10"),
                 record("planning_snapshot_variant", "day_03", "9"),
                 record("planning_snapshot_variant", "day_04", "8")]
    manual = [record("planning_variant", "day_02", "3"),
              record("planning_variant", "day_03", "0"),
              record("planning_variant", "day_04", '""')]
    fetch_snapshot = AsyncMock(return_value=snapshots)
    monkeypatch.setattr(planning, "_fetch_planning_snapshot_rows", fetch_snapshot)
    monkeypatch.setattr(planning, "_fetch_planning_manual_rows", AsyncMock(return_value=manual))
    builder = RnpSkuBuilder()
    builder._svc = object()
    result = await builder._load_planning_qty("sheet", 123, Period(date(2026, 7, 1), date(2026, 7, 4)),
                                              vendor_code="vendor")
    assert result == {"2026-07-01": 11, "2026-07-02": 3, "2026-07-03": 0}
    fetch_snapshot.assert_awaited_once_with("sheet", date(2026, 7, 1))


@pytest.mark.asyncio
async def test_sku_plans_use_exact_article_key_and_requested_dates(monkeypatch):
    snapshot = {"123|vendor:vendor|size:": {"day_01": 7, "day_02": "2,0", "day_03": 0},
                "123|vendor:another|size:": {"day_02": 999},
                "123|barcode:old-size": {"day_02": 999},
                "1234|vendor:vendor|size:": {"day_02": 999}}
    loader = AsyncMock(return_value=({}, snapshot))
    monkeypatch.setattr(planning, "load_or_build_planning_snapshot", loader)
    builder = RnpSkuBuilder()
    builder._svc = object()
    result = await builder._load_planning_qty("sheet", 123, Period(date(2026, 7, 2), date(2026, 7, 3)),
                                              vendor_code=" vendor ")
    assert result == {"2026-07-02": 2, "2026-07-03": 0}
    assert loader.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("start,end,months", [
    (date(2026, 12, 31), date(2027, 1, 1), [date(2026, 12, 1), date(2027, 1, 1)]),
    (date(2028, 2, 28), date(2028, 3, 1), [date(2028, 2, 1), date(2028, 3, 1)]),
])
async def test_sku_snapshot_loader_crosses_months_and_leap_day(monkeypatch, start, end, months):
    async def load(service, sid, month):
        return {}, {"123|vendor:vendor|size:": {f"day_{day:02d}": day for day in range(1, 32)}}

    loader = AsyncMock(side_effect=load)
    monkeypatch.setattr(planning, "load_or_build_planning_snapshot", loader)
    builder = RnpSkuBuilder()
    builder._svc = object()
    result = await builder._load_planning_qty("sheet", 123, Period(start, end), vendor_code="vendor")
    assert [call.args[2] for call in loader.await_args_list] == months
    assert len(result) == (end - start).days + 1
    assert all(start <= date.fromisoformat(key) <= end for key in result)
    assert result[start.isoformat()] == start.day and result[end.isoformat()] == end.day


@pytest.mark.asyncio
async def test_unknown_article_does_not_build_any_snapshots(monkeypatch):
    loader = AsyncMock()
    monkeypatch.setattr(planning, "load_or_build_planning_snapshot", loader)
    result = await RnpSkuBuilder()._load_planning_qty("sheet", 0, Period(date(2026, 7, 1), date(2026, 7, 2)),
                                                     vendor_code="vendor")
    assert result == {}
    loader.assert_not_awaited()


@pytest.mark.parametrize("qty", [0, 11, None])
def test_daily_sku_plan_preserves_zero_and_distinguishes_missing(qty):
    columns = [HeaderColumn("E", "01.07.2026", "среда", False, date(2026, 7, 1))]
    matrix = [[""] for _ in range(DATA_LAST_ROW - DATA_FIRST_ROW + 1)]
    RnpSkuBuilder()._fill_daily_column(matrix, 0, columns, RnpSkuDayMetrics(), [], planning_qty=qty)
    assert matrix[13 - DATA_FIRST_ROW][0] == ("" if qty is None else qty)
