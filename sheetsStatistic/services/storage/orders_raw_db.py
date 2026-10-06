from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import SupplierOrderRaw
from database.session import get_session
from services.wildberries.schemas import OrderEventRow

_POSTGRES_SAFE_BATCH_SIZE = 500
_MSK = timezone(timedelta(hours=3))


def _parse_wb_datetime(value: str) -> datetime | None:
    if not value or value == "0001-01-01T00:00:00":
        return None
    normalized = value.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_MSK)
    return dt


def _row_to_payload(
    spreadsheet_id: str,
    row: OrderEventRow,
    telegram_id: int | None = None,
) -> dict:
    order_dt = _parse_wb_datetime(row.order_datetime)
    if order_dt is None:
        raise ValueError("order_datetime is required for raw order rows")
    last_change_dt = _parse_wb_datetime(row.last_change_datetime) or order_dt
    cancel_dt = _parse_wb_datetime(row.cancel_datetime)
    # Trim text fields. WB API sometimes returns the seller article with
    # trailing whitespace/tabs (e.g. "ЖилетРозМ ", "...\t\t"); if we
    # store those raw, downstream filters that compare against a UI-level
    # trimmed value (heatmap, РНП по SKU dropdowns) silently miss the
    # rows. Normalising on the way in keeps DB clean for new data.
    def _t(value: str | None) -> str:
        return (value or "").strip()
    return {
        "spreadsheet_id": spreadsheet_id,
        "telegram_id": telegram_id,
        "report_date": order_dt.date(),
        "order_datetime": order_dt,
        "last_change_datetime": last_change_dt,
        "cancel_datetime": cancel_dt,
        "warehouse_name": _t(row.warehouse_name),
        "warehouse_type": _t(row.warehouse_type),
        "country_name": _t(row.country_name),
        "oblast_okrug_name": _t(row.oblast_okrug_name),
        "region_name": _t(row.region_name),
        "supplier_article": _t(row.seller_code),
        "nm_id": row.nm_id,
        "barcode": _t(row.barcode),
        "category": _t(row.category),
        "subject": _t(row.subject),
        "brand": _t(row.brand),
        "tech_size": _t(row.tech_size),
        "income_id": row.income_id,
        "is_supply": row.is_supply,
        "is_realization": row.is_realization,
        "total_price": row.total_price,
        "discount_percent": row.discount_percent,
        "spp": row.spp,
        "finished_price": row.finished_price,
        "price_with_disc": row.price_with_disc,
        "is_cancel": row.is_cancel,
        "sticker": _t(row.sticker),
        "g_number": _t(row.g_number),
        "srid": _t(row.srid),
    }


def _model_to_row(model: SupplierOrderRaw) -> OrderEventRow:
    return OrderEventRow(
        order_datetime=model.order_datetime.isoformat(),
        last_change_datetime=model.last_change_datetime.isoformat(),
        cancel_datetime=model.cancel_datetime.isoformat() if model.cancel_datetime else "",
        warehouse_name=model.warehouse_name,
        warehouse_type=model.warehouse_type,
        country_name=model.country_name,
        oblast_okrug_name=model.oblast_okrug_name,
        region_name=model.region_name,
        seller_code=model.supplier_article,
        nm_id=model.nm_id,
        barcode=model.barcode,
        category=model.category,
        subject=model.subject,
        brand=model.brand,
        tech_size=model.tech_size,
        income_id=model.income_id,
        is_supply=model.is_supply,
        is_realization=model.is_realization,
        total_price=model.total_price,
        discount_percent=model.discount_percent,
        spp=model.spp,
        finished_price=model.finished_price,
        price_with_disc=model.price_with_disc,
        is_cancel=model.is_cancel,
        sticker=model.sticker,
        g_number=model.g_number,
        srid=model.srid,
    )


class OrdersRawDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def upsert_rows(
        self,
        spreadsheet_id: str,
        rows: list[OrderEventRow],
        telegram_id: int | None = None,
    ) -> int:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows if row.srid]
        latest = {}
        for payload in payloads:
            old = latest.get(payload["srid"])
            if old is None or payload["last_change_datetime"] >= old["last_change_datetime"]:
                latest[payload["srid"]] = payload
        payloads = list(latest.values())
        if not payloads:
            return 0
        async with get_session() as session:
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                stmt = insert(SupplierOrderRaw).values(batch)
                excluded = stmt.excluded
                await session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["spreadsheet_id", "srid"],
                        set_={
                            "telegram_id": excluded.telegram_id,
                            "report_date": excluded.report_date,
                            "order_datetime": excluded.order_datetime,
                            "last_change_datetime": excluded.last_change_datetime,
                            "cancel_datetime": excluded.cancel_datetime,
                            "warehouse_name": excluded.warehouse_name,
                            "warehouse_type": excluded.warehouse_type,
                            "country_name": excluded.country_name,
                            "oblast_okrug_name": excluded.oblast_okrug_name,
                            "region_name": excluded.region_name,
                            "supplier_article": excluded.supplier_article,
                            "nm_id": excluded.nm_id,
                            "barcode": excluded.barcode,
                            "category": excluded.category,
                            "subject": excluded.subject,
                            "brand": excluded.brand,
                            "tech_size": excluded.tech_size,
                            "income_id": excluded.income_id,
                            "is_supply": excluded.is_supply,
                            "is_realization": excluded.is_realization,
                            "total_price": excluded.total_price,
                            "discount_percent": excluded.discount_percent,
                            "spp": case((excluded.finished_price > 0, excluded.spp), else_=SupplierOrderRaw.spp),
                            "finished_price": case((excluded.finished_price > 0, excluded.finished_price), else_=SupplierOrderRaw.finished_price),
                            "price_with_disc": excluded.price_with_disc,
                            "is_cancel": excluded.is_cancel,
                            "sticker": excluded.sticker,
                            "g_number": excluded.g_number,
                            "updated_at": datetime.now(timezone.utc),
                        },
                        where=excluded.last_change_datetime >= SupplierOrderRaw.last_change_datetime,
                    )
                )
        return len(payloads)

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[OrderEventRow]:
        async with get_session() as session:
            result = await session.execute(
                select(SupplierOrderRaw)
                .where(
                    SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                    SupplierOrderRaw.report_date >= date_from,
                    SupplierOrderRaw.report_date <= date_to,
                )
                .order_by(
                    SupplierOrderRaw.order_datetime.asc(),
                    SupplierOrderRaw.nm_id.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_latest_last_change_datetime(
        self,
        spreadsheet_id: str,
    ) -> datetime | None:
        async with get_session() as session:
            result = await session.execute(
                select(SupplierOrderRaw.last_change_datetime)
                .where(SupplierOrderRaw.spreadsheet_id == spreadsheet_id)
                .order_by(SupplierOrderRaw.last_change_datetime.desc())
                .limit(1)
            )
            return result.scalar_one_or_none()
