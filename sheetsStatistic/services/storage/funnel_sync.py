from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date

from loguru import logger
from sqlalchemy import text

from database.engine import engine
from services.storage.funnel_db import FunnelDbService
from services.wildberries.client import WBRetryLaterError
from services.wildberries.funnel import FunnelService
from services.wildberries.schemas import FunnelRow
from services.wildberries.spp import SppService
from services.wildberries.token_tier import WB_TOKEN_BASIC
from services.wildberries.access import effective_token_tier


@dataclass(frozen=True)
class FunnelSyncResult:
    rows_written: int
    last_persisted_date: date | None
    completed: bool


async def resolve_telegram_id_by_spreadsheet(spreadsheet_id: str) -> int | None:
    query = text(
        "select ca.legacy_telegram_id "
        "from client_spreadsheet cs "
        "join client_account ca on ca.id = cs.client_id "
        "where cs.spreadsheet_id = :spreadsheet_id "
        "limit 1"
    )
    async with engine.connect() as conn:
        row = (await conn.execute(query, {"spreadsheet_id": spreadsheet_id})).first()
    if not row or row[0] is None:
        return None
    return int(row[0])


def enrich_funnel_rows_with_spp(
    rows: list[FunnelRow],
    spp_map: dict[tuple[int, str], tuple[float, float]],
) -> list[FunnelRow]:
    for row in rows:
        values = spp_map.get((row.nm_id, row.date))
        if values is None or values[1] <= 0:
            continue
        avg_spp, avg_price = values
        row.spp_price = avg_price
        avg_price_before = (float(row.order_sum) / float(row.order_count)) if row.order_count > 0 else 0.0
        if avg_price_before > 0 and avg_price > 0:
            computed_spp = max(0.0, round((1 - (avg_price / avg_price_before)) * 100, 2))
            row.spp_discount = computed_spp
        else:
            row.spp_discount = avg_spp
    return rows


async def sync_funnel_period_to_db(
    spreadsheet_id: str,
    wb_api_key: str,
    date_from: date,
    date_to: date,
    *,
    max_retry_wait_seconds: float | None = None,
    allow_partial_on_rate_limit: bool = False,
    fetch_spp: bool | None = None,
    return_result: bool = False,
) -> int | FunnelSyncResult:
    db = FunnelDbService()
    await db.ensure_tables()

    telegram_id = await resolve_telegram_id_by_spreadsheet(spreadsheet_id)
    logger.info(
        f"Syncing funnel to PostgreSQL for {spreadsheet_id}: "
        f"{date_from.isoformat()} → {date_to.isoformat()}"
    )

    if fetch_spp is None:
        fetch_spp = effective_token_tier(wb_api_key) != WB_TOKEN_BASIC

    if allow_partial_on_rate_limit or max_retry_wait_seconds is not None:
        # Pre-fetch SPP map for the whole period in one request. We do this
        # before the day-by-day funnel loop so that even if funnel is
        # interrupted mid-period by a rate-limit, the days that *were*
        # persisted have correct spp_price / spp_discount values.
        # Failure to load SPP must not block funnel persistence — log and
        # continue with an empty map.
        if fetch_spp:
            try:
                spp_map = await SppService(
                    wb_api_key,
                    max_retry_wait_seconds=max_retry_wait_seconds,
                ).fetch(date_from, date_to)
                logger.info(
                    f"Funnel partial sync: prefetched SPP for {len(spp_map)} (nm,date) keys"
                )
            except WBRetryLaterError as exc:
                logger.warning(
                    f"Funnel partial sync: SPP prefetch hit rate limit ({exc}); "
                    "continuing with empty SPP map"
                )
                spp_map = {}
            except Exception as exc:
                logger.warning(
                    f"Funnel partial sync: SPP prefetch failed ({exc}); "
                    "continuing with empty SPP map"
                )
        else:
            spp_map = {}
            logger.info("Funnel partial sync: using persisted orders for SPP enrichment")

        persisted_rows = 0
        last_persisted_day: date | None = None

        async def _persist_day(day: date, rows: list[FunnelRow]) -> None:
            nonlocal persisted_rows, last_persisted_day
            if not rows:
                return
            enrich_funnel_rows_with_spp(rows, spp_map)
            await db.upsert_rows(
                spreadsheet_id=spreadsheet_id,
                rows=rows,
                telegram_id=telegram_id,
            )
            persisted_rows += len(rows)
            last_persisted_day = day
            logger.info(
                f"Funnel PostgreSQL partial sync: {day.isoformat()} -> {len(rows)} rows "
                f"(persisted so far: {persisted_rows})"
            )

        try:
            funnel_rows = await FunnelService(
                wb_api_key,
                max_retry_wait_seconds=max_retry_wait_seconds,
            ).fetch(
                date_from,
                date_to,
                on_day_done=_persist_day,
            )
        except WBRetryLaterError:
            if allow_partial_on_rate_limit and persisted_rows > 0:
                logger.warning(
                    "Funnel PostgreSQL sync stopped by rate limit after partial success: "
                    f"{persisted_rows} rows already persisted"
                )
                if return_result:
                    return FunnelSyncResult(
                        rows_written=persisted_rows,
                        last_persisted_date=last_persisted_day,
                        completed=False,
                    )
                return persisted_rows
            raise

        logger.success(f"Funnel PostgreSQL sync complete: {len(funnel_rows)} rows")
        if return_result:
            return FunnelSyncResult(
                rows_written=len(funnel_rows),
                last_persisted_date=last_persisted_day,
                completed=True,
            )
        return len(funnel_rows)

    if fetch_spp:
        funnel_task = asyncio.create_task(FunnelService(wb_api_key).fetch(date_from, date_to))
        spp_task = asyncio.create_task(SppService(wb_api_key).fetch(date_from, date_to))
        funnel_rows, spp_map = await asyncio.gather(funnel_task, spp_task)
        enrich_funnel_rows_with_spp(funnel_rows, spp_map)
    else:
        funnel_rows = await FunnelService(wb_api_key).fetch(date_from, date_to)
        logger.info("Funnel sync: using persisted orders for SPP enrichment")

    await db.replace_period(
        spreadsheet_id=spreadsheet_id,
        date_from=date_from,
        date_to=date_to,
        rows=funnel_rows,
        telegram_id=telegram_id,
    )
    logger.success(f"Funnel PostgreSQL sync complete: {len(funnel_rows)} rows")
    if return_result:
        last_persisted_day = max((date.fromisoformat(row.date) for row in funnel_rows), default=None)
        return FunnelSyncResult(
            rows_written=len(funnel_rows),
            last_persisted_date=last_persisted_day,
            completed=True,
        )
    return len(funnel_rows)
