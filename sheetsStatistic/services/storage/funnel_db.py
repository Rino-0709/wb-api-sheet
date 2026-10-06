from __future__ import annotations

from datetime import date

from sqlalchemy import case, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import FunnelDaily
from database.session import get_session
from services.wildberries.schemas import FunnelRow

_POSTGRES_SAFE_BATCH_SIZE = 1000


async def _lock_spp(session, spreadsheet_id: str) -> None:
    # Serialise price enrichment with funnel writes, whichever stream finishes first.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                          {"key": "funnel-spp:" + spreadsheet_id})


async def _refresh_spp(session, spreadsheet_id: str, date_from: date, date_to: date) -> int:
    result = await session.execute(text("""
        WITH prices AS (
            SELECT report_date, nm_id, avg(finished_price) AS price, avg(spp) AS discount
            FROM supplier_order_raw
            WHERE spreadsheet_id = :sheet AND report_date BETWEEN :start AND :end
              AND NOT is_cancel AND finished_price > 0
            GROUP BY report_date, nm_id
        ), enriched AS (
            SELECT f.id, round(p.price::numeric, 2)::float AS price,
                CASE WHEN f.order_count > 0 AND f.order_sum > 0 THEN
                    greatest(0, round((100 * (1 - p.price / (f.order_sum / f.order_count)))::numeric, 2))::float
                ELSE round(p.discount::numeric, 2)::float END AS discount
            FROM funnel_daily f JOIN prices p USING (report_date, nm_id)
            WHERE f.spreadsheet_id = :sheet
        )
        UPDATE funnel_daily f SET spp_price = e.price, spp_discount = e.discount
        FROM enriched e WHERE f.id = e.id
          AND (f.spp_price IS DISTINCT FROM e.price OR f.spp_discount IS DISTINCT FROM e.discount)
    """), {"sheet": spreadsheet_id, "start": date_from, "end": date_to})
    return result.rowcount


def _row_to_payload(
    spreadsheet_id: str,
    row: FunnelRow,
    telegram_id: int | None = None,
) -> dict:
    return {
        "spreadsheet_id": spreadsheet_id,
        "telegram_id": telegram_id,
        "report_date": date.fromisoformat(row.date),
        "nm_id": row.nm_id,
        "vendor_code": row.vendor_code,
        "brand": row.brand,
        "subject": row.subject,
        "open_count": row.open_count,
        "cart_count": row.cart_count,
        "add_to_cart_pct": row.add_to_cart_pct,
        "cart_to_order_pct": row.cart_to_order_pct,
        "buyout_pct": row.buyout_pct,
        "stocks": row.stocks,
        "order_count": row.order_count,
        "order_sum": row.order_sum,
        "buyout_count": row.buyout_count,
        "buyout_sum": row.buyout_sum,
        "cancel_count": row.cancel_count,
        "cancel_sum": row.cancel_sum,
        "feedback_rating": row.feedback_rating,
        "spp_discount": row.spp_discount,
        "spp_price": row.spp_price,
    }


def _model_to_row(model: FunnelDaily) -> FunnelRow:
    return FunnelRow(
        nm_id=model.nm_id,
        vendor_code=model.vendor_code,
        brand=model.brand,
        subject=model.subject,
        date=model.report_date.isoformat(),
        open_count=model.open_count,
        cart_count=model.cart_count,
        add_to_cart_pct=model.add_to_cart_pct,
        cart_to_order_pct=model.cart_to_order_pct,
        buyout_pct=model.buyout_pct,
        stocks=model.stocks,
        order_count=model.order_count,
        order_sum=model.order_sum,
        buyout_count=model.buyout_count,
        buyout_sum=model.buyout_sum,
        cancel_count=model.cancel_count,
        cancel_sum=model.cancel_sum,
        feedback_rating=model.feedback_rating,
        spp_discount=model.spp_discount,
        spp_price=model.spp_price,
    )


class FunnelDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def refresh_spp_from_orders(
        self, spreadsheet_id: str, date_from: date = date.min, date_to: date = date.max,
    ) -> int:
        async with get_session() as session:
            await _lock_spp(session, spreadsheet_id)
            return await _refresh_spp(session, spreadsheet_id, date_from, date_to)

    async def replace_period(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        rows: list[FunnelRow],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        async with get_session() as session:
            await _lock_spp(session, spreadsheet_id)
            existing = (await session.execute(select(
                FunnelDaily.report_date, FunnelDaily.nm_id, FunnelDaily.spp_price, FunnelDaily.spp_discount,
            ).where(FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.report_date.between(date_from, date_to), FunnelDaily.spp_price > 0))).all()
            saved_prices = {(r.report_date, r.nm_id): r for r in existing}
            for payload in payloads:
                saved = saved_prices.get((payload["report_date"], payload["nm_id"]))
                if payload["spp_price"] <= 0 and saved is not None:
                    payload.update(spp_price=saved.spp_price, spp_discount=saved.spp_discount)
            await session.execute(
                delete(FunnelDaily).where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.report_date >= date_from,
                    FunnelDaily.report_date <= date_to,
                )
            )
            for batch_start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[batch_start : batch_start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                stmt = insert(FunnelDaily).values(batch)
                await session.execute(stmt)
            await _refresh_spp(session, spreadsheet_id, date_from, date_to)

    async def upsert_rows(
        self,
        spreadsheet_id: str,
        rows: list[FunnelRow],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        if not payloads:
            return
        async with get_session() as session:
            await _lock_spp(session, spreadsheet_id)
            for batch_start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[batch_start : batch_start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                stmt = insert(FunnelDaily).values(batch)
                update_cols = {
                    col: getattr(stmt.excluded, col)
                    for col in (
                        "telegram_id",
                        "vendor_code",
                        "brand",
                        "subject",
                        "open_count",
                        "cart_count",
                        "add_to_cart_pct",
                        "cart_to_order_pct",
                        "buyout_pct",
                        "stocks",
                        "order_count",
                        "order_sum",
                        "buyout_count",
                        "buyout_sum",
                        "cancel_count",
                        "cancel_sum",
                        "feedback_rating",
                        "spp_discount",
                        "spp_price",
                    )
                }
                for col in ("spp_price", "spp_discount"):
                    update_cols[col] = case(
                        (stmt.excluded.spp_price > 0, getattr(stmt.excluded, col)),
                        else_=getattr(FunnelDaily, col),
                    )
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_funnel_daily_sheet_date_nm",
                    set_=update_cols,
                )
                await session.execute(stmt)
            await _refresh_spp(session, spreadsheet_id,
                               min(p["report_date"] for p in payloads),
                               max(p["report_date"] for p in payloads))

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[FunnelRow]:
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.report_date >= date_from,
                    FunnelDaily.report_date <= date_to,
                )
                .order_by(
                    FunnelDaily.report_date.asc(),
                    FunnelDaily.nm_id.asc(),
                    FunnelDaily.vendor_code.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_rows_upto(
        self,
        spreadsheet_id: str,
        date_to: date,
    ) -> list[FunnelRow]:
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.report_date <= date_to,
                )
                .order_by(
                    FunnelDaily.report_date.asc(),
                    FunnelDaily.nm_id.asc(),
                    FunnelDaily.vendor_code.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_rows_upto_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
        date_to: date,
    ) -> list[FunnelRow]:
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.nm_id == int(nm_id or 0),
                    FunnelDaily.report_date <= date_to,
                )
                .order_by(FunnelDaily.report_date.asc(), FunnelDaily.id.asc())
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_rows_upto_nms(
        self,
        spreadsheet_id: str,
        nm_ids: list[int] | set[int],
        date_to: date,
    ) -> list[FunnelRow]:
        nm_id_set = {int(nm_id) for nm_id in (nm_ids or []) if int(nm_id or 0) > 0}
        if not nm_id_set:
            return []
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    FunnelDaily.nm_id.in_(sorted(nm_id_set)),
                    FunnelDaily.report_date <= date_to,
                )
                .order_by(
                    FunnelDaily.report_date.asc(),
                    FunnelDaily.nm_id.asc(),
                    FunnelDaily.vendor_code.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_unique_articles(
        self,
        spreadsheet_id: str,
    ) -> list[dict[str, object]]:
        """
        Return one representative row per nm_id for the spreadsheet.

        We intentionally take the latest known row per article so that vendorCode
        / subject are populated even if older rows had blanks.
        """
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(FunnelDaily.spreadsheet_id == spreadsheet_id)
                .order_by(
                    FunnelDaily.nm_id.asc(),
                    FunnelDaily.report_date.desc(),
                    FunnelDaily.id.desc(),
                )
                .distinct(FunnelDaily.nm_id)
            )
            models = list(result.scalars().all())

        return [
            {
                "nmId": model.nm_id,
                "vendorCode": model.vendor_code or "",
                "subjectName": model.subject or "",
                "brandName": model.brand or "",
            }
            for model in models
        ]

    async def get_article_by_vendor_code(
        self,
        spreadsheet_id: str,
        vendor_code: str,
    ) -> dict[str, object]:
        vendor_code = str(vendor_code or "").strip()
        if not vendor_code:
            return {}

        # WB API stores some vendor_codes with trailing/leading whitespace
        # (real examples: "ЖилетРозМ ", "набор_киндер с лабубой/кола\t\t").
        # The lookup needs to ignore any whitespace on either side —
        # otherwise the article is "lost", selected_nm_id stays 0, and
        # the РНП по SKU sheet shows zeros for an article that actually
        # has orders. PostgreSQL btrim() defaults to only stripping
        # ASCII spaces, so we pass the explicit whitespace set.
        async with get_session() as session:
            result = await session.execute(
                select(FunnelDaily)
                .where(
                    FunnelDaily.spreadsheet_id == spreadsheet_id,
                    func.btrim(FunnelDaily.vendor_code, " \t\n\r") == vendor_code,
                )
                .order_by(FunnelDaily.report_date.desc(), FunnelDaily.id.desc())
                .limit(1)
            )
            model = result.scalar_one_or_none()

        if model is None:
            return {}

        return {
            "nmId": model.nm_id,
            "vendorCode": (model.vendor_code or "").strip(),
            "subjectName": model.subject or "",
            "brandName": model.brand or "",
        }
