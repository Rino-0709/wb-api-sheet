from __future__ import annotations

import math
from typing import Any


# WB routes product images by the "vol" part of nmId. The old ceil(vol / 144)
# rule is wrong for newer articles, so keep the ranges explicit.
_BASKET_RANGES: tuple[tuple[int, int], ...] = (
    (143, 1),
    (287, 2),
    (431, 3),
    (719, 4),
    (1007, 5),
    (1061, 6),
    (1115, 7),
    (1169, 8),
    (1313, 9),
    (1601, 10),
    (1655, 11),
    (1919, 12),
    (2045, 13),
    (2189, 14),
    (2405, 15),
    (2621, 16),
    (2837, 17),
    (3053, 18),
    (3269, 19),
    (3485, 20),
    (3701, 21),
    (3917, 22),
    (4133, 23),
    (4349, 24),
    (4565, 25),
    (4877, 26),
    (5189, 27),
    (5501, 28),
    (5813, 29),
    (6125, 30),
    (6437, 31),
    (6749, 32),
    (7061, 33),
    (7373, 34),
    (7685, 35),
    (7997, 36),
    (8309, 37),
    (8621, 38),
    (8933, 39),
    (10109, 40),
)


def wb_basket_number(nm_id: int | str) -> int:
    nm = int(nm_id or 0)
    vol = nm // 100000
    for max_vol, basket in _BASKET_RANGES:
        if vol <= max_vol:
            return basket

    last_max_vol, last_basket = _BASKET_RANGES[-1]
    return last_basket + max(1, math.ceil((vol - last_max_vol) / 312))


def wb_image_url(nm_id: int | str, *, image_size: str = "c246x328", ext: str = "webp") -> str:
    nm = int(nm_id or 0)
    vol = nm // 100000
    part = nm // 1000
    basket = wb_basket_number(nm)
    return f"https://basket-{basket:02d}.wbbasket.ru/vol{vol}/part{part}/{nm}/images/{image_size}/1.{ext}"


def wb_product_link_formula(nm_id: int | str) -> str:
    return f'=ГИПЕРССЫЛКА("https://www.wildberries.ru/catalog/{nm_id}/detail.aspx";"{nm_id}")'


def wb_image_formula(
    nm_id: int | str,
    *,
    image_size: str = "c246x328",
    height: int = 120,
    width: int = 90,
) -> str:
    return f'=ЕСЛИОШИБКА(IMAGE("{wb_image_url(nm_id, image_size=image_size)}";4;{height};{width});"")'


def _basket_formula_for_vol(vol_expr: str) -> str:
    expr = f"{_BASKET_RANGES[-1][1]}+ОКРУГЛВВЕРХ(({vol_expr}-{_BASKET_RANGES[-1][0]})/312;0)"
    for max_vol, basket in reversed(_BASKET_RANGES):
        expr = f"ЕСЛИ({vol_expr}<={max_vol};{basket};{expr})"
    return expr


def wb_image_formula_for_expr(
    nm_expr: str,
    *,
    image_size: str = "c246x328",
    height: int | None = None,
    width: int | None = None,
) -> str:
    vol_expr = f"ЦЕЛОЕ({nm_expr}/100000)"
    part_expr = f"ЦЕЛОЕ({nm_expr}/1000)"
    basket_expr = f'ТЕКСТ({_basket_formula_for_vol(vol_expr)};"00")'
    url_expr = (
        f'"https://basket-"&{basket_expr}&".wbbasket.ru/vol"&{vol_expr}'
        f'&"/part"&{part_expr}&"/"&{nm_expr}&"/images/{image_size}/1.webp"'
    )
    if height is not None and width is not None:
        image_expr = f"IMAGE({url_expr};4;{height};{width})"
    else:
        image_expr = f"IMAGE({url_expr})"
    return f'=ЕСЛИОШИБКА(ЕСЛИ({nm_expr}="";"";{image_expr});"")'


__all__ = [
    "wb_basket_number",
    "wb_image_formula",
    "wb_image_formula_for_expr",
    "wb_image_url",
    "wb_product_link_formula",
]
