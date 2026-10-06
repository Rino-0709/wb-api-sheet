from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services import backfill_coordinator as coordinator
from services.storage.funnel_sync import enrich_funnel_rows_with_spp
from services.storage import rnp_cluster_metrics as cluster
from services.wildberries import order_events
from services.wildberries.client import WBRetryLaterError
from services.wildberries.schemas import FunnelRow, OrderEventRow
from services.wildberries.spp import SppService

DAY = date(2026, 10, 5)


def test_missing_spp_never_clears_known_price_and_zero_discount_is_valid():
    row = FunnelRow(nm_id=1, date=DAY.isoformat(), order_count=2, order_sum=200,
                    spp_price=80, spp_discount=20)
    enrich_funnel_rows_with_spp([row], {})
    assert (row.spp_price, row.spp_discount) == (80, 20)
    enrich_funnel_rows_with_spp([row], {(1, row.date): (0, 0)})
    assert (row.spp_price, row.spp_discount) == (80, 20)
    enrich_funnel_rows_with_spp([row], {(1, row.date): (0, 100)})
    assert (row.spp_price, row.spp_discount) == (100, 0)


def test_spp_never_uses_seller_price_as_buyer_price():
    items = [{"date": DAY.isoformat(), "nmId": 1, "finishedPrice": 80, "spp": 20},
             {"date": DAY.isoformat(), "nmId": 1, "priceWithDisc": 100, "finishedPrice": 0},
             {"date": DAY.isoformat(), "nmId": 1, "finishedPrice": 999, "isCancel": True}]
    assert SppService._parse_period(items, DAY, DAY) == {(1, DAY.isoformat()): (20, 80)}


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [None, {}, [None], [{"srid": "a", "date": "2026-10-05", "lastChangeDate": "2026-10-05T00:00:00"}]])
async def test_bad_or_stalled_orders_page_is_not_completion(monkeypatch, response):
    class Client:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, *args, **kwargs): return response
    monkeypatch.setattr(order_events, "WBClient", Client)
    with pytest.raises(ValueError):
        await order_events.OrderEventsService("test").fetch_range_page(
            cursor="2026-10-05T00:00:00", date_from=DAY, date_to=DAY)


@pytest.mark.asyncio
async def test_spp_direct_helper_drains_pages_and_deduplicates(monkeypatch):
    first = OrderEventRow(srid="one", nm_id=1, order_datetime=DAY.isoformat(), spp=20, finished_price=80)
    second = OrderEventRow(srid="two", nm_id=1, order_datetime=DAY.isoformat(), spp=0, finished_price=100)
    pages = AsyncMock(side_effect=[([first], "2026-10-05T01:00:00", 1),
                                  ([first, second], "2026-10-05T02:00:00", 2), ([], None, 0)])
    monkeypatch.setattr(order_events.OrderEventsService, "fetch_range_page", pages)
    assert await SppService("test").fetch(DAY, DAY) == {(1, DAY.isoformat()): (10, 90)}
    assert pages.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("limited", [False, True])
async def test_orders_resume_cursor_and_require_empty_page(monkeypatch, limited):
    cursor = "2026-10-05T12:34:56.123456"
    progress = SimpleNamespace(cursor_text=cursor, checkpoint_json={"orders_mode": coordinator._ORDERS_SPP_MODE})
    monkeypatch.setattr(coordinator.settings, "reduced_service_mode", True)
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    monkeypatch.setattr(coordinator, "_stream_spec_for", lambda *args: SimpleNamespace(interval_seconds=60))
    sync = AsyncMock(return_value={"response_rows": 0, "rows_written": 0, "next_cursor": None})
    if limited:
        sync.side_effect = WBRetryLaterError(method="GET", path="orders", status=429,
                                            retry_after_seconds=120, url="test")
    monkeypatch.setattr(coordinator, "sync_order_events_page_to_db", sync)
    success, retry, enrich = AsyncMock(), AsyncMock(), AsyncMock(return_value=2)
    monkeypatch.setattr(coordinator, "_mark_success", success)
    monkeypatch.setattr(coordinator, "_mark_retry", retry)
    monkeypatch.setattr(coordinator.FunnelDbService, "refresh_spp_from_orders", enrich)
    await coordinator._process_orders_raw(1, coordinator.STREAM_ORDERS_RAW, "sheet", "test", DAY, DAY)
    assert sync.await_args.kwargs["cursor"] == cursor
    if limited:
        assert retry.await_args.kwargs["cursor_text"] == cursor
        success.assert_not_awaited()
        enrich.assert_not_awaited()
    else:
        enrich.assert_awaited_once_with("sheet")
        assert success.await_args.kwargs["done"] is True
        assert success.await_args.kwargs["cursor_text"] == cursor


def test_nightly_orders_upgrade_once_then_overlap_changes():
    assert coordinator._orders_refresh_start({}, DAY) == date(2026, 7, 8)
    state = {"orders_mode": coordinator._ORDERS_SPP_MODE, "target_date_to": "2026-10-04"}
    assert coordinator._orders_refresh_start(state, DAY) == date(2026, 10, 3)


@pytest.mark.asyncio
async def test_cluster_missing_spp_does_not_hide_price_or_dilute_other_product(monkeypatch):
    rows = [FunnelRow(nm_id=1, date=DAY.isoformat(), order_count=1, order_sum=100,
                      spp_price=80, spp_discount=20),
            FunnelRow(nm_id=2, date=DAY.isoformat(), order_count=9, order_sum=1800)]
    monkeypatch.setattr(cluster.FunnelDbService, "get_rows_upto_nms", AsyncMock(return_value=rows))
    for service, method in [(cluster.AdCampaignsDbService, "get_rows_for_nms"),
                            (cluster.AdCampaignsDbService, "get_successful_dates"),
                            (cluster.WarehousesDbService, "get_rows_for_nms"),
                            (cluster.FeedbacksDbService, "get_rows_for_nms")]:
        monkeypatch.setattr(service, method, AsyncMock(return_value=[]))
    result = (await cluster.RnpClusterMetricsService().build_metrics("sheet", [1, 2], DAY, DAY))[DAY.isoformat()]
    assert result.avg_price_before == 190
    assert result.avg_price_after == 80
    assert result.spp_pct == 20
    assert result.members[2].avg_price_before == 200
    assert result.members[2].avg_price_after is None
