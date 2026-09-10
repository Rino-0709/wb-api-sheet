from pathlib import Path


PROJECT = Path(__file__).resolve().parent.parent


def _source(relative_path: str) -> str:
    return (PROJECT / relative_path).read_text(encoding="utf-8")


def test_rnp_sku_frozen_revenue_uses_price_before_spp() -> None:
    source = _source("services/sheets/rnp_sku_builder.py")
    metrics_source = _source("services/storage/rnp_sku_metrics.py")

    assert 'put_formula(103, f"=IFERROR({stock_total}*{col_letter}21;' in source
    assert 'put_formula(104, f"=IFERROR({col_letter}92*{col_letter}21;' in source
    assert '103: f"=IFERROR({stock_total_w}*{wk}21;' in source
    assert '104: f"=IFERROR({wk}92*{wk}21;' in source
    assert 'put_formula(103, f"=IFERROR({stock_total}*{col_letter}23;' not in source
    assert 'put_formula(104, f"=IFERROR({col_letter}92*{col_letter}23;' not in source
    assert "if m.latest_price_with_spp is not None:" in source
    assert "put(23, m.latest_price_with_spp)" in source
    assert "put_formula(23" not in source
    assert (
        "latest_price_no_spp = round(float(row.order_sum or 0.0) / float(row.order_count), 2)"
        in metrics_source
    )


def test_rnp_cluster_frozen_revenue_uses_price_before_spp() -> None:
    source = _source("services/sheets/rnp_cluster_builder.py")

    assert (
        "frozen_revenue_stock = round(member_stock_qty * avg_price_before_member, 2)"
        in source
    )
    assert (
        "frozen_revenue_transit = round(member_transit_qty * avg_price_before_member, 2)"
        in source
    )
    assert "member_stock_qty * avg_price_after_member" not in source
    assert "member_transit_qty * avg_price_after_member" not in source


def test_rnp_store_frozen_revenue_uses_funnel_average_order_price() -> None:
    source = _source("services/storage/rnp_store_metrics.py")

    assert "base_price = float(row.order_sum or 0.0) / float(row.order_count)" in source
    assert "row.spp_price / discount_factor" not in source
    assert "stock_capital_acc += quantity * price" in source
    assert "transit_capital_acc += quantity * price" in source


def test_rnp_roi_and_profit_use_actual_buyout_sum() -> None:
    cluster_source = _source("services/sheets/rnp_cluster_builder.py")
    sku_source = _source("services/storage/rnp_sku_metrics.py")

    assert cluster_source.count("revenue_after_spp = buyout_sum") == 2
    assert "revenue_after_spp = buyout_count * avg_price_after_member" not in cluster_source
    assert cluster_source.count("tax_rub = revenue_after_spp * tax_rate") == 2
    assert cluster_source.count("profit_day_num = (\n                        revenue_after_spp") == 1
    assert cluster_source.count("profit_day_num = (\n                    revenue_after_spp") == 1

    assert "day.revenue_after_spp_rub = round(float(day.buyout_sum or 0.0), 2)" in sku_source
    assert "float(day.latest_price_with_spp or 0.0) * float(day.buyout_count or 0)" not in sku_source
    assert "day.tax_rub = round(day.revenue_after_spp_rub * day.tax_rate, 2)" in sku_source
    assert "profit_before_roi = (\n                day.revenue_after_spp_rub" in sku_source
