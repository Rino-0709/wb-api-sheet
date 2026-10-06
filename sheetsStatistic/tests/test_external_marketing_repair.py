"""Independent expected totals used by the scoped live-sheet verification."""

from datetime import date
import importlib.util
from pathlib import Path

import pytest


path = Path(__file__).resolve().parents[2] / "deployment/worker/repair_brandmart_external_marketing.py"
spec = importlib.util.spec_from_file_location("external_marketing_repair", path)
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)


def placement(target, budget=44444):
    return ["", 46297, 46299, "", False, False, budget, target]


def test_live_expected_total_counts_placement_once_for_duplicate_targets():
    total = sum(
        repair.daily_budget([placement("sku_1")], ["1", "sku_1", "SKU_1"], date(2026, 10, day))
        for day in range(1, 6)
    )
    assert total == pytest.approx(44444)


def test_live_expected_total_never_matches_substrings_or_empty_target():
    assert repair.daily_budget([placement("sku_1"), placement("")], ["1", ""], date(2026, 10, 2)) == 0


def test_live_expected_total_accepts_exact_group_and_normalized_spaces():
    rows = [placement(" group\u00a01 ", 30), placement("sku", 60)]
    assert repair.daily_budget(rows, ["GROUP 1", "sku"], date(2026, 10, 2)) == 30


def test_live_expected_total_ignores_invalid_window_and_nonpositive_budget():
    reversed_dates = placement("sku")
    reversed_dates[1], reversed_dates[2] = reversed_dates[2], reversed_dates[1]
    rows = [reversed_dates, placement("sku", 0), placement("sku", -30), []]
    assert repair.daily_budget(rows, ["sku"], date(2026, 10, 3)) == 0


def test_google_dates_and_column_letters():
    assert repair.as_date(46297) == repair.as_date("02.10.2026") == date(2026, 10, 2)
    assert repair.col_letter(107) == "DC"
    assert repair.col_letter(115) == "DK"
