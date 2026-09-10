"""DB layer for WB tariff snapshots.

The four tables are global (not per-spreadsheet): tariffs are identical
for every seller. ``effective_date`` lets us audit changes over time.

Each ``replace_*`` method does a transactional delete-then-insert for
the given effective_date so re-running the nightly fetch is idempotent
and a partial fetch from the previous run can never leave stale rows.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import (
    WbTariffBoxDaily,
    WbTariffPalletDaily,
    WbTariffCommission,
    WbTariffReturnDaily,
)
from database.session import get_session


_BATCH_SIZE = 1000


class WbTariffsDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    # ── BOX ───────────────────────────────────────────────────────────────

    async def replace_box(
        self,
        *,
        effective_date: dt.date,
        dt_next_box: dt.date | None,
        dt_till_max: dt.date | None,
        warehouses: list[dict[str, Any]],
    ) -> int:
        if not warehouses:
            return 0
        async with get_session() as session:
            await session.execute(
                delete(WbTariffBoxDaily).where(
                    WbTariffBoxDaily.effective_date == effective_date
                )
            )
            payloads = [
                {
                    "effective_date": effective_date,
                    "dt_next_box": dt_next_box,
                    "dt_till_max": dt_till_max,
                    **w,
                }
                for w in warehouses
                if (w.get("warehouse_name") or "").strip()
            ]
            for start in range(0, len(payloads), _BATCH_SIZE):
                await session.execute(
                    insert(WbTariffBoxDaily).values(payloads[start : start + _BATCH_SIZE])
                )
        return len(payloads)

    async def get_box(self, effective_date: dt.date | None = None) -> list[WbTariffBoxDaily]:
        async with get_session() as session:
            stmt = select(WbTariffBoxDaily)
            if effective_date is None:
                latest = await session.execute(
                    select(WbTariffBoxDaily.effective_date)
                    .order_by(WbTariffBoxDaily.effective_date.desc())
                    .limit(1)
                )
                effective_date = latest.scalar_one_or_none()
                if effective_date is None:
                    return []
            stmt = stmt.where(WbTariffBoxDaily.effective_date == effective_date).order_by(
                WbTariffBoxDaily.geo_name.asc(),
                WbTariffBoxDaily.warehouse_name.asc(),
            )
            result = await session.execute(stmt)
            return list(result.scalars().all())

    # ── PALLET ────────────────────────────────────────────────────────────

    async def replace_pallet(
        self,
        *,
        effective_date: dt.date,
        dt_next_pallet: dt.date | None,
        dt_till_max: dt.date | None,
        warehouses: list[dict[str, Any]],
    ) -> int:
        if not warehouses:
            return 0
        async with get_session() as session:
            await session.execute(
                delete(WbTariffPalletDaily).where(
                    WbTariffPalletDaily.effective_date == effective_date
                )
            )
            payloads = [
                {
                    "effective_date": effective_date,
                    "dt_next_pallet": dt_next_pallet,
                    "dt_till_max": dt_till_max,
                    **w,
                }
                for w in warehouses
                if (w.get("warehouse_name") or "").strip()
            ]
            for start in range(0, len(payloads), _BATCH_SIZE):
                await session.execute(
                    insert(WbTariffPalletDaily).values(payloads[start : start + _BATCH_SIZE])
                )
        return len(payloads)

    async def get_pallet(self, effective_date: dt.date | None = None) -> list[WbTariffPalletDaily]:
        async with get_session() as session:
            if effective_date is None:
                latest = await session.execute(
                    select(WbTariffPalletDaily.effective_date)
                    .order_by(WbTariffPalletDaily.effective_date.desc())
                    .limit(1)
                )
                effective_date = latest.scalar_one_or_none()
                if effective_date is None:
                    return []
            result = await session.execute(
                select(WbTariffPalletDaily)
                .where(WbTariffPalletDaily.effective_date == effective_date)
                .order_by(WbTariffPalletDaily.warehouse_name.asc())
            )
            return list(result.scalars().all())

    # ── COMMISSION ────────────────────────────────────────────────────────

    async def replace_commission(
        self,
        *,
        effective_date: dt.date,
        rows: list[dict[str, Any]],
    ) -> int:
        if not rows:
            return 0
        async with get_session() as session:
            await session.execute(
                delete(WbTariffCommission).where(
                    WbTariffCommission.effective_date == effective_date
                )
            )
            # Dedupe by subject_id (unique constraint includes effective_date,
            # subject_id). The API occasionally returns the same subject more
            # than once (subject can map to multiple parents in catalogue);
            # keep the first occurrence.
            seen: set[int] = set()
            payloads: list[dict[str, Any]] = []
            for r in rows:
                sid = int(r.get("subject_id") or 0)
                if sid in seen:
                    continue
                seen.add(sid)
                payloads.append({"effective_date": effective_date, **r})
            for start in range(0, len(payloads), _BATCH_SIZE):
                await session.execute(
                    insert(WbTariffCommission).values(payloads[start : start + _BATCH_SIZE])
                )
        return len(payloads)

    async def get_commission(self, effective_date: dt.date | None = None) -> list[WbTariffCommission]:
        async with get_session() as session:
            if effective_date is None:
                latest = await session.execute(
                    select(WbTariffCommission.effective_date)
                    .order_by(WbTariffCommission.effective_date.desc())
                    .limit(1)
                )
                effective_date = latest.scalar_one_or_none()
                if effective_date is None:
                    return []
            result = await session.execute(
                select(WbTariffCommission)
                .where(WbTariffCommission.effective_date == effective_date)
                .order_by(
                    WbTariffCommission.parent_name.asc(),
                    WbTariffCommission.subject_name.asc(),
                )
            )
            return list(result.scalars().all())

    # ── RETURN ────────────────────────────────────────────────────────────

    async def replace_return(
        self,
        *,
        effective_date: dt.date,
        dt_next_delivery_dump_kgt: dt.date | None,
        dt_next_delivery_dump_srg: dt.date | None,
        dt_next_delivery_dump_sup: dt.date | None,
        warehouses: list[dict[str, Any]],
    ) -> int:
        if not warehouses:
            return 0
        async with get_session() as session:
            await session.execute(
                delete(WbTariffReturnDaily).where(
                    WbTariffReturnDaily.effective_date == effective_date
                )
            )
            payloads = [
                {
                    "effective_date": effective_date,
                    "dt_next_delivery_dump_kgt": dt_next_delivery_dump_kgt,
                    "dt_next_delivery_dump_srg": dt_next_delivery_dump_srg,
                    "dt_next_delivery_dump_sup": dt_next_delivery_dump_sup,
                    **w,
                }
                for w in warehouses
                if (w.get("warehouse_name") or "").strip()
            ]
            for start in range(0, len(payloads), _BATCH_SIZE):
                await session.execute(
                    insert(WbTariffReturnDaily).values(payloads[start : start + _BATCH_SIZE])
                )
        return len(payloads)

    async def get_return(self, effective_date: dt.date | None = None) -> list[WbTariffReturnDaily]:
        async with get_session() as session:
            if effective_date is None:
                latest = await session.execute(
                    select(WbTariffReturnDaily.effective_date)
                    .order_by(WbTariffReturnDaily.effective_date.desc())
                    .limit(1)
                )
                effective_date = latest.scalar_one_or_none()
                if effective_date is None:
                    return []
            result = await session.execute(
                select(WbTariffReturnDaily)
                .where(WbTariffReturnDaily.effective_date == effective_date)
                .order_by(WbTariffReturnDaily.warehouse_name.asc())
            )
            return list(result.scalars().all())
