from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import AdCampaignDaily, AdCampaignFetchDay
from database.session import get_session
from services.wildberries.schemas import AdCampaignRow

_POSTGRES_SAFE_BATCH_SIZE = 1000


def _successful_fetch_day_payloads(
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
    telegram_id: int | None = None,
) -> list[dict]:
    if date_to < date_from:
        return []
    return [
        {
            "spreadsheet_id": spreadsheet_id,
            "telegram_id": telegram_id,
            "report_date": date_from + timedelta(days=offset),
        }
        for offset in range((date_to - date_from).days + 1)
    ]


def _row_to_payload(
    spreadsheet_id: str,
    row: AdCampaignRow,
    telegram_id: int | None = None,
) -> dict:
    return {
        "spreadsheet_id": spreadsheet_id,
        "telegram_id": telegram_id,
        "report_date": date.fromisoformat(row.date),
        "advert_id": row.advert_id,
        "nm_id": row.nm_id,
        "imt_id": row.imt_id,
        "nm_count": row.nm_count,
        "advert_type": row.advert_type,
        "cpm": row.cpm,
        "views": row.views,
        "ctr": row.ctr,
        "clicks": row.clicks,
        "cr": row.cr,
        "cpc": row.cpc,
        "spend": row.spend,
        "atbs": row.atbs,
        "basket_price": row.basket_price,
        "shks": row.shks,
        "order_price": row.order_price,
        "avg_price": row.avg_price,
        "sum_price": row.sum_price,
    }


def _model_to_row(model: AdCampaignDaily) -> AdCampaignRow:
    return AdCampaignRow(
        advert_id=model.advert_id,
        nm_id=model.nm_id,
        imt_id=model.imt_id,
        nm_count=model.nm_count,
        advert_type=model.advert_type,
        date=model.report_date.isoformat(),
        cpm=model.cpm,
        views=model.views,
        ctr=model.ctr,
        clicks=model.clicks,
        cr=model.cr,
        cpc=model.cpc,
        spend=model.spend,
        atbs=model.atbs,
        basket_price=model.basket_price,
        shks=model.shks,
        order_price=model.order_price,
        avg_price=model.avg_price,
        sum_price=model.sum_price,
    )


class AdCampaignsDbService:
    async def upsert_partial(self, spreadsheet_id: str, rows: list[AdCampaignRow]) -> None:
        # Unknown batches must neither erase old rows nor mark dates complete.
        payloads = [_row_to_payload(spreadsheet_id, row) for row in rows]
        async with get_session() as session:
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                stmt = insert(AdCampaignDaily).values(payloads[start:start + _POSTGRES_SAFE_BATCH_SIZE])
                await session.execute(stmt.on_conflict_do_update(
                    constraint="uq_ad_campaign_daily_sheet_date_ad_nm",
                    set_={key: getattr(stmt.excluded, key) for key in payloads[start]
                          if key not in {"spreadsheet_id", "report_date", "advert_id", "nm_id", "telegram_id"}}))

    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_period(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        rows: list[AdCampaignRow],
        telegram_id: int | None = None,
    ) -> None:
        payloads = [_row_to_payload(spreadsheet_id, row, telegram_id) for row in rows]
        fetched_days = _successful_fetch_day_payloads(
            spreadsheet_id,
            date_from,
            date_to,
            telegram_id,
        )
        async with get_session() as session:
            await session.execute(
                delete(AdCampaignDaily).where(
                    AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                    AdCampaignDaily.report_date >= date_from,
                    AdCampaignDaily.report_date <= date_to,
                )
            )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                await session.execute(insert(AdCampaignDaily).values(batch))
            if fetched_days:
                statement = insert(AdCampaignFetchDay).values(fetched_days)
                await session.execute(
                    statement.on_conflict_do_update(
                        constraint="uq_ad_campaign_fetch_day_sheet_date",
                        set_={
                            "telegram_id": statement.excluded.telegram_id,
                            "fetched_at": func.now(),
                        },
                    )
                )

    async def get_successful_dates(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> set[str]:
        async with get_session() as session:
            result = await session.execute(
                select(AdCampaignFetchDay.report_date).where(
                    AdCampaignFetchDay.spreadsheet_id == spreadsheet_id,
                    AdCampaignFetchDay.report_date >= date_from,
                    AdCampaignFetchDay.report_date <= date_to,
                )
            )
            return {report_date.isoformat() for report_date in result.scalars().all()}

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[AdCampaignRow]:
        async with get_session() as session:
            result = await session.execute(
                select(AdCampaignDaily)
                .where(
                    AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                    AdCampaignDaily.report_date >= date_from,
                    AdCampaignDaily.report_date <= date_to,
                )
                .order_by(
                    AdCampaignDaily.report_date.asc(),
                    AdCampaignDaily.advert_id.asc(),
                    AdCampaignDaily.nm_id.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_rows_for_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
        date_from: date,
        date_to: date,
    ) -> list[AdCampaignRow]:
        async with get_session() as session:
            result = await session.execute(
                select(AdCampaignDaily)
                .where(
                    AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                    AdCampaignDaily.nm_id == int(nm_id or 0),
                    AdCampaignDaily.report_date >= date_from,
                    AdCampaignDaily.report_date <= date_to,
                )
                .order_by(
                    AdCampaignDaily.report_date.asc(),
                    AdCampaignDaily.advert_id.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_rows_for_nms(
        self,
        spreadsheet_id: str,
        nm_ids: list[int] | set[int],
        date_from: date,
        date_to: date,
    ) -> list[AdCampaignRow]:
        nm_id_set = {int(nm_id) for nm_id in (nm_ids or []) if int(nm_id or 0) > 0}
        if not nm_id_set:
            return []
        async with get_session() as session:
            result = await session.execute(
                select(AdCampaignDaily)
                .where(
                    AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                    AdCampaignDaily.nm_id.in_(sorted(nm_id_set)),
                    AdCampaignDaily.report_date >= date_from,
                    AdCampaignDaily.report_date <= date_to,
                )
                .order_by(
                    AdCampaignDaily.report_date.asc(),
                    AdCampaignDaily.advert_id.asc(),
                    AdCampaignDaily.nm_id.asc(),
                )
            )
            models = list(result.scalars().all())
        return [_model_to_row(model) for model in models]

    async def get_spend_by_nm_for_periods(
        self,
        spreadsheet_id: str,
        compare_from: date,
        compare_to: date,
        current_from: date,
        current_to: date,
    ) -> tuple[dict[int, float], dict[int, float]]:
        window_start = min(compare_from, current_from)
        window_end = max(compare_to, current_to)
        async with get_session() as session:
            result = await session.execute(
                select(
                    AdCampaignDaily.nm_id,
                    func.sum(
                        case(
                            (
                                (AdCampaignDaily.report_date >= compare_from)
                                & (AdCampaignDaily.report_date <= compare_to),
                                AdCampaignDaily.spend,
                            ),
                            else_=0.0,
                        )
                    ).label("compare_spend"),
                    func.sum(
                        case(
                            (
                                (AdCampaignDaily.report_date >= current_from)
                                & (AdCampaignDaily.report_date <= current_to),
                                AdCampaignDaily.spend,
                            ),
                            else_=0.0,
                        )
                    ).label("current_spend"),
                )
                .where(
                    AdCampaignDaily.spreadsheet_id == spreadsheet_id,
                    AdCampaignDaily.report_date >= window_start,
                    AdCampaignDaily.report_date <= window_end,
                )
                .group_by(AdCampaignDaily.nm_id)
            )
            rows = result.all()

        compare: dict[int, float] = {}
        current: dict[int, float] = {}
        for nm_id, compare_spend, current_spend in rows:
            parsed_nm_id = int(nm_id or 0)
            if parsed_nm_id <= 0:
                continue
            compare[parsed_nm_id] = round(float(compare_spend or 0.0), 2)
            current[parsed_nm_id] = round(float(current_spend or 0.0), 2)
        return current, compare
