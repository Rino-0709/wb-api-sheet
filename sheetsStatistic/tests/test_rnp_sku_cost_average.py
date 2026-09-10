from services.sheets.rnp_sku_builder import (
    _is_active_my_products_row,
    _parse_cost_number,
)


def test_parse_cost_number_accepts_russian_decimal_text() -> None:
    assert _parse_cost_number("1 234,50") == 1234.5


def test_parse_cost_number_ignores_empty_zero_and_invalid_values() -> None:
    assert _parse_cost_number("") is None
    assert _parse_cost_number(0) is None
    assert _parse_cost_number("not-a-number") is None


def test_my_products_blank_active_flag_means_active() -> None:
    assert _is_active_my_products_row("")
    assert _is_active_my_products_row("TRUE")
    assert not _is_active_my_products_row("нет")
