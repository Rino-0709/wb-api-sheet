from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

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


def test_buyout_based_price_metrics() -> None:
    row = SimpleNamespace(
        date="2025-01-10",
        nm_id=101,
        open_count=100,
        cart_count=20,
        order_count=10,
        order_sum=1000.0,
        buyout_count=2,
        buyout_sum=180.0,
        spp_discount=10.0,
        spp_price=90.0,
    )
    metrics_by_nm = mod._aggregate_funnel_period([row], date(2025, 1, 10), date(2025, 1, 10))
    metrics = metrics_by_nm[101]

    assert metrics.spp_price_weight == 2
    assert mod._average_price_after_spp(metrics) == 90.0
    assert mod._average_price_before_spp(metrics) == 100.0
    assert mod._revenue_before_spp(metrics) == 200.0


def test_external_sheet_spend_is_spread_across_overlap_days() -> None:
    rows = [
        ["", "2025-01-01", "2025-01-05", "", "", "", 500.0, "sku-1, sku-2"],
        ["", "2025-01-03", "2025-01-03", "", "", "", 99.0, "other-sku"],
    ]

    total = mod._sum_external_sheet_period(rows, "SKU-1", date(2025, 1, 2), date(2025, 1, 3))
    assert total == 200.0


def test_article_records_use_only_active_my_products(monkeypatch) -> None:
    async def fake_get_unique_articles(_self, _spreadsheet_id: str) -> list[dict[str, object]]:
        return [
            {"nmId": 1, "vendorCode": "SKU-1", "subjectName": "Subj 1", "brandName": "Brand 1"},
            {"nmId": 2, "vendorCode": "SKU-2", "subjectName": "Subj 2", "brandName": "Brand 2"},
        ]

    async def fake_read_article_state(_service, _spreadsheet_id: str) -> dict[int, dict[str, object]]:
        return {
            1: {"vendor_code": "SKU-1", "brand": "Brand 1", "active": True, "cost": 10.0},
            2: {"vendor_code": "SKU-2", "brand": "Brand 2", "active": False, "cost": 20.0},
            3: {"vendor_code": "SKU-3", "brand": "Brand 3", "active": True, "cost": 30.0},
        }

    async def fake_load_manual_series(_spreadsheet_id: str) -> dict[str, dict[str, dict[date, float]]]:
        return {}

    async def fake_load_latest_warehouse_totals(_spreadsheet_id: str, _date_to: date) -> dict[int, int]:
        return {1: 5, 3: 7}

    monkeypatch.setattr(mod.FunnelDbService, "get_unique_articles", fake_get_unique_articles)
    monkeypatch.setattr(mod, "_read_article_state", fake_read_article_state)
    monkeypatch.setattr(mod, "_load_manual_series", fake_load_manual_series)
    monkeypatch.setattr(mod, "_load_latest_warehouse_totals", fake_load_latest_warehouse_totals)

    records = asyncio.run(mod._load_article_records(None, "sheet", date(2025, 1, 31)))

    assert [record.nm_id for record in records] == [1, 3]
    assert [record.vendor_code for record in records] == ["SKU-1", "SKU-3"]


def test_order_articles_sorts_by_current_revenue_desc() -> None:
    articles = [
        mod.ArticleRecord(1, "SKU-B", "", tuple(), "Brand", "Item 1", 10.0, 0),
        mod.ArticleRecord(2, "SKU-A", "", tuple(), "Brand", "Item 2", 10.0, 0),
        mod.ArticleRecord(3, "SKU-C", "", tuple(), "Brand", "Item 3", 10.0, 0),
    ]

    ordered = mod._order_articles(
        articles,
        {
            1: 500.0,
            2: 1200.0,
            3: 500.0,
        },
    )

    assert [article.nm_id for article in ordered] == [2, 1, 3]
