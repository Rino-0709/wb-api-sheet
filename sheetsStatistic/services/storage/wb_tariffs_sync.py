"""Periodic refresh of WB tariff catalogue.

Tariffs are global so we run this exactly once per night on the worker
node, using the service-level test API key. Output goes into the
``wb_tariff_*`` tables.

Failure of any single endpoint is logged and skipped — partial cache is
acceptable; the seller-facing constructor falls back to the most recent
cached snapshot.
"""

from __future__ import annotations

import asyncio
import datetime as dt

from loguru import logger

from services.storage.wb_tariffs_db import WbTariffsDbService
from services.wildberries.tariffs import WbTariffsService
from utils.date_utils import msk_today as _msk_today


async def sync_wb_tariffs(api_key: str, *, on_date: dt.date | None = None) -> dict[str, int]:
    """Fetch all 4 tariff endpoints with the given API key and replace
    the cached snapshot for ``on_date`` (today by default).

    Returns a dict mapping endpoint name → number of rows persisted.
    Endpoints that fail are reported as -1 in the dict; the function
    does not raise so the rest of the nightly job can continue.
    """
    on_date = on_date or _msk_today()
    db = WbTariffsDbService()
    await db.ensure_tables()
    api = WbTariffsService(api_key)

    counts: dict[str, int] = {}

    # Box
    try:
        box = await api.fetch_box(on_date)
        n = await db.replace_box(
            effective_date=on_date,
            dt_next_box=box.get("dt_next_box"),
            dt_till_max=box.get("dt_till_max"),
            warehouses=box.get("warehouses", []),
        )
        logger.info(f"WB tariffs/box: persisted {n} warehouses for {on_date}")
        counts["box"] = n
    except Exception as exc:
        logger.warning(f"WB tariffs/box fetch failed: {exc}")
        counts["box"] = -1

    # Pallet
    try:
        pallet = await api.fetch_pallet(on_date)
        n = await db.replace_pallet(
            effective_date=on_date,
            dt_next_pallet=pallet.get("dt_next_pallet"),
            dt_till_max=pallet.get("dt_till_max"),
            warehouses=pallet.get("warehouses", []),
        )
        logger.info(f"WB tariffs/pallet: persisted {n} warehouses for {on_date}")
        counts["pallet"] = n
    except Exception as exc:
        logger.warning(f"WB tariffs/pallet fetch failed: {exc}")
        counts["pallet"] = -1

    # Commission — 1 req/min limit, so let it have its own buffer
    try:
        rows = await api.fetch_commission()
        n = await db.replace_commission(effective_date=on_date, rows=rows)
        logger.info(f"WB tariffs/commission: persisted {n} subjects for {on_date}")
        counts["commission"] = n
    except Exception as exc:
        logger.warning(f"WB tariffs/commission fetch failed: {exc}")
        counts["commission"] = -1

    # Return
    try:
        ret = await api.fetch_return(on_date)
        n = await db.replace_return(
            effective_date=on_date,
            dt_next_delivery_dump_kgt=ret.get("dt_next_delivery_dump_kgt"),
            dt_next_delivery_dump_srg=ret.get("dt_next_delivery_dump_srg"),
            dt_next_delivery_dump_sup=ret.get("dt_next_delivery_dump_sup"),
            warehouses=ret.get("warehouses", []),
        )
        logger.info(f"WB tariffs/return: persisted {n} warehouses for {on_date}")
        counts["return"] = n
    except Exception as exc:
        logger.warning(f"WB tariffs/return fetch failed: {exc}")
        counts["return"] = -1

    return counts
