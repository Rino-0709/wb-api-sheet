from datetime import date
import os

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

from services.storage.rnp_sku_metrics import (
    FBS_WAREHOUSE_NAME,
    RnpSkuDayMetrics,
    _apply_warehouse_rows,
    _warehouse_rows_by_visible_day,
)


def test_apply_warehouse_rows_copies_fbs_stock() -> None:
    metric = RnpSkuDayMetrics()

    _apply_warehouse_rows(
        metric,
        [
            {
                "nmId": 412499270,
                "warehouseName": FBS_WAREHOUSE_NAME,
                "quantity": 4135,
                "techSize": "0",
            }
        ],
        412499270,
    )

    assert metric.warehouse_has_data
    assert metric.fbs_qty == 4135


def test_missing_snapshot_carries_latest_rows_forward() -> None:
    rows = [{"nmId": 1, "warehouseName": FBS_WAREHOUSE_NAME, "quantity": 7}]
    result = _warehouse_rows_by_visible_day(
        {"2026-06-11": rows},
        {date(2026, 6, 11)},
        {date(2026, 6, 10), date(2026, 6, 11), date(2026, 6, 12)},
    )

    assert result["2026-06-10"] == []
    assert result["2026-06-11"] == rows
    assert result["2026-06-12"] == rows


def test_existing_snapshot_without_sku_resets_stock_to_zero() -> None:
    rows = [{"nmId": 1, "warehouseName": FBS_WAREHOUSE_NAME, "quantity": 7}]
    result = _warehouse_rows_by_visible_day(
        {"2026-06-11": rows},
        {date(2026, 6, 11), date(2026, 6, 12)},
        {date(2026, 6, 11), date(2026, 6, 12), date(2026, 6, 13)},
    )

    assert result["2026-06-11"] == rows
    assert result["2026-06-12"] == []
    assert result["2026-06-13"] == []
