from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

from services.sheets.rnp_sku_builder import (  # noqa: E402
    HeaderColumn,
    RnpSkuBuilder,
    _build_summary_values_from_builder_daily_matrix,
)


def _columns() -> list[HeaderColumn]:
    return [
        HeaderColumn(letter="E", label_date="01.05.2026", label_dow="пятница", is_weekly=False, day=date(2026, 5, 1)),
        HeaderColumn(letter="F", label_date="02.05.2026", label_dow="суббота", is_weekly=False, day=date(2026, 5, 2)),
        HeaderColumn(letter="G", label_date="01.05-02.05", label_dow="неделя", is_weekly=True, day=None),
        HeaderColumn(letter="H", label_date="03.05.2026", label_dow="воскресенье", is_weekly=False, day=date(2026, 5, 3)),
    ]


def test_summary_is_computed_from_raw_daily_values() -> None:
    summary = _build_summary_values_from_builder_daily_matrix(
        columns=_columns(),
        row_values=[1, 2, "=WEEKLY()", 3],
        row_number=6,
        blank_summary_rows=frozenset(),
        c_only_blank_rows=frozenset(),
    )

    assert summary == (6.0, 2.0)


def test_summary_falls_back_when_daily_formula_is_present() -> None:
    summary = _build_summary_values_from_builder_daily_matrix(
        columns=_columns(),
        row_values=[1, "=E6-F6", "=WEEKLY()", 3],
        row_number=6,
        blank_summary_rows=frozenset(),
        c_only_blank_rows=frozenset(),
    )

    assert summary is None


def test_special_rows_69_95_and_c_only_rows_keep_current_display_rules() -> None:
    columns = _columns()

    assert _build_summary_values_from_builder_daily_matrix(
        columns=columns,
        row_values=[0, 0, "", 0],
        row_number=69,
        blank_summary_rows=frozenset(),
        c_only_blank_rows=frozenset(),
    ) == (0.0, 0.0)

    assert _build_summary_values_from_builder_daily_matrix(
        columns=columns,
        row_values=[2, 4, "", 6],
        row_number=95,
        blank_summary_rows=frozenset(),
        c_only_blank_rows=frozenset(),
    ) == ("", 4.0)

    assert _build_summary_values_from_builder_daily_matrix(
        columns=columns,
        row_values=["", "", "", ""],
        row_number=114,
        blank_summary_rows=frozenset(),
        c_only_blank_rows=frozenset({114}),
    ) == ("", "-")


def test_conversion_summary_ignores_gaps_and_falls_back_to_zero() -> None:
    builder = RnpSkuBuilder()
    _, c_cell, d_cell = builder._summary_celldata_for_row(
        r=18,
        last_col_letter="H",
        columns=_columns(),
        row_values=["=IFERROR(E16/E62;0)", "", "=WEEKLY()", "=IFERROR(H16/H62;0)"],
    )

    formula = d_cell["userEnteredValue"]["formulaValue"]
    assert c_cell == {}
    assert "AVERAGE(FILTER(" in formula
    assert "SUMPRODUCT" not in formula
    assert "ISNUMBER(E18:H18)" in formula
    assert 'E$5:H$5<>"неделя"' in formula
    assert formula.endswith(";0)")


@pytest.mark.parametrize("row", [18, 19, 27, 28, 30, 44, 45, 46, 47, 48, 49, 57, 58, 59, 61, 65, 95])
def test_nonadditive_summaries_keep_total_blank_in_both_paths(row):
    builder = RnpSkuBuilder()
    _, c_raw, d_raw = builder._summary_celldata_for_row(row, "H", _columns(), [0, "-", 9999, .2])
    assert c_raw == {}
    assert d_raw == {"userEnteredValue": {"numberValue": .1}}
    _, c_formula, d_formula = builder._summary_celldata_for_row(row, "H", _columns(), ["=0", "-", 9999, .2])
    assert c_formula == {}
    formula = d_formula["userEnteredValue"]["formulaValue"]
    assert f'AVERAGE(FILTER(E{row}:H{row};E$5:H$5<>"неделя";ISNUMBER(E{row}:H{row})))' in formula
    assert "SUMPRODUCT" not in formula


@pytest.mark.parametrize("row,empty_total,empty_average", [(18, "", 0), (19, "", 0), (69, 0, 0), (95, "", 0), (44, "", "-"), (112, "-", "-")])
def test_empty_summary_policies_are_consistent(row, empty_total, empty_average):
    builder = RnpSkuBuilder()
    _, c, d = builder._summary_celldata_for_row(row, "H", _columns(), ["-", "", 9999, ""])
    assert c == builder._summary_scalar_cell(empty_total)
    assert d == builder._summary_scalar_cell(empty_average)
    _, c, d = builder._summary_celldata_for_row(row, "H", _columns(), ['="-"', "", 9999, ""])
    formula = d["userEnteredValue"]["formulaValue"]
    assert formula.endswith(';0)' if empty_average == 0 else ';"-")')
    if empty_total == "":
        assert c == {}


def test_additive_summary_filters_text_before_aggregation():
    builder = RnpSkuBuilder()
    _, c, d = builder._summary_celldata_for_row(112, "H", _columns(), ["=10", "-", 9999, 0])
    assert c["userEnteredValue"]["formulaValue"] == '=IFERROR(SUM(FILTER(E112:H112;E$5:H$5<>"неделя";ISNUMBER(E112:H112)));"-")'
    assert d["userEnteredValue"]["formulaValue"] == '=IFERROR(AVERAGE(FILTER(E112:H112;E$5:H$5<>"неделя";ISNUMBER(E112:H112)));"-")'


@pytest.mark.asyncio
@pytest.mark.parametrize("last_col", ["H", "DK"])
async def test_standalone_rewrite_and_matrix_share_the_same_summary_formulas(last_col):
    from tests.test_value_batches import written_cells

    builder = RnpSkuBuilder()
    writes = []

    def batch_update(**kwargs):
        writes.extend(kwargs["body"]["data"])
        return SimpleNamespace(execute=lambda: {})

    values = SimpleNamespace(batchUpdate=batch_update,
                             batchClear=lambda **kwargs: SimpleNamespace(execute=lambda: {}))
    builder._svc = SimpleNamespace(spreadsheets=lambda: SimpleNamespace(values=lambda: values))

    async def run_sync(callback):
        return callback()

    builder._run_sync = run_sync
    await builder._rewrite_summary_formulas("test", last_col)
    cells = {(row, col): value for _, row, col, value in written_cells(writes)}
    for row in range(6, 127):
        matrix_cells = builder._summary_celldata_for_row(row, last_col, _columns(), ['="-"', "", 9999, ""])
        for col, cell in enumerate(matrix_cells, 2):
            assert cells[row, col] == cell.get("userEnteredValue", {}).get("formulaValue", "")


def test_row_21_summary_uses_total_order_sum_divided_by_total_order_count() -> None:
    builder = RnpSkuBuilder()
    _, c_cell, d_cell = builder._summary_celldata_for_row(
        r=21,
        last_col_letter="H",
        columns=_columns(),
        row_values=[100.0, 200.0, "=WEEKLY()", 300.0],
    )

    assert c_cell == {}
    formula = d_cell["userEnteredValue"]["formulaValue"]
    assert "E9:H9" in formula
    assert "E6:H6" in formula
    assert 'E$5:H$5<>"неделя"' in formula
    assert "SUM(FILTER(E9:H9" in formula
    assert "SUM(FILTER(E6:H6" in formula
    assert "SUMPRODUCT" not in formula


def test_row_21_weekly_value_uses_week_order_sum_divided_by_week_order_count() -> None:
    builder = RnpSkuBuilder()
    columns = _columns()
    matrix = [["" for _ in columns] for _ in range(121)]

    builder._fill_weekly_column(
        matrix=matrix,
        col_idx=2,
        columns=columns,
        week_start_idx=0,
        metrics_by_day={},
    )

    assert matrix[21 - 6][2] == '=IFERROR(SUM(E9:F9)/SUM(E6:F6);"-")'
