from services.sheets.cluster_ad_costs import advertising_unit_costs, average_cost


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
