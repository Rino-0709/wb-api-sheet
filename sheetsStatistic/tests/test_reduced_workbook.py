from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from api.endpoints.sheets import router
from services.storage import rnp_sku_metrics as metrics_module


def test_removed_sheet_refresh_routes_are_not_exposed():
    paths = {route.path for route in router.routes}
    assert "/api/v1/sheets/save-cost-history" not in paths
    for suffix in ("dds", "abc-analysis", "heatmap", "supply-plan", "warehouse-accounting"):
        assert f"/api/v1/sheets/refresh-{suffix}" not in paths
    for suffix in ("rnp-store", "rnp-sku", "rnp-cluster", "planning", "plan-fact"):
        assert f"/api/v1/sheets/refresh-{suffix}" in paths


@pytest.mark.asyncio
@pytest.mark.parametrize("cost, profit, roi", [(200, 500, 1.25), (0, 900, None), (None, 900, None)])
async def test_sku_profit_needs_no_operations_data(monkeypatch, cost, profit, roi):
    day = date(2026, 6, 1)
    row = SimpleNamespace(
        nm_id=1, date=day.isoformat(), order_count=2, order_sum=1000,
        spp_price=500, spp_discount=0, feedback_rating=0, cart_count=2,
        open_count=10, buyout_count=2, buyout_sum=1000,
    )
    monkeypatch.setattr(metrics_module.FunnelDbService, "get_rows_upto_nm", AsyncMock(return_value=[row]))
    for cls, method in (
        (metrics_module.AdCampaignsDbService, "get_rows_for_nm"),
        (metrics_module.AdCampaignsDbService, "get_successful_dates"),
        (metrics_module.WarehousesDbService, "get_rows_for_nm"),
        (metrics_module.FinanceDbService, "get_rows_for_nm"),
        (metrics_module.FeedbacksDbService, "get_rows_for_nm"),
    ):
        monkeypatch.setattr(cls, method, AsyncMock(return_value=[]))
    monkeypatch.setattr(metrics_module.WarehousesDbService, "get_snapshot_dates", AsyncMock(return_value=set()))
    monkeypatch.setattr(metrics_module, "_load_external_ads_by_day", AsyncMock(return_value={day.isoformat(): 100}))
    monkeypatch.setattr(metrics_module, "_enrich_marketing_share", AsyncMock())
    session = Mock(side_effect=AssertionError("Unexpected manual-input query"))
    monkeypatch.setattr(metrics_module, "get_session", session)

    result = await metrics_module.RnpSkuMetricsService().build_metrics(
        "sheet", 1, "SKU", day, day, unit_cost_by_day={} if cost is None else {day: cost},
    )

    metric = result[day.isoformat()]
    assert metric.cost_on_day == cost
    assert metric.profit_day_rub == profit
    assert metric.avg_profit_per_sale_rub == profit / 2
    assert metric.roi_pct == roi
    session.assert_not_called()
