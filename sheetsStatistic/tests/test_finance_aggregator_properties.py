"""Property-based tests for the finance aggregator and tax allocator.

Validates: Requirements FR-8, QR-3
- FR-8: The aggregate of per-SKU finance contributions equals the total of the
  stored rows (no lost or duplicated rubles).
- QR-3: Per-column totals reconcile against the raw row totals (amounts in /
  amounts out).

Run with: pytest sheetsStatistic/tests/test_finance_aggregator_properties.py
Target: <30 s total execution time with max_examples=200.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

# ---------------------------------------------------------------------------
# Module loading (mirrors tools/_abc_quick_check.py approach)
# ---------------------------------------------------------------------------
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

spec = importlib.util.spec_from_file_location(
    "build_abc_analysis_sheet",
    PROJECT / "scripts" / "build_abc_analysis_sheet.py",
)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
sys.modules["build_abc_analysis_sheet"] = mod
spec.loader.exec_module(mod)  # type: ignore[union-attr]

_aggregate_finance_period = mod._aggregate_finance_period
_allocate_tax_from_operations = mod._allocate_tax_from_operations
FinancePeriodMetrics = mod.FinancePeriodMetrics

# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------
DATE_FROM = date(2025, 1, 1)
DATE_TO = date(2025, 1, 31)

# Generate dates within the fixed range as ISO strings (one of the formats
# _parse_sheet_date accepts).
_date_strategy = st.dates(
    min_value=DATE_FROM, max_value=DATE_TO
).map(lambda d: d.strftime("%Y-%m-%d"))

_money = st.floats(min_value=-10000.0, max_value=10000.0, allow_nan=False, allow_infinity=False)
_quantity = st.integers(min_value=1, max_value=100)
_nm_id = st.integers(min_value=1, max_value=10)
_doc_type = st.sampled_from(["Продажа", "Возврат"])


@st.composite
def finance_row(draw: st.DrawFn) -> dict:
    """Generate a single finance row with bounded money values."""
    return {
        "rrDate": draw(_date_strategy),
        "nmId": draw(_nm_id),
        "docTypeName": draw(_doc_type),
        "quantity": draw(_quantity),
        "retailPriceWithDisc": draw(_money),
        "ppvzSalesCommission": draw(_money),
        "deliveryService": draw(_money),
        "rebillLogisticCost": draw(_money),
        "paidAcceptance": draw(_money),
        "acquiringFee": draw(_money),
        "forPay": draw(_money),
    }


finance_rows_strategy = st.lists(finance_row(), min_size=1, max_size=50)


# ---------------------------------------------------------------------------
# Property tests — Aggregator
# ---------------------------------------------------------------------------

class TestAggregatorProperties:
    """Property tests for _aggregate_finance_period.

    **Validates: Requirements FR-8, QR-3**
    """

    @given(rows=finance_rows_strategy)
    @settings(max_examples=200, deadline=None)
    def test_commission_sum_equals_total(self, rows: list[dict]) -> None:
        """Sum of per-SKU commission_rub equals sum of all rows' ppvzSalesCommission.

        **Validates: Requirements FR-8**
        """
        result = _aggregate_finance_period(rows, DATE_FROM, DATE_TO)
        total_aggregated = sum(m.commission_rub for m in result.values())
        total_raw = sum(float(r["ppvzSalesCommission"]) for r in rows)
        assert abs(total_aggregated - total_raw) < 1e-6, (
            f"commission mismatch: aggregated={total_aggregated}, raw={total_raw}"
        )

    @given(rows=finance_rows_strategy)
    @settings(max_examples=200, deadline=None)
    def test_logistics_sum_equals_total(self, rows: list[dict]) -> None:
        """Sum of per-SKU logistics_rub equals sum of all rows' (deliveryService + rebillLogisticCost).

        **Validates: Requirements FR-8**
        """
        result = _aggregate_finance_period(rows, DATE_FROM, DATE_TO)
        total_aggregated = sum(m.logistics_rub for m in result.values())
        total_raw = sum(
            float(r["deliveryService"]) + float(r["rebillLogisticCost"])
            for r in rows
        )
        assert abs(total_aggregated - total_raw) < 1e-6, (
            f"logistics mismatch: aggregated={total_aggregated}, raw={total_raw}"
        )

    @given(rows=finance_rows_strategy)
    @settings(max_examples=200, deadline=None)
    def test_for_pay_sum_equals_total(self, rows: list[dict]) -> None:
        """Sum of per-SKU for_pay_rub equals sum of all rows' forPay.

        **Validates: Requirements FR-8**
        """
        result = _aggregate_finance_period(rows, DATE_FROM, DATE_TO)
        total_aggregated = sum(m.for_pay_rub for m in result.values())
        total_raw = sum(float(r["forPay"]) for r in rows)
        assert abs(total_aggregated - total_raw) < 1e-6, (
            f"forPay mismatch: aggregated={total_aggregated}, raw={total_raw}"
        )

    @given(rows=finance_rows_strategy)
    @settings(max_examples=200, deadline=None)
    def test_acquiring_sum_equals_total(self, rows: list[dict]) -> None:
        """Sum of per-SKU acquiring_rub equals sum of all rows' acquiringFee.

        **Validates: Requirements FR-8**
        """
        result = _aggregate_finance_period(rows, DATE_FROM, DATE_TO)
        total_aggregated = sum(m.acquiring_rub for m in result.values())
        total_raw = sum(float(r["acquiringFee"]) for r in rows)
        assert abs(total_aggregated - total_raw) < 1e-6, (
            f"acquiring mismatch: aggregated={total_aggregated}, raw={total_raw}"
        )

    @given(rows=finance_rows_strategy)
    @settings(max_examples=200, deadline=None)
    def test_acceptance_sum_equals_total(self, rows: list[dict]) -> None:
        """Sum of per-SKU acceptance_rub equals sum of all rows' paidAcceptance.

        **Validates: Requirements QR-3**
        """
        result = _aggregate_finance_period(rows, DATE_FROM, DATE_TO)
        total_aggregated = sum(m.acceptance_rub for m in result.values())
        total_raw = sum(float(r["paidAcceptance"]) for r in rows)
        assert abs(total_aggregated - total_raw) < 1e-6, (
            f"acceptance mismatch: aggregated={total_aggregated}, raw={total_raw}"
        )


# ---------------------------------------------------------------------------
# Property tests — Tax Allocator
# ---------------------------------------------------------------------------

# Strategy for operations rows with tax entries
_tax_categories = st.sampled_from([
    "(-) Налог на прибыль",
    "(-) Налог УСН",
    "(-) Налог",
])
_non_tax_categories = st.sampled_from([
    "(-) Пополнение рекламных кабинетов",
    "Продажа",
    "Возврат",
    "Логистика",
])

_ops_date_strategy = st.dates(
    min_value=DATE_FROM, max_value=DATE_TO
).map(lambda d: d.strftime("%d.%m.%Y"))

_tax_amount = st.floats(min_value=1.0, max_value=100000.0, allow_nan=False, allow_infinity=False)
_revenue = st.floats(min_value=0.01, max_value=100000.0, allow_nan=False, allow_infinity=False)


@st.composite
def tax_ops_row(draw: st.DrawFn) -> list:
    """Generate an operations row that IS a tax entry."""
    return [
        draw(_ops_date_strategy),
        "",
        draw(_tax_amount),
        draw(_tax_categories),
    ]


@st.composite
def non_tax_ops_row(draw: st.DrawFn) -> list:
    """Generate an operations row that is NOT a tax entry."""
    return [
        draw(_ops_date_strategy),
        "",
        draw(_tax_amount),
        draw(_non_tax_categories),
    ]


@st.composite
def finance_by_nm_strategy(draw: st.DrawFn) -> dict[int, FinancePeriodMetrics]:
    """Generate a dict of nm_id -> FinancePeriodMetrics with positive revenue."""
    nm_ids = draw(st.lists(_nm_id, min_size=1, max_size=10, unique=True))
    result = {}
    for nm_id in nm_ids:
        revenue = draw(_revenue)
        result[nm_id] = FinancePeriodMetrics(buyout_sum_after_spp=revenue)
    return result


class TestTaxAllocatorProperties:
    """Property tests for _allocate_tax_from_operations.

    **Validates: Requirements FR-8, QR-3**
    """

    @given(
        tax_rows=st.lists(tax_ops_row(), min_size=1, max_size=10),
        non_tax_rows=st.lists(non_tax_ops_row(), min_size=0, max_size=5),
        finance_by_nm=finance_by_nm_strategy(),
    )
    @settings(max_examples=200, deadline=None)
    def test_allocation_sums_to_total_tax(
        self,
        tax_rows: list[list],
        non_tax_rows: list[list],
        finance_by_nm: dict[int, FinancePeriodMetrics],
    ) -> None:
        """Tax allocation sums back to total tax within ±1 RUB.

        **Validates: Requirements FR-8**
        """
        ops_rows = tax_rows + non_tax_rows
        allocation = _allocate_tax_from_operations(
            ops_rows, finance_by_nm, DATE_FROM, DATE_TO
        )

        # Compute expected total tax from tax rows
        expected_total = sum(abs(float(row[2])) for row in tax_rows)

        # Sum of allocated values must be within ±1 RUB of expected total
        allocated_total = sum(allocation.values())
        assert abs(allocated_total - expected_total) < 1.0, (
            f"allocation total {allocated_total} != expected {expected_total} "
            f"(diff={abs(allocated_total - expected_total)})"
        )

    @given(
        non_tax_rows=st.lists(non_tax_ops_row(), min_size=1, max_size=10),
        finance_by_nm=finance_by_nm_strategy(),
    )
    @settings(max_examples=200, deadline=None)
    def test_allocation_empty_when_no_tax(
        self,
        non_tax_rows: list[list],
        finance_by_nm: dict[int, FinancePeriodMetrics],
    ) -> None:
        """Tax allocation returns empty dict when no tax rows exist.

        **Validates: Requirements QR-3**
        """
        allocation = _allocate_tax_from_operations(
            non_tax_rows, finance_by_nm, DATE_FROM, DATE_TO
        )
        assert allocation == {}, (
            f"expected empty allocation with no tax rows, got {allocation}"
        )
