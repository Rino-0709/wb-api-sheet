"""Sheet set owned by the shortened client template."""

from __future__ import annotations


CLIENT_TEMPLATE_SHEET_ORDER: tuple[str, ...] = (
    "РНП по кабинету",
    "РНП по SKU",
    "РНП по склейке",
    "Внешняя реклама и самовыкупы",
    "Мои товары",
    "Дата",
    "Планирование",
    "План/Факт",
    "__service_config",
    "_Технический",
)

CLIENT_TEMPLATE_SHEET_NAMES: frozenset[str] = frozenset(CLIENT_TEMPLATE_SHEET_ORDER)
