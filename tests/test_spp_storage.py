"""SPP persistence against a disposable PostgreSQL schema, never live services."""
import asyncio
import os
import unittest
from datetime import date
from unittest.mock import patch

import test_cabinet_flow as fixture
from services.storage.funnel_db import FunnelDbService
from services.storage.orders_raw_db import OrdersRawDbService
from services.wildberries.schemas import FunnelRow, OrderEventRow


@unittest.skipUnless(os.getenv("CABINET_TEST_DB_URL"), "Use disposable local PG")
class SppStorageTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixture.CabinetFlowTests.asyncTearDown

    async def asyncSetUp(self):
        await fixture.CabinetFlowTests.asyncSetUp(self)
        for module in ("funnel_db", "orders_raw_db"):
            p = patch(f"services.storage.{module}.get_session", self.session)
            self.patches.append(p)
            p.start()
        self.funnel, self.orders = FunnelDbService(), OrdersRawDbService()
        self.day = date(2026, 10, 5)

    def order(self, srid="one", price=80, discount=20, **kwargs):
        return OrderEventRow(srid=srid, nm_id=1, order_datetime="2026-10-05T10:00:00",
                             last_change_datetime="2026-10-05T11:00:00", finished_price=price,
                             spp=discount, **kwargs)

    def row(self, **kwargs):
        return FunnelRow(nm_id=1, date=self.day.isoformat(), order_count=2, order_sum=200, **kwargs)

    async def prices(self, sheet="sheet"):
        row, = await self.funnel.get_rows(sheet, self.day, self.day)
        return row.spp_price, row.spp_discount

    async def test_orders_first_then_funnel_and_repeated_funnel_preserve_prices(self):
        await self.orders.upsert_rows("sheet", [self.order()])
        await self.funnel.upsert_rows("sheet", [self.row()])
        self.assertEqual(await self.prices(), (80, 20))
        await self.funnel.upsert_rows("sheet", [self.row()])
        self.assertEqual(await self.prices(), (80, 20))
        await self.funnel.replace_period("sheet", self.day, self.day, [self.row()])
        self.assertEqual(await self.prices(), (80, 20))

    async def test_orders_complete_later_enrich_existing_funnel_with_no_cross_cabinet_leak(self):
        await self.funnel.upsert_rows("sheet", [self.row()])
        await self.funnel.upsert_rows("other", [self.row()])
        await self.orders.upsert_rows("sheet", [self.order(), self.order("two", price=100, discount=0),
                                              self.order("cancelled", price=999, is_cancel=True),
                                              self.order("unpriced", price=0)])
        await self.funnel.refresh_spp_from_orders("sheet")
        self.assertEqual(await self.prices(), (90, 10))
        self.assertEqual(await self.prices("other"), (0, 0))

    async def test_funnel_only_refresh_preserves_legacy_spp_without_raw_orders(self):
        await self.funnel.upsert_rows("sheet", [self.row(spp_price=80, spp_discount=20)])
        await self.funnel.upsert_rows("sheet", [self.row()])
        self.assertEqual(await self.prices(), (80, 20))
        await self.funnel.replace_period("sheet", self.day, self.day, [self.row()])
        self.assertEqual(await self.prices(), (80, 20))

    async def test_new_zero_discount_is_not_confused_with_missing_data(self):
        await self.funnel.upsert_rows("sheet", [self.row(spp_price=80, spp_discount=20)])
        await self.orders.upsert_rows("sheet", [self.order(price=100, discount=0)])
        await self.funnel.refresh_spp_from_orders("sheet")
        self.assertEqual(await self.prices(), (100, 0))

    async def test_deduplicated_large_page_and_temporary_zero_do_not_corrupt_prices(self):
        items = [self.order(str(i)) for i in range(1100)]
        await self.orders.upsert_rows("sheet", items + [items[0]])
        await self.orders.upsert_rows("sheet", [self.order("0", price=0, discount=0)])
        rows = await self.orders.get_rows("sheet", self.day, self.day)
        self.assertEqual(len(rows), 1100)
        self.assertTrue(all(row.finished_price == 80 for row in rows))

    async def test_concurrent_funnel_and_price_refresh_never_lose_committed_prices(self):
        await self.orders.upsert_rows("sheet", [self.order()])
        await asyncio.gather(self.funnel.upsert_rows("sheet", [self.row()]),
                             self.funnel.refresh_spp_from_orders("sheet"))
        self.assertEqual(await self.prices(), (80, 20))
