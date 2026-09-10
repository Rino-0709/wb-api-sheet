from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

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
    _, _, d_cell = builder._summary_celldata_for_row(
        r=18,
        last_col_letter="H",
        columns=_columns(),
        row_values=["=IFERROR(E16/E62;0)", "", "=WEEKLY()", "=IFERROR(H16/H62;0)"],
    )

    formula = d_cell["userEnteredValue"]["formulaValue"]
    assert "ISNUMBER(E18:H18)" in formula
    assert 'E$5:H$5<>"неделя"' in formula
    assert formula.endswith(";0)")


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
