from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import SupplierSaleRaw
from database.session import get_session
from services.wildberries.schemas import SaleEventRow

_POSTGRES_SAFE_BATCH_SIZE = 1000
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
    row: SaleEventRow,
    telegram_id: int | None = None,
) -> dict:
    sale_dt = _parse_wb_datetime(row.sale_datetime)
    if sale_dt is None:
        raise ValueError("sale_datetime is required for raw sale rows")
    last_change_dt = _parse_wb_datetime(row.last_change_datetime) or sale_dt
    # Trim text fields. Same reasoning as in orders_raw_db._row_to_payload —
    # WB returns trailing whitespace on some seller articles.
    def _t(value: str | None) -> str:
        return (value or "").strip()
    return {
        "spreadsheet_id": spreadsheet_id,
        "telegram_id": telegram_id,
        "report_date": sale_dt.date(),
        "sale_datetime": sale_dt,
        "last_change_datetime": last_change_dt,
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
        "payment_sale_amount": row.payment_sale_amount,
        "for_pay": row.for_pay,
        "finished_price": row.finished_price,
        "price_with_disc": row.price_with_disc,
        "sale_id": _t(row.sale_id),
        "sticker": _t(row.sticker),
        "g_number": _t(row.g_number),
        "srid": _t(row.srid),
    }


def _model_to_row(model: SupplierSaleRaw) -> SaleEventRow:
    return SaleEventRow(
        sale_datetime=model.sale_datetime.isoformat(),
        last_change_datetime=model.last_change_datetime.isoformat(),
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
        payment_sale_amount=model.payment_sale_amount,
        for_pay=model.for_pay,
        finished_price=model.finished_price,
        price_with_disc=model.price_with_disc,
        sale_id=model.sale_id,
        sticker=model.sticker,
        g_number=model.g_number,
        srid=model.srid,
    )


class SalesRawDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def upsert_rows(
        self,
        spreadsheet_id: str,
        rows: list[SaleEventRow],
        telegram_id: int | None = None,
    ) -> int:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows if row.sale_id]
        if not payloads:
            return 0
        async with get_session() as session:
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                stmt = insert(SupplierSaleRaw).values(batch)
                excluded = stmt.excluded
                await session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["spreadsheet_id", "sale_id"],
                        set_={
                            "telegram_id": excluded.telegram_id,
                            "report_date": excluded.report_date,
                            "sale_datetime": excluded.sale_datetime,
                            "last_change_datetime": excluded.last_change_datetime,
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
                            "spp": excluded.spp,
                            "payment_sale_amount": excluded.payment_sale_amount,
                            "for_pay": excluded.for_pay,
                            "finished_price": excluded.finished_price,
                            "price_with_disc": excluded.price_with_disc,
                            "sticker": excluded.sticker,
                            "g_number": excluded.g_number,
                            "srid": excluded.srid,
                            "updated_at": datetime.now(timezone.utc),
                        },
                    )
                )
        return len(payloads)

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[SaleEventRow]:
        async with get_session() as session:
            result = await session.execute(
                select(SupplierSaleRaw)
                .where(
                    SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                    SupplierSaleRaw.report_date >= date_from,
                    SupplierSaleRaw.report_date <= date_to,
                )
                .order_by(
                    SupplierSaleRaw.sale_datetime.asc(),
                    SupplierSaleRaw.nm_id.asc(),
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
                select(SupplierSaleRaw.last_change_datetime)
                .where(SupplierSaleRaw.spreadsheet_id == spreadsheet_id)
                .order_by(SupplierSaleRaw.last_change_datetime.desc())
                .limit(1)
            )
            return result.scalar_one_or_none()
