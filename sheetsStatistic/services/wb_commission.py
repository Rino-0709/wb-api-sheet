"""Seller-side sale fees, not WB's net remuneration after platform discounts.

Raw finance facts remain unchanged. Round only the report's aggregated amounts.
Operation names and document direction are shared by Python and SQL consumers.
"""

from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import and_, case, func, or_


TRADE_OPERATIONS = (
    "Продажа", "Возврат", "Сторно продаж", "Сторно возвратов",
    "Корректная продажа", "Корректный возврат",
    "Коррекция продаж", "Коррекция возвратов",
)
ACQUIRING_CORRECTIONS = ("Корректировка эквайринга", "Коррекция эквайринга")
NON_SALE_OPERATIONS = (
    "Возмещение за выдачу и возврат товаров на ПВЗ",
    "Возмещение издержек по перевозке/по складским операциям с товаром",
    "Возмещение издержек по перемещению и операционной обработке товара",
    "Добровольная компенсация при возврате", "Компенсация ущерба",
    "Оплата брака", "Оплата по итогам инвентаризации", "Частичная компенсация брака",
    "Авансовая оплата за товар без движения",
    "Компенсация скидки по программе лояльности",
    "Коррекция компенсации скидки по программе лояльности",
)
_FIELDS = {
    "quantity": "quantity", "retailPriceWithDisc": "retail_price_with_disc",
    "retailAmount": "retail_amount", "vw": "vw", "vwNds": "vw_nds",
    "ppvzReward": "ppvz_reward", "acquiringFee": "acquiring_fee", "forPay": "for_pay",
}


class UnsupportedCommissionOperation(ValueError):
    """Do not publish a guessed zero for a new fee-bearing WB operation."""


def _decimal(value: Any) -> Decimal:
    result = Decimal(str(value if value not in (None, "") else 0))
    if not result.is_finite():
        raise ValueError("Non-finite finance amount")
    return result


def sale_fees(row: Mapping[str, Any]) -> tuple[float, float]:
    """Return (WB commission, acquiring); a refund is a negative expense.

    Method 2: seller amount - buyer amount + vw + vwNds + ppvzReward.
    The document already reverses storno; do not reverse it a second time.
    A sale correction with zero prices contributes just its fee adjustment.
    """
    operation = str(row.get("sellerOperName") or "").strip()
    if operation in NON_SALE_OPERATIONS:
        return 0.0, 0.0
    values = {key: _decimal(row.get(key)) for key in _FIELDS}
    if operation not in TRADE_OPERATIONS + ACQUIRING_CORRECTIONS:
        monetary = [values[key] for key in _FIELDS if key != "quantity"]
        if any(monetary):
            raise UnsupportedCommissionOperation(f"Unclassified sale fees: {operation!r}")
        return 0.0, 0.0
    document = str(row.get("docTypeName") or "").strip()
    if document not in ("Продажа", "Возврат"):
        raise UnsupportedCommissionOperation(f"Missing fee document direction: {operation!r}")
    sign = -1 if document == "Возврат" else 1
    acquiring = values["acquiringFee"]
    if operation in ACQUIRING_CORRECTIONS:
        # Some WB adjustments carry the refund in forPay, with acquiringFee=0.
        return 0.0, float(sign * (acquiring or -values["forPay"]))
    required = {"quantity", "retailPriceWithDisc", "retailAmount", "vw", "vwNds", "ppvzReward"}
    if not required.issubset(row):
        raise UnsupportedCommissionOperation("Incomplete sale fee source fields")
    commission = (values["retailPriceWithDisc"] * values["quantity"]
                  - values["retailAmount"] + values["vw"] + values["vwNds"]
                  + values["ppvzReward"])
    return float(sign * commission), float(sign * acquiring)


def sale_fee_expressions(model):
    """SQL equivalents plus a guard against unsupported monetary operations."""
    operation = func.trim(func.coalesce(model.seller_oper_name, ""))
    document = func.trim(func.coalesce(model.doc_type_name, ""))
    values = {key: func.coalesce(getattr(model, column), 0.0) for key, column in _FIELDS.items()}
    sign = case((document == "Возврат", -1), else_=1)
    trade = operation.in_(TRADE_OPERATIONS)
    correction = operation.in_(ACQUIRING_CORRECTIONS)
    commission = case((trade, sign * (
        values["retailPriceWithDisc"] * values["quantity"] - values["retailAmount"]
        + values["vw"] + values["vwNds"] + values["ppvzReward"]
    )), else_=0.0)
    acquiring = case(
        (trade, sign * values["acquiringFee"]),
        (correction, sign * case((values["acquiringFee"] != 0, values["acquiringFee"]),
                                else_=-values["forPay"])),
        else_=0.0,
    )
    monetary = or_(*(value != 0 for key, value in values.items() if key != "quantity"))
    unsupported = or_(
        and_(monetary, ~operation.in_(TRADE_OPERATIONS + ACQUIRING_CORRECTIONS + NON_SALE_OPERATIONS)),
        and_(or_(trade, correction), ~document.in_(("Продажа", "Возврат"))),
    )
    return commission, acquiring, unsupported
