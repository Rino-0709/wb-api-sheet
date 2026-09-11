from datetime import date, timedelta
from pathlib import Path

import pytest

from services.sheets.my_products_costs import _parse_cost, build_my_products_cost_lookup


def product(cost, active=True, nm_id=1, vendor="SKU"):
    row = [""] * 16
    row[7], row[12], row[14], row[15] = nm_id, vendor, cost, active
    return row


@pytest.mark.parametrize("raw, expected", [
    (0, 0.0), ("0", 0.0), ("0,00", 0.0), (" 1 234,50 ", 1234.5),
    ("", None), (None, None), (" ", None), (False, None), (True, None),
    (-1, None), ("-1", None), ("nan", None), (float("inf"), None),
])
def test_cost_parser_distinguishes_zero_from_missing(raw, expected):
    assert _parse_cost(raw) == expected


def test_current_average_applies_to_all_days_and_all_sizes():
    start = date(2026, 1, 1)
    end = start + timedelta(days=30)
    rows = [product(100), product(200, active=False), product(0), product("")]
    # Removed history must not influence the current O value.
    rows[0].extend([999, "2020-01-01", 888, "2027-01-01"])
    lookup = build_my_products_cost_lookup(rows, start, end)
    for offset in range(31):
        day = start + timedelta(days=offset)
        assert lookup.for_nm(1, day) == 100
        assert lookup.for_vendor(" sku ", day) == 100
        assert lookup.for_member(1, "SKU", day) == 100


def test_missing_zero_and_other_products_are_separate():
    day = date(2026, 1, 1)
    lookup = build_my_products_cost_lookup([
        product(0), product(""), product("", nm_id=2, vendor="Other"),
        product(200, nm_id=3, vendor="Third"),
    ], day, day)
    assert lookup.for_nm(1, day) == 0
    assert lookup.for_nm(2, day) is None
    assert lookup.for_nm(3, day) == 200
    assert lookup.for_vendor("Other", day) is None


def test_changing_or_clearing_current_cost_replaces_past_costs():
    day = date(2020, 1, 1)
    for value, expected in [(100, 100), (0, 0), ("", None)]:
        lookup = build_my_products_cost_lookup([product(value)], day, day)
        assert lookup.for_nm(1, day) == expected


def test_empty_period():
    day = date(2026, 1, 1)
    lookup = build_my_products_cost_lookup([product(100)], day, day - timedelta(days=1))
    assert lookup.by_nm_day == {}


def test_planning_formula_includes_zero_and_all_sizes():
    from scripts.build_planning_sheet import _my_products_average_cost_formula

    formula = _my_products_average_cost_formula(7)
    assert "'Мои товары'!$O$4:$O" in formula
    assert "'Мои товары'!$M$4:$M=$C7" in formula
    assert '$O$4:$O<>""' in formula
    assert "$P$" not in formula
    assert formula.endswith(';"")')


def test_no_runtime_cost_history_fallbacks():
    root = Path(__file__).resolve().parents[1]
    for directory in ("services", "api", "google_apps_script"):
        for path in (root / directory).rglob("*"):
            if path.suffix in (".py", ".gs"):
                text = path.read_text(encoding="utf-8-sig")
                assert "NmCostHistoryService" not in text, path
                assert "/save-cost-history" not in text, path
