"""Persistence layer for WB finance detailed report rows.

Mirrors the pattern of ``paid_storage_db.py``: replace_period does a
transactional delete+insert for the given window, get_rows returns dicts
for the aggregator, and last_success_at / last_pending_cursor support the
scheduler's rate-limit decisions.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import case, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import FinanceDetailedDaily, FinanceFetchLog
from database.session import get_session
from services.wb_commission import UnsupportedCommissionOperation, sale_fee_expressions

_POSTGRES_SAFE_BATCH_SIZE = 300


def _money(value: Any) -> float:
    """Parse WB money strings like '1 234,56' or '1234.56' into float."""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) >= 10:
        text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:26], fmt)
        except ValueError:
            continue
    return None


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert a raw WB finance response row into DB-ready values."""
    return {
        "report_id": int(row.get("reportId") or 0),
        "report_date": _parse_date(row.get("rrDate")) or _parse_date(row.get("dateFrom")),
        "date_from": _parse_date(row.get("dateFrom")),
        "date_to": _parse_date(row.get("dateTo")),
        "create_date": _parse_date(row.get("createDate")),
        "report_type": int(row.get("reportType") or 0),
        "rrd_id": int(row.get("rrdId") or 0),
        "nm_id": int(row.get("nmId") or 0),
        "vendor_code": str(row.get("vendorCode") or ""),
        "doc_type_name": str(row.get("docTypeName") or ""),
        "seller_oper_name": str(row.get("sellerOperName") or ""),
        "quantity": float(row.get("quantity") or 0),
        "retail_amount": _money(row.get("retailAmount")),
        "retail_price_with_disc": _money(row.get("retailPriceWithDisc")),
        "rr_date": _parse_date(row.get("rrDate")),
        "ppvz_sales_commission": _money(row.get("ppvzSalesCommission")),
        "for_pay": _money(row.get("forPay")),
        "ppvz_reward": _money(row.get("ppvzReward")),
        "acquiring_fee": _money(row.get("acquiringFee")),
        "vw": _money(row.get("vw")),
        "vw_nds": _money(row.get("vwNds")),
        "penalty": _money(row.get("penalty")),
        "additional_payment": _money(row.get("additionalPayment")),
        "rebill_logistic_cost": _money(row.get("rebillLogisticCost")),
        "paid_storage": _money(row.get("paidStorage")),
        "paid_acceptance": _money(row.get("paidAcceptance")),
        "deduction": _money(row.get("deduction")),
        "delivery_service": _money(row.get("deliveryService")),
        "delivery_amount": int(float(row.get("deliveryAmount") or 0)),
        "return_amount": int(float(row.get("returnAmount") or 0)),
        "cashback_amount": _money(row.get("cashbackAmount")),
        "cashback_discount": _money(row.get("cashbackDiscount")),
        "cashback_commission_change": _money(row.get("cashbackCommissionChange")),
    }


class FinanceDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_period(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
        *,
        replace_existing: bool = True,
    ) -> int:
        """Delete existing rows for the window and insert fresh ones.

        Uses ``rr_date`` (the WB operation date) as the window boundary,
        matching the aggregator's semantics.
        """
        payloads: list[dict[str, Any]] = []
        for row in rows:
            normalized = _normalize_row(row)
            if normalized["report_date"] is None or normalized["nm_id"] <= 0:
                continue
            payloads.append(
                {
                    "spreadsheet_id": spreadsheet_id,
                    "telegram_id": telegram_id,
                    **normalized,
                }
            )

        async with get_session() as session:
            if replace_existing:
                await session.execute(
                    delete(FinanceDetailedDaily).where(
                        FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                        FinanceDetailedDaily.rr_date >= date_from,
                        FinanceDetailedDaily.rr_date <= date_to,
                    )
                )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                stmt = insert(FinanceDetailedDaily).values(batch)
                stmt = stmt.on_conflict_do_nothing(
                    constraint="uq_finance_detailed_daily_sheet_rrd"
                )
                await session.execute(stmt)
        return len(payloads)

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        """Return finance rows for the aggregator, keyed by rr_date."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceDetailedDaily)
                .where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.rr_date >= date_from,
                    FinanceDetailedDaily.rr_date <= date_to,
                )
                .order_by(
                    FinanceDetailedDaily.rr_date.asc(),
                    FinanceDetailedDaily.nm_id.asc(),
                    FinanceDetailedDaily.rrd_id.asc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for m in models:
            rows.append({
                "rrDate": m.rr_date.isoformat() if m.rr_date else "",
                "nmId": m.nm_id,
                "vendorCode": m.vendor_code,
                "docTypeName": m.doc_type_name,
                "sellerOperName": m.seller_oper_name,
                "quantity": m.quantity,
                "retailPriceWithDisc": m.retail_price_with_disc,
                "retailAmount": m.retail_amount,
                "ppvzReward": m.ppvz_reward,
                "ppvzSalesCommission": m.ppvz_sales_commission,
                "forPay": m.for_pay,
                "deliveryService": m.delivery_service,
                "deliveryAmount": m.delivery_amount,
                "returnAmount": m.return_amount,
                "rebillLogisticCost": m.rebill_logistic_cost,
                "paidAcceptance": m.paid_acceptance,
                "acquiringFee": m.acquiring_fee,
                "vw": m.vw,
                "vwNds": m.vw_nds,
                "paidStorage": m.paid_storage,
            })
        return rows

    async def get_rows_for_nm(
        self,
        spreadsheet_id: str,
        nm_id: int,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        """Return finance rows for one nm_id, keyed by rr_date."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceDetailedDaily)
                .where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.nm_id == nm_id,
                    FinanceDetailedDaily.rr_date >= date_from,
                    FinanceDetailedDaily.rr_date <= date_to,
                )
                .order_by(
                    FinanceDetailedDaily.rr_date.asc(),
                    FinanceDetailedDaily.rrd_id.asc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for m in models:
            rows.append({
                "rrDate": m.rr_date.isoformat() if m.rr_date else "",
                "nmId": m.nm_id,
                "vendorCode": m.vendor_code,
                "docTypeName": m.doc_type_name,
                "sellerOperName": m.seller_oper_name,
                "quantity": m.quantity,
                "retailPriceWithDisc": m.retail_price_with_disc,
                "retailAmount": m.retail_amount,
                "ppvzReward": m.ppvz_reward,
                "ppvzSalesCommission": m.ppvz_sales_commission,
                "forPay": m.for_pay,
                "deliveryService": m.delivery_service,
                "deliveryAmount": m.delivery_amount,
                "returnAmount": m.return_amount,
                "rebillLogisticCost": m.rebill_logistic_cost,
                "paidAcceptance": m.paid_acceptance,
                "acquiringFee": m.acquiring_fee,
                "vw": m.vw,
                "vwNds": m.vw_nds,
                "paidStorage": m.paid_storage,
            })
        return rows

    async def get_rows_for_nms(
        self,
        spreadsheet_id: str,
        nm_ids: set[int] | list[int],
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        """Return finance rows for multiple nm_ids, keyed by rr_date."""
        nm_id_set = {int(nm_id) for nm_id in nm_ids if int(nm_id) > 0}
        if not nm_id_set:
            return []

        async with get_session() as session:
            result = await session.execute(
                select(FinanceDetailedDaily)
                .where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.nm_id.in_(nm_id_set),
                    FinanceDetailedDaily.rr_date >= date_from,
                    FinanceDetailedDaily.rr_date <= date_to,
                )
                .order_by(
                    FinanceDetailedDaily.rr_date.asc(),
                    FinanceDetailedDaily.nm_id.asc(),
                    FinanceDetailedDaily.rrd_id.asc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for m in models:
            rows.append({
                "rrDate": m.rr_date.isoformat() if m.rr_date else "",
                "nmId": m.nm_id,
                "vendorCode": m.vendor_code,
                "docTypeName": m.doc_type_name,
                "sellerOperName": m.seller_oper_name,
                "quantity": m.quantity,
                "retailPriceWithDisc": m.retail_price_with_disc,
                "retailAmount": m.retail_amount,
                "ppvzReward": m.ppvz_reward,
                "ppvzSalesCommission": m.ppvz_sales_commission,
                "forPay": m.for_pay,
                "deliveryService": m.delivery_service,
                "deliveryAmount": m.delivery_amount,
                "returnAmount": m.return_amount,
                "rebillLogisticCost": m.rebill_logistic_cost,
                "paidAcceptance": m.paid_acceptance,
                "acquiringFee": m.acquiring_fee,
                "vw": m.vw,
                "vwNds": m.vw_nds,
                "paidStorage": m.paid_storage,
            })
        return rows

    async def get_metrics_by_nm_for_periods(
        self,
        spreadsheet_id: str,
        compare_from: date,
        compare_to: date,
        current_from: date,
        current_to: date,
    ) -> tuple[dict[int, dict[str, float]], dict[int, dict[str, float]]]:
        window_start = min(compare_from, current_from)
        window_end = max(compare_to, current_to)
        commission, acquiring, unsupported = sale_fee_expressions(FinanceDetailedDaily)

        def _period_sum(column, date_from: date, date_to: date):
            return func.sum(
                case(
                    (
                        (FinanceDetailedDaily.rr_date >= date_from)
                        & (FinanceDetailedDaily.rr_date <= date_to),
                        column,
                    ),
                    else_=0.0,
                )
            )

        current_sale_qty = case((FinanceDetailedDaily.doc_type_name == "Продажа", FinanceDetailedDaily.quantity), else_=0.0)
        current_return_qty = case((FinanceDetailedDaily.doc_type_name == "Возврат", FinanceDetailedDaily.quantity), else_=0.0)
        current_sale_sum = case(
            (FinanceDetailedDaily.doc_type_name == "Продажа", FinanceDetailedDaily.retail_price_with_disc * FinanceDetailedDaily.quantity),
            else_=0.0,
        )
        current_return_sum = case(
            (FinanceDetailedDaily.doc_type_name == "Возврат", FinanceDetailedDaily.retail_price_with_disc * FinanceDetailedDaily.quantity),
            else_=0.0,
        )

        async with get_session() as session:
            invalid = await session.execute(
                select(FinanceDetailedDaily.seller_oper_name).where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.rr_date >= window_start,
                    FinanceDetailedDaily.rr_date <= window_end,
                    unsupported,
                ).limit(1)
            )
            if invalid.first() is not None:
                raise UnsupportedCommissionOperation("Unclassified sale fees in finance period")
            result = await session.execute(
                select(
                    FinanceDetailedDaily.nm_id,
                    _period_sum(commission, compare_from, compare_to).label("compare_commission"),
                    _period_sum(FinanceDetailedDaily.delivery_service, compare_from, compare_to).label("compare_logistics"),
                    _period_sum(FinanceDetailedDaily.paid_acceptance, compare_from, compare_to).label("compare_acceptance"),
                    _period_sum(acquiring, compare_from, compare_to).label("compare_acquiring"),
                    _period_sum(FinanceDetailedDaily.for_pay, compare_from, compare_to).label("compare_for_pay"),
                    (_period_sum(current_sale_qty, compare_from, compare_to) - _period_sum(current_return_qty, compare_from, compare_to)).label("compare_buyouts_qty"),
                    (_period_sum(current_sale_sum, compare_from, compare_to) - _period_sum(current_return_sum, compare_from, compare_to)).label("compare_buyout_sum"),
                    _period_sum(commission, current_from, current_to).label("current_commission"),
                    _period_sum(FinanceDetailedDaily.delivery_service, current_from, current_to).label("current_logistics"),
                    _period_sum(FinanceDetailedDaily.paid_acceptance, current_from, current_to).label("current_acceptance"),
                    _period_sum(acquiring, current_from, current_to).label("current_acquiring"),
                    _period_sum(FinanceDetailedDaily.for_pay, current_from, current_to).label("current_for_pay"),
                    (_period_sum(current_sale_qty, current_from, current_to) - _period_sum(current_return_qty, current_from, current_to)).label("current_buyouts_qty"),
                    (_period_sum(current_sale_sum, current_from, current_to) - _period_sum(current_return_sum, current_from, current_to)).label("current_buyout_sum"),
                )
                .where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.rr_date >= window_start,
                    FinanceDetailedDaily.rr_date <= window_end,
                )
                .group_by(FinanceDetailedDaily.nm_id)
            )
            rows = result.all()

        def _pack(
            commission: float,
            logistics: float,
            acceptance: float,
            acquiring: float,
            for_pay: float,
            buyouts_qty: float,
            buyout_sum_after_spp: float,
        ) -> dict[str, float]:
            return {
                "commission_rub": float(commission or 0.0),
                "logistics_rub": float(logistics or 0.0),
                "acceptance_rub": float(acceptance or 0.0),
                "acquiring_rub": float(acquiring or 0.0),
                "for_pay_rub": float(for_pay or 0.0),
                "buyouts_qty": float(buyouts_qty or 0.0),
                "buyout_sum_after_spp": float(buyout_sum_after_spp or 0.0),
            }

        compare: dict[int, dict[str, float]] = {}
        current: dict[int, dict[str, float]] = {}
        for row in rows:
            parsed_nm_id = int(row[0] or 0)
            if parsed_nm_id <= 0:
                continue
            compare[parsed_nm_id] = _pack(*row[1:8])
            current[parsed_nm_id] = _pack(*row[8:15])
        return current, compare

    async def last_success_at(self, spreadsheet_id: str) -> datetime | None:
        """Return the timestamp of the last successful finance fetch."""
        async with get_session() as session:
            result = await session.execute(
                select(func.max(FinanceFetchLog.completed_at)).where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.status == "ok",
                )
            )
            return result.scalar_one_or_none()

    async def recent_call_times(
        self,
        spreadsheet_id: str,
        *,
        since: datetime,
    ) -> list[datetime]:
        """Return started_at timestamps for finance calls since ``since``."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceFetchLog.started_at).where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.started_at >= since,
                )
            )
            return [row[0] for row in result.all() if row[0] is not None]

    async def last_retry_after(
        self,
        spreadsheet_id: str,
    ) -> tuple[float | None, datetime | None]:
        """Return the last retry-after metadata for the spreadsheet."""
        async with get_session() as session:
            result = await session.execute(
                select(
                    FinanceFetchLog.retry_after_seconds,
                    FinanceFetchLog.started_at,
                )
                .where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.status == "retry_after",
                    FinanceFetchLog.retry_after_seconds.is_not(None),
                )
                .order_by(FinanceFetchLog.started_at.desc())
                .limit(1)
            )
            row = result.first()
            if row is None:
                return None, None
            return row[0], row[1]

    async def last_pending_cursor(self, spreadsheet_id: str) -> int | None:
        """Return the rrdId cursor from the last incomplete pagination, if any."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceFetchLog.rrd_id_to)
                .where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.status.in_(("pagination_stopped", "retry_after")),
                    FinanceFetchLog.rrd_id_to > 0,
                )
                .order_by(FinanceFetchLog.started_at.desc())
                .limit(1)
            )
            return result.scalar_one_or_none()

    async def detailed_resume_state(
        self, spreadsheet_id: str, *, date_from: date, date_to: date, period: str,
    ) -> tuple[int, bool]:
        """Resume only persisted pages of this exact window and report type."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceFetchLog.rrd_id_to, FinanceFetchLog.status)
                .where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.date_from == date_from,
                    FinanceFetchLog.date_to == date_to,
                    FinanceFetchLog.request_kind == period,
                    FinanceFetchLog.status.in_(("ok", "pagination_stopped", "retry_after")),
                )
                .order_by(FinanceFetchLog.started_at.desc(), FinanceFetchLog.id.desc())
                .limit(1)
            )
            row = result.first()
            return (int(row[0] or 0), row[1] == "ok") if row else (0, False)

    async def has_completed_request(
        self,
        spreadsheet_id: str,
        *,
        date_from: date,
        date_to: date,
        request_kinds: list[str] | tuple[str, ...],
    ) -> bool:
        """Return True when the exact period has a completed finance fetch log."""
        kinds = [str(kind).strip() for kind in request_kinds if str(kind).strip()]
        if not kinds:
            return False
        async with get_session() as session:
            result = await session.execute(
                select(FinanceFetchLog.id)
                .where(
                    FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                    FinanceFetchLog.date_from == date_from,
                    FinanceFetchLog.date_to == date_to,
                    FinanceFetchLog.status == "ok",
                    FinanceFetchLog.request_kind.in_(kinds),
                )
                .limit(1)
            )
            return result.scalar_one_or_none() is not None

    async def last_completed_request_date_to(
        self,
        spreadsheet_id: str,
        *,
        request_kinds: list[str] | tuple[str, ...],
        min_date_to: date | None = None,
    ) -> date | None:
        """Return the latest successful request end-date for the given kinds."""
        kinds = [str(kind).strip() for kind in request_kinds if str(kind).strip()]
        if not kinds:
            return None
        async with get_session() as session:
            conditions = [
                FinanceFetchLog.spreadsheet_id == spreadsheet_id,
                FinanceFetchLog.status == "ok",
                FinanceFetchLog.request_kind.in_(kinds),
                FinanceFetchLog.date_to.is_not(None),
            ]
            if min_date_to is not None:
                conditions.append(FinanceFetchLog.date_to >= min_date_to)
            result = await session.execute(
                select(func.max(FinanceFetchLog.date_to)).where(*conditions)
            )
            return result.scalar_one_or_none()

    async def log_start(
        self,
        spreadsheet_id: str,
        *,
        request_kind: str = "initial",
        date_from: date | None = None,
        date_to: date | None = None,
        rrd_id_from: int = 0,
        telegram_id: int | None = None,
    ) -> int:
        """Record the start of a finance API call. Returns the log row id."""
        async with get_session() as session:
            row = FinanceFetchLog(
                spreadsheet_id=spreadsheet_id,
                telegram_id=telegram_id,
                request_kind=request_kind,
                date_from=date_from,
                date_to=date_to,
                rrd_id_from=rrd_id_from,
                status="started",
            )
            session.add(row)
            await session.flush()
            log_id = row.id
        return log_id

    async def log_complete(
        self,
        log_id: int,
        *,
        status: str = "ok",
        rrd_id_to: int = 0,
        pages: int = 0,
        rows_written: int = 0,
        http_status: int | None = None,
        retry_after_seconds: float | None = None,
        error_message: str | None = None,
    ) -> None:
        """Update a log entry on completion."""
        async with get_session() as session:
            result = await session.execute(
                select(FinanceFetchLog).where(FinanceFetchLog.id == log_id)
            )
            row = result.scalar_one_or_none()
            if row is None:
                return
            row.status = status
            row.rrd_id_to = rrd_id_to
            row.pages = pages
            row.rows_written = rows_written
            row.http_status = http_status
            row.retry_after_seconds = retry_after_seconds
            row.error_message = error_message
            row.completed_at = func.now()
