from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from database.engine import create_tables
from database.models import FinanceDetailedDaily
from database.session import get_session

# finance_detailed rows are wide (~90 columns), so asyncpg hits the
# 32767-parameter cap long before 1000 rows. Keep the batch conservative.
_POSTGRES_SAFE_BATCH_SIZE = 250


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    if len(text) >= 10:
        text = text[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _to_float(value: Any) -> float:
    if value in ("", None):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: Any) -> int:
    if value in ("", None):
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _normalize_row(row: dict[str, Any]) -> dict[str, Any] | None:
    report_date = _parse_date(row.get("rrDate"))
    rrd_id = _to_int(row.get("rrdId"))
    if report_date is None or rrd_id <= 0:
        return None
    return {
        "report_id": _to_int(row.get("reportId")),
        "report_date": report_date,
        "date_from": _parse_date(row.get("dateFrom")),
        "date_to": _parse_date(row.get("dateTo")),
        "create_date": _parse_date(row.get("createDate")),
        "rrd_id": rrd_id,
        "report_type": _to_int(row.get("reportType")),
        "nm_id": _to_int(row.get("nmId")),
        "vendor_code": str(row.get("vendorCode", "") or ""),
        "seller_oper_name": str(row.get("sellerOperName", "") or ""),
        "doc_type_name": str(row.get("docTypeName", "") or ""),
        "quantity": _to_float(row.get("quantity")),
        "retail_amount": _to_float(row.get("retailAmount")),
        "retail_price_with_disc": _to_float(row.get("retailPriceWithDisc")),
        "rr_date": report_date,
        "ppvz_sales_commission": _to_float(row.get("ppvzSalesCommission")),
        "for_pay": _to_float(row.get("forPay")),
        "acquiring_fee": _to_float(row.get("acquiringFee")),
        "vw": _to_float(row.get("vw")),
        "vw_nds": _to_float(row.get("vwNds")),
        "delivery_service": _to_float(row.get("deliveryService")),
        "delivery_amount": _to_int(row.get("deliveryAmount")),
        "return_amount": _to_int(row.get("returnAmount")),
        "paid_storage": _to_float(row.get("paidStorage")),
        "paid_acceptance": _to_float(row.get("paidAcceptance")),
        "deduction": _to_float(row.get("deduction")),
        "penalty": _to_float(row.get("penalty")),
        "additional_payment": _to_float(row.get("additionalPayment")),
        "rebill_logistic_cost": _to_float(row.get("rebillLogisticCost")),
        "cashback_amount": _to_float(row.get("cashbackAmount")),
        "cashback_discount": _to_float(row.get("cashbackDiscount")),
        "cashback_commission_change": _to_float(row.get("cashbackCommissionChange")),
        "ppvz_reward": _to_float(row.get("ppvzReward")),
    }


class FinanceDetailedDbService:
    async def ensure_tables(self) -> None:
        await create_tables()

    async def replace_period(
        self,
        *,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
        rows: list[dict[str, Any]],
        telegram_id: int | None = None,
        replace_existing: bool = True,
    ) -> int:
        payloads: list[dict[str, Any]] = []
        for row in rows:
            normalized = _normalize_row(row)
            if normalized is None:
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
                        FinanceDetailedDaily.report_date >= date_from,
                        FinanceDetailedDaily.report_date <= date_to,
                    )
                )
            for start in range(0, len(payloads), _POSTGRES_SAFE_BATCH_SIZE):
                batch = payloads[start : start + _POSTGRES_SAFE_BATCH_SIZE]
                if not batch:
                    continue
                stmt = insert(FinanceDetailedDaily).values(batch)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_finance_detailed_daily_sheet_rrd",
                    set_={key: getattr(stmt.excluded, key) for key in batch[0]
                          if key not in {"spreadsheet_id", "rrd_id"}},
                )
                await session.execute(stmt)
        return len(payloads)

    async def get_rows(
        self,
        spreadsheet_id: str,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        async with get_session() as session:
            result = await session.execute(
                select(FinanceDetailedDaily)
                .where(
                    FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                    FinanceDetailedDaily.report_date >= date_from,
                    FinanceDetailedDaily.report_date <= date_to,
                )
                .order_by(
                    FinanceDetailedDaily.report_date.asc(),
                    FinanceDetailedDaily.rrd_id.asc(),
                )
            )
            models = list(result.scalars().all())

        rows: list[dict[str, Any]] = []
        for model in models:
            rows.append(
                {
                    "reportId": model.report_id,
                    "dateFrom": model.date_from.isoformat() if model.date_from else "",
                    "dateTo": model.date_to.isoformat() if model.date_to else "",
                    "createDate": model.create_date.isoformat() if model.create_date else "",
                    "rrDate": model.report_date.isoformat(),
                    "rrdId": model.rrd_id,
                    "reportType": model.report_type,
                    "nmId": model.nm_id,
                    "vendorCode": model.vendor_code,
                    "sellerOperName": model.seller_oper_name,
                    "docTypeName": model.doc_type_name,
                    "quantity": model.quantity,
                    "retailAmount": model.retail_amount,
                    "retailPriceWithDisc": model.retail_price_with_disc,
                    "ppvzSalesCommission": model.ppvz_sales_commission,
                    "forPay": model.for_pay,
                    "acquiringFee": model.acquiring_fee,
                    "vw": model.vw,
                    "vwNds": model.vw_nds,
                    "deliveryService": model.delivery_service,
                    "deliveryAmount": model.delivery_amount,
                    "returnAmount": model.return_amount,
                    "paidStorage": model.paid_storage,
                    "paidAcceptance": model.paid_acceptance,
                    "deduction": model.deduction,
                    "penalty": model.penalty,
                    "additionalPayment": model.additional_payment,
                    "rebillLogisticCost": model.rebill_logistic_cost,
                    "cashbackAmount": model.cashback_amount,
                    "cashbackDiscount": model.cashback_discount,
                    "cashbackCommissionChange": model.cashback_commission_change,
                    "ppvzReward": model.ppvz_reward,
                    "bankPaymentSum": model.for_pay,
                }
            )
        return rows
