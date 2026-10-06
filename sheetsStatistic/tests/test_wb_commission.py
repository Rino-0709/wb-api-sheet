import pytest
from sqlalchemy import create_engine, insert, select

from database.models import FinanceDetailedDaily
from services.storage.finance_db import _normalize_row
from services.wb_commission import (
    NON_SALE_OPERATIONS, UnsupportedCommissionOperation, sale_fee_expressions, sale_fees,
)


def sale(**overrides):
    row = {"rrdId": 1, "rrDate": "2026-07-08", "nmId": 1,
           "sellerOperName": "Продажа", "docTypeName": "Продажа", "quantity": 1,
           "retailPriceWithDisc": 850, "retailAmount": 482,
           "vw": -93.95409836065573, "vwNds": -20.67, "ppvzReward": 12.254,
           "forPay": 565.09, "acquiringFee": 19.28}
    return {**row, **overrides}


@pytest.mark.parametrize("raw", [
    sale(),
    sale(retailPriceWithDisc=750, retailAmount=564, vw=35.568852459,
         vwNds=7.83, ppvzReward=23.736, acquiringFee=22.56, forPay=474.31),
])
def test_sale_matches_independent_payout_residual(raw):
    commission, acquiring = sale_fees(raw)
    residual = raw["retailPriceWithDisc"] * raw["quantity"] - raw["forPay"] - acquiring
    assert commission > 0
    assert abs(commission - residual) <= .005
    assert raw["vw"] != commission  # Raw DB remuneration is not overwritten.


@pytest.mark.parametrize("operation,document,sign", [
    ("Продажа", "Продажа", 1), ("Возврат", "Возврат", -1),
    ("Сторно продаж", "Возврат", -1), ("Сторно возвратов", "Продажа", 1),
    ("Корректная продажа", "Продажа", 1), ("Корректный возврат", "Возврат", -1),
])
def test_document_reverses_fees_exactly_once(operation, document, sign):
    assert sale_fees(sale(sellerOperName=operation, docTypeName=document)) == pytest.approx(
        tuple(sign * value for value in sale_fees(sale()))
    )


@pytest.mark.parametrize("operation", NON_SALE_OPERATIONS)
def test_compensations_are_not_sale_commission(operation):
    assert sale_fees(sale(sellerOperName=operation, vw=-100, forPay=100)) == (0, 0)


@pytest.mark.parametrize("payment,fee,expected", [(62.96, 0, -62.96), (-10, 0, 10), (0, -8, -8), (8, -8, -8)])
def test_acquiring_refund_does_not_change_wb_commission(payment, fee, expected):
    assert sale_fees(sale(sellerOperName="Корректировка эквайринга", forPay=payment,
                         acquiringFee=fee)) == (0, expected)


def test_sale_adjustment_is_a_genuine_negative_expense():
    row = sale(sellerOperName="Коррекция продаж", retailPriceWithDisc=0, retailAmount=0,
               vw=-63.75, vwNds=0, ppvzReward=0, acquiringFee=0, forPay=63.75)
    assert sale_fees(row) == (-63.75, 0)


def test_quantity_multiplies_only_unit_price():
    assert sale_fees(sale(quantity=2))[0] == pytest.approx(sale_fees(sale())[0] + 850)


def test_no_rounding_or_abs_on_individual_entries():
    row = sale(retailPriceWithDisc=0, retailAmount=0, ppvzReward=0, vw=-.004, vwNds=0)
    assert sale_fees(row)[0] == -.004
    assert round(sum(sale_fees(row)[0] for _ in range(3)), 2) == -.01


@pytest.mark.parametrize("overrides", [{"sellerOperName": "Новая комиссия"}, {"docTypeName": ""}])
def test_unknown_fees_fail_instead_of_publishing_zero(overrides):
    with pytest.raises(UnsupportedCommissionOperation):
        sale_fees(sale(**overrides))


def test_missing_new_source_field_is_not_a_zero_discount():
    row = sale()
    del row["retailAmount"]
    with pytest.raises(UnsupportedCommissionOperation):
        sale_fees(row)


@pytest.mark.parametrize("raw", [
    sale(), sale(sellerOperName="Возврат", docTypeName="Возврат"),
    sale(sellerOperName="Коррекция продаж", retailPriceWithDisc=0, retailAmount=0,
         vw=-63.75, vwNds=0, ppvzReward=0, acquiringFee=0),
    sale(sellerOperName="Возмещение за выдачу и возврат товаров на ПВЗ"),
    sale(sellerOperName="Корректировка эквайринга", acquiringFee=0, forPay=62.96),
    sale(sellerOperName="Корректировка эквайринга", acquiringFee=-8, forPay=8),
])
def test_sql_matches_python(raw):
    engine = create_engine("sqlite://")
    table = FinanceDetailedDaily.__table__
    table.create(engine)
    with engine.begin() as connection:
        connection.execute(insert(table).values(spreadsheet_id="test", **_normalize_row(raw)))
        commission, acquiring, unsupported = sale_fee_expressions(FinanceDetailedDaily)
        values = connection.execute(select(commission, acquiring, unsupported)).one()
    assert values[:2] == pytest.approx(sale_fees(raw))
    assert not values[2]
    engine.dispose()
