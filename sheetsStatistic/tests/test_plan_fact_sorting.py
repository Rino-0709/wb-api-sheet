from __future__ import annotations

from scripts.build_plan_fact_sheet import PlanFactRow, _sort_plan_fact_rows


def _row(nm_id: int, vendor_code: str, cluster: str, fact_qty: int, fact_sum: float = 0.0) -> PlanFactRow:
    item = PlanFactRow(nm_id=nm_id, vendor_code=vendor_code, category=cluster)
    if fact_qty:
        item.fact_daily_qty[1] = fact_qty
    if fact_sum:
        item.fact_daily_sum[1] = fact_sum
    return item


def test_sort_plan_fact_rows_keeps_clusters_together_and_orders_inside_by_orders_per_day() -> None:
    rows = [
        _row(1, "chem-1", "Химия", 20, 2000.0),
        _row(2, "sweet-1", "Сладкие наборы", 50, 5000.0),
        _row(3, "chem-2", "Химия", 10, 1000.0),
        _row(4, "sweet-2", "Сладкие наборы", 30, 3000.0),
    ]

    ordered = _sort_plan_fact_rows(rows, elapsed_days=10)

    assert [item.vendor_code for item in ordered] == [
        "sweet-1",
        "sweet-2",
        "chem-1",
        "chem-2",
    ]


def test_sort_plan_fact_rows_does_not_merge_unclustered_items_into_one_block() -> None:
    rows = [
        _row(1, "sku-b", "", 5, 500.0),
        _row(2, "sku-a", "", 15, 1500.0),
        _row(3, "clustered", "Наборы", 10, 1000.0),
    ]

    ordered = _sort_plan_fact_rows(rows, elapsed_days=5)

    assert [item.vendor_code for item in ordered] == [
        "sku-a",
        "clustered",
        "sku-b",
    ]
