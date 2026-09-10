"""Tests for `scripts/build_dds_sheet.py`.

The builder has two surfaces:

* DB layer (`_compute_month_revenue` and helpers) — selects from
  ``finance_detailed_daily`` / ``supplier_sale_raw`` and combines them.
* Sheets layer (`rebuild_year`, `nightly_refresh`) — calls Google Sheets
  through a service object, and reads the year selector from B1.

We mock both layers so this file does not need a live Postgres or live
Sheets credential. Hybrid-source semantics, year-mismatch behavior, the
12-cell column mapping, and rounding all get exercised here.
"""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from scripts import build_dds_sheet
from scripts.build_dds_sheet import (
    ALLOWED_YEARS,
    COLUMN_TO_INDEX,
    MONTH_COLUMN_BY_INDEX,
    REVENUE_ROW,
    TITLE,
    nightly_refresh,
    rebuild_year,
)


SID = "TEST_SHEET_ID"


# ─── helpers ────────────────────────────────────────────────────────────────


class FakeSheetsService:
    """A minimal stand-in for the googleapiclient sheets service.

    Records every batchUpdate body and remembers the value reported for
    B1 so the builder can read the year selector.
    """

    def __init__(self, b1_year=None):
        self.b1_year = b1_year
        self.batch_calls: list[dict] = []
        self.get_calls: list[str] = []

    def spreadsheets(self):
        return self

    # values()
    def values(self):
        return self

    def get(self, *, spreadsheetId, range, valueRenderOption=None):
        self.get_calls.append(range)
        b1 = self.b1_year
        body = {"values": [[str(b1)]]} if b1 is not None else {"values": []}

        return SimpleNamespace(execute=lambda: body)

    def batchUpdate(self, *, spreadsheetId, body):
        self.batch_calls.append(body)
        return SimpleNamespace(execute=lambda: {"replies": []})


def _patch_db(finance_days_by_month, finance_sums, sales_sums):
    """Patch the three DB helpers used by the builder.

    * ``finance_days_by_month``: maps (year, month) -> set of dates that
      have at least one row in finance_detailed_daily.
    * ``finance_sums``: maps frozenset(days) -> float to return for
      _finance_for_pay_sum(spreadsheet_id, days).
    * ``sales_sums``: maps frozenset(days) -> float to return for
      _sales_for_pay_sum(spreadsheet_id, days).
    """

    async def fake_finance_days(spreadsheet_id, year, month):
        return set(finance_days_by_month.get((year, month), set()))

    async def fake_finance_sum(spreadsheet_id, days):
        key = frozenset(days)
        return float(finance_sums.get(key, 0.0))

    async def fake_sales_sum(spreadsheet_id, days):
        key = frozenset(days)
        return float(sales_sums.get(key, 0.0))

    return (
        patch.object(build_dds_sheet, "_finance_days_in_month", fake_finance_days),
        patch.object(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum),
        patch.object(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum),
    )


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def _disable_formula_extension(request, monkeypatch):
    """Most tests don't care about the formula-extension pass and the
    FakeSheetsService isn't built to satisfy its FORMULA-render reads.
    Replace it with a no-op for every test that doesn't explicitly
    exercise the extender (those have ``extend`` in the test name).
    """
    if "extend" in request.node.name:
        return  # the test wants the real extender

    async def _noop(*_args, **_kwargs):
        return 0

    monkeypatch.setattr(build_dds_sheet, "_extend_formulas_for_year", _noop)


# ─── basic invariants ───────────────────────────────────────────────────────


def test_month_column_mapping_is_complete_and_distinct():
    assert set(MONTH_COLUMN_BY_INDEX.keys()) == set(range(1, 13))
    cols = list(MONTH_COLUMN_BY_INDEX.values())
    assert len(set(cols)) == 12
    # No quarter columns (F, J, N, R) and no year column (B) in the map.
    forbidden = {"B", "F", "J", "N", "R"}
    assert forbidden.isdisjoint(cols)
    # Stays in A:R window of the sheet.
    assert all(c in {"C", "D", "E", "G", "H", "I", "K", "L", "M", "O", "P", "Q"} for c in cols)


def test_revenue_row_is_5():
    assert REVENUE_ROW == 5


def test_allowed_years_contains_dropdown_set():
    assert ALLOWED_YEARS == {2026, 2027, 2028}


# ─── hybrid source: pure-finance month ──────────────────────────────────────


def test_compute_month_revenue_pure_finance(monkeypatch):
    """Every day of the month is covered by finance — sales must not be
    consulted, finance value is what we get back.
    """
    year, month = 2026, 4  # April: 30 days
    all_days = [date(year, month, d) for d in range(1, 31)]

    async def fake_finance_days(_sid, _y, _m):
        return set(all_days)

    async def fake_finance_sum(_sid, days):
        # Sanity: we should be asked exactly for those 30 days.
        assert frozenset(days) == frozenset(all_days)
        return 1_000_000.0

    async def fake_sales_sum(_sid, days):
        # Should never be called with any day in this scenario.
        assert days == [], "sales fallback called for days finance covered"
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    result = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert result == pytest.approx(1_000_000.0)


# ─── hybrid source: pure-sales month ────────────────────────────────────────


def test_compute_month_revenue_pure_sales(monkeypatch):
    """No finance day is present — fall back to supplier_sale_raw entirely.

    Confirms returns (negative for_pay) flow through unchanged: we hand
    a pre-netted figure to the test.
    """
    year, month = 2026, 5  # May: 31 days
    all_days = [date(year, month, d) for d in range(1, 32)]

    async def fake_finance_days(_sid, _y, _m):
        return set()

    async def fake_finance_sum(_sid, days):
        assert days == []
        return 0.0

    async def fake_sales_sum(_sid, days):
        assert frozenset(days) == frozenset(all_days)
        # Net of sales (+S rows) minus returns (-R rows): 800k.
        return 800_000.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    result = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert result == pytest.approx(800_000.0)


# ─── hybrid source: mixed month ─────────────────────────────────────────────


def test_compute_month_revenue_hybrid_split(monkeypatch):
    """First 5 days covered by finance, remaining 25 by raw sales — sum
    must be the addition of the two sources without overlap.
    """
    year, month = 2026, 4  # April, 30 days
    finance_days = {date(year, month, d) for d in range(1, 6)}
    sales_days = {date(year, month, d) for d in range(6, 31)}

    async def fake_finance_days(_sid, _y, _m):
        return set(finance_days)

    async def fake_finance_sum(_sid, days):
        assert frozenset(days) == frozenset(finance_days)
        return 100_000.0

    async def fake_sales_sum(_sid, days):
        assert frozenset(days) == sales_days, (
            f"sales fallback should only be called for the sales-only days, "
            f"got {set(days) ^ sales_days} extra/missing"
        )
        return 200_000.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    result = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert result == pytest.approx(300_000.0)


# ─── hybrid source: empty month ─────────────────────────────────────────────


def test_compute_month_revenue_empty_month(monkeypatch):
    year, month = 2027, 1

    async def fake_finance_days(_sid, _y, _m):
        return set()

    async def fake_finance_sum(_sid, days):
        return 0.0

    async def fake_sales_sum(_sid, days):
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    result = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert result == 0.0


# ─── leap year handling ─────────────────────────────────────────────────────


def test_compute_month_revenue_february_leap(monkeypatch):
    """2028 February has 29 days — code must enumerate all 29."""
    year, month = 2028, 2
    captured_finance_days = []

    async def fake_finance_days(_sid, _y, _m):
        return set()

    async def fake_finance_sum(_sid, days):
        return 0.0

    async def fake_sales_sum(_sid, days):
        captured_finance_days.extend(days)
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert len(captured_finance_days) == 29
    assert captured_finance_days[-1] == date(2028, 2, 29)


def test_compute_month_revenue_february_non_leap(monkeypatch):
    """2026 February has 28 days, 2027 too. 2028 is the only leap year
    in our dropdown set.
    """
    year, month = 2026, 2
    captured = []

    async def fake_finance_days(_sid, _y, _m):
        return set()

    async def fake_finance_sum(_sid, days):
        return 0.0

    async def fake_sales_sum(_sid, days):
        captured.extend(days)
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_finance_days_in_month", fake_finance_days)
    monkeypatch.setattr(build_dds_sheet, "_finance_for_pay_sum", fake_finance_sum)
    monkeypatch.setattr(build_dds_sheet, "_sales_for_pay_sum", fake_sales_sum)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._compute_month_revenue(SID, year, month)
    )
    assert len(captured) == 28
    assert captured[-1] == date(2026, 2, 28)


# ─── rebuild_year writes 12 cells in the right A1 addresses ─────────────────


def test_rebuild_year_writes_all_12_cells(monkeypatch):
    """rebuild_year must call batchUpdate once with exactly 12 cell
    updates whose ranges are 'ДДС'!<col><5> for col ∈ MONTH_COLUMN_BY_INDEX.
    """
    svc = FakeSheetsService(b1_year=2026)

    async def fake_compute(_sid, year, month):
        # Encode the month into the value so we can read it back.
        return float(month) * 1000.0

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    written = asyncio.get_event_loop().run_until_complete(
        rebuild_year(SID, year=2026, service=svc)
    )

    assert len(svc.batch_calls) == 1
    body = svc.batch_calls[0]
    assert body["valueInputOption"] == "USER_ENTERED"
    data = body["data"]
    assert len(data) == 12

    # Build the expected (range, value) set.
    expected = {
        f"'{TITLE}'!{MONTH_COLUMN_BY_INDEX[m]}{REVENUE_ROW}": float(m) * 1000.0
        for m in range(1, 13)
    }
    for entry in data:
        assert entry["range"] in expected
        assert entry["values"][0][0] == expected[entry["range"]]

    # And the helper return is consistent.
    assert {col for col in written} == set(MONTH_COLUMN_BY_INDEX.values())


def test_rebuild_year_reads_year_from_b1_when_omitted(monkeypatch):
    svc = FakeSheetsService(b1_year=2027)

    captured_years: list[int] = []

    async def fake_compute(_sid, year, _month):
        captured_years.append(year)
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    asyncio.get_event_loop().run_until_complete(rebuild_year(SID, service=svc))

    # Every month invocation got year=2027 from B1.
    assert set(captured_years) == {2027}
    assert len(captured_years) == 12


def test_rebuild_year_raises_when_b1_empty():
    svc = FakeSheetsService(b1_year=None)

    with pytest.raises(ValueError):
        asyncio.get_event_loop().run_until_complete(rebuild_year(SID, service=svc))


def test_rebuild_year_uses_explicit_year_over_b1(monkeypatch):
    """When the caller passes year=2026 but B1 says 2028, the explicit
    arg must win.
    """
    svc = FakeSheetsService(b1_year=2028)

    seen_years: list[int] = []

    async def fake_compute(_sid, year, _month):
        seen_years.append(year)
        return 0.0

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    asyncio.get_event_loop().run_until_complete(
        rebuild_year(SID, year=2026, service=svc)
    )
    assert set(seen_years) == {2026}


# ─── nightly_refresh: month picking & year-mismatch skip ────────────────────


def test_nightly_refresh_writes_only_target_month(monkeypatch):
    svc = FakeSheetsService(b1_year=2026)

    async def fake_compute(_sid, _year, month):
        return float(month) * 100.0

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    result = asyncio.get_event_loop().run_until_complete(
        nightly_refresh(SID, target_date=date(2026, 5, 15), service=svc)
    )

    assert result == {"H": 500.0}
    assert len(svc.batch_calls) == 1
    data = svc.batch_calls[0]["data"]
    assert len(data) == 1
    assert data[0]["range"] == f"'{TITLE}'!H{REVENUE_ROW}"


def test_nightly_refresh_skips_when_year_mismatch(monkeypatch):
    svc = FakeSheetsService(b1_year=2026)

    monkeypatch.setattr(
        build_dds_sheet,
        "_compute_month_revenue",
        lambda *_a, **_k: pytest.fail("compute called despite year mismatch"),
    )

    result = asyncio.get_event_loop().run_until_complete(
        nightly_refresh(SID, target_date=date(2027, 6, 1), service=svc)
    )

    assert result is None
    assert svc.batch_calls == []  # no write attempted


def test_nightly_refresh_skips_when_b1_empty(monkeypatch):
    svc = FakeSheetsService(b1_year=None)

    monkeypatch.setattr(
        build_dds_sheet,
        "_compute_month_revenue",
        lambda *_a, **_k: pytest.fail("compute called despite empty B1"),
    )

    result = asyncio.get_event_loop().run_until_complete(
        nightly_refresh(SID, target_date=date(2026, 5, 15), service=svc)
    )

    assert result is None
    assert svc.batch_calls == []


def test_nightly_refresh_each_month_maps_to_correct_column(monkeypatch):
    """Looped check: target_date in any of the 12 months writes to the
    right column from MONTH_COLUMN_BY_INDEX.
    """

    async def fake_compute(_sid, _year, month):
        return float(month)

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    for month in range(1, 13):
        svc = FakeSheetsService(b1_year=2026)
        result = asyncio.get_event_loop().run_until_complete(
            nightly_refresh(SID, target_date=date(2026, month, 1), service=svc)
        )
        col = MONTH_COLUMN_BY_INDEX[month]
        assert result == {col: float(month)}
        data = svc.batch_calls[0]["data"]
        assert data[0]["range"] == f"'{TITLE}'!{col}{REVENUE_ROW}"


# ─── B1 parsing edge cases ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("b1_value", "expected"),
    [
        ("2026", 2026),
        ("  2027 ", 2027),
        ("2028.0", 2028),
        ("", None),
        ("not-a-year", None),
    ],
)
def test_read_year_from_sheet(b1_value, expected):
    if b1_value == "":
        svc = FakeSheetsService(b1_year=None)  # truly empty cell
    else:
        svc = FakeSheetsService(b1_year=b1_value)

    out = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._read_year_from_sheet(svc, SID)
    )
    assert out == expected


# ─── round-or-zero ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1234.567, 1234.57),
        (0, 0.0),
        (None, 0.0),
        (-50.5, -50.5),
        (-1234.567, -1234.57),  # returns flowing as negative
        (1.005, 1.0),  # IEEE-754: round-half-to-even
    ],
)
def test_round_or_zero(value, expected):
    assert build_dds_sheet._round_or_zero(value) == pytest.approx(expected)


# ─── idempotency ────────────────────────────────────────────────────────────


def test_rebuild_year_is_idempotent(monkeypatch):
    """Calling rebuild_year twice with the same DB state must produce
    the same set of writes (same body up to ordering).
    """
    svc = FakeSheetsService(b1_year=2026)

    async def fake_compute(_sid, _year, month):
        return float(month) * 7.0

    monkeypatch.setattr(build_dds_sheet, "_compute_month_revenue", fake_compute)

    asyncio.get_event_loop().run_until_complete(rebuild_year(SID, year=2026, service=svc))
    first = sorted(
        (entry["range"], entry["values"][0][0]) for entry in svc.batch_calls[0]["data"]
    )
    asyncio.get_event_loop().run_until_complete(rebuild_year(SID, year=2026, service=svc))
    second = sorted(
        (entry["range"], entry["values"][0][0]) for entry in svc.batch_calls[1]["data"]
    )
    assert first == second


# ─── _months_available ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("year", "today", "expected"),
    [
        # Past year — every month available.
        (2026, date(2027, 3, 15), set(range(1, 13))),
        (2025, date(2026, 1, 1), set(range(1, 13))),
        # Future year — nothing available.
        (2027, date(2026, 5, 15), set()),
        (2028, date(2026, 12, 31), set()),
        # Current year — only months that have already started.
        (2026, date(2026, 5, 16), {1, 2, 3, 4, 5}),
        (2026, date(2026, 1, 1), {1}),
        (2026, date(2026, 12, 31), set(range(1, 13))),
        (2026, date(2026, 6, 1), {1, 2, 3, 4, 5, 6}),
    ],
)
def test_months_available(year, today, expected):
    assert build_dds_sheet._months_available(year, today) == expected


# ─── _shift_formula ────────────────────────────────────────────────────────


def test_shift_formula_simple_sum():
    """=SUM(C8:E8) is the F-column total for Q1; cloning to N (Q3)
    must produce =SUM(K8:M8).
    """
    src = "=SUM(C8:E8)"
    out = build_dds_sheet._shift_formula(src, 0, 2, target_month=7)
    assert out == "=SUM(K8:M8)"


def test_shift_formula_quarter_total_self_reference():
    """Quarter total formulas like =SUM(C5:E5;G5:I5;K5:M5;O5:Q5) only
    appear in column B (year total). They should not get the per-quarter
    shift since they reference all 4 quarters already; we don't call
    shift on them — but if we did, the column-letter rewrite must NOT
    corrupt the formula."""
    src = "=SUM(C5:E5;G5:I5;K5:M5;O5:Q5)"
    # When src_q=0, dst_q=1 the C..E references in the formula get
    # remapped to G..I — that's intentional behaviour of _shift_formula
    # (it's not designed for the year-column edge case). Ensure we just
    # don't crash and the shape stays valid.
    out = build_dds_sheet._shift_formula(src, 0, 1, target_month=4)
    assert out.startswith("=SUM(")
    assert out.count(";") == 3


def test_shift_formula_month_in_date():
    src = (
        '=IFERROR(SUMPRODUCT('
        'N(\'Операции\'!$B$2:$B>=DATE($B$1;1;1));'
        'N(\'Операции\'!$B$2:$B<EOMONTH(DATE($B$1;1;1);0)+1);'
        'N(\'Операции\'!$E$2:$E="(+) Прочие поступления"));0)'
    )
    out = build_dds_sheet._shift_formula(src, 0, 1, target_month=6)
    # Month number replaced.
    assert "DATE($B$1;6;1)" in out
    assert "DATE($B$1;1;1)" not in out


def test_shift_formula_does_not_touch_quoted_text():
    """Sheet names like 'Операции' are inside single quotes — the
    column-letter rewriter must skip them entirely. If we accidentally
    rewrote letters inside the sheet name, the formula would break.
    """
    src = "=IFERROR(VLOOKUP('Операции'!$C$2:$C;'Операции'!$L$2:$M$5000;2;FALSE);\"RUB\")"
    out = build_dds_sheet._shift_formula(src, 0, 1, target_month=4)
    # The 'Операции' literal must survive unchanged.
    assert "'Операции'" in out
    # The C reference inside 'Операции' is preserved (we only rewrite
    # bare references on the ДДС sheet, and the function looks at
    # whole-segment ranges that aren't inside single quotes).
    assert "'Операции'!$C$2:$C" in out


def test_shift_formula_q3_q4_chain():
    """Cloning the same Q1 formula to Q3 and Q4 produces the right
    column shifts and the right month numbers."""
    src = (
        "=IFERROR(SUMPRODUCT(N('Операции'!$B$2:$B>=DATE($B$1;1;1));"
        "N('Операции'!$B$2:$B<EOMONTH(DATE($B$1;1;1);0)+1);'Операции'!$D$2:$D);0)"
    )
    q3 = build_dds_sheet._shift_formula(src, 0, 2, target_month=7)
    q4 = build_dds_sheet._shift_formula(src, 0, 3, target_month=10)
    assert "DATE($B$1;7;1)" in q3
    assert "DATE($B$1;10;1)" in q4


# ─── _extend_formulas_for_year ─────────────────────────────────────────────


class FormulaExtendFakeService:
    """Stand-in that returns a synthetic ДДС formula matrix and
    captures any batchUpdate calls.
    """

    def __init__(self, formulas: list[list[str]]):
        # formulas[r-1][col_index_within_B..R] -> formula string
        self.formulas = formulas
        self.batch_calls: list[dict] = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, *, spreadsheetId, range, valueRenderOption=None):
        # Always returns the canned formula matrix.
        body = {"values": self.formulas}
        return SimpleNamespace(execute=lambda: body)

    def batchUpdate(self, *, spreadsheetId, body):
        self.batch_calls.append(body)
        return SimpleNamespace(execute=lambda: {"replies": []})


def _make_template_row(jan: str, feb: str, mar: str, q1: str, *, others_blank: bool = True) -> list[str]:
    """Build a 17-cell row B..R: B(year-total), C(jan), D(feb), E(mar),
    F(q1), G..R blank when ``others_blank`` is True.
    """
    row = [""] * 17
    # B index 0, C=1, D=2, E=3, F=4
    row[1] = jan
    row[2] = feb
    row[3] = mar
    row[4] = q1
    return row


def test_extend_only_for_started_months(monkeypatch):
    """Today = 2026-05-16, year = 2026 → months 1..5 available.
    Only April and May (Q2 cols G/H) get filled; June (I), Q3, Q4 stay
    blank. Q2 quarter total J is filled because its quarter has at
    least one available month.
    """
    jan = "=IFERROR(SUMPRODUCT(N('Операции'!$B$2:$B>=DATE($B$1;1;1));N('Операции'!$B$2:$B<EOMONTH(DATE($B$1;1;1);0)+1);'Операции'!$D$2:$D);0)"
    feb = jan.replace(";1;1)", ";2;1)")
    mar = jan.replace(";1;1)", ";3;1)")
    q1 = "=SUM(C8:E8)"

    rows = [_make_template_row("", "", "", "") for _ in range(87)]
    rows[7] = _make_template_row(jan, feb, mar, q1)

    svc = FormulaExtendFakeService(rows)

    written = asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._extend_formulas_for_year(
            svc, "SID", 2026, date(2026, 5, 16), last_row=87
        )
    )

    assert written > 0
    body = svc.batch_calls[0]
    ranges = [d["range"] for d in body["data"]]
    # April (G) and May (H) at row 8 should be present.
    assert f"'{TITLE}'!G8" in ranges
    assert f"'{TITLE}'!H8" in ranges
    # June (I) must NOT be there yet.
    assert f"'{TITLE}'!I8" not in ranges
    # Q2 total (J) must be there.
    assert f"'{TITLE}'!J8" in ranges
    # Q3 and Q4 cells at row 8 must NOT be there.
    for col in ("K", "L", "M", "N", "O", "P", "Q", "R"):
        assert f"'{TITLE}'!{col}8" not in ranges, f"{col}8 should not be written"


def test_extend_full_year_when_year_passed(monkeypatch):
    """Year 2025, today 2026-03-01 → every month available, everything
    that has a Q1 source gets cloned.
    """
    jan = "=IFERROR(SUMPRODUCT(N('Операции'!$B$2:$B>=DATE($B$1;1;1));N('Операции'!$B$2:$B<EOMONTH(DATE($B$1;1;1);0)+1);'Операции'!$D$2:$D);0)"
    feb = jan.replace(";1;1)", ";2;1)")
    mar = jan.replace(";1;1)", ";3;1)")
    q1 = "=SUM(C8:E8)"

    rows = [_make_template_row("", "", "", "") for _ in range(87)]
    rows[7] = _make_template_row(jan, feb, mar, q1)

    svc = FormulaExtendFakeService(rows)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._extend_formulas_for_year(
            svc, "SID", 2025, date(2026, 3, 1), last_row=87
        )
    )

    body = svc.batch_calls[0]
    ranges = {d["range"] for d in body["data"]}
    # All 9 month cells (Q2/Q3/Q4) + 3 quarter totals = 12 writes.
    expected = {
        f"'{TITLE}'!{c}8" for c in ("G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R")
    }
    assert expected.issubset(ranges)


def test_extend_skips_when_year_in_future(monkeypatch):
    rows = [_make_template_row("", "", "", "") for _ in range(87)]
    rows[7] = _make_template_row("=A1", "=A2", "=A3", "=SUM(C1:E1)")

    svc = FormulaExtendFakeService(rows)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._extend_formulas_for_year(
            svc, "SID", 2027, date(2026, 5, 16), last_row=87
        )
    )

    # No months available — nothing to write.
    assert svc.batch_calls == []


def test_extend_does_not_overwrite_existing(monkeypatch):
    """If Q2 cell already has a formula, the extender must leave it
    alone."""
    jan = "=Q1_FORMULA"
    feb = "=FEB"
    mar = "=MAR"
    q1 = "=Q1_TOTAL"

    rows = [_make_template_row("", "", "", "") for _ in range(87)]
    rows[7] = _make_template_row(jan, feb, mar, q1)
    # Pre-fill April (G8) with a different formula.
    rows[7][COLUMN_TO_INDEX["G"]] = "=PRESERVE_ME"

    svc = FormulaExtendFakeService(rows)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._extend_formulas_for_year(
            svc, "SID", 2026, date(2026, 5, 16), last_row=87
        )
    )

    body = svc.batch_calls[0]
    for d in body["data"]:
        if d["range"] == f"'{TITLE}'!G8":
            pytest.fail("G8 was overwritten")


def test_extend_skips_revenue_row():
    """Row 5 (REVENUE_ROW) holds raw values written by rebuild_year and
    must never be touched by the formula extender.
    """
    rows = [_make_template_row("", "", "", "") for _ in range(87)]
    # Row 5 has values in Q1 (we mimic that as if rebuild_year just ran)
    rows[4] = _make_template_row("100", "200", "300", "=SUM(C5:E5)")
    # Make sure there's a real formula somewhere else so the call has
    # something to do.
    rows[7] = _make_template_row("=A1", "=A2", "=A3", "=SUM(C8:E8)")

    svc = FormulaExtendFakeService(rows)

    asyncio.get_event_loop().run_until_complete(
        build_dds_sheet._extend_formulas_for_year(
            svc, "SID", 2026, date(2026, 12, 1), last_row=87
        )
    )

    body = svc.batch_calls[0]
    for d in body["data"]:
        # No write should land on row 5.
        assert not d["range"].endswith("5")


# ─── COLUMN_TO_INDEX coverage ───────────────────────────────────────────────


def test_column_to_index_covers_b_through_r():
    expected = {chr(b): i for i, b in enumerate(range(ord("B"), ord("R") + 1))}
    assert build_dds_sheet.COLUMN_TO_INDEX == expected
