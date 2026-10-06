"""Independent arithmetic and coordinate checks for the scoped production repair."""

import importlib.util
from pathlib import Path

import pytest


path = Path(__file__).resolve().parents[2] / "deployment/worker/repair_brandmart_rnp_summaries.py"
spec = importlib.util.spec_from_file_location("rnp_summary_repair", path)
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)


def test_summary_verifier_excludes_weekly_text_and_preserves_zero():
    cells = {(5, 5): "пятница", (5, 6): "суббота", (5, 7): "неделя", (5, 8): "воскресенье"}
    for row, data in {18: [.2, .4, 999, "-"], 44: [0, "-", 999, .2],
                      6: [1, 1, 999, 0], 9: [100, 300, 999, 0]}.items():
        cells.update({(row, col): value for col, value in enumerate(data, 5)})
    expected = repair.expected_sku_summaries(cells, 8)
    assert expected[18, 3] == expected[44, 3] == ""
    assert expected[18, 4] == pytest.approx(.3)
    assert expected[44, 4] == pytest.approx(.1)
    assert expected[21, 4] == 200
    assert expected[19, 4] == 0
    assert expected[112, 3] == expected[112, 4] == "-"


def test_weekly_repair_targets_only_week_columns_and_no_neighboring_totals():
    cells = {(5, 5): "суббота", (5, 6): "воскресенье", (5, 7): "неделя",
             (5, 8): "воскресенье", (5, 9): "неделя"}
    for row, data in {136: [10, "-", 999, -2, 999], 137: [2, 3, 999, 3, 999],
                      138: [12, 3, 999, 1, 999]}.items():
        cells.update({(row, col): value for col, value in enumerate(data, 5)})
    changes, expected = repair.weekly_logistics_changes(cells, 9)
    assert [item["range"] for item in changes] == ["'РНП по склейке'!G136:G138", "'РНП по склейке'!I136:I138"]
    assert "SUM(E136:F136)" in changes[0]["values"][0][0]
    assert "SUM(H136)" in changes[1]["values"][0][0]
    assert [expected[row, 7] for row in (136, 137, 138)] == [10, 5, 15]
    assert [expected[row, 9] for row in (136, 137, 138)] == [-2, 3, 1]


def test_verifier_rejects_text_errors_bool_and_wrong_sums():
    assert repair.verify_cells({}, {(18, 3): ""})
    for observed in ("-", "#VALUE!", True, 4):
        assert not repair.verify_cells({(1, 1): observed}, {(1, 1): 1})
    assert repair.verify_cells({(1, 1): 1 + 1e-10}, {(1, 1): 1})
