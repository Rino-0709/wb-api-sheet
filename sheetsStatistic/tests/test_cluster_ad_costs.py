from services.sheets.cluster_ad_costs import advertising_unit_costs, average_cost
from services.sheets.cluster_ad_costs import advertising_totals
from services.sheets.cluster_ad_costs import advertising_drr


def test_common_drr_uses_total_revenue():
    assert advertising_drr(100 + 900, 1000 + 19000) == 5
    assert advertising_drr(1000, 5000) == 20


def test_drr_preserves_missing_zero_and_empty_revenue():
    assert advertising_drr("-", 100) == "-"
    assert advertising_drr(0, 0) == 0
    assert advertising_drr(10, 0) == "-"
    assert advertising_drr(10, "-") == "-"


def test_advertising_totals_and_ratios():
    result = advertising_totals([[100], [300]], [[10], [30]], [[1000], [1000]],
                                [[10], [30]], [[1], [2]], [[2], [3]])
    assert result == dict(ad_spend=400, ad_bid=20, ad_views=2000,
                         ad_clicks=40, ad_baskets=3, ad_orders=5, ad_ctr=2, ad_cpc=10)


def test_advertising_totals_missing_and_zero():
    assert all(v == "-" for v in advertising_totals(*([["-"]],) * 6).values())
    result = advertising_totals(*([[0]],) * 6)
    assert result["ad_spend"] == 0
    assert result["ad_ctr"] == result["ad_cpc"] == "-"


def test_costs_use_cluster_totals_and_buyout_percentage():
    assert advertising_unit_costs([[100], [500]], [[2], [4]], 50) == (100, 200)


def test_missing_and_zero_are_distinct():
    assert advertising_unit_costs([[0]], [[2]], 50) == (0, 0)
    assert advertising_unit_costs([["-"]], [[2]], 50) == ("-", "-")
    assert advertising_unit_costs([[100]], [[0]], 50) == ("-", "-")
    assert advertising_unit_costs([[100]], [[2]], "-") == (50, "-")


def test_weekly_and_period_averages_preserve_existing_rules():
    assert average_cost([0, 100, "-"]) == 50
    assert average_cost([0, 100, "-"], exclude_zero=True) == 100
    assert average_cost(["", "-"]) == "-"
