"""
Tests for the cost-history lookup used by 'РНП по кабинету' rows
84 ('Деньги в товаре на складах') and 85 ('Деньги в товаре катаются').

The actual formula lives inside ``_cost_at_date_expr`` (closure inside
``MasterSheetBuilder._create_rnp_store_sheet``) and runs in Google Sheets.
We can't reach the closure directly without spinning up the whole
builder, but we can:

  1. Build a Python reference for the lookup ("pick the cost whose
     date is the largest one still ≤ target") and exhaustively test it
     against tricky histories.

  2. Re-grep the source of master_builder.py to verify the actually-shipped
     formula contains the MAX-by-date logic (and not the old
     `INDEX(FILTER(...);1)` first-match logic that ignored chronological
     ordering).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable

import pytest
from hypothesis import given, settings, strategies as st


# ── 1. Python reference of the lookup formula ────────────────────────────────


def cost_at_date(history: list[tuple[date, float]], target: date) -> float:
    """
    Reference implementation of what the Google Sheets formula must compute:

        Of all (effective_date, cost) entries whose effective_date <= target
        and whose cost is non-empty, return the cost from the entry with the
        largest effective_date. If no entry qualifies, return 0.

    Tie-breaks (same date with different costs) are not specified by the
    business rule — `MATCH` in Sheets returns the first match, so we mirror
    that here for the sake of deterministic tests, but the production code
    treats two same-date entries as a data-quality problem upstream.
    """
    eligible = [(d, c) for d, c in history if d <= target and c not in ("", None)]
    if not eligible:
        return 0.0
    max_date = max(d for d, _ in eligible)
    for d, c in eligible:
        if d == max_date:
            return float(c)
    return 0.0


# ── 2. Hand-rolled cases ─────────────────────────────────────────────────────


def test_picks_latest_within_window():
    history = [
        (date(2026, 4, 3), 100.0),
        (date(2026, 4, 26), 75.0),
        (date(2026, 5, 19), 250.0),  # outside the window
    ]
    assert cost_at_date(history, date(2026, 5, 15)) == 75.0


def test_returns_zero_when_no_history_before_target():
    history = [
        (date(2026, 5, 19), 250.0),
    ]
    assert cost_at_date(history, date(2026, 4, 1)) == 0.0


def test_handles_empty_cost_entries():
    history = [
        (date(2026, 4, 3), 100.0),
        (date(2026, 5, 1), ""),
        (date(2026, 5, 5), None),
    ]
    assert cost_at_date(history, date(2026, 5, 15)) == 100.0


def test_unsorted_history_picks_chronological_max():
    """Real-world data from 'Мои товары' is stored in arbitrary column order.
    The lookup must not rely on the input order."""
    history = [
        (date(2026, 5, 19), 250.0),  # leftmost slot, but in the future
        (date(2026, 4, 3), 40.0),
        (date(2026, 4, 2), 50.0),
        (date(2026, 4, 26), 75.0),  # this is the one we want
    ]
    assert cost_at_date(history, date(2026, 5, 15)) == 75.0


def test_target_equal_to_history_date():
    """target == effective_date should include that entry (≤, not <)."""
    history = [
        (date(2026, 4, 3), 100.0),
        (date(2026, 5, 15), 50.0),
    ]
    assert cost_at_date(history, date(2026, 5, 15)) == 50.0


def test_single_entry_in_history():
    history = [(date(2026, 4, 6), 220.0)]
    assert cost_at_date(history, date(2026, 5, 15)) == 220.0
    assert cost_at_date(history, date(2026, 4, 6)) == 220.0
    assert cost_at_date(history, date(2026, 4, 5)) == 0.0


# ── 3. Property-based tests ──────────────────────────────────────────────────


@st.composite
def histories(draw):
    n = draw(st.integers(min_value=1, max_value=16))
    entries = []
    for _ in range(n):
        d = draw(st.dates(min_value=date(2024, 1, 1), max_value=date(2027, 12, 31)))
        c = draw(st.floats(min_value=1.0, max_value=10000.0, allow_nan=False, allow_infinity=False))
        entries.append((d, round(c, 2)))
    return entries


@given(history=histories(), target=st.dates(min_value=date(2024, 1, 1), max_value=date(2027, 12, 31)))
@settings(max_examples=300, deadline=None)
def test_property_picks_strictly_latest_eligible_cost(history, target):
    eligible = [(d, c) for d, c in history if d <= target]
    result = cost_at_date(history, target)
    if not eligible:
        assert result == 0.0
    else:
        max_d = max(d for d, _ in eligible)
        eligible_at_max = [c for d, c in eligible if d == max_d]
        assert result in eligible_at_max


@given(history=histories(), target=st.dates(min_value=date(2024, 1, 1), max_value=date(2027, 12, 31)))
@settings(max_examples=200, deadline=None)
def test_property_order_invariance(history, target):
    """Permuting the history must not change the result.

    Skipped when the eligible window has ties on the maximum date —
    in that case Sheets MATCH/MAX picks whichever entry comes first
    in column order, which is order-dependent. Ties are upstream
    data-quality issues and out of scope for this invariant.
    """
    import random

    eligible = [(d, c) for d, c in history if d <= target]
    if not eligible:
        return
    max_d = max(d for d, _ in eligible)
    distinct_costs_at_max = {c for d, c in eligible if d == max_d}
    if len(distinct_costs_at_max) > 1:
        return  # tie on the max date → order-dependent by design

    shuffled = list(history)
    random.Random(0).shuffle(shuffled)
    assert cost_at_date(shuffled, target) == cost_at_date(history, target)


@given(history=histories())
@settings(max_examples=100, deadline=None)
def test_property_zero_before_first_date(history):
    """Targets strictly before the earliest date must return 0."""
    earliest = min(d for d, _ in history)
    one_day_before = date.fromordinal(earliest.toordinal() - 1)
    assert cost_at_date(history, one_day_before) == 0.0


@given(history=histories())
@settings(max_examples=100, deadline=None)
def test_property_returns_some_eligible_cost(history):
    """For target ≥ max date, result must equal the cost of the latest entry."""
    latest = max(d for d, _ in history)
    expected = next(c for d, c in history if d == latest)
    # If multiple entries share the latest date, any of them is acceptable.
    eligible_at_latest = [c for d, c in history if d == latest]
    assert cost_at_date(history, latest) in eligible_at_latest
    assert expected in eligible_at_latest


# ── 4. Source-level guard: the actually-shipped formula must use MAX(date) ──


def test_master_builder_formula_uses_max_date_lookup():
    """
    Regression guard for the bug where the formula was returning the first
    entry from FILTER(costs;dates<=col$2;...) — i.e. whatever happened to
    be in the leftmost column slot, not the most recently effective one.
    """
    src = Path(__file__).parent.parent / "services" / "sheets" / "master_builder.py"
    text = src.read_text(encoding="utf-8")
    # The fix introduced these two FILTER bindings followed by INDEX/MATCH(MAX(fd)).
    assert 'fc;FILTER(costs;dates<=' in text, (
        "Cost-history lookup no longer extracts the filtered cost array — "
        "the bug fix in _cost_at_date_expr appears to have been reverted."
    )
    assert 'fd;FILTER(dates;dates<=' in text, (
        "Cost-history lookup no longer extracts the filtered date array."
    )
    assert 'INDEX(fc;MATCH(MAX(fd);fd;0))' in text, (
        "Cost-history lookup no longer picks the entry with the maximum date "
        "≤ target — formulas will silently return the wrong historical cost."
    )
    # Make sure the old buggy first-match expression is gone.
    assert 'INDEX(FILTER(costs;dates<=' not in text, (
        "Old first-match cost-history lookup is still present — it picks "
        "whichever entry is in the leftmost history slot, ignoring dates."
    )
