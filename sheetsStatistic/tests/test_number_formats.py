import ast
from pathlib import Path

import pytest

from services.sheets.number_formats import (
    COUNT, MONEY, CPC, DECIMAL, PERCENT, PERCENT_POINTS, TEXT,
    row_formats, metric_format_requests, column_format_requests,
)


def cluster_entries():
    """Execute only the literal layout declarations, never the builder or APIs."""
    source = Path("services/sheets/rnp_cluster_builder.py").read_text(encoding="utf-8")
    body = next(n for n in ast.parse(source).body
                if isinstance(n, ast.AsyncFunctionDef) and n.name == "create_rnp_cluster_sheet").body
    start = next(i for i, n in enumerate(body) if isinstance(n, ast.AnnAssign)
                 and isinstance(n.target, ast.Name) and n.target.id == "entries")
    end = next(i for i, n in enumerate(body) if isinstance(n, ast.Expr)
               and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)
               and n.value.func.id == "validate_label_layout")
    from services.sheets.cluster_label_layout import validate_label_layout
    ns = {"Any": object, "DATA_START_ROW": 6, "MAX_MEMBERS": 30,
          "validate_label_layout": validate_label_layout}
    exec(compile(ast.Module(body=body[start:end + 1], type_ignores=[]), "layout", "exec"), ns)
    return ns["entries"]


def test_cluster_layout_covers_only_metrics_and_all_details():
    entries = cluster_entries()
    formats = row_formats("РНП по склейке")
    assert set(formats) == {r for r, e in enumerate(entries, 6) if e["type"] == "metric"}
    percentages = {"conv_cart", "conv_order", "spp_pct", "drr_orders", "drr_buyouts",
                   "ad_ctr", "buyout_pct", "marketing_pct", "roi_day"}
    money = {"orders_rub", "artificial_rub", "organic_rub", "plan_rub",
             "avg_price_before", "avg_price_after", "ad_spend", "ad_bid", "cpo", "cps",
             "buyouts_rub", "capitalization", "frozen_money", "frozen_cost",
             "frozen_cost_stock", "frozen_cost_transit", "frozen_revenue",
             "frozen_revenue_stock", "frozen_revenue_transit", "frozen_profit",
             "frozen_profit_stock", "frozen_profit_transit", "external_marketing",
             "total_marketing", "should_spend", "marketing_diff", "cost_sum",
             "commission_avg", "commission_pct", "commission_rub", "logistics_to",
             "logistics_back", "logistics_total", "avg_profit_per_sale", "profit_day"}
    for row, entry in enumerate(entries, 6):
        if entry["type"] != "metric":
            continue
        key = entry["key"].split("__detail_")[0]
        expected = (PERCENT_POINTS if key in percentages else MONEY if key in money
                    else CPC if key == "ad_cpc" else DECIMAL if key == "avg_rating" else COUNT)
        assert formats[row] == expected, (row, key)


def at(requests, row, col):
    result = None
    for request in requests:
        cell = request.get("repeatCell", {})
        if cell.get("fields") != "userEnteredFormat.numberFormat":
            continue
        r = cell["range"]
        if (r["startRowIndex"] <= row - 1 < r["endRowIndex"]
                and r["startColumnIndex"] <= col - 1 < r["endColumnIndex"]):
            result = cell["cell"]["userEnteredFormat"]["numberFormat"]
    return result


def test_percentage_scales_and_cpc():
    assert row_formats("РНП по SKU")[18] == PERCENT
    assert row_formats("РНП по склейке")[228] == PERCENT_POINTS
    assert row_formats("РНП по кабинету")[12] == PERCENT_POINTS
    for title, row in [("РНП по SKU", 47), ("РНП по склейке", 245), ("РНП по кабинету", 24)]:
        assert row_formats(title)[row] == CPC


def test_count_averages_keep_fractional_precision():
    for title, row, col in [("РНП по SKU", 6, 4), ("РНП по склейке", 6, 4),
                            ("РНП по кабинету", 5, 5)]:
        requests = metric_format_requests(title, 1, 80)
        assert at(requests, row, col) == DECIMAL
        assert at(requests, row, 80) == COUNT


@pytest.mark.parametrize("title,last_col", [("РНП по SKU", 150), ("РНП по склейке", 100),
                                            ("РНП по кабинету", 66)])
def test_only_number_formats_and_dynamic_last_column(title, last_col):
    requests = metric_format_requests(title, 17, last_col)
    for req in requests:
        cell = req["repeatCell"]
        assert cell["fields"] == "userEnteredFormat.numberFormat"
        assert set(cell["cell"]) == {"userEnteredFormat"}
        assert set(cell["cell"]["userEnteredFormat"]) == {"numberFormat"}
    for row, fmt in row_formats(title).items():
        assert at(requests, row, last_col) == fmt
    assert at(requests, 2, last_col) is None


def test_columns_cover_tail_without_headers_or_checkboxes():
    products = column_format_requests("Мои товары", 1, 4000, 16)
    assert at(products, 4000, 2) == TEXT
    assert at(products, 4000, 6) == TEXT
    assert at(products, 4000, 15) == MONEY
    assert at(products, 3, 2) is None
    assert at(products, 4, 16) is None
    plan = column_format_requests("Планирование", 2, 1500, 53)
    for col, fmt in [(40, COUNT), (41, MONEY), (43, PERCENT), (44, MONEY),
                     (49, COUNT), (51, MONEY), (53, PERCENT)]:
        assert at(plan, 1500, col) == fmt
    assert at(plan, 2, 41) is None
    fact = column_format_requests("План/Факт", 3, 2000, 193)
    for row in [6, 72, 73, 2000]:
        for col in [8, 12, 16, 171, 172, 191, 192]:
            assert at(fact, row, col) == MONEY
    assert at(fact, 4, 21) is None
    assert at(fact, 5, 19) == COUNT
    assert at(fact, 5, 21) == MONEY


def test_plan_fact_builder_overrides_copied_formats_last():
    from scripts.build_plan_fact_sheet import _extended_day_format_requests
    requests = _extended_day_format_requests(2, row_count=1000)
    assert at(requests, 6, 8) == MONEY
    assert at(requests, 1000, 171) == MONEY
    last_copy = max(i for i, r in enumerate(requests) if "copyPaste" in r)
    assert all("repeatCell" in r for r in requests[last_copy + 1:])


def test_sku_percent_policy_matches_builder():
    from services.sheets.rnp_sku_builder import RnpSkuBuilder
    from services.sheets.number_formats import SKU_PERCENT
    assert SKU_PERCENT == RnpSkuBuilder.PERCENT_ROWS


def test_repair_verification_detects_wrong_format_and_preserves_values():
    from scripts.repair_metric_formats import verify, values, prepare
    from services.sheets.number_formats import repeat_number_format
    snapshot = {"sheets": [{"properties": {"sheetId": 1, "title": "test"},
                            "data": [{"rowData": [{"values": [{
                                "userEnteredValue": {"formulaValue": "=1/4"},
                                "userEnteredFormat": {"numberFormat": PERCENT},
                            }]}]}]}]}
    before = values(snapshot)
    request = repeat_number_format(1, 1, 1, 1, 1, PERCENT)
    assert verify(snapshot, [request]) == 1
    assert before == values(snapshot)
    with pytest.raises(ValueError, match="verification failed"):
        verify(snapshot, [repeat_number_format(1, 1, 1, 1, 1, PERCENT_POINTS)])
    with pytest.raises(ValueError, match="missing required"):
        prepare(snapshot)
