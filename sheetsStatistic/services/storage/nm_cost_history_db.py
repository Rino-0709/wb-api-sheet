"""
Service layer for the `nm_cost_history` table.

Cost-of-goods (себестоимость) per nm_id × effective_date per spreadsheet.

Updates flow:
  • Apps Script onEdit on 'Мои товары' Q:R → POST /save-cost-history → upsert_one()
  • Periodic full sync from 'Мои товары' Q:AU columns → replace_all()
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Iterable, Optional

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import NmCostHistory
from database.session import get_session


_POSTGRES_SAFE_BATCH_SIZE = 1000


CostHistoryEntry = tuple[int, date, float]
"""(nm_id, effective_date, cost)"""


class NmCostHistoryService:
    """CRUD for `nm_cost_history`."""

    async def ensure_tables(self) -> None:
        await create_tables()

    # ── Writes ────────────────────────────────────────────────────────────

    async def upsert_one(
        self,
        spreadsheet_id: str,
        nm_id: int,
        effective_date: date,
        cost: float,
        telegram_id: Optional[int] = None,
    ) -> None:
        """Insert or update a single (nm_id, effective_date) pair."""
        if nm_id <= 0 or effective_date is None:
            return
        payload = {
            "spreadsheet_id": spreadsheet_id,
            "telegram_id": telegram_id,
            "nm_id": int(nm_id),
            "effective_date": effective_date,
            "cost": float(cost or 0.0),
            "updated_at": datetime.utcnow(),
        }
        async with get_session() as session:
            stmt = insert(NmCostHistory).values(**payload)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_nm_cost_history_sheet_nm_date",
                set_={
                    "cost": stmt.excluded.cost,
                    "telegram_id": stmt.excluded.telegram_id,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            await session.execute(stmt)
            await session.commit()

    async def upsert_many(
        self,
        spreadsheet_id: str,
        entries: Iterable[CostHistoryEntry],
        telegram_id: Optional[int] = None,
    ) -> int:
        """
        Bulk-upsert a list of (nm_id, effective_date, cost) entries.

        Returns the number of accepted rows.
        """
        deduped_entries = self._normalize_entries(entries)
        if not deduped_entries:
            return 0

        rows: list[dict] = []
        now = datetime.utcnow()
        for nm_id_int, eff_date, cost_value in deduped_entries:
            rows.append({
                "spreadsheet_id": spreadsheet_id,
                "telegram_id": telegram_id,
                "nm_id": nm_id_int,
                "effective_date": eff_date,
                "cost": cost_value,
                "updated_at": now,
            })
        if not rows:
            return 0
        async with get_session() as session:
            for chunk_start in range(0, len(rows), _POSTGRES_SAFE_BATCH_SIZE):
                chunk = rows[chunk_start:chunk_start + _POSTGRES_SAFE_BATCH_SIZE]
                stmt = insert(NmCostHistory).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_nm_cost_history_sheet_nm_date",
                    set_={
                        "cost": stmt.excluded.cost,
                        "telegram_id": stmt.excluded.telegram_id,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
                await session.execute(stmt)
            await session.commit()
        return len(rows)

    async def replace_for_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
        entries: Iterable[CostHistoryEntry],
        telegram_id: Optional[int] = None,
    ) -> int:
        """
        Replace all history rows for one nm_id inside one spreadsheet.

        Used when the user manually fixes historical columns on 'Мои товары'.
        """
        try:
            nm_id_int = int(nm_id)
        except (TypeError, ValueError):
            return 0
        if nm_id_int <= 0:
            return 0

        rows = self._normalize_entries(entries, allowed_nm_ids={nm_id_int})
        async with get_session() as session:
            await session.execute(
                delete(NmCostHistory).where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                    NmCostHistory.nm_id == nm_id_int,
                )
            )
            await session.commit()
        return await self.upsert_many(spreadsheet_id, rows, telegram_id=telegram_id)

    async def replace_all(
        self,
        spreadsheet_id: str,
        entries: Iterable[CostHistoryEntry],
        telegram_id: Optional[int] = None,
    ) -> int:
        """
        Replace ALL records for the spreadsheet with the given entries.
        Use this when re-syncing from 'Мои товары' Q:AU after a full rebuild.
        """
        rows = self._normalize_entries(entries)
        async with get_session() as session:
            await session.execute(
                delete(NmCostHistory).where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                )
            )
            await session.commit()
        return await self.upsert_many(spreadsheet_id, rows, telegram_id=telegram_id)

    # ── Reads ─────────────────────────────────────────────────────────────

    async def get_history_for_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
    ) -> list[tuple[date, float]]:
        """Return [(effective_date, cost), ...] sorted by date asc."""
        async with get_session() as session:
            result = await session.execute(
                select(NmCostHistory.effective_date, NmCostHistory.cost)
                .where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                    NmCostHistory.nm_id == int(nm_id),
                )
                .order_by(NmCostHistory.effective_date.asc())
            )
            return [(row.effective_date, float(row.cost)) for row in result.all()]

    async def get_cost_at_date(
        self,
        spreadsheet_id: str,
        nm_id: int,
        on_date: date,
    ) -> Optional[float]:
        """
        Return the cost for `nm_id` that was effective on `on_date`.

        Definition: max(effective_date) where effective_date <= on_date.
        Returns None if no historical entry exists at or before that date.
        """
        async with get_session() as session:
            result = await session.execute(
                select(NmCostHistory.cost)
                .where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                    NmCostHistory.nm_id == int(nm_id),
                    NmCostHistory.effective_date <= on_date,
                )
                .order_by(NmCostHistory.effective_date.desc())
                .limit(1)
            )
            row = result.first()
            return float(row.cost) if row else None

    async def get_costs_for_period(
        self,
        spreadsheet_id: str,
        nm_ids: Iterable[int],
        date_from: date,
        date_to: date,
    ) -> dict[tuple[int, date], float]:
        """
        Bulk lookup: for every (nm_id, day) in [date_from, date_to] return the
        cost that was effective on that day.

        Returns dict[(nm_id, day) -> cost]. Days where no historical entry
        existed (i.e. the cost was unknown that early) are absent from the dict.
        """
        nm_ids_list = sorted({int(nm_id) for nm_id in nm_ids if nm_id})
        if not nm_ids_list or date_from > date_to:
            return {}

        async with get_session() as session:
            result = await session.execute(
                select(
                    NmCostHistory.nm_id,
                    NmCostHistory.effective_date,
                    NmCostHistory.cost,
                )
                .where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                    NmCostHistory.nm_id.in_(nm_ids_list),
                )
                .order_by(NmCostHistory.nm_id.asc(), NmCostHistory.effective_date.asc())
            )
            history_by_nm: dict[int, list[tuple[date, float]]] = {}
            for row in result.all():
                history_by_nm.setdefault(int(row.nm_id), []).append(
                    (row.effective_date, float(row.cost))
                )

        # For each (nm_id, day) — pick the latest history entry where effective_date ≤ day
        out: dict[tuple[int, date], float] = {}
        for nm_id, history in history_by_nm.items():
            if not history:
                continue
            day_count = (date_to - date_from).days + 1
            for offset in range(day_count):
                from datetime import timedelta
                day = date_from + timedelta(days=offset)
                effective_cost: Optional[float] = None
                for eff_date, cost_value in history:
                    if eff_date <= day:
                        effective_cost = cost_value
                    else:
                        break
                if effective_cost is not None:
                    out[(nm_id, day)] = effective_cost
        return out

    # ── Delete ────────────────────────────────────────────────────────────

    async def delete_for_spreadsheet(self, spreadsheet_id: str) -> None:
        async with get_session() as session:
            await session.execute(
                delete(NmCostHistory).where(
                    NmCostHistory.spreadsheet_id == spreadsheet_id,
                )
            )
            await session.commit()

    def _normalize_entries(
        self,
        entries: Iterable[CostHistoryEntry],
        *,
        allowed_nm_ids: set[int] | None = None,
    ) -> list[CostHistoryEntry]:
        deduped: dict[tuple[int, date], float] = {}
        for entry in entries:
            try:
                nm_id, eff_date, cost = entry
            except (TypeError, ValueError):
                continue
            if not nm_id or eff_date is None:
                continue
            try:
                nm_id_int = int(nm_id)
            except (TypeError, ValueError):
                continue
            if nm_id_int <= 0:
                continue
            if allowed_nm_ids is not None and nm_id_int not in allowed_nm_ids:
                continue
            try:
                cost_value = float(cost) if cost not in ("", None) else 0.0
            except (TypeError, ValueError):
                continue
            deduped[(nm_id_int, eff_date)] = cost_value
        return [
            (nm_id_int, eff_date, cost_value)
            for (nm_id_int, eff_date), cost_value in deduped.items()
        ]
