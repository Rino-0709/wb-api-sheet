from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select

from database.models import SupplierOrderRaw, SupplierSaleRaw
from database.session import get_session

_MSK = timezone(timedelta(hours=3))


@dataclass
class RnpEventDayMetrics:
    buyout_count: int = 0
    buyout_sum: float = 0.0
    cancel_count: int = 0
    cancel_sum: float = 0.0


@dataclass
class RnpEventMetricsResult:
    metrics: dict[str, dict[int, RnpEventDayMetrics]]
    covered_days: set[str]


def _empty_nm_day_map() -> dict[str, dict[int, RnpEventDayMetrics]]:
    return defaultdict(lambda: defaultdict(RnpEventDayMetrics))


class RnpEventMetricsService:
    async def build_metrics(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        *,
        nm_ids: set[int] | None = None,
    ) -> dict[str, dict[int, RnpEventDayMetrics]]:
        result = await self.build_metrics_with_coverage(
            spreadsheet_id,
            date_from,
            date_to,
            nm_ids=nm_ids,
        )
        return result.metrics

    async def build_metrics_with_coverage(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        *,
        nm_ids: set[int] | None = None,
    ) -> RnpEventMetricsResult:
        nm_id_set = {int(nm_id) for nm_id in (nm_ids or set()) if int(nm_id) > 0}
        metrics = _empty_nm_day_map()
        covered_days: set[str] = set()
        if date_to < date_from:
            return RnpEventMetricsResult(metrics=metrics, covered_days=covered_days)

        async with get_session() as session:
            sales_filters = [
                SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                SupplierSaleRaw.report_date >= date_from,
                SupplierSaleRaw.report_date <= date_to,
                ~SupplierSaleRaw.sale_id.startswith("R"),
            ]
            if nm_id_set:
                sales_filters.append(SupplierSaleRaw.nm_id.in_(nm_id_set))

            sales_result = await session.execute(
                select(SupplierSaleRaw.report_date, SupplierSaleRaw.nm_id, SupplierSaleRaw.finished_price)
                .where(*sales_filters)
            )
            sales_rows = sales_result.all()

            order_day_filters = [
                SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                SupplierOrderRaw.report_date >= date_from,
                SupplierOrderRaw.report_date <= date_to,
            ]
            if nm_id_set:
                order_day_filters.append(SupplierOrderRaw.nm_id.in_(nm_id_set))
            order_day_result = await session.execute(
                select(SupplierOrderRaw.report_date)
                .where(*order_day_filters)
                .distinct()
            )
            order_days = order_day_result.scalars().all()

            cancel_start = datetime.combine(date_from, time.min, tzinfo=_MSK)
            cancel_end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=_MSK)
            cancel_filters = [
                SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                SupplierOrderRaw.is_cancel.is_(True),
                SupplierOrderRaw.cancel_datetime.is_not(None),
                SupplierOrderRaw.cancel_datetime >= cancel_start,
                SupplierOrderRaw.cancel_datetime < cancel_end,
            ]
            if nm_id_set:
                cancel_filters.append(SupplierOrderRaw.nm_id.in_(nm_id_set))

            cancel_result = await session.execute(
                select(
                    SupplierOrderRaw.cancel_datetime,
                    SupplierOrderRaw.nm_id,
                    SupplierOrderRaw.finished_price,
                ).where(*cancel_filters)
            )
            cancel_rows = cancel_result.all()

        for report_date, nm_id, finished_price in sales_rows:
            if not report_date or not nm_id:
                continue
            covered_days.add(report_date.isoformat())
            day = metrics[report_date.isoformat()][int(nm_id)]
            day.buyout_count += 1
            day.buyout_sum += float(finished_price or 0.0)

        for report_date in order_days:
            if report_date:
                covered_days.add(report_date.isoformat())

        for cancel_datetime, nm_id, finished_price in cancel_rows:
            if not cancel_datetime or not nm_id:
                continue
            cancel_day = cancel_datetime.astimezone(_MSK).date()
            covered_days.add(cancel_day.isoformat())
            day = metrics[cancel_day.isoformat()][int(nm_id)]
            day.cancel_count += 1
            day.cancel_sum += float(finished_price or 0.0)

        return RnpEventMetricsResult(metrics=metrics, covered_days=covered_days)
