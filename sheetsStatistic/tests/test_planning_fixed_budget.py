from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from scripts import build_planning_sheet as planning
from services.storage.rnp_sku_metrics import RnpSkuDayMetrics, _enrich_marketing_share


def product():
    return SimpleNamespace(nm_id=123, vendor_code="vendor", barcode="barcode", size="",
                           brand="brand", category="category", cluster="cluster",
                           advice_qty=31, avg_check=1000)


def manual():
    return {"123|barcode:barcode": {"internal_ads": 3100, "external_ads": 620,
                                   "drr_pct": 0.99}}


def test_creation_layout_and_formulas_use_fixed_budget():
    template = planning._load_template(planning.DEFAULT_TEMPLATE_JSON)
    values = planning._build_values(template, [product()], date(2026, 1, 1), 31,
                                    row_count=16, manual_settings={"drr_mode": "percent"},
                                    manual_by_variant=manual(),
                                    manual_expenses={"legacy expense": 1000})
    assert len(values[0]) == 53
    assert values[3][43] == ""
    assert values[6][43:45] == [3100, 620]
    assert values[6][46:53] == [
        '=ЕСЛИОШИБКА($AW7*$AP7;0)',
        '=ЕСЛИОШИБКА($I7*$AO7;0)',
        '=ЕСЛИОШИБКА(ОКРУГЛВНИЗ($I7*$AQ7;0);0)',
        '=ЕСЛИОШИБКА($AW7*$AO7;0)',
        '=ЕСЛИОШИБКА($AX7-$AU7-$AR7-$AS7;0)',
        '=ЕСЛИОШИБКА($AY7/$AX7;0)',
        '=ЕСЛИОШИБКА($AY7/$AU7;0)',
    ]
    assert values[4][39] == 31
    assert values[1][40:42] == [2026, "Январь"]
    assert "внутрен" in values[4][43].lower()
    assert "внешн" in values[4][44].lower()
    requests = planning._control_requests(1, date(2026, 1, 1))
    assert "BOOLEAN" not in str(requests)
    merges = [planning._shift_template_merged_range(r) for r in template["merged_ranges"]]
    assert "AR5:AR6" in merges
    for merged in merges:
        assert planning._parse_a1(merged.split(":")[1])[1] <= 53
    for request in planning._dimension_requests(1, template, row_count=16):
        dimension = request.get("updateDimensionProperties", {}).get("range", {})
        if dimension.get("dimension") == "COLUMNS":
            assert dimension["startIndex"] < dimension["endIndex"] <= 53
    for request in planning._number_format_requests(1, row_count=16):
        cell = request["repeatCell"]
        if cell["cell"]["userEnteredFormat"]["numberFormat"]["type"] == "PERCENT":
            assert not cell["range"]["startColumnIndex"] <= 43 < cell["range"]["endColumnIndex"]


@pytest.mark.asyncio
@pytest.mark.parametrize("structural", [False, True])
@pytest.mark.parametrize("with_products", [False, True])
@pytest.mark.parametrize("anchor,days,first", [
    (date(2026, 7, 1), 31, "ср"),
    (date(2026, 10, 1), 31, "чт"),
    (date(2027, 2, 1), 28, "пн"),
    (date(2028, 2, 1), 29, "вт"),
])
async def test_refresh_rewrites_calendar_like_creation(monkeypatch, structural, with_products, anchor, days, first):
    service = Mock()
    monkeypatch.setattr(planning, "_run_sync", AsyncMock())
    rows = [product()] if with_products else []
    await planning._write_data_only(service, "sheet", rows, anchor, days, {}, {}, {},
                                    row_count=16, structural_refresh=structural)
    data = service.spreadsheets().values().batchUpdate.call_args.kwargs["body"]["data"]
    headers = next(item["values"] for item in data if item["range"] == "'Планирование'!J5:AN6")
    assert headers[0] == list(range(1, days + 1)) + [""] * (31 - days)
    assert headers[1][0] == first
    assert headers[1][days:] == [""] * (31 - days)
    full = planning._build_values(planning._load_template(planning.DEFAULT_TEMPLATE_JSON),
                                  rows, anchor, days, row_count=16)
    assert headers == [full[4][9:40], full[5][9:40]]


@pytest.mark.asyncio
@pytest.mark.parametrize("structural", [False, True])
async def test_refresh_uses_shifted_ranges(monkeypatch, structural):
    service = Mock()
    monkeypatch.setattr(planning, "_run_sync", AsyncMock())
    await planning._write_data_only(service, "sheet", [product()], date(2026, 1, 1), 31,
                                    {"drr_mode": "percent"}, manual(), {}, row_count=16,
                                    structural_refresh=structural)
    payload = service.spreadsheets().values().batchUpdate.call_args.kwargs["body"]["data"]
    by_range = {item["range"].split("!")[1]: item["values"] for item in payload}
    assert by_range["AR7:AS7"] == [[3100, 620]]
    assert "AU7:BA7" in by_range
    if structural:
        assert len(by_range["B8:BA16"][0]) == 52
    for key in by_range:
        assert planning._parse_a1(key.split(":")[-1])[1] <= 53


def test_legacy_percent_does_not_enter_snapshot():
    settings, variants = planning._resolved_planning_snapshot(
        [product()], date(2026, 1, 1), 31,
        manual_settings={"drr_mode": "percent"}, manual_by_variant=manual())
    assert settings["drr_mode"] == "fixed"
    assert "drr_pct" not in variants["123|barcode:barcode"]
    assert variants["123|barcode:barcode"]["internal_ads"] == 3100


@pytest.mark.asyncio
@pytest.mark.parametrize("budget,expected", [(3100, 0.1), (0, 0.0)])
async def test_sku_uses_fixed_budget_even_with_legacy_percent(monkeypatch, budget, expected):
    from database import session as db
    barcode_result = Mock()
    barcode_result.scalar.return_value = "barcode"
    values_result = Mock()
    values_result.all.return_value = [
        ("planning_variant", "123|barcode:barcode", "internal_ads", str(budget)),
        ("planning_variant", "123|barcode:barcode", "drr_pct", "0.99"),
    ]
    session = SimpleNamespace(execute=AsyncMock(side_effect=[barcode_result, values_result]))

    @asynccontextmanager
    async def get_session():
        yield session

    monkeypatch.setattr(db, "get_session", get_session)
    day = RnpSkuDayMetrics(order_sum=1000)
    await _enrich_marketing_share({"2026-01-01": day}, spreadsheet_id="sheet", nm_id=123,
                                 date_from=date(2026, 1, 1), date_to=date(2026, 1, 1))
    assert day.marketing_share == expected
    assert session.execute.await_count == 2  # No separate percent-mode query.


def test_apps_script_columns_match_backend():
    script = (Path(__file__).parents[1] / "google_apps_script/manual_storage_sync.gs").read_text(encoding="utf-8")
    for name, col in [("INTERNAL_ADS", 44), ("EXTERNAL_ADS", 45)]:
        assert f"const PLANNING_{name}_COL = {col};" in script
    assert "syncPlanningDrrModeEdit_" not in script
    assert "PLANNING_DRR_PCT_COL" not in script
    assert "restorePlanningInternalAdsFormulas_" not in script
    assert "PLANNING_EXPENSE" not in script
    assert "syncPlanningExpenseEdit_" not in script
