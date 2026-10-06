from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.sheets.rnp_sku_builder import HeaderColumn, RnpSkuBuilder
from services.storage import rnp_sku_metrics as sku
from services.storage.finance_db import _normalize_row
from tests.test_cluster_compact_layout import CompactSheets, build, data_sources
from tests.test_cluster_value_batches import no_external_io
from services.sheets import rnp_cluster_builder as cluster
from services.sheets import rnp_cluster_legacy as legacy
from tests.test_cluster_value_batches import run_sync


def fee_row(vw, vat, fee, seller=0, buyer=0, reward=0):
    return {"sellerOperName": "Продажа" if seller else "Коррекция продаж",
            "docTypeName": "Продажа", "quantity": 1,
            "retailPriceWithDisc": seller, "retailAmount": buyer, "ppvzReward": reward,
            "vw": vw, "vwNds": vat, "acquiringFee": fee}


@pytest.mark.parametrize("sign", [-1, 1])
def test_finance_normalization_preserves_source_signs(sign):
    row = _normalize_row({"vw": str(sign * 10), "vwNds": str(sign * 2),
                          "acquiringFee": str(sign * 3)})
    assert (row["vw"], row["vw_nds"], row["acquiring_fee"]) == (sign * 10, sign * 2, sign * 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("entries,expected", [
    ([(-100, -20, 10)], (-120, 10)),
    ([(100, 20, 10)], (120, 10)),
    ([(-100, -20, -10)], (-120, -10)),
    ([(-100, -20, 10), (40, 8, -3)], (-72, 7)),
    ([(-1.004, 0, 0), (-1.004, 0, 0)], (-2.01, 0)),
    ([(0, 0, 0)], (0, 0)),
    ([], (0, 0)),
    ([(-93.95409836065573, -20.67, 19.28, 850, 482, 12.254)], (265.63, 19.28)),
])
async def test_sku_signed_metrics_and_builder(monkeypatch, entries, expected):
    start, end = date(2026, 7, 11), date(2026, 7, 12)
    for cls, method in [
        (sku.AdCampaignsDbService, "get_rows_for_nm"),
        (sku.AdCampaignsDbService, "get_successful_dates"),
        (sku.WarehousesDbService, "get_rows_for_nm"),
        (sku.FeedbacksDbService, "get_rows_for_nm"),
    ]:
        monkeypatch.setattr(cls, method, AsyncMock(return_value=[]))
    monkeypatch.setattr(sku.WarehousesDbService, "get_snapshot_dates", AsyncMock(return_value=set()))
    monkeypatch.setattr(sku, "_load_external_ads_by_day", AsyncMock(return_value={}))
    monkeypatch.setattr(sku, "_enrich_marketing_share", AsyncMock())
    monkeypatch.setattr(sku.FunnelDbService, "get_rows_upto_nm", AsyncMock(return_value=[
        SimpleNamespace(nm_id=1, date=day.isoformat(), order_count=2, order_sum=200,
                        spp_price=100, spp_discount=0, feedback_rating=0, cart_count=2,
                        open_count=10, buyout_count=2, buyout_sum=200)
        for day in (start, end)
    ]))
    monkeypatch.setattr(sku.FinanceDbService, "get_rows_for_nm", AsyncMock(return_value=[
        {"rrDate": day.isoformat(), **fee_row(*entry)}
        for day in (start, end) for entry in entries
    ]))
    metrics = await sku.RnpSkuMetricsService().build_metrics(
        "test", 1, "vendor", start, end, {start: 50, end: 50},
    )
    columns = [HeaderColumn("E", "11.07.2026", "суббота", False, start),
               HeaderColumn("F", "12.07.2026", "воскресенье", False, end),
               HeaderColumn("G", "11.07-12.07", "неделя", True, None)]
    matrix = [[""] * 3 for _ in range(121)]
    builder = RnpSkuBuilder()
    profit = round(100 - sum(expected), 2)
    for index, day in enumerate((start, end)):
        metric = metrics[day.isoformat()]
        assert (metric.wb_commission_rub, metric.acquiring_rub) == expected
        assert metric.profit_day_rub == pytest.approx(profit)
        builder._fill_daily_column(matrix, index, columns, metric, [])
        assert matrix[118 - 6][index] == expected[0]
        assert matrix[119 - 6][index] == expected[1]
        letter = columns[index].letter
        assert matrix[120 - 6][index] == f'=IFERROR({letter}118+{letter}119;"")'
    builder._fill_weekly_column(matrix, 2, columns, 0, metrics)
    for row in (118, 119, 120):
        assert matrix[row - 6][2] == f'=IFERROR(SUM(E{row}:F{row});"")'
    assert matrix[126 - 6][2] == pytest.approx(profit * 2)
    assert matrix[124 - 6][2] == pytest.approx(profit / 100)
    for row, total in [(118, expected[0] * 2), (119, expected[1] * 2)]:
        _, c, _ = builder._summary_celldata_for_row(row, "G", columns, matrix[row - 6])
        assert c["userEnteredValue"]["numberValue"] == total


@pytest.mark.parametrize("fast", [False, True])
def test_cluster_signed_commissions_full_and_cached_refresh(no_external_io, data_sources, monkeypatch, fast):
    start, end = date(2026, 7, 8), date(2026, 7, 12)
    amounts = [(-100, -20, 10), (40, 8, -3), (-.004, 0, -.004), (0, 0, 0)]

    async def finance(self, spreadsheet_id, nm_ids, date_from, date_to):
        return [{"rrDate": (start + timedelta(days=offset)).isoformat(), "nmId": nm,
                 **fee_row(vw, vat, fee)}
                for offset, (vw, vat, fee) in enumerate(amounts) for nm in nm_ids]

    monkeypatch.setattr(cluster.FinanceDbService, "get_rows_for_nms", finance)
    service = CompactSheets()
    for group, count, mode in [("A", 2, fast), ("B", 1, True)]:
        service.group = group
        build(no_external_io, service, fast=mode, start=start, end=end)
        for col, (vw, vat, fee) in enumerate(amounts, 5):
            commission, acquiring = round((vw + vat) * count, 2), round(fee * count, 2)
            assert service.cells[133, col] == commission
            assert service.cells[134, col] == acquiring
            assert service.cells[135, col] == pytest.approx(round(commission + acquiring, 2))
        for row in (133, 134, 135):
            assert service.cells[row, 9] == "-"  # No finance, distinct from an explicit zero.
            assert f"СУММ(E{row}:I{row})" in service.cells[row, 10]
            assert "SUM(FILTER(" in service.cells[row, 3]
        weekly = [sum(service.cells[row, col] for col in range(5, 9)) for row in (133, 134, 135)]
        assert weekly[2] == pytest.approx(weekly[0] + weekly[1])


@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("is_legacy", [False, True])
def test_real_sale_formula_used_in_both_cluster_layouts(no_external_io, data_sources, monkeypatch, fast, is_legacy):
    from tests.test_wb_commission import sale

    async def finance(self, spreadsheet_id, nm_ids, date_from, date_to):
        return [sale(nmId=nm, rrDate=date_from.isoformat()) for nm in nm_ids]

    monkeypatch.setattr(cluster.FinanceDbService, "get_rows_for_nms", finance)
    monkeypatch.setattr(legacy, "get_session", cluster.get_session)
    service = CompactSheets()
    target = legacy if is_legacy else cluster
    no_external_io.run(target.create_rnp_cluster_sheet(
        SimpleNamespace(_svc=service, _run_sync=run_sync), "test", 42,
        date(2026, 7, 8), date(2026, 7, 8), fast_values_only=fast, skip_formatting=True,
    ))
    service.apply_writes()
    first = 546 if is_legacy else 133
    assert service.cells[first, 5] == 531.26
    assert service.cells[first + 1, 5] == 38.56
    assert service.cells[first + 2, 5] == 569.82
