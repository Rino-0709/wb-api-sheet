"""Build and refresh the shortened client workbook.

The supported tabs are defined by CLIENT_TEMPLATE_SHEET_ORDER.
Raw Wildberries data is stored in PostgreSQL; every public operation
receives the client credentials and spreadsheet identifier explicitly.
"""


from __future__ import annotations


import asyncio


import ssl

from dataclasses import dataclass

from datetime import date, datetime, timedelta

from typing import Any


from loguru import logger


from config import settings

from sqlalchemy import func, select

from database.models import UserSheet

from database.session import get_session

from scripts.build_plan_fact_sheet import (

    DEFAULT_TEMPLATE_JSON as PLAN_FACT_TEMPLATE_JSON,

    TITLE as PLAN_FACT_SHEET_TITLE,

    main as build_plan_fact_sheet_main,

)

from services.sheets.auth import get_drive_service, get_sheets_service
from services.sheets.client_template import (
    CLIENT_TEMPLATE_SHEET_NAMES,
    CLIENT_TEMPLATE_SHEET_ORDER,
)

from services.sheets.sheet_tabs import apply_prototype_tab_layout
from services.sheets.my_products_costs import build_my_products_cost_lookup


from services.storage.ad_campaigns_db import AdCampaignsDbService

from services.storage.ad_campaigns_sync import sync_ad_campaigns_period_to_db

from services.storage.feedbacks_db import FeedbacksDbService

from services.storage.funnel_db import FunnelDbService
from services.storage.manual_inputs_db import ManualInputsDbService

from services.storage.rnp_cluster_metrics import ClusterDayMetrics, RnpClusterMetricsService

from services.storage.rnp_store_metrics import RnpStoreDayMetrics, RnpStoreMetricsService

from services.storage.rnp_sku_metrics import RnpSkuMetricsService

from services.storage.funnel_sync import sync_funnel_period_to_db
from services.storage.order_events_sync import sync_order_events_period_to_db
from services.storage.sale_events_sync import sync_sale_events_period_to_db

from services.storage.warehouses_db import WAREHOUSE_HEADERS, WarehousesDbService

from services.storage.warehouses_sync import sync_warehouse_snapshot_to_db

from services.wildberries.images import wb_image_formula, wb_image_formula_for_expr, wb_image_url
from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.schemas import AdCampaignRow
from services.wildberries.seller_info import SellerInfoService
from services.wildberries.token_tier import WB_TOKEN_BASIC, detect_wb_token_tier

from services.wildberries.spp import SppMap, SppService

from utils.date_utils import fmt_date, msk_today, msk_yesterday
from utils.encryption import decrypt_key


# ── Sheet names (order is critical) ───────────────────────────────────────────


SHEET_NAMES: list[str] = list(CLIENT_TEMPLATE_SHEET_ORDER)


DEPRECATED_CLIENT_SHEET_NAMES: set[str] = {

    "Dashboard",

    "Отзывы",

    "Тепловая карта заказов",
    "АБС-анализ",
    "ABC Анализ",
    "ABC анализ",
    "Тепловая карта",
    "ОПиУ",
    "ОПиУ - P&L",
    "ДДС",
    "Операции",

    "Остатки",

    "Склады",

    "помощь по кабинету",

    " помощь по кабинету",

    "ИИ помощь по кабинету",

    "Технический",

    "ДРР по артикулу",

    "СПП по артикулу",

}

REMOVED_SHORT_TEMPLATE_SHEET_NAMES: set[str] = {
    "ABC Анализ",
    "ABC анализ",
    "Тепловая карта",
    "ОПиУ",
    "ОПиУ - P&L",
    "ДДС",
    "Операции",
    "План поставок",
    "Складской учет",
}



# Exact header columns for "Воронка продаж" (matches FunnelRow field order)

# 18 columns: A–R

FUNNEL_HEADERS: list[str] = [

    "Артикул WB",                               # A  nmId

    "Артикул продавца",                         # B  vendorCode

    "Название бренд",                           # C  brandName

    "Название предмета",                        # D  subjectName

    "Дата",                                     # E  period.start (== end)

    "Количество переходов в карточку товара",   # F  openCount

    "Положили в корзину шт",                    # G  cartCount

    "Конверсия в корзину",                      # H  addToCartPercent

    "Конверсия в заказ",                        # I  cartToOrderPercent

    "Процент выкупа",                           # J  buyoutPercent

    "Остатки",                                  # K  stocks

    "Заказы шт",                                # L  orderCount

    "Заказы, руб",                              # M  orderSum

    "Продажи",                                  # N  buyoutCount

    "Продажи, руб",                             # O  buyoutSum

    "Отмены",                                   # P  cancelCount

    "Отмены, руб",                              # Q  cancelSum

    "Рейтинг отзывов",                          # R  feedbackRating

    "Скидка СПП",                               # S  spp (%)

    "Цена с СПП",                               # T  finishedPrice (₽)

]


# Exact header columns for "Рекламные компании" (matches AdCampaignRow field order)

# 19 columns: A–S

AD_CAMPAIGNS_HEADERS: list[str] = [

    "advertId",                     # A  advert_id

    "Артикул WB",                   # B  nm_id

    "imt_id",                       # C  imt_id

    "Артикулов в РК",               # D  nm_count

    "Тип ставки",                   # E  bid_type ("unified"/"manual")

    "Дата",                         # F  date

    "Ставка",                       # G  cpm (₽)

    "Показы",                       # H  views

    "CTR",                          # I  ctr (%)

    "Клики",                        # J  clicks

    "CR",                           # K  cr (%)

    "CPC",                          # L  cpc (₽)

    "Расходы",                      # M  spend (₽)

    "Корзины, шт",                  # N  atbs

    "Цена корзины",                 # O  basket_price (₽)

    "Заказы, шт",                   # P  shks

    "Цена заказа",                  # Q  order_price (₽)

    "Средняя цена",                 # R  avg_price (₽)

    "Заказы, руб",                  # S  sum_price (₽)

]


# ── Sheet #2 — РНП по кабинету: full 105-row layout ──────────────────────────

# Row 1 = index 0.  Empty strings = spacer rows.

# Dates occupy E2:last_col in row 2 (index 1); column A label = "Дата".


RNP_STORE_LABELS: list[str] = [
    "Название магазина",                            # row  1
    "",                                             # row  2
    "Отсчет с даты",                                # row  3
    "Сумма заказов",                                # row  4
    "Общее количество Заказов",                     # row  5
    "Органические заказы в деньгах",                # row  6
    "Органические заказы в штуках",                 # row  7
    "Искусственные заказы в штуках",                # row  8
    "",                                             # row  9
    "Средний чек",                                  # row 10
    "",                                             # row 11
    "ДРР от Заказов",                               # row 12
    "",                                             # row 13
    "ДРР от Выкупов",                               # row 14
    "",                                             # row 15
    "Расходы на рекламу (Все РК)",                  # row 16
    "Расход: Единая РК",                            # row 17
    "Расход: Ручная РК",                            # row 18
    "",                                             # row 19
    "Общая ставка CPM (Все РК)",                    # row 20
    "Ставка: Единая РК",                            # row 21
    "Ставка: Ручная РК",                            # row 22
    "",                                             # row 23
    "Общий CPC (Все РК)",                           # row 24
    "CPC: Единая РК",                               # row 25
    "CPC: Ручная РК",                               # row 26
    "",                                             # row 27
    "Общий CTR (Все РК)",                           # row 28
    "CTR: Единая РК",                               # row 29
    "CTR: Ручная РК",                               # row 30
    "",                                             # row 31
    "Конверсия в Корзину (CR1)",                    # row 32
    "",                                             # row 33
    "Конверсия в Заказ (CR2)",                      # row 34
    "",                                             # row 35
    "Общий CPO (Все РК)",                           # row 36
    "",                                             # row 37
    "Общий CPS (Все РК)",                           # row 38
    "",                                             # row 39
    "Сумма Показов (Все РК)",                       # row 40
    "Показы: Единая РК",                            # row 41
    "Показы: Ручная РК",                            # row 42
    "",                                             # row 43
    "Сумма кликов (Все РК)",                        # row 44
    "Клики: Единая РК",                             # row 45
    "Клики: Ручная РК",                             # row 46
    "",                                             # row 47
    "Процент органических кликов",                  # row 48
    "Сумма переходов в карточку из воронки",        # row 49
    "Сумма органических переходов в карточку",      # row 50
    "",                                             # row 51
    "Сумма Выкупов",                                # row 52
    "Количество продаж",                            # row 53
    "",                                             # row 54
    "Процент выкупа (%)",                           # row 55
    "",                                             # row 56
    "Остаток на складах WB (шт)",                   # row 57
    "",                                             # row 58
    "",                                             # row 59
    "",                                             # row 60
    "",                                             # row 61
    "",                                             # row 62
    "",                                             # row 63
    "",                                             # row 64
    "",                                             # row 65
    "",                                             # row 66
    "",                                             # row 67
    "",                                             # row 68
    "",                                             # row 69
    "",                                             # row 70
    "",                                             # row 71
    "",                                             # row 72
    "",                                             # row 73
    "",                                             # row 74
    "",                                             # row 75
    "",                                             # row 76
    "",                                             # row 77
    "Остаток на FBS (шт)",                          # row 78 (label sits in the template; constructor never writes it back, but we keep it here so the row participates in sparkline / D / E loops)
    "Еще катается (шт)",                            # row 79
    "В пути к покупателю",                          # row 80
    "В пути от покупателя",                         # row 81
    "",                                             # row 82
    "Заморожено в себестоимости",                   # row 83
    "Деньги в товаре на складах",                   # row 84
    "Деньги в товаре катаются",                     # row 85
    "",                                             # row 86
    "Заморожено в выручке",                         # row 87
    "Деньги в товаре на складах",                   # row 88
    "Деньги в товаре катаются",                     # row 89
    "",                                             # row 90
    "Заморожено в прибыли",                         # row 91
    "Деньги в товаре на складах",                   # row 92
    "Деньги в товаре катаются",                     # row 93
    "",                                             # row 94
    "ТОП 5 самых сильных SKU по заказам",           # row 95
    "1 место",                                      # row 96
    "сумма заказов за день",                        # row 97
    "2 место",                                      # row 98
    "сумма заказов за день",                        # row 99
    "3 место",                                      # row 100
    "сумма заказов за день",                        # row 101
    "4 место",                                      # row 102
    "сумма заказов за день",                        # row 103
    "5 место",                                      # row 104
    "сумма заказов за день",                        # row 105
]


# Keep old list for any other sheets that still reference it

RNP_STORE_METRICS: list[str] = RNP_STORE_LABELS   # alias


# ── Colours ───────────────────────────────────────────────────────────────────


def _rgb(r: int, g: int, b: int) -> dict:

    return {"red": r / 255, "green": g / 255, "blue": b / 255}


def _normalize_rnp_store_warehouse_name(value: Any) -> str:

    return str(value or "").strip()


def _is_rnp_store_excluded_warehouse(value: Any) -> bool:

    return _normalize_rnp_store_warehouse_name(value) in {

        "Всего находится на складах",

        "В пути до получателей",

        "В пути возвраты на склад WB",

        "FBS (свой склад)",

    }


_HEADER_BG  = _rgb(28,  56,  96)

_HEADER_FG  = _rgb(255, 255, 255)

_COL_A_BG   = _rgb(220, 226, 236)

_BORDER_CLR = _rgb(180, 180, 180)


_ROW_BG: dict[int, dict] = {

    **{i: _rgb(219, 234, 254) for i in range(0, 5)},

    5:  _rgb(252, 252, 252),

    **{i: _rgb(255, 237, 213) for i in range(6, 8)},

    **{i: _rgb(254, 226, 226) for i in range(8, 11)},

    **{i: _rgb(237, 224, 255) for i in range(11, 17)},

    **{i: _rgb(220, 252, 231) for i in range(17, 20)},

    20: _rgb(252, 252, 252),

    **{i: _rgb(220, 252, 231) for i in range(21, 23)},

    **{i: _rgb(219, 234, 254) for i in range(23, 29)},

    **{i: _rgb(254, 249, 195) for i in range(29, 33)},

    **{i: _rgb(187, 247, 208) for i in range(33, 35)},

}


# ── RNP store sheet number-format sets ───────────────────────────────────────

_MONEY_METRICS: frozenset[str] = frozenset({

    "Сумма заказов",

    "Органические заказы в деньгах",

    "Средний чек",

    "Расходы на рекламу (Все РК)",

    "Расход: Единая РК",

    "Расход: Ручная РК",

    "Общая ставка CPM (Все РК)",

    "Ставка: Единая РК",

    "Ставка: Ручная РК",

    "Общий CPC (Все РК)",

    "CPC: Единая РК",

    "CPC: Ручная РК",

    "Общий CPO (Все РК)",

    "Общий CPS (Все РК)",

    "Сумма Выкупов",

    "Заморожено в себестоимости",

    "Заморожено в выручке",

    "Заморожено в прибыли",

    "Деньги в товаре на складах",

    "Деньги в товаре катаются",

    "сумма заказов за день",

})


_PCT_METRICS: frozenset[str] = frozenset({

    "ДРР от Заказов",

    "ДРР от Выкупов",

    "Общий CTR (Все РК)",

    "CTR: Единая РК",

    "CTR: Ручная РК",

    "Конверсия в Корзину (CR1)",

    "Конверсия в Заказ (CR2)",

    "Процент органических кликов",

    "Процент выкупа (%)",

})


# 0-based row indices that get bold col-A labels (group headers + key standalone metrics)

_RNP_BOLD_ROW_INDICES: frozenset[int] = frozenset({

    0,   # row  1  П ванов А А

    3,   # row  4  Сумма заказов

    9,   # row 10  Средний чек

    11,  # row 12  ДРР от Заказов

    13,  # row 14  ДРР от Выкупов

    15,  # row 16  Расходы на рекламу (Все РК)

    19,  # row 20  Общая ставка CPM (Все РК)

    23,  # row 24  Общий CPC (Все РК)

    27,  # row 28  Общий CTR (Все РК)

    31,  # row 32  Конверсия в Корзину (CR1)

    33,  # row 34  Конверсия в Заказ (CR2)

    35,  # row 36  Общий CPO (Все РК)

    37,  # row 38  Общий CPS (Все РК)

    39,  # row 40  Сумма Показов (Все РК)

    43,  # row 44  Сумма кликов (Все РК)

    47,  # row 48  Процент органических кликов

    51,  # row 52  Сумма Выкупов

    54,  # row 55  Процент выкупа (%)

    56,  # row 57  Остаток на складах WB (шт)

    78,  # row 79  Еще катается (шт)

    82,  # row 83  Заморожено в себестоимости

    86,  # row 87  Заморожено в выручке

    90,  # row 91  Заморожено в прибыли

    94,  # row 95  ТОП 5 самых сильных SKU по заказам

})


# Row groups: list of (startIndex, endIndex) in 0-based exclusive notation.

# startIndex is one row AFTER the group header so the header stays visible when collapsed.

_RNP_ROW_GROUPS: list[tuple[int, int]] = [

    (4,  8),   # rows  5- 8 collapse under row  4

    (16, 18),  # rows 17-18 collapse under row 16

    (20, 22),  # rows 21-22 collapse under row 20

    (24, 26),  # rows 25-26 collapse under row 24

    (28, 30),  # rows 29-30 collapse under row 28

    (40, 42),  # rows 41-42 collapse under row 40

    (44, 46),  # rows 45-46 collapse under row 44

    (48, 50),  # rows 49-50 collapse under row 48

    (52, 53),  # row  53    collapses under row 52

    (57, 78),  # rows 58-78 collapse under row 57

    (79, 81),  # rows 80-81 collapse under row 79

    (83, 85),  # rows 84-85 collapse under row 83

    (87, 89),  # rows 88-89 collapse under row 87

    (91, 93),  # rows 92-93 collapse under row 91

    (95, 105),  # rows 96-105 collapse under row 95

]


# Rows whose date cells on "РНП по кабинету" are written directly by backend

# values instead of formulas that reference raw helper sheets.

_RNP_STORE_DB_VALUE_ROWS: frozenset[int] = frozenset({

    3,   # row  4  Сумма заказов

    4,   # row  5  Общее количество заказов

    15, 16, 17,  # rows 16-18 ad spend block

    31,  # row 32  Конверсия в Корзину (CR1)

    33,  # row 34  Конверсия в Заказ (CR2)

    39, 40, 41,  # rows 40-42 ad views block

    43, 44, 45,  # rows 44-46 ad clicks block

    48,  # row 49  Сумма переходов в карточку

    51,  # row 52  Сумма Выкупов

    52,  # row 53  Количество продаж

    54,  # row 55  Процент выкупа (%)

    56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 74, 75, 76, 77,

    79, 80,  # warehouse transit quantity block

    87, 88,  # rows 88-89 — заморожено в выручке (DB-direct values)

    95, 96, 97, 98, 99, 100, 101, 102, 103, 104,  # rows 96-105 TOP-5 block

})


# ── DayStats dataclass ────────────────────────────────────────────────────────


@dataclass

class DayStats:

    date: str

    orders_sum: float = 0.0

    orders_count: int = 0

    sales_sum: float = 0.0

    sales_count: int = 0

    card_visits: int = 0

    basket_count: int = 0

    ad_spend_total: float = 0.0

    ad_views_total: int = 0

    ad_clicks_total: int = 0

    ad_orders_total: int = 0

    ad_spend_unified: float = 0.0

    ad_views_unified: int = 0

    ad_clicks_unified: int = 0

    ad_orders_unified: int = 0

    ad_spend_manual: float = 0.0

    ad_views_manual: int = 0

    ad_clicks_manual: int = 0

    ad_orders_manual: int = 0


    @property

    def avg_price(self) -> float:

        return round(self.sales_sum / self.sales_count, 2) if self.sales_count else 0.0


    @property

    def cpm_total(self) -> float:

        return round(self.ad_spend_total / self.ad_views_total * 1000, 2) if self.ad_views_total else 0.0


    @property

    def cpm_unified(self) -> float:

        return round(self.ad_spend_unified / self.ad_views_unified * 1000, 2) if self.ad_views_unified else 0.0


    @property

    def cpm_manual(self) -> float:

        return round(self.ad_spend_manual / self.ad_views_manual * 1000, 2) if self.ad_views_manual else 0.0


    @property

    def organic_orders_count(self) -> int:

        return max(0, self.orders_count - self.ad_orders_total)


    @property

    def organic_orders_sum(self) -> float:

        if self.orders_count > 0:

            ratio = self.organic_orders_count / self.orders_count

            return round(self.orders_sum * ratio, 2)

        return 0.0


def _get_metric_value(metric: str, day: DayStats) -> float | int:

    d = day

    match metric:

        case "Сумма заказов":                          return round(d.orders_sum, 2)

        case "Количество Заказов":                     return d.orders_count

        case "Сумма OЗ (органические заказы)":         return round(d.organic_orders_sum, 2)

        case "Заказы Органика":                        return d.organic_orders_count

        case "Заказы искусственные":                  return d.ad_orders_total

        case "Средняя цена":                           return d.avg_price

        case "ДРР от Заказов":                         return round(d.ad_spend_total / d.orders_sum * 100, 2) if d.orders_sum else 0

        case "ДРР от Продаж":                          return round(d.ad_spend_total / d.sales_sum * 100, 2) if d.sales_sum else 0

        case "Расходы рекламу (Все РК)":               return round(d.ad_spend_total, 2)

        case "Расход: Единая РК":                      return round(d.ad_spend_unified, 2)

        case "Расход: Ручная РК":                      return round(d.ad_spend_manual, 2)

        case "Общая ставка CPM (Все РК)":              return d.cpm_total

        case "Ставка: Единая РК":                      return d.cpm_unified

        case "Ставка: Ручная РК":                      return d.cpm_manual

        case "Общий CPC (Все РК)":                     return round(d.ad_spend_total / d.ad_clicks_total, 2) if d.ad_clicks_total else 0

        case "CPC: Единая РК":                         return round(d.ad_spend_unified / d.ad_clicks_unified, 2) if d.ad_clicks_unified else 0

        case "CPC: Ручная РК":                         return round(d.ad_spend_manual / d.ad_clicks_manual, 2) if d.ad_clicks_manual else 0

        case "Общий CTR (Все РК)":                     return round(d.ad_clicks_total / d.ad_views_total * 100, 2) if d.ad_views_total else 0

        case "CTR: Единая РК":                         return round(d.ad_clicks_unified / d.ad_views_unified * 100, 2) if d.ad_views_unified else 0

        case "CTR: Ручная РК":                         return round(d.ad_clicks_manual / d.ad_views_manual * 100, 2) if d.ad_views_manual else 0

        case "CR (%)":                                 return round(d.ad_orders_total / d.ad_clicks_total * 100, 2) if d.ad_clicks_total else 0

        case "Конверсия в Заказ (%)":                  return round(d.orders_count / d.basket_count * 100, 2) if d.basket_count else 0

        case "Конверсия в Корзину (%)":                return round(d.basket_count / d.card_visits * 100, 2) if d.card_visits else 0

        case "Сумма Показов (Все РК)":                 return d.ad_views_total

        case "Показы: Единая РК":                      return d.ad_views_unified

        case "Показы: Ручная РК":                      return d.ad_views_manual

        case "Сумма кликов (Все РК)":                  return d.ad_clicks_total

        case "Клики: Единая РК":                       return d.ad_clicks_unified

        case "Клики: Ручная РК":                       return d.ad_clicks_manual

        case "% нерекламных кликов":                   return round(max(0, d.card_visits - d.ad_clicks_total) / d.card_visits * 100, 2) if d.card_visits else 0

        case "Сумма переходов в карточку из воронки":  return d.card_visits

        case "Сумма органических переходов в карточку":return max(0, d.card_visits - d.ad_clicks_total)

        case "Количество корзин из Воронки":            return d.basket_count

        case "Сумма Продаж":                           return round(d.sales_sum, 2)

        case "Количество продаж":                      return d.sales_count

        case _:                                        return 0


# ═════════════════════════════════════════════════════════════════════════════

# MasterSheetBuilder

# ═════════════════════════════════════════════════════════════════════════════


class SheetRebuildUnavailableError(RuntimeError):
    """Raised after WB caches are synced when the Google Sheets target is unavailable."""


class MasterSheetBuilder:

    """

    Creates and refreshes the 13-sheet WB Statistics Google Spreadsheet.


    One instance can serve multiple users — API keys are passed per-call,

    not stored at construction time.

    """


    def __init__(self) -> None:

        self._svc   = get_sheets_service()

        self._drive = get_drive_service()

        # Per-call keys (set by _set_keys before any data fetch)

        self._stats_key:     str = ""

        self._analytics_key: str = ""

        self._advert_key:    str = ""
        self._current_spreadsheet_id: str = ""


    # ── Key management ────────────────────────────────────────────────────────


    def _set_keys(

        self,

        wb_api_key:       str,

        wb_analytics_key: str = "",

        wb_advert_key:    str = "",

    ) -> None:

        """

        Store per-call API keys.

        Unset specialized keys fall back to the main statistics key.

        """

        self._stats_key     = wb_api_key

        self._analytics_key = wb_analytics_key or wb_api_key

        self._advert_key    = wb_advert_key    or wb_api_key

    # =========================================================================

    # Public API

    # =========================================================================


    async def build(

        self,

        wb_api_key:          str,

        wb_analytics_key:    str = "",

        wb_advert_key:       str = "",

        title:               str = "WB Статистика",

        spreadsheet_id:      str = "",

        date_from_override:  "date | None" = None,

        date_to_override:    "date | None" = None,

        complete_initial:    bool = False,

    ) -> str:

        """

        Create OR update the master spreadsheet.


        - spreadsheet_id = ""  → create a brand-new spreadsheet (first run)

        - spreadsheet_id = "<id>" → update existing spreadsheet in place.

          Any sheets missing from SHEET_NAMES are added automatically.

          The "Дата" sheet is NOT overwritten so the user's date config is preserved.

        - date_from_override / date_to_override → skip reading 'Дата' sheet,

          use these dates directly (useful for CLI testing).


        Returns the spreadsheet ID (same as input when updating).

        """

        self._set_keys(wb_api_key, wb_analytics_key, wb_advert_key)


        if spreadsheet_id:

            # ── Update existing ────────────────────────────────────────────────

            logger.info(f"Updating existing spreadsheet: {spreadsheet_id}")

            sid = spreadsheet_id

            info = await self._run_sync(

                self._svc.spreadsheets().get(

                    spreadsheetId=sid, fields="sheets.properties"

                ).execute

            )

            sheet_ids: dict[str, int] = {

                s["properties"]["title"]: s["properties"]["sheetId"]

                for s in info["sheets"]

            }

            if complete_initial:
                required = {"Дата", "Мои товары", "РНП по кабинету", "РНП по SKU",
                            "РНП по склейке", "Планирование", "План/Факт"}
                missing = required - sheet_ids.keys()
                if missing:
                    raise SheetRebuildUnavailableError("Initial workbook is missing sheets: " + ", ".join(sorted(missing)))

            await self._delete_deprecated_client_sheets(sid, sheet_ids)
            await self._delete_non_template_client_sheets(sid, sheet_ids)
            await self._hide_sheet_if_present(sid, sheet_ids, "_Технический")


            # Read user-configured date range from "Дата" sheet (unless overridden)

            if date_from_override and date_to_override:
                date_from, date_to = date_from_override, date_to_override

            elif date_from_override or date_to_override:

                sheet_from, sheet_to = await self._read_date_config(sid)

                date_from = date_from_override or sheet_from

                date_to   = date_to_override   or sheet_to

            else:

                date_from, date_to = await self._read_date_config(sid)

        else:

            # ── Create new ────────────────────────────────────────────────────

            logger.info("Creating new master spreadsheet…")

            sid, sheet_ids = await self._create_spreadsheet(title)

            logger.info(f"Spreadsheet created: {sid}")

            # Default date range for first run: 2026-04-01 to yesterday

            # (today is excluded — the day hasn't finished yet)

            date_to   = msk_yesterday()

            date_from = date(2026, 4, 1)


        logger.info(f"Period: {fmt_date(date_from)} → {fmt_date(date_to)}")

        rnp_to = date_to
        rnp_from = rnp_to - timedelta(days=6)
        rnp_dates = [fmt_date(rnp_from + timedelta(days=i)) for i in range(7)]

        self._current_spreadsheet_id = sid
        shared_warehouse_names = [
            name
            for name in await WarehousesDbService().get_unique_warehouse_names(sid)
            if name not in {
                "Всего находится на складах",
                "В пути до получателей",
                "В пути возвраты на склад WB",
            }
        ][:21]


        # Write/update sheets.

        # "Дата" is only written for new spreadsheets (preserves user edits on update).

        if not spreadsheet_id:

            await self._create_date_sheet(sid, sheet_ids["Дата"], date_from, date_to)


        # ── Active sheets ─────────────────────────────────────────────────

        # Raw WB sheets are no longer required as a prerequisite for the

        # analytical sheets below. Refresh them explicitly only when needed.


        # "Мои товары" is preserved on regular rebuilds, but a freshly copied
        # starter workbook is cleaned before first fill and should be repopulated.
        should_rebuild_articles = not spreadsheet_id
        if not should_rebuild_articles and "Мои товары" in sheet_ids:
            should_rebuild_articles = await self._range_is_effectively_empty(
                sid,
                "'Мои товары'!A4:A10",
            )

        if should_rebuild_articles and "Мои товары" in sheet_ids:

            await self._create_articles_sheet(sid, sheet_ids["Мои товары"])

        # NOTE: 'Внешняя реклама и самовыкупы' constructor was removed —
        # the sheet is copied from the master template (its layout,
        # validations, dropdowns and formatting all live there) and is
        # filled exclusively by the client. Apps Script
        # `syncExternalAdsSelfBuyoutsEdit_` mirrors edits to PostgreSQL.
        await self._rebuild_rnp_sku(
            sid,
            shared_warehouse_names=shared_warehouse_names,
            date_from=date_from,
            date_to=date_to,
        )


        await self._create_rnp_store_sheet(
            sid,
            sheet_ids["РНП по кабинету"],
            date_from,
            date_to,
            fast_values_only=True,
            warehouse_names_override=shared_warehouse_names,
        )

        if complete_initial:
            # Initial publication must include every analytical tab, not just
            # RNP store/SKU. These builders read the DB, never re-fetch WB.
            from scripts.build_planning_sheet import main as build_planning_sheet_main

            await build_planning_sheet_main(spreadsheet_id=sid, structural_refresh=True)
            await build_plan_fact_sheet_main(
                spreadsheet_id=sid, template_json=PLAN_FACT_TEMPLATE_JSON, structural_refresh=True,
            )
            await self._create_rnp_cluster_sheet(
                sid, sheet_ids["РНП по склейке"], date_from, date_to,
                fast_values_only=True, skip_formatting=True,
            )


        # ── Other sheets — disabled until APIs are verified ───────────────

        # TODO: re-enable after fixing each sheet's API endpoints

        # day_stats = await self._fetch_7day_data(rnp_from, rnp_to, rnp_dates)

        # await self._create_dashboard_sheet       (sid, sheet_ids["Dashboard"],                rnp_dates, day_stats)

        # await self._create_rnp_article_sheet     (sid, sheet_ids["РНП по артикулу"],          rnp_dates, day_stats)

        # await self._create_rnp_cluster_sheet     (sid, sheet_ids["РНП по склейке"],           rnp_dates, day_stats)

        # Deprecated client-visible/raw sheets are intentionally not created:
        # "Остатки", "Склады", "помощь по кабинету", "Технический",
        # "ДРР по артикулу", "СПП по артикулу".
        # API/raw data lives in PostgreSQL now.

        # await self._create_unit_economics_sheet  (sid, sheet_ids["Юнит-экономика"])


        # await self._create_tech_sheet            (sid, sheet_ids["Технический"])

        await apply_prototype_tab_layout(self._svc, sid)

        url = f"https://docs.google.com/spreadsheets/d/{sid}/edit"

        logger.success(f"Master spreadsheet ready: {url}")

        return sid


    async def _delete_deprecated_client_sheets(
        self,
        sid: str,
        sheet_ids: dict[str, int],
    ) -> None:
        delete_requests = [
            {"deleteSheet": {"sheetId": sheet_id}}
            for title, sheet_id in list(sheet_ids.items())
            if title in DEPRECATED_CLIENT_SHEET_NAMES
        ]
        if not delete_requests:
            return

        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": delete_requests},
            ).execute
        )
        for title in list(sheet_ids):
            if title in DEPRECATED_CLIENT_SHEET_NAMES:
                sheet_ids.pop(title, None)
        logger.info(
            "Deleted deprecated client sheets: "
            + ", ".join(sorted(DEPRECATED_CLIENT_SHEET_NAMES))
        )

    async def _delete_non_template_client_sheets(
        self,
        sid: str,
        sheet_ids: dict[str, int],
    ) -> None:
        removed_titles = [
            title
            for title in list(sheet_ids)
            if title not in CLIENT_TEMPLATE_SHEET_NAMES
        ]
        if not removed_titles:
            return

        delete_requests = [
            {"deleteSheet": {"sheetId": sheet_ids[title]}}
            for title in removed_titles
        ]
        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": delete_requests},
            ).execute
        )
        for title in removed_titles:
            sheet_ids.pop(title, None)
        logger.info(
            "Deleted sheets not present in the shortened client template: "
            + ", ".join(sorted(removed_titles))
        )

    async def _hide_sheet_if_present(
        self,
        sid: str,
        sheet_ids: dict[str, int],
        title: str,
    ) -> None:
        sheet_id = sheet_ids.get(title)
        if sheet_id is None:
            return

        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={
                    "requests": [
                        {
                            "updateSheetProperties": {
                                "properties": {
                                    "sheetId": sheet_id,
                                    "hidden": True,
                                },
                                "fields": "hidden",
                            }
                        }
                    ]
                },
            ).execute
        )

    async def _resolve_wb_api_key_for_spreadsheet(self, sid: str) -> str:
        async with get_session() as session:
            user_sheet = (
                await session.execute(
                    select(UserSheet).where(
                        UserSheet.spreadsheet_id == sid,
                        UserSheet.wb_api_key_encrypted.is_not(None),
                    )
                )
            ).scalar_one_or_none()
        if user_sheet is None or not user_sheet.wb_api_key_encrypted:
            return ""
        try:
            return decrypt_key(user_sheet.wb_api_key_encrypted)
        except Exception as exc:
            logger.warning(
                "РНП по кабинету: could not decrypt WB key for spreadsheet "
                f"{sid} ({exc})"
            )
            return ""


    async def refresh_sheet(

        self,

        spreadsheet_id:   str,

        sheet_name:       str,

        wb_api_key:       str,

        wb_analytics_key: str = "",

        wb_advert_key:    str = "",

    ) -> None:

        """

        Refresh data in ONE sheet of an existing spreadsheet.

        Reads date range from 'Дата'!B2:B3 before fetching API data.

        Called by the scheduler (nightly) or the Telegram bot (on demand).

        """

        self._set_keys(wb_api_key, wb_analytics_key, wb_advert_key)

        self._current_spreadsheet_id = spreadsheet_id


        info = await self._run_sync(

            self._svc.spreadsheets().get(

                spreadsheetId=spreadsheet_id,

                fields="sheets.properties",

            ).execute

        )

        sheet_ids: dict[str, int] = {

            s["properties"]["title"]: s["properties"]["sheetId"]

            for s in info["sheets"]

        }

        await self._delete_deprecated_client_sheets(spreadsheet_id, sheet_ids)
        await self._delete_non_template_client_sheets(spreadsheet_id, sheet_ids)
        await self._hide_sheet_if_present(spreadsheet_id, sheet_ids, "_Технический")

        if sheet_name in REMOVED_SHORT_TEMPLATE_SHEET_NAMES:

            raise ValueError(

                f"Sheet '{sheet_name}' is disabled in the shortened client template."

            )

        if sheet_name in DEPRECATED_CLIENT_SHEET_NAMES:

            raise ValueError(

                f"Sheet '{sheet_name}' is deprecated: API/raw data is stored in PostgreSQL "

                "and this client-visible sheet should not be recreated."

            )

        if sheet_name not in sheet_ids:

            raise ValueError(f"Sheet '{sheet_name}' not found in {spreadsheet_id}")


        sid      = spreadsheet_id

        sheet_id = sheet_ids[sheet_name]


        # Read user-configured date range

        date_from, date_to = await self._read_date_config(sid)

        rnp_to    = date_to

        rnp_from  = rnp_to - timedelta(days=6)

        rnp_dates = [fmt_date(rnp_from + timedelta(days=i)) for i in range(7)]


        match sheet_name:

            case "Дата":

                # Re-apply formatting only — never overwrite user's date values

                await self._format_date_sheet_only(sid, sheet_id)

            case "РНП по кабинету":

                await self._create_rnp_store_sheet(sid, sheet_id, date_from, date_to, fast_values_only=True)

            case "Dashboard":

                day_stats = await self._fetch_7day_data(rnp_from, rnp_to, rnp_dates)

                await self._create_dashboard_sheet(sid, sheet_id, rnp_dates, day_stats)

            case "РНП по артикулу":

                day_stats = await self._fetch_7day_data(rnp_from, rnp_to, rnp_dates)

                await self._create_rnp_article_sheet(sid, sheet_id, rnp_dates, day_stats)

            case "РНП по SKU":

                await self._rebuild_rnp_sku(sid, date_from=date_from, date_to=date_to)

            case "РНП по склейке":

                await self._create_rnp_cluster_sheet(sid, sheet_id, date_from, date_to)

            case " помощь по кабинету":

                day_stats = await self._fetch_7day_data(rnp_from, rnp_to, rnp_dates)

                await self._create_ai_help_sheet(sid, sheet_id, rnp_dates, day_stats)

            case "Склады" | "Остатки":

                await self._create_warehouses_sheet(sid, sheet_id)

            case "Отзывы":

                await self._create_feedbacks_sheet(sid, sheet_id)

            case "СПП по артикулу":

                await self._create_spp_sheet(sid, sheet_id)

            case "ДРР по артикулу":

                day_stats = await self._fetch_7day_data(rnp_from, rnp_to, rnp_dates)

                await self._create_drr_sheet(sid, sheet_id, rnp_dates, day_stats)

            case "Юнит-экономика":

                await self._create_unit_economics_sheet(sid, sheet_id)

            case "Внешняя реклама и самовыкупы":

                # No-op: this sheet is filled by the client only and lives
                # in the master template. Constructor was removed
                # intentionally; Apps Script keeps it synced to the DB.
                logger.info("Внешняя реклама и самовыкупы: rebuild skipped (template-only sheet)")

            case "Мои товары":

                await self._create_articles_sheet(sid, sheet_id)

            case "Планирование":

                from scripts.build_planning_sheet import main as build_planning_sheet_main

                await build_planning_sheet_main(spreadsheet_id=sid)

            case "План/Факт" | "План  Факт":

                await build_plan_fact_sheet_main(

                    spreadsheet_id=sid,

                    template_json=PLAN_FACT_TEMPLATE_JSON,

                )

            case "Технический":

                await self._create_tech_sheet(sid, sheet_id)

            case "Рекламные компании":

                await self._create_ad_campaigns_sheet(sid, sheet_id, date_from, date_to)

            case _:

                logger.warning(f"refresh_sheet: '{sheet_name}' not handled")


        await apply_prototype_tab_layout(self._svc, sid)

        logger.success(f"Refreshed '{sheet_name}' in {spreadsheet_id}")


    # =========================================================================

    # Spreadsheet creation

    # =========================================================================


    async def _create_spreadsheet(self, title: str) -> tuple[str, dict[str, int]]:

        body = {

            "properties": {

                "title":    title,

                "locale":   "ru_RU",

                "timeZone": "Europe/Moscow",

            },

            "sheets": [

                {

                    "properties": {

                        "sheetId":  idx,

                        "title":    name,

                        "index":    idx,

                        "gridProperties": {"rowCount": 5000, "columnCount": 40},

                    }

                }

                for idx, name in enumerate(SHEET_NAMES)

            ],

        }

        result = await self._run_sync(

            self._svc.spreadsheets().create(body=body).execute

        )

        sid: str = result["spreadsheetId"]

        sheet_ids = {

            s["properties"]["title"]: s["properties"]["sheetId"]

            for s in result["sheets"]

        }

        folder_id = settings.drive_folder_id

        if folder_id:

            await self._run_sync(

                self._drive.files().update(

                    fileId=sid, addParents=folder_id,

                    removeParents="root", fields="id, parents",

                ).execute

            )

            logger.info(f"Moved to Drive folder: {folder_id}")

        return sid, sheet_ids


    # =========================================================================

    # Data fetch (all sources independent — failures → zeros)

    # =========================================================================

    async def _write_table_shell(

        self,

        sid:          str,

        sheet_id:     int,

        sheet_name:   str,

        headers:      list[str],

        col_widths:   list[int] | None = None,

        freeze_rows:  int = 1,

        freeze_cols:  int = 1,

        extra_rows:   list[list] | None = None,

    ) -> None:

        """

        Write a header row + optional extra rows, then apply navy formatting,

        column widths, borders, and freeze panes.


        extra_rows: additional data rows written below the header (e.g. P&L lines)

        """

        values: list[list] = [headers]

        if extra_rows:

            values.extend(extra_rows)


        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range=f"'{sheet_name}'!A1",

                valueInputOption="USER_ENTERED",

                body={"values": values},

            ).execute

        )


        n_cols = len(headers)

        n_rows = len(values)

        requests: list[dict] = []


        # Freeze

        requests.append({

            "updateSheetProperties": {

                "properties": {

                    "sheetId": sheet_id,

                    "gridProperties": {

                        "frozenRowCount": freeze_rows,

                        "frozenColumnCount": freeze_cols,

                    },

                },

                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

            }

        })


        # Column widths

        widths = col_widths or ([200] + [120] * (n_cols - 1))

        for ci, px in enumerate(widths[:n_cols]):

            requests.append({

                "updateDimensionProperties": {

                    "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                              "startIndex": ci, "endIndex": ci + 1},

                    "properties": {"pixelSize": px},

                    "fields": "pixelSize",

                }

            })


        # Header row formatting

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": 1,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "cell": {

                    "userEnteredFormat": {

                        "backgroundColor": _HEADER_BG,

                        "textFormat": {

                            "bold": True,

                            "foregroundColor": _HEADER_FG,

                            "fontSize": 10,

                        },

                        "horizontalAlignment": "CENTER",

                        "verticalAlignment": "MIDDLE",

                        "wrapStrategy": "CLIP",

                    }

                },

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",

            }

        })


        # First-column style for data rows

        if n_rows > 1:

            requests.append({

                "repeatCell": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": 1, "endRowIndex": n_rows,

                              "startColumnIndex": 0, "endColumnIndex": 1},

                    "cell": {

                        "userEnteredFormat": {

                            "backgroundColor": _COL_A_BG,

                            "textFormat": {"bold": True, "fontSize": 9},

                            "verticalAlignment": "MIDDLE",

                        }

                    },

                    "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",

                }

            })


        # Borders

        thin = {"style": "SOLID", "width": 1, "color": _BORDER_CLR}

        requests.append({

            "updateBorders": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": n_rows,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "top": thin, "bottom": thin, "left": thin, "right": thin,

                "innerHorizontal": thin, "innerVertical": thin,

            }

        })


        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid, body={"requests": requests}

            ).execute

        )


    # =========================================================================

    # Sheet #1 — Dashboard

    # =========================================================================


    async def _create_dashboard_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        dates:     list[str],

        day_stats: dict[str, DayStats],

    ) -> None:

        """

        Summary KPI dashboard — shows period totals + daily sparkline data.

        TODO: add charts / sparklines when Sheets Charts API is added.

        """

        # Aggregate totals across period

        total_orders_count = sum(s.orders_count for s in day_stats.values())

        total_orders_sum   = round(sum(s.orders_sum   for s in day_stats.values()), 2)

        total_sales_count  = sum(s.sales_count  for s in day_stats.values())

        total_sales_sum    = round(sum(s.sales_sum    for s in day_stats.values()), 2)

        total_ad_spend     = round(sum(s.ad_spend_total for s in day_stats.values()), 2)

        avg_price          = round(total_sales_sum / total_sales_count, 2) if total_sales_count else 0

        drr                = round(total_ad_spend / total_orders_sum * 100, 2) if total_orders_sum else 0


        period = f"{dates[0]} — {dates[-1]}" if dates else "—"


        kpi_rows = [

            ["Показатель",           "Значение",         "Ед. изм.", "Примечание"],

            ["Период",               period,              "",         ""],

            ["",                     "",                  "",         ""],

            ["Заказы (шт)",          total_orders_count,  "шт",       ""],

            ["Заказы (₽)",           total_orders_sum,    "₽",        ""],

            ["Продажи / выкупы (шт)", total_sales_count,  "шт",       ""],

            ["Продажи / выкупы (₽)", total_sales_sum,     "₽",        ""],

            ["Средняя цена продажи", avg_price,           "₽",        ""],

            ["Расходы на рекламу",   total_ad_spend,      "₽",        "0 — нет доступа к Advert API"],

            ["ДРР от заказов",       drr,                 "%",        "0 — нет расходов на РК"],

            ["",                     "",                  "",         ""],

            ["— Воронка —",          "",                  "",         "Требует analytics API key"],

            ["Переходов в карточку", 0,                   "шт",       ""],

            ["Положили в корзину",   0,                   "шт",       ""],

            ["Конверсия в корзину",  0,                   "%",        ""],

            ["Конверсия в заказ",    0,                   "%",        ""],

            ["",                     "",                  "",         ""],

            ["— Реклама —",          "",                  "",         "Требует advertising API key"],

            ["Показы (Все РК)",      0,                   "шт",       ""],

            ["Клики (Все РК)",       0,                   "шт",       ""],

            ["CTR (Все РК)",         0,                   "%",        ""],

            ["CR (%)",               0,                   "%",        ""],

        ]


        await self._write_table_shell(

            sid, sheet_id, "Dashboard",

            headers=kpi_rows[0],

            col_widths=[230, 160, 80, 280],

            extra_rows=kpi_rows[1:],

            freeze_cols=1,

        )

        logger.info("Dashboard: written")


    # =========================================================================

    # Sheet #2 — РНП по кабинету

    # =========================================================================


    async def _create_rnp_store_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        date_from: date,

        date_to:   date,

        *,

        fast_values_only: bool = False,
        warehouse_names_override: list[str] | None = None,

    ) -> None:

        """

        Formula-based daily metrics table for the store cabinet.


        Layout

        ------

        Row 1  : A1 = "П ванов А А" (company name)

        Row 2  : A2 = "Дата" label; E2 = ='Дата'!B2, F2 = =E2+1 … up to date_to

        Row 3  : empty spacer

        Rows 4+: one metric per row as defined in RNP_STORE_LABELS[3:]


        Col A is frozen with a wide label column; cols E+ are narrow date columns.

        No background colors on this sheet.

        """

        def _col_letter(n: int) -> str:

            """1-based column index → spreadsheet letter(s): 1→A, 27→AA …"""

            result = ""

            while n > 0:

                n, rem = divmod(n - 1, 26)

                result = chr(65 + rem) + result

            return result

        def _weekday_name_ru(day_value: date) -> str:
            weekday_names = (
                "понедельник",
                "вторник",
                "среда",
                "четверг",
                "пятница",
                "суббота",
                "воскресенье",
            )
            return weekday_names[day_value.weekday()]


        existing_seller_name = ""

        # ── Dimensions ───────────────────────────────────────────────────────

        n_days         = max(1, (date_to - date_from).days + 1)

        DATE_START_COL = 6                                    # F (1-based)

        last_col_idx   = DATE_START_COL + n_days - 1         # 1-based

        last_col       = _col_letter(last_col_idx)

        total_rows     = len(RNP_STORE_LABELS)               # 105

        existing_column_count = 0
        existing_row_count = 0
        existing_date_col_count = 0
        existing_date_read_failed = False
        existing_date_column_pixel_size = 96
        existing_warehouse_labels: list[str] = []
        try:
            state_resp = await self._run_sync(
                self._svc.spreadsheets().get(
                    spreadsheetId=sid,
                    ranges=[
                        "'РНП по кабинету'!A1",
                        "'РНП по кабинету'!F2:ZZ2",
                        "'РНП по кабинету'!A58:A77",
                    ],
                    includeGridData=True,
                    fields=(
                        "sheets(properties(sheetId,gridProperties(rowCount,columnCount)),"
                        "data(startRow,startColumn,rowData.values.formattedValue,columnMetadata.pixelSize))"
                    ),
                ).execute
            )
            for sheet_info in state_resp.get("sheets", []):
                props = sheet_info.get("properties", {})
                if props.get("sheetId") != sheet_id:
                    continue
                grid_props = props.get("gridProperties", {})
                existing_column_count = int(grid_props.get("columnCount", 0) or 0)
                existing_row_count = int(grid_props.get("rowCount", 0) or 0)
                for data_block in sheet_info.get("data", []):
                    start_row = int(data_block.get("startRow", 0) or 0)
                    start_col = int(data_block.get("startColumn", 0) or 0)
                    row_data = data_block.get("rowData", []) or []
                    if start_row == 0 and start_col == 0 and row_data:
                        first_values = row_data[0].get("values", []) or []
                        if first_values:
                            existing_seller_name = str(first_values[0].get("formattedValue") or "").strip()
                            if existing_seller_name in {"П ванов А А", "Название магазина"}:
                                existing_seller_name = ""
                    elif start_row == 1 and start_col == DATE_START_COL - 1 and row_data:
                        date_values = row_data[0].get("values", []) or []
                        existing_date_col_count = len(date_values)
                        column_metadata = data_block.get("columnMetadata", []) or []
                        if existing_date_col_count > 0 and len(column_metadata) >= existing_date_col_count:
                            existing_date_column_pixel_size = int(
                                column_metadata[existing_date_col_count - 1].get(
                                    "pixelSize", existing_date_column_pixel_size
                                )
                            )
                    elif start_row == 57 and start_col == 0:
                        for warehouse_row in row_data:
                            row_values = warehouse_row.get("values", []) or []
                            label = _normalize_rnp_store_warehouse_name(
                                row_values[0].get("formattedValue") if row_values else ""
                            )
                            if _is_rnp_store_excluded_warehouse(label):
                                existing_warehouse_labels.append("")
                            else:
                                existing_warehouse_labels.append(label)
                break
        except Exception as exc:
            existing_date_read_failed = True
            logger.debug(f"РНП по кабинету: could not read existing sheet state ({exc})")

        previous_last_col_idx = (
            DATE_START_COL + existing_date_col_count - 1
            if existing_date_col_count > 0
            else DATE_START_COL - 1
        )
        preserve_existing_formatting = existing_date_col_count > 0 or existing_date_read_failed

        def _existing_rnp_store_format_requests() -> list[dict]:
            requests: list[dict] = []

            target_column_count = max(existing_column_count, last_col_idx)
            if existing_row_count < total_rows or existing_column_count < target_column_count:
                requests.append({
                    "updateSheetProperties": {
                        "properties": {
                            "sheetId": sheet_id,
                            "gridProperties": {
                                "rowCount": total_rows,
                                "columnCount": target_column_count,
                            },
                        },
                        "fields": "gridProperties.rowCount,gridProperties.columnCount",
                    }
                })

            if previous_last_col_idx >= DATE_START_COL and last_col_idx > previous_last_col_idx:
                requests.append({
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": previous_last_col_idx,
                            "endIndex": last_col_idx,
                        },
                        "properties": {"pixelSize": existing_date_column_pixel_size},
                        "fields": "pixelSize",
                    }
                })
                requests.append({
                    "copyPaste": {
                        "source": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": total_rows,
                            "startColumnIndex": previous_last_col_idx - 1,
                            "endColumnIndex": previous_last_col_idx,
                        },
                        "destination": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": total_rows,
                            "startColumnIndex": previous_last_col_idx,
                            "endColumnIndex": last_col_idx,
                        },
                        "pasteType": "PASTE_FORMAT",
                        "pasteOrientation": "NORMAL",
                    }
                })

            return requests


        # ── 1. Clear old content + delete existing dimension groups ──────────
        # We only clear the daily-data area (F2 onwards) and the warehouse
        # rows in column A (58:77). Labels in A1:A57 / A78:A105, the merge
        # of A1:B3, the C1:E3 helpers and column B all live in the template
        # and must never be wiped. This guarantees that an interrupted
        # rebuild leaves the sheet in a usable state.
        needs_tail_clear = existing_date_read_failed or (
            existing_date_col_count > 0 and existing_date_col_count > n_days
        )
        if needs_tail_clear:
            await self._run_sync(
                self._svc.spreadsheets().values().clear(
                    spreadsheetId=sid,
                    range=f"'РНП по кабинету'!{_col_letter(last_col_idx + 1)}2:ZZ{total_rows}"
                    if last_col_idx < 702
                    else f"'РНП по кабинету'!F2:ZZ{total_rows}",
                ).execute
            )


        # Delete all existing row/column groups on this sheet so they don't

        # stack up each time the sheet is rebuilt.

        sheet_meta = {"sheets": []}
        if not fast_values_only and not preserve_existing_formatting:
            sheet_meta = await self._run_sync(

                self._svc.spreadsheets().get(

                    spreadsheetId=sid,

                    fields="sheets(properties.sheetId,rowGroups,columnGroups)",

                ).execute

            )

        delete_group_requests: list[dict] = []

        for s in sheet_meta.get("sheets", []):

            if s["properties"]["sheetId"] != sheet_id:

                continue

            for grp in s.get("rowGroups", []):

                rng = grp["range"]

                delete_group_requests.append({

                    "deleteDimensionGroup": {

                        "range": {

                            "sheetId":    sheet_id,

                            "dimension":  "ROWS",

                            "startIndex": rng["startIndex"],

                            "endIndex":   rng["endIndex"],

                        }

                    }

                })

            for grp in s.get("columnGroups", []):

                rng = grp["range"]

                delete_group_requests.append({

                    "deleteDimensionGroup": {

                        "range": {

                            "sheetId":    sheet_id,

                            "dimension":  "COLUMNS",

                            "startIndex": rng["startIndex"],

                            "endIndex":   rng["endIndex"],

                        }

                    }

                })

        if delete_group_requests:

            await self._run_sync(

                self._svc.spreadsheets().batchUpdate(

                    spreadsheetId=sid,

                    body={"requests": delete_group_requests},

                ).execute

            )

            logger.debug(f"РНП по кабинету: deleted {len(delete_group_requests)} existing groups")


        # ── 2. Write labels in col A (rows 1-105) ────────────────────────────

        seller_name = existing_seller_name or RNP_STORE_LABELS[0]
        seller_info_keys: list[str] = []
        if self._stats_key:
            seller_info_keys.append(self._stats_key)
        fallback_stats_key = await self._resolve_wb_api_key_for_spreadsheet(sid)
        if fallback_stats_key and fallback_stats_key not in seller_info_keys:
            seller_info_keys.append(fallback_stats_key)

        for candidate_key in seller_info_keys:
            try:
                seller_info = await SellerInfoService(candidate_key).fetch()
                if seller_info.get("name"):
                    seller_name = str(seller_info["name"]).strip() or seller_name
                    break
            except Exception as exc:
                logger.warning(f"РНП по кабинету: could not fetch seller-info ({exc})")


        # We do NOT bulk-write A1:A{total_rows} anymore — the labels in
        # rows 4-57 and 79-105 are part of the template the client
        # received and must never be touched. Only A1 (seller name) gets
        # updated, and only when it has actually changed.
        value_updates: list[dict[str, Any]] = []
        if seller_name and seller_name != existing_seller_name:
            value_updates.append({
                "range": "'РНП по кабинету'!A1",
                "values": [[seller_name]],
            })
            logger.info(
                f"РНП по кабинету: seller name updated "
                f"({existing_seller_name!r} -> {seller_name!r})"
            )


        # C2:E2 ("График"/"Итого:"/"1 заказ:") and B3 are part of the
        # template header — never touched by the rebuild.

        # ── Warehouses A58:A77 ─────────────────────────────────────────────
        # Rules:
        #   * Once a warehouse appears in this 20-slot block, its label is
        #     never removed — even if it stops being used. Doing so would
        #     break historical data displayed in that row.
        #   * New warehouses are added to free slots (empty cells).
        #   * If the active set has > 20 names, only the first 20 are kept.
        #   * Active rows are sorted descending by stock count of the last
        #     day of the period; deactivated warehouses (still present but
        #     with no current stock) drop to the end.
        # ───────────────────────────────────────────────────────────────────
        if warehouse_names_override is not None:
            active_warehouse_names = [

                _normalize_rnp_store_warehouse_name(name)

                for name in warehouse_names_override

                if not _is_rnp_store_excluded_warehouse(name)

            ][:20]
        else:
            active_warehouse_names = [

                _normalize_rnp_store_warehouse_name(name)

                for name in await WarehousesDbService().get_unique_warehouse_names(sid)

                if not _is_rnp_store_excluded_warehouse(name)

            ][:20]

        while len(existing_warehouse_labels) < 20:
            existing_warehouse_labels.append("")

        # Combine: keep all previously-known warehouses, then append any
        # active warehouses that aren't already present.
        seen_names = {n for n in existing_warehouse_labels if n}
        merged_warehouse_names: list[str] = [n for n in existing_warehouse_labels if n]
        for name in active_warehouse_names:
            if name and name not in seen_names:
                merged_warehouse_names.append(name)
                seen_names.add(name)

        # WB-warehouse slots are A58..A77 (20 rows). Row 78 is reserved
        # for the FBS (seller-warehouse) total — its label sits in the
        # template and we never overwrite it from the warehouse-sort
        # logic.
        merged_warehouse_names = merged_warehouse_names[:20]

        # Sort by last-day stock (descending). Warehouses with zero on the
        # last day fall to the end but stay in the block. Sorting is stable,
        # so the historical ordering is kept among ties.
        last_day_stocks: dict[str, int] = {}
        try:
            warehouse_db_rows = await WarehousesDbService().get_rows(
                sid, date_from=date_to, date_to=date_to
            )
            for row in warehouse_db_rows:
                wname = _normalize_rnp_store_warehouse_name(row.get("warehouseName", ""))
                if not wname or _is_rnp_store_excluded_warehouse(wname):
                    continue
                qty = int(row.get("quantity") or 0)
                last_day_stocks[wname] = last_day_stocks.get(wname, 0) + qty
        except Exception as exc:
            logger.debug(f"РНП по кабинету: could not read last-day stocks ({exc})")

        merged_warehouse_names.sort(
            key=lambda n: last_day_stocks.get(n, 0),
            reverse=True,
        )

        warehouse_label_values = (
            [[name] for name in merged_warehouse_names]
            + [[""] for _ in range(20 - len(merged_warehouse_names))]
        )
        warehouse_names = merged_warehouse_names
        # Labels are dynamic data, not template styling: keep them aligned with
        # the newly sorted stock rows even during the initial/fast refresh.
        value_updates.append({
            "range": "'РНП по кабинету'!A58:A77",
            "values": warehouse_label_values,
        })

        # Use direct values instead of formulas linked to B3.
        # This keeps the whole sheet consistent while the async rebuild is running:
        # otherwise only the date header shifts immediately after editing B3.
        date_formulas = [fmt_date(date_from)]
        for i in range(1, n_days):
            date_formulas.append(fmt_date(date_from + timedelta(days=i)))


        # ── 4. Day-of-week values in row 3 (F3 onwards) ─────────────────────
        dow_formulas = [
            _weekday_name_ru(date_from + timedelta(days=i))
            for i in range(n_days)
        ]
        value_updates.extend([
            {
                "range": f"'РНП по кабинету'!F2:{last_col}2",
                "values": [date_formulas],
            },
            {
                "range": f"'РНП по кабинету'!F3:{last_col}3",
                "values": [dow_formulas],
            },
        ])


        current_cost_by_nm: dict[int, float] = {}
        cost_by_nm_day: dict[tuple[int, date], float] = {}
        try:
            products_resp = (
                self._svc.spreadsheets().values().get(
                    spreadsheetId=sid,
                    range="'Мои товары'!A4:P",
                    valueRenderOption="FORMATTED_VALUE",
                ).execute()
            )
            cost_lookup = build_my_products_cost_lookup(
                products_resp.get("values", []) or [],
                date_from,
                date_to,
            )
            cost_by_nm_day = cost_lookup.by_nm_day
            current_cost_by_nm = {
                nm_id: cost
                for (nm_id, day), cost in cost_by_nm_day.items()
                if day == date_to
            }
        except Exception as exc:
            logger.warning(f"РНП по кабинету: failed to read current costs from 'Мои товары': {exc}")

        db_funnel_metrics = await RnpStoreMetricsService().build_funnel_metrics(

            spreadsheet_id=sid,

            date_from=date_from,

            date_to=date_to,

            current_cost_by_nm=current_cost_by_nm,
            cost_by_nm_day=cost_by_nm_day,

        )


        logger.info(

            f"РНП по кабинету: structure written "

            f"({n_days} date columns, {total_rows} label rows)"

        )


        # ── 6. All metric formulas rows 5–105 (one batchUpdate call) ─────────


        def _row_formula(ri: int, col: str, day_idx: int = 0) -> str | None:

            """Return formula string (with leading '=') for 0-based row index ri.

            day_idx is the 0-based day offset used for inter-day comparisons.
            All formulas use IFERROR to handle '-' (missing data) gracefully."""

            match ri:

                # row 5  — Общее количество Заказов

                case 4:  return None

                # row 6  — Органические заказы в деньгах = органические шт × средний чек

                case 5:  return f'=ЕСЛИОШИБКА({col}7*{col}10;"-")'

                # row 7  — Органические заказы в штуках = total − ad orders

                case 6:  return f'=ЕСЛИОШИБКА(МАКС(0;{col}5-{col}8);"-")'

                # row 8  — Искусственные заказы в штуках (вводится вручную продавцом)

                case 7:  return None

                # row 10 — Средний чек

                case 9:  return f'=ЕСЛИОШИБКА(ЕСЛИ({col}5>0;{col}4/{col}5;"-");"-")'

                # row 12 — ДРР от Заказов

                case 11: return f'=ЕСЛИ(ЕЧИСЛО({col}16);ЕСЛИ({col}16=0;0;ЕСЛИОШИБКА(ЕСЛИ({col}4>0;{col}16/{col}4*100;"-");"-"));"-")'

                # row 14 — ДРР от Выкупов

                case 13: return f'=ЕСЛИ(ЕЧИСЛО({col}16);ЕСЛИ({col}16=0;0;ЕСЛИОШИБКА(ЕСЛИ({col}52>0;{col}16/{col}52*100;"-");"-"));"-")'

                # row 16 — Расходы на рекламу (Все РК)

                case 15: return None

                # row 17 — Расход Единая РК

                case 16: return None

                # row 18 — Расход Ручная РК

                case 17: return None

                # row 20 — Общая ставка CPM (руб/1000 показов)

                case 19: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}40>0;{col}16/{col}40*1000;"-");"-")'

                # row 21 — Ставка Единая РК

                case 20: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}41>0;{col}17/{col}41*1000;"-");"-")'

                # row 22 — Ставка Ручная РК

                case 21: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}42>0;{col}18/{col}42*1000;"-");"-")'

                # row 24 — Общий CPC

                case 23: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}44>0;{col}16/{col}44;"-");"-")'

                # row 25 — CPC Единая

                case 24: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}45>0;{col}17/{col}45;"-");"-")'

                # row 26 — CPC Ручная

                case 25: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}46>0;{col}18/{col}46;"-");"-")'

                # row 28 — Общий CTR (%)

                case 27: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}40>0;{col}44/{col}40*100;"-");"-")'

                # row 29 — CTR Единая

                case 28: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}41>0;{col}45/{col}41*100;"-");"-")'

                # row 30 — CTR Ручная

                case 29: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}42>0;{col}46/{col}42*100;"-");"-")'

                # row 32 — Конверсия в Корзину CR1 = cartCount / openCount

                case 31: return None

                # row 34 — Конверсия в Заказ CR2 = orderCount / cartCount

                case 33: return None

                # row 36 — Общий CPO = spend / orders

                case 35: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}5>0;{col}16/{col}5;"-");"-")'

                # row 38 — Общий CPS = spend / buyouts

                case 37: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}53>0;{col}16/{col}53;"-");"-")'

                # row 40 — Сумма Показов (Все РК)

                case 39: return None

                # row 41 — Показы Единая

                case 40: return None

                # row 42 — Показы Ручная

                case 41: return None

                # row 44 — Сумма кликов (Все РК)

                case 43: return None

                # row 45 — Клики Единая

                case 44: return None

                # row 46 — Клики Ручная

                case 45: return None

                # row 48 — Процент органических кликов

                case 47: return f'=ЕСЛИОШИБКА(ЕСЛИ({col}49>0;МАКС(0;({col}49-{col}44)/{col}49*100);"-");"-")'

                # row 49 — Сумма переходов в карточку (openCount)

                case 48: return None

                # row 50 — Органические переходы = openCount − ad clicks

                case 49: return f'=ЕСЛИОШИБКА(МАКС(0;{col}49-{col}44);"-")'

                # row 52 — Сумма Выкупов (buyoutSum, руб)

                case 51: return None

                # row 53 — Количество продаж (buyoutCount, шт)

                case 52: return None

                # row 55 — Процент выкупа:

                # среднее по артикулам из воронки как

                #   Продажи / (Продажи + Отмены) * 100

                # учитываются только артикулы, где (Продажи + Отмены) > 0

                case 54: return None

                # rows 57-93 — остатки и замороженные деньги по данным PostgreSQL cache

                case 56:

                    return None

                case 57 | 58 | 59 | 60 | 61 | 62 | 63 | 64 | 65 | 66 | 67 | 68 | 69 | 70 | 71 | 72 | 73 | 74 | 75 | 76 | 77:

                    return None

                case 78:

                    return (

                        f'=IF(OR({col}80="-";{col}81="-");"-";{col}80+{col}81)'

                    )

                case 79:

                    return None

                case 80:

                    return None

                case 82:

                    return (

                        f'=IF(OR({col}84="-";{col}85="-");"-";{col}84+{col}85)'

                    )

                case 83:

                    # Direct value from RnpStoreMetricsService.capital_in_stock_cost.
                    return None

                case 84:

                    # Direct value from RnpStoreMetricsService.capital_in_transit_cost.
                    return None

                case 86:

                    return (

                        f'=IF(OR({col}88="-";{col}89="-");"-";{col}88+{col}89)'

                    )

                case 87:

                    # Direct value from RnpStoreMetricsService.capital_in_stock
                    # — per-SKU sum of quantity × seller-discounted price.
                    return None

                case 88:

                    # Direct value from RnpStoreMetricsService.capital_in_transit.
                    return None

                case 90:

                    return f'=IF(OR({col}87="-";{col}83="-");"-";{col}87-{col}83)'

                case 91:

                    return f'=IF(OR({col}88="-";{col}84="-");"-";{col}88-{col}84)'

                case 92:

                    return f'=IF(OR({col}89="-";{col}85="-");"-";{col}89-{col}85)'

                # row 95 — "ТОП 5 ...": change detector vs previous day

                # "Локомотивы изменились!" только если появился новый артикул,

                # которого не было вчера или пропал старый. Перестановка мест
                # при том же множестве артикулов — «Локомотивы прежние».

                # Логика: сравниваем множество nm_id за сегодня с множеством
                # nm_id за вчера без учёта порядка.

                # Для этого проверяем включение в обе стороны.

                case 94:

                    if day_idx == 0:

                        return ""   # first day — no previous day to compare

                    prev = _col_letter(DATE_START_COL + day_idx - 1)

                    nm_rows = (96, 98, 100, 102, 104)

                    # Вертикальные массивы из 5 nm_id за сегодня и вчера.

                    prev_arr = f"{{{prev}96;{prev}98;{prev}100;{prev}102;{prev}104}}"
                    cur_arr = f"{{{col}96;{col}98;{col}100;{col}102;{col}104}}"

                    checks_today_in_prev = ";".join(

                        f"ЕСЛИОШИБКА(СЧЁТЕСЛИ({prev_arr};{col}{r})>0;ЛОЖЬ)"

                        for r in nm_rows

                    )
                    checks_prev_in_today = ";".join(

                        f"ЕСЛИОШИБКА(СЧЁТЕСЛИ({cur_arr};{prev}{r})>0;ЛОЖЬ)"

                        for r in nm_rows

                    )
                    both_empty = f"И(СЧЁТЗ({prev_arr})=0;СЧЁТЗ({cur_arr})=0)"

                    return (

                        f'=ЕСЛИ(ИЛИ({both_empty};И({checks_today_in_prev};{checks_prev_in_today}))'

                        f';"Локомотивы прежние";"Локомотивы изменились!")'

                    )

                # rows 96,98,100,102,104 — TOP-5 nm_id with hyperlink to WB

                case 95 | 97 | 99 | 101 | 103:

                    return None

                # rows 97,99,101,103,105 — TOP-5 order sum

                case 96 | 98 | 100 | 102 | 104:

                    return None

                case _:

                    return None


        # Build batch data: one entry per non-empty metric row

        batch_data: list[dict] = []

        for ri, label in enumerate(RNP_STORE_LABELS):

            if ri < 4:      # rows 1-4 already written above

                continue

            day_formulas: list[str] = []

            for i in range(n_days):

                col = _col_letter(DATE_START_COL + i)

                f = _row_formula(ri, col, i)

                day_formulas.append(f if f is not None else "")

            # Skip entirely-empty rows (all spacers have no formula)

            if any(day_formulas):

                sheet_row = ri + 1   # 1-based

                batch_data.append({

                    "range": (

                        f"'РНП по кабинету'!"

                        f"F{sheet_row}:{last_col}{sheet_row}"

                    ),

                    "values": [day_formulas],

                })


        if batch_data:
            value_updates.extend(batch_data)
            logger.info(

                f"РНП по кабинету: metric formulas written "

                f"({len(batch_data)} rows × {n_days} days)"

            )


        db_direct_data: list[dict] = []

        row_values: dict[int, list] = {

            4: [],

            5: [],

            16: [],

            17: [],

            18: [],

            32: [],

            34: [],

            40: [],

            41: [],

            42: [],

            44: [],

            45: [],

            46: [],

            49: [],

            52: [],

            53: [],

            55: [],

            57: [],

            58: [],

            59: [],

            60: [],

            61: [],

            62: [],

            63: [],

            64: [],

            65: [],

            66: [],

            67: [],

            68: [],

            69: [],

            70: [],

            71: [],

            72: [],

            73: [],

            74: [],

            75: [],

            76: [],

            77: [],

            78: [],

            80: [],

            81: [],

            84: [],

            85: [],

            88: [],

            89: [],

            96: [],

            97: [],

            98: [],

            99: [],

            100: [],

            101: [],

            102: [],

            103: [],

            104: [],

            105: [],

        }

        for i in range(n_days):

            day_key = (date_from + timedelta(days=i)).isoformat()

            metric = db_funnel_metrics.get(day_key) or RnpStoreDayMetrics()

            row_values[4].append(metric.order_sum if metric.has_funnel_data else "-")

            row_values[5].append(metric.order_count if metric.has_funnel_data else "-")

            row_values[16].append(metric.ad_spend_total if metric.has_ad_data else "-")

            row_values[17].append(metric.ad_spend_unified if metric.has_ad_data else "-")

            row_values[18].append(metric.ad_spend_manual if metric.has_ad_data else "-")

            row_values[32].append(metric.conv_cart_pct if metric.has_funnel_data else "-")

            row_values[34].append(metric.conv_order_pct if metric.has_funnel_data else "-")

            row_values[40].append(metric.ad_views_total if metric.has_ad_data else "-")

            row_values[41].append(metric.ad_views_unified if metric.has_ad_data else "-")

            row_values[42].append(metric.ad_views_manual if metric.has_ad_data else "-")

            row_values[44].append(metric.ad_clicks_total if metric.has_ad_data else "-")

            row_values[45].append(metric.ad_clicks_unified if metric.has_ad_data else "-")

            row_values[46].append(metric.ad_clicks_manual if metric.has_ad_data else "-")

            row_values[49].append(metric.open_count if metric.has_funnel_data else "-")

            row_values[52].append(metric.buyout_sum if metric.has_buyout_data else "-")

            row_values[53].append(metric.buyout_count if metric.has_buyout_data else "-")

            row_values[55].append(metric.buyout_pct_avg if metric.has_buyout_data else "-")


            row_values[57].append(metric.warehouse_total_qty if metric.warehouse_has_data else "-")

            for warehouse_index in range(20):

                warehouse_name = warehouse_names[warehouse_index] if warehouse_index < len(warehouse_names) else ""

                sheet_row = 58 + warehouse_index

                if not warehouse_name:

                    row_values[sheet_row].append("")

                elif metric.warehouse_has_data:

                    row_values[sheet_row].append(metric.warehouse_named_qty.get(warehouse_name, 0))

                else:

                    row_values[sheet_row].append("-")

            # Row 78 — FBS (own warehouse) total. fbs_qty is None for
            # days where we did not yet record a snapshot.
            row_values[78].append(metric.fbs_qty if metric.fbs_qty is not None else "-")


            row_values[80].append(metric.warehouse_to_customer_qty if metric.warehouse_has_data else "-")

            row_values[81].append(metric.warehouse_return_qty if metric.warehouse_has_data else "-")

            row_values[84].append(
                round(metric.capital_in_stock_cost, 2)
                if metric.capital_in_stock_cost is not None
                else "-"
            )
            row_values[85].append(
                round(metric.capital_in_transit_cost, 2)
                if metric.capital_in_transit_cost is not None
                else "-"
            )

            # Row 88 / 89 — Заморожено в выручке (per-SKU spp_price).
            # capital_in_stock and capital_in_transit are computed by
            # RnpStoreMetricsService as SUM(qty × spp_price) per nm,
            # which matches what the WB seller cabinet shows ("сумма
            # цен всех остатков с учётом скидок продавца").
            row_values[88].append(
                round(metric.capital_in_stock, 2)
                if metric.capital_in_stock is not None
                else "-"
            )
            row_values[89].append(
                round(metric.capital_in_transit, 2)
                if metric.capital_in_transit is not None
                else "-"
            )

            for rank in range(5):

                nm_row = 96 + rank * 2

                sum_row = 97 + rank * 2

                if rank < len(metric.top_skus):

                    top_item = metric.top_skus[rank]

                    hyperlink_formula = (

                        '=ГИПЕРССЫЛКА('

                        f'"https://www.wildberries.ru/catalog/{top_item.nm_id}/detail.aspx";'

                        f'"{top_item.nm_id}")'

                    )

                    row_values[nm_row].append(hyperlink_formula)

                    row_values[sum_row].append(top_item.order_sum)

                else:

                    row_values[nm_row].append("")

                    row_values[sum_row].append("")


        for sheet_row, values in row_values.items():

            if values:

                db_direct_data.append({

                    "range": f"'РНП по кабинету'!F{sheet_row}:{last_col}{sheet_row}",

                    "values": [values],

                })


        if db_direct_data:
            value_updates.extend(db_direct_data)
            logger.info(

                f"РНП по кабинету: DB-backed funnel values written "

                f"({len(db_direct_data)} rows × {n_days} days)"

            )


        manual_row_values = [
            (
                f'=IFERROR(SUMIF(\'Внешняя реклама и самовыкупы\'!$K:$K;{_col_letter(DATE_START_COL + i)}$2;'
                f'\'Внешняя реклама и самовыкупы\'!$M:$M);0)'
                f'+IFERROR(SUMPRODUCT(('
                f'\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000<>"")*'
                f'(IFERROR(\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000+0;'
                f'IFERROR(DATE(VALUE(RIGHT(\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000;4));'
                f'VALUE(MID(\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000;4;2));'
                f'VALUE(LEFT(\'Внешняя реклама и самовыкупы\'!$A$5:$A$1000;2)));0))='
                f'IFERROR({_col_letter(DATE_START_COL + i)}$2+0;'
                f'IFERROR(DATE(VALUE(RIGHT({_col_letter(DATE_START_COL + i)}$2;4));'
                f'VALUE(MID({_col_letter(DATE_START_COL + i)}$2;4;2));'
                f'VALUE(LEFT({_col_letter(DATE_START_COL + i)}$2;2)));0))'
                f')*(\'Внешняя реклама и самовыкупы\'!$E$5:$E$1000=TRUE));0)'
            )
            for i in range(n_days)
        ]
        manual_store_data = [{

            "range": f"'РНП по кабинету'!F8:{last_col}8",

            "values": [manual_row_values],

        }]
        value_updates.extend(manual_store_data)


        # ── 7. Итого (D) and На единицу (E) column formulas ─────────────────

        # D: СУММ(F{row}:{last_col}{row}) for non-pct rows with data

        # E: СРЗНАЧ(F{row}:{last_col}{row}) for all rows with data (incl. pct)

        cd_data: list[dict] = []

        for ri, label in enumerate(RNP_STORE_LABELS):

            if not label:

                continue          # spacer row — nothing in C/D

            if ri < 3:

                continue          # rows 1-3: company name / date / day-of-week

            sheet_row = ri + 1   # 1-based

            # ri==3  = "Сумма заказов": formula written separately in step 5, not via _row_formula

            # ri==7  = "Искусственные заказы": manual input — no C/D aggregates

            # ri==94 = "ТОП 5 ...": text label, no C/D

            # ri=95,97,99,101,103 = "N место" (nm_id hyperlinks): no C/D

            # ri=96,98,100,102,104 = "сумма заказов за день" под TOP-5:
            #   each day a *different* nm_id can occupy that position,
            #   so summing/averaging those values is meaningless.

            # summing nm_ids is meaningless

            _NO_CD = frozenset({94, 95, 96, 97, 98, 99, 100, 101, 102, 103, 104})
            # rows where Sum (D) is meaningless — only the average (E) is shown.
            #   ri=9   row 10  Средний чек          (already a daily average — summing dailies is wrong)
            #   ri=19  row 20  CPM Все РК           (₽ per 1000 impressions — per-day rate)
            #   ri=20  row 21  CPM Единая РК
            #   ri=21  row 22  CPM Ручная РК
            #   ri=23  row 24  CPC Все РК           (₽ per click — per-day rate)
            #   ri=24  row 25  CPC Единая РК
            #   ri=25  row 26  CPC Ручная РК
            #   ri=35  row 36  CPO                  (₽ per order)
            #   ri=37  row 38  CPS                  (₽ per sale)
            #   ri=56  row 57  Остаток на складах WB (snapshot)
            #   ri=77..80 rows 78:81 warehouse/FBS transit snapshots
            #   ri=82..84 rows 83:85 frozen capital in cost snapshots
            #   ri=86..88 rows 87:89 frozen capital in revenue snapshots
            #   ri=90..92 rows 91:93 frozen capital in profit snapshots
            _NO_D_SUM = frozenset({
                9, 19, 20, 21, 23, 24, 25, 35, 37, 56,
                77, 78, 79, 80,
                82, 83, 84,
                86, 87, 88,
                90, 91, 92,
            })

            has_data = (

                (_row_formula(ri, "F") is not None)

                or (ri == 3)

                or (ri in _RNP_STORE_DB_VALUE_ROWS)

            ) and (ri not in _NO_CD)

            is_pct   = label in _PCT_METRICS

            if not has_data:

                continue

            sum_f = (

                ""

                if is_pct or ri in _NO_D_SUM else

                f'=ЕСЛИ(СЧЁТ(F{sheet_row}:{last_col}{sheet_row})>0;'

                f'СУММ(F{sheet_row}:{last_col}{sheet_row});"-")'

            )

            avg_f = (

                f'=ЕСЛИ(СЧЁТ(F{sheet_row}:{last_col}{sheet_row})>0;'

                f'СРЗНАЧ(F{sheet_row}:{last_col}{sheet_row});"-")'

            )

            cd_data.append({

                "range": f"'РНП по кабинету'!D{sheet_row}:E{sheet_row}",

                "values": [[sum_f, avg_f]],

            })

        # Sparklines + D/E aggregates must always be rebuilt because the
        # period width changes together with the active date window.
        _NO_SPARKLINE = frozenset({0, 1, 2, 94, 95, 97, 99, 101, 103})
        spark_data: list[dict] = []
        for ri, label in enumerate(RNP_STORE_LABELS):
            if not label:
                continue
            if ri in _NO_SPARKLINE:
                continue
            sheet_row = ri + 1
            spark_f = (
                f'=ЕСЛИОШИБКА(SPARKLINE(F{sheet_row}:{last_col}{sheet_row};'
                f'{{"charttype"\\"column";'
                f'"color"\\"#2F6BFF";'
                f'"highcolor"\\"#0B5394";'
                f'"lowcolor"\\"#9AA0A6";'
                f'"empty"\\"zero";'
                f'"nan"\\"convert";'
                f'"ymin"\\0;'
                f'"axis"\\TRUE;'
                f'"axiscolor"\\"#BDBDBD"}});"")'
            )
            spark_data.append({
                "range": f"'РНП по кабинету'!C{sheet_row}",
                "values": [[spark_f]],
            })

        if cd_data or spark_data:
            value_updates.extend(cd_data + spark_data)
            logger.info(
                "РНП по кабинету: D/E aggregates + sparklines written "
                f"({len(cd_data) + len(spark_data)} rows)"
            )

        pre_value_requests = _existing_rnp_store_format_requests()
        if pre_value_requests:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": pre_value_requests},
                ).execute
            )

        if value_updates:
            await self._run_sync(
                self._svc.spreadsheets().values().batchUpdate(
                    spreadsheetId=sid,
                    body={"valueInputOption": "USER_ENTERED", "data": value_updates},
                ).execute
            )


        # ── 9. Formatting ─────────────────────────────────────────────────────
        # The reduced service always starts from a ready-made template, so the
        # sheet structure/formatting must stay template-owned:
        #   - row/column groups
        #   - widths / heights
        #   - header fills
        #   - merges / borders / static fonts
        #
        # Reapplying those styles from Python caused real drift from the
        # template: duplicated groups, changed widths and mismatched header
        # colors. From here on the builder only writes values/formulas above;
        # all visual structure is preserved exactly as copied from the
        # template (plus the small format-extension helper used before values
        # are written when the date range grows to the right).
        logger.success("РНП по кабинету: values ready; template formatting preserved")
        return

        requests = []

        requests.append({
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {
                        "rowCount": total_rows,
                    },
                },
                "fields": "gridProperties.rowCount",
            }
        })


        # Clear ALL background colors first (set entire used range to white)

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": total_rows,

                          "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},

                }},

                "fields": "userEnteredFormat.backgroundColor",

            }

        })


        # Clear old merged ranges in A:E rows 1-3, then rebuild.
        requests.append({
            "unmergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 0, "endRowIndex": 3,
                          "startColumnIndex": 0, "endColumnIndex": 5},
            }
        })
        # Also unmerge A:B for data rows
        requests.append({
            "unmergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 3, "endRowIndex": total_rows,
                          "startColumnIndex": 0, "endColumnIndex": 2},
            }
        })

        # Merge A1:B3 (company name spans all 3 header rows)
        requests.append({
            "mergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 0, "endRowIndex": 3,
                          "startColumnIndex": 0, "endColumnIndex": 2},
                "mergeType": "MERGE_ALL",
            }
        })
        # Merge C2:C3
        requests.append({
            "mergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 1, "endRowIndex": 3,
                          "startColumnIndex": 2, "endColumnIndex": 3},
                "mergeType": "MERGE_ALL",
            }
        })
        # Merge D2:D3
        requests.append({
            "mergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 1, "endRowIndex": 3,
                          "startColumnIndex": 3, "endColumnIndex": 4},
                "mergeType": "MERGE_ALL",
            }
        })
        # Merge E2:E3
        requests.append({
            "mergeCells": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 1, "endRowIndex": 3,
                          "startColumnIndex": 4, "endColumnIndex": 5},
                "mergeType": "MERGE_ALL",
            }
        })

        for row_idx in range(3, total_rows):
            requests.append({
                "mergeCells": {
                    "range": {"sheetId": sheet_id,
                              "startRowIndex": row_idx, "endRowIndex": row_idx + 1,
                              "startColumnIndex": 0, "endColumnIndex": 2},
                    "mergeType": "MERGE_ALL",
                }
            })


        # Group columns C-E so graph/total/per-unit can be collapsed with +

        requests.append({

            "addDimensionGroup": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 2, "endIndex": 5},

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 2, "endIndex": 4},

                "properties": {"hiddenByUser": False}, "fields": "hiddenByUser",

            }

        })


        # Freeze rows 1-3 and columns A-E

        requests.append({

            "updateSheetProperties": {

                "properties": {

                    "sheetId": sheet_id,

                    "gridProperties": {"frozenRowCount": 3, "frozenColumnCount": 5},

                },

                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

            }

        })


        # Column widths

        # Prototype layout: A/B labels, C graph, D total, E avg/unit, F+ dates.

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 0, "endIndex": 1},

                "properties": {"pixelSize": 126}, "fields": "pixelSize",

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 1, "endIndex": 2},

                "properties": {"pixelSize": 126}, "fields": "pixelSize",

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 2, "endIndex": 3},

                "properties": {"pixelSize": 164}, "fields": "pixelSize",

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 3, "endIndex": 4},

                "properties": {"pixelSize": 120}, "fields": "pixelSize",

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 4, "endIndex": 5},

                "properties": {"pixelSize": 114}, "fields": "pixelSize",

            }

        })

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 5, "endIndex": last_col_idx},

                "properties": {"pixelSize": 96}, "fields": "pixelSize",

            }

        })


        # Column E (1 заказ / среднее) — always float format
        requests.append({
            "repeatCell": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": 3, "endRowIndex": total_rows,
                          "startColumnIndex": 4, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,##0.00"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        })

        # Row 95 (index 94) — taller + wrap so "Локомотивы изменились!" fits

        requests.append({

            "updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 94, "endIndex": 95},

                "properties": {"pixelSize": 60},

                "fields": "pixelSize",

            }

        })

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 94, "endRowIndex": 95,

                          "startColumnIndex": 5, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "wrapStrategy": "WRAP",

                    "verticalAlignment": "MIDDLE",

                    "horizontalAlignment": "CENTER",

                }},

                "fields": "userEnteredFormat(wrapStrategy,verticalAlignment,horizontalAlignment)",

            }

        })


        # All label cells (cols A:B, all 105 rows) — base style: size 10, NOT bold

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": total_rows,

                          "startColumnIndex": 0, "endColumnIndex": 2},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"bold": False, "fontSize": 10},

                    "verticalAlignment": "MIDDLE", "wrapStrategy": "WRAP",

                }},

                "fields": "userEnteredFormat(textFormat,verticalAlignment,wrapStrategy)",

            }

        })


        # Bold + size 12 for company name (A1:B2)

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 2,

                          "startColumnIndex": 0, "endColumnIndex": 2},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"bold": True, "fontSize": 12},

                    "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(textFormat,verticalAlignment)",

            }

        })


        # Bold for group-header and key standalone metric rows

        for bold_idx in _RNP_BOLD_ROW_INDICES:

            if bold_idx == 0:

                continue   # already handled above with larger font

            bold_font = 13 if bold_idx == 3 else 10   # row 4 = "Сумма заказов"

            requests.append({

                "repeatCell": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": bold_idx, "endRowIndex": bold_idx + 1,

                              "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                    "cell": {"userEnteredFormat": {

                        "textFormat": {"bold": True, "fontSize": bold_font},

                    }},

                    "fields": "userEnteredFormat.textFormat",

                }

            })


        # Row 2 — font size 12 across entire used width (dates + B/C/D headers)

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"fontSize": 12},

                }},

                "fields": "userEnteredFormat.textFormat",

            }

        })


        # Row 4 (Сумма заказов) — font size 13, bold across entire used width

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 3, "endRowIndex": 4,

                          "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"bold": True, "fontSize": 13},

                }},

                "fields": "userEnteredFormat.textFormat",

            }

        })


        # C2/D2/E2 — bold (on top of size-12 set above)

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 2, "endColumnIndex": 5},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"bold": True, "fontSize": 12},

                    "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",

            }

        })


        # B3 and day-of-week row F3+ — centered text, size 10

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 3,

                          "startColumnIndex": 1, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",

                    "textFormat": {"fontSize": 10},

                }},

                "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment,textFormat)",

            }

        })


        # Date row F2+ — bold, size 12 (inherits), centered, date format

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 5, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"bold": True, "fontSize": 12},

                    "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE",

                    "numberFormat": {"type": "DATE", "pattern": "dd.mm.yyyy"},

                }},

                "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment,numberFormat)",

            }

        })


        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 7, "endRowIndex": 8,

                          "startColumnIndex": 5, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {"backgroundColor": _rgb(255, 253, 210)}},

                "fields": "userEnteredFormat.backgroundColor",

            }

        })

        requests.append({
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 3,
                          "startColumnIndex": 1, "endColumnIndex": 2},
                "cell": {"userEnteredFormat": {
                    "numberFormat": {"type": "DATE", "pattern": "dd.mm.yyyy"},
                    "horizontalAlignment": "CENTER",
                    "verticalAlignment": "MIDDLE",
                }},
                "fields": "userEnteredFormat(numberFormat,horizontalAlignment,verticalAlignment)",
            }
        })

        # Reset old weekend coloring to the right of the current period.  When a
        # user moves B3 forward, the sheet becomes narrower, so previous green
        # date/day headers outside the new range must be cleared too.
        requests.append({
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": 3,
                          "startColumnIndex": 5},
                "cell": {"userEnteredFormat": {
                    "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                }},
                "fields": "userEnteredFormat.backgroundColor",
            }
        })

        requests.append({
            "setDataValidation": {
                "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 3,
                          "startColumnIndex": 1, "endColumnIndex": 2},
                "rule": {
                    "condition": {
                        "type": "DATE_ON_OR_AFTER",
                        "values": [{"userEnteredValue": "='Дата'!B2"}],
                    },
                    "inputMessage": "Дата не может быть раньше даты начала аналитики",
                    "strict": True,
                    "showCustomUi": True,
                },
            }
        })


        # Row groups (collapsible sections)

        for start_idx, end_idx in _RNP_ROW_GROUPS:

            requests.append({

                "addDimensionGroup": {

                    "range": {"sheetId": sheet_id, "dimension": "ROWS",

                              "startIndex": start_idx, "endIndex": end_idx},

                }

            })


        # Per-row number formats for date columns (no background colors)

        money_fmt = {"type": "NUMBER", "pattern": "#,##0.00"}

        pct_fmt   = {"type": "NUMBER", "pattern": '0.00"%"'}   # stored as plain number, e.g. 30 = 30%

        count_fmt = {"type": "NUMBER", "pattern": "#,##0"}

        # Warehouse rows (58:78) — labels and column F+ values are written
        # by the rebuild flow. We DO NOT reformat them here: doing so wipes
        # the user's font (Montserrat) and the template-supplied alignment.
        # Number formatting for warehouse stock cells (count_fmt) is enough
        # at the value-write step; do not push it via repeatCell.


        for row_idx, metric in enumerate(RNP_STORE_LABELS):

            if not metric:        # skip empty spacer rows

                continue

            if row_idx < 2:       # skip row 1 (company name) and row 2 (date row — has its own DATE format)

                continue

            sr       = row_idx    # 0-based row index matches label index directly

            fmt = (money_fmt if metric in _MONEY_METRICS

                   else pct_fmt if metric in _PCT_METRICS

                   else count_fmt)

            # Only set numberFormat + alignment. We MUST NOT push a textFormat
            # here — that would wipe the user's Montserrat font and any
            # template-set bolding (row 4 title, row 95 локомотив header, …).
            requests.append({

                "repeatCell": {

                    "range": {"sheetId": sheet_id, "startRowIndex": sr, "endRowIndex": sr + 1,

                              "startColumnIndex": 5, "endColumnIndex": last_col_idx},

                    "cell": {"userEnteredFormat": {

                        "horizontalAlignment": "RIGHT", "verticalAlignment": "MIDDLE",

                        "numberFormat": fmt,

                    }},

                    "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment,numberFormat)",

                }

            })

            # For percent metrics also format column E (the average) as a
            # percent so it reads "4,59%" instead of "4,59". We leave D
            # alone — its sum is suppressed for percent rows above.
            if metric in _PCT_METRICS:
                requests.append({
                    "repeatCell": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": sr,
                            "endRowIndex": sr + 1,
                            "startColumnIndex": 4,
                            "endColumnIndex": 5,
                        },
                        "cell": {"userEnteredFormat": {"numberFormat": pct_fmt}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                })


        from services.sheets.number_formats import metric_format_requests
        requests.extend(metric_format_requests("РНП по кабинету", sheet_id, last_col_idx))

        # Borders across the whole used area

        thin = {"style": "SOLID", "width": 1, "color": _BORDER_CLR}

        requests.append({

            "updateBorders": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": total_rows,

                          "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                "top": thin, "bottom": thin, "left": thin, "right": thin,

                "innerHorizontal": thin, "innerVertical": thin,

            }

        })

        # Delete all existing conditional formats to avoid duplication
        # (they accumulate on each rebuild otherwise)
        try:
            cf_meta = await self._run_sync(
                self._svc.spreadsheets().get(
                    spreadsheetId=sid,
                    fields='sheets(properties.sheetId,conditionalFormats)',
                ).execute
            )
            for s in cf_meta.get('sheets', []):
                if s['properties']['sheetId'] != sheet_id:
                    continue
                cf_count = len(s.get('conditionalFormats', []))
                if cf_count > 0:
                    # Delete from last to first to avoid index shifting
                    delete_cf_requests = [
                        {"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": i}}
                        for i in range(cf_count - 1, -1, -1)
                    ]
                    await self._run_sync(
                        self._svc.spreadsheets().batchUpdate(
                            spreadsheetId=sid,
                            body={"requests": delete_cf_requests},
                        ).execute
                    )
                    logger.debug(f"РНП по кабинету: deleted {cf_count} old conditional formats")
        except Exception:
            pass

        # Conditional formatting — Сумма заказов (row 4, index 3)
        # Green = high orders (good), Red = low orders (bad)
        rng_orders = {"sheetId": sheet_id, "startRowIndex": 3, "endRowIndex": 4,
                      "startColumnIndex": 5, "endColumnIndex": last_col_idx}
        requests += [
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_orders], "booleanRule": {
                "condition": {
                    "type": "CUSTOM_FORMULA",
                    "values": [{
                        "userEnteredValue": (
                            f'=И(F4<>"";СРЗНАЧ($F4:${last_col}$4)>0;F4>=СРЗНАЧ($F4:${last_col}$4)*0,7)'
                        )
                    }],
                },
                "format": {"backgroundColor": _rgb(134, 239, 172)}}}, "index": 0}},
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_orders], "booleanRule": {
                "condition": {
                    "type": "CUSTOM_FORMULA",
                    "values": [{
                        "userEnteredValue": (
                            f'=И(F4<>"";СРЗНАЧ($F4:${last_col}$4)>0;'
                            f'F4<СРЗНАЧ($F4:${last_col}$4)*0,7;F4>=СРЗНАЧ($F4:${last_col}$4)*0,4)'
                        )
                    }],
                },
                "format": {"backgroundColor": _rgb(253, 224, 71)}}}, "index": 0}},
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_orders], "booleanRule": {
                "condition": {
                    "type": "CUSTOM_FORMULA",
                    "values": [{
                        "userEnteredValue": (
                            f'=И(F4<>"";СРЗНАЧ($F4:${last_col}$4)>0;F4<СРЗНАЧ($F4:${last_col}$4)*0,4)'
                        )
                    }],
                },
                "format": {"backgroundColor": _rgb(252, 165, 165)}}}, "index": 0}},
        ]

        # Conditional formatting — ДРР (values stored as plain %, e.g. 30 = 30%)

        for row_idx, metric in enumerate(RNP_STORE_LABELS):

            if metric not in ("ДРР от Заказов", "ДРР от Выкупов"):

                continue

            sr  = row_idx

            rng = {"sheetId": sheet_id, "startRowIndex": sr, "endRowIndex": sr + 1,

                   "startColumnIndex": 5, "endColumnIndex": 200}

            requests += [

                {"addConditionalFormatRule": {"rule": {"ranges": [rng], "booleanRule": {

                    "condition": {"type": "NUMBER_GREATER",  "values": [{"userEnteredValue": "30"}]},

                    "format": {"backgroundColor": _rgb(252, 165, 165)}}}, "index": 0}},

                {"addConditionalFormatRule": {"rule": {"ranges": [rng], "booleanRule": {

                    "condition": {"type": "NUMBER_BETWEEN",

                                  "values": [{"userEnteredValue": "15"}, {"userEnteredValue": "30"}]},

                    "format": {"backgroundColor": _rgb(253, 224, 71)}}}, "index": 0}},

                {"addConditionalFormatRule": {"rule": {"ranges": [rng], "booleanRule": {

                    "condition": {"type": "NUMBER_LESS",    "values": [{"userEnteredValue": "15"}]},

                    "format": {"backgroundColor": _rgb(134, 239, 172)}}}, "index": 0}},

            ]


        # Conditional formatting — CTR (values stored as plain %, e.g. 0,5 = 0.5%)

        for row_idx, metric in enumerate(RNP_STORE_LABELS):

            if metric not in ("Общий CTR (Все РК)", "CTR: Единая РК", "CTR: Ручная РК"):

                continue

            sr  = row_idx

            rng = {"sheetId": sheet_id, "startRowIndex": sr, "endRowIndex": sr + 1,

                   "startColumnIndex": 5, "endColumnIndex": 200}

            requests += [

                {"addConditionalFormatRule": {"rule": {"ranges": [rng], "booleanRule": {

                    "condition": {"type": "NUMBER_LESS",    "values": [{"userEnteredValue": "0,5"}]},

                    "format": {"backgroundColor": _rgb(252, 165, 165)}}}, "index": 0}},

                {"addConditionalFormatRule": {"rule": {"ranges": [rng], "booleanRule": {

                    "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "1,5"}]},

                    "format": {"backgroundColor": _rgb(134, 239, 172)}}}, "index": 0}},

            ]

        # Conditional formatting — CPO (row 36, index 35)
        # Green = low CPO (good), Red = high CPO (bad)
        rng_cpo = {"sheetId": sheet_id, "startRowIndex": 35, "endRowIndex": 36,
                   "startColumnIndex": 5, "endColumnIndex": 200}
        requests += [
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_cpo], "booleanRule": {
                "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "1500"}]},
                "format": {"backgroundColor": _rgb(252, 165, 165)}}}, "index": 0}},
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_cpo], "booleanRule": {
                "condition": {"type": "NUMBER_BETWEEN",
                              "values": [{"userEnteredValue": "500"}, {"userEnteredValue": "1500"}]},
                "format": {"backgroundColor": _rgb(253, 224, 71)}}}, "index": 0}},
            {"addConditionalFormatRule": {"rule": {"ranges": [rng_cpo], "booleanRule": {
                "condition": {"type": "NUMBER_LESS", "values": [{"userEnteredValue": "500"}]},
                "format": {"backgroundColor": _rgb(134, 239, 172)}}}, "index": 0}},
        ]

        # E column: % format for percentage rows (E32, E34, E48, E55)
        # These rows show averages of percentage values
        for pct_row in (32, 34, 48, 55):
            requests.append({"repeatCell": {
                "range": {"sheetId": sheet_id,
                          "startRowIndex": pct_row - 1, "endRowIndex": pct_row,
                          "startColumnIndex": 4, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": '#,##0.00"%"'}}},
                "fields": "userEnteredFormat.numberFormat",
            }})

        # Rows 58:78 (warehouses) — Montserrat font
        requests.append({"repeatCell": {
            "range": {"sheetId": sheet_id,
                      "startRowIndex": 57, "endRowIndex": 78,
                      "startColumnIndex": 0, "endColumnIndex": 200},
            "cell": {"userEnteredFormat": {"textFormat": {"fontFamily": "Montserrat"}}},
            "fields": "userEnteredFormat.textFormat.fontFamily",
        }})

        # Montserrat font — applied last so it doesn't get overwritten

        requests.append({

            "repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": total_rows,

                          "startColumnIndex": 0, "endColumnIndex": last_col_idx},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"fontFamily": "Montserrat"},

                }},

                "fields": "userEnteredFormat.textFormat.fontFamily",

            }

        })


        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid, body={"requests": requests}

            ).execute

        )

        logger.success("РНП по кабинету: ready")


    # =========================================================================

    # Sheet #3 — РНП по артикулу

    # =========================================================================


    async def _append_rnp_store_day(
        self,
        sid: str,
        sheet_id: int,
        date_from: date,
        target_date: date,
        warehouse_names_override: list[str] | None = None,
    ) -> None:
        """Single entry point for the РНП по кабинету sheet.

        Used by both the nightly path and the date-change handler.
        Internally rebuilds the data area from the database — header,
        labels and formats from the template are preserved.
        """
        await self._create_rnp_store_sheet(
            sid,
            sheet_id,
            date_from,
            target_date,
            warehouse_names_override=warehouse_names_override,
        )
        logger.info(f"РНП по кабинету: appended/refreshed day {fmt_date(target_date)}")



    async def _create_rnp_article_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        dates:     list[str],

        day_stats: dict[str, DayStats],

    ) -> None:

        """

        Per-article RNP: key metrics aggregated over the 7-day period, one row per SKU.

        TODO: implement per-article data breakdown using funnel + orders + ad data.

        """

        # TODO: Implement later. We will do one sheet at a time.

        headers = [

            "Артикул WB", "Артикул продавца", "Бренд", "Категория",

            "Заказы шт", "Заказы ₽", "Продажи шт", "Продажи ₽",

            "Средняя цена", "Расходы РК", "ДРР %",

            "CTR %", "CR %", "Конверсия в заказ %", "Конверсия в корзину %",

        ]

        await self._write_table_shell(

            sid, sheet_id, "РНП по артикулу",

            headers=headers,

            col_widths=[120, 150, 120, 150, 90, 110, 90, 110, 110, 100, 80, 80, 80, 130, 140],

        )

        logger.info("РНП по артикулу: shell written (TODO: data)")


    # =========================================================================

    # Sheet #4 — РНП по склейке

    # =========================================================================


    async def _create_rnp_cluster_sheet(

        self,

        sid: str,

        sheet_id: int,

        date_from: date,

        date_to: date,

        *,

        fast_values_only: bool = False,
        skip_formatting: bool = False,

    ) -> None:

        from services.sheets.rnp_cluster_builder import create_rnp_cluster_sheet

        await create_rnp_cluster_sheet(
            self,
            sid,
            sheet_id,
            date_from,
            date_to,
            fast_values_only=fast_values_only,
            skip_formatting=skip_formatting,
        )


    # =========================================================================

    # Sheet #5 —  помощь по кабинету

    # =========================================================================


    async def _create_ai_help_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        dates:     list[str],

        day_stats: dict[str, DayStats],

    ) -> None:

        """

        AI-generated store summary, recommendations, and alerts.

        TODO: integrate GigaChat batch analysis of full store data.

        """

        # TODO: Implement later. We will do one sheet at a time.

        period = f"{dates[0]} — {dates[-1]}" if dates else "—"


        total_orders = sum(s.orders_count for s in day_stats.values())

        total_sales  = round(sum(s.sales_sum for s in day_stats.values()), 2)


        rows = [

            ["Поле",               "Содержание"],

            ["Период анализа",     period],

            ["Заказы (шт)",        total_orders],

            ["Выручка (₽)",        total_sales],

            ["",                   ""],

            ["📊 Сводка",          "—  анализ будет сгенерирован автоматически —"],

            ["",                   ""],

            ["💡 Рекомендация 1",  ""],

            ["💡 Рекомендация 2",  ""],

            ["💡 Рекомендация 3",  ""],

            ["💡 Рекомендация 4",  ""],

            ["💡 Рекомендация 5",  ""],

            ["",                   ""],

            ["⚠️ Предупреждения",  "— нет данных —"],

        ]

        await self._write_table_shell(

            sid, sheet_id, " помощь по кабинету",

            headers=rows[0],

            col_widths=[220, 500],

            extra_rows=rows[1:],

            freeze_cols=1,

        )

        logger.info(" помощь по кабинету: shell written (TODO: AI generation)")


    # =========================================================================

    # Sheet #6 — Склады

    # =========================================================================

    async def _create_stock_sheet(self, sid: str, sheet_id: int) -> None:

        """Backward-compatible alias for older paths."""

        await self._create_warehouses_sheet(sid, sheet_id)


    async def _get_unique_articles_from_funnel(self, sid: str) -> list[dict[str, Any]]:

        """Read unique nmId/vendorCode/subjectName triplets from PostgreSQL funnel cache."""

        articles = await FunnelDbService().get_unique_articles(sid)

        logger.info(f"Unique articles loaded from PostgreSQL: {len(articles)}")

        return articles


    # =========================================================================

    # Sheet #7 — СПП по артикулу

    # =========================================================================


    async def _create_spp_sheet(self, sid: str, sheet_id: int) -> None:

        """

        SPP (Seller Protection Program) discount per article.

        TODO: implement via WB Prices API (/api/v2/list/goods/filter).

        """

        # TODO: Implement later. We will do one sheet at a time.

        headers = [

            "Артикул WB", "Артикул продавца", "Бренд", "Категория",

            "Базовая цена (₽)", "СПП (%)", "Цена с СПП (₽)",

            "Цена до скидки (₽)", "Дата обновления",

        ]

        await self._write_table_shell(

            sid, sheet_id, "СПП по артикулу",

            headers=headers,

            col_widths=[120, 150, 120, 150, 130, 90, 120, 130, 130],

        )

        logger.info("СПП по артикулу: shell written (TODO: prices API)")


    # =========================================================================

    # Sheet #8 — ДРР по артикулу

    # =========================================================================


    async def _create_drr_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        dates:     list[str],

        day_stats: dict[str, DayStats],

    ) -> None:

        """

        Advertising Cost Ratio (ДРР) per article for the period.

        TODO: implement per-article ad breakdown from cached ad metrics.

        """

        # TODO: Implement later. We will do one sheet at a time.

        headers = [

            "Артикул WB", "Артикул продавца", "Бренд",

            "Заказы (шт)", "Заказы (₽)", "Продажи (₽)",

            "Расходы РК (₽)", "ДРР от заказов (%)", "ДРР от продаж (%)",

            "Показы", "Клики", "CTR (%)", "CPC (₽)", "CR (%)",

        ]

        await self._write_table_shell(

            sid, sheet_id, "ДРР по артикулу",

            headers=headers,

            col_widths=[120, 150, 120, 100, 110, 110, 110, 140, 130, 100, 90, 80, 90, 80],

        )

        logger.info("ДРР по артикулу: shell written (TODO: ad data)")


    async def _create_unit_economics_sheet(self, sid: str, sheet_id: int) -> None:

        """

        Unit economics per article: price, cost, WB fees, margin.

        TODO: add cost-of-goods input + WB commission rates per category.

        """

        # TODO: Implement later. We will do one sheet at a time.

        headers = [

            "Артикул WB", "Артикул продавца", "Бренд", "Категория",

            "Цена продажи (₽)", "Себестоимость (₽)", "Комиссия WB (%)",

            "Логистика (₽)", "Хранение (₽)", "Реклама/шт (₽)",

            "Итого расходы (₽)", "Прибыль/шт (₽)", "Рентабельность (%)",

        ]

        await self._write_table_shell(

            sid, sheet_id, "Юнит-экономика",

            headers=headers,

            col_widths=[120, 150, 120, 150, 130, 130, 120, 110, 110, 110, 130, 120, 130],

        )

        logger.info("Юнит-экономика: shell written (TODO: cost inputs)")


    # NOTE: _create_external_ads_self_buyouts_sheet was removed —
    # 'Внешняя реклама и самовыкупы' is now a pure template-copied sheet.
    # Layout, validations, dropdowns, formatting all live in the master
    # template; the client fills it manually. Apps Script
    # syncExternalAdsSelfBuyoutsEdit_ mirrors edits to PostgreSQL via
    # /api/v1/sheets/manual-inputs/save so other sheets can read it back
    # if needed. The nightly rebuild does NOT touch this sheet.

    # template-copied sheet (header / column widths / merges / data validation
    # / fill colors / Y:AA reference rows all live in the master template
    # tab). The only piece of automation we keep is currency-rate refresh,
    # which lives in ``_refresh_operations_currency_rates`` and is invoked
    # nightly. Manual edits in B2:AA1000 are mirrored to PostgreSQL by the
    # Apps Script ``syncOperationsSheetEdit_`` trigger so other sheets can
    # read consistent values back when needed.

    async def _load_external_ads_self_buyouts_rows_from_db(self, sid: str) -> list[list[Any]]:
        items = await ManualInputsDbService().get_values(
            spreadsheet_id=sid,
            entity_type="external_ads_self_buyouts",
            entity_key="__rows__",
        )
        rows_by_number: dict[int, list[Any]] = {}
        for item in items:
            field_key = str(item.get("field_key") or "")
            if not field_key.startswith("row_"):
                continue
            try:
                row_number = int(field_key.split("_", 1)[1])
            except ValueError:
                continue

            value = item.get("value")
            if not isinstance(value, dict):
                continue

            row_values = ["" for _ in range(13)]
            left = list(value.get("left") or [])[:9]
            right = list(value.get("right") or [])[:3]
            for idx, cell_value in enumerate(left):
                row_values[idx] = self._external_manual_cell_value(cell_value, idx)
            for idx, cell_value in enumerate(right):
                row_values[10 + idx] = self._external_manual_cell_value(cell_value, 10 + idx)
            rows_by_number[row_number] = row_values

        if not rows_by_number:
            return []

        first_data_row = 5
        last_row = max(rows_by_number)
        restored: list[list[Any]] = []
        for row_number in range(first_data_row, last_row + 1):
            restored.append(rows_by_number.get(row_number, ["" for _ in range(13)]))
        return restored

    @staticmethod
    def _external_manual_cell_value(value: Any, col_index: int) -> Any:
        if value in (None, ""):
            return ""
        if col_index in {0, 1, 2, 10} and isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value[:10]).date()
                return parsed.strftime("%d.%m.%Y")
            except ValueError:
                return value
        return value


    async def _create_funnel_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        date_from: date,

        date_to:   date,

    ) -> None:

        """

        Raw funnel sheet is now only a PostgreSQL-backed compatibility view.

        """

        await sync_funnel_period_to_db(

            spreadsheet_id=sid,

            wb_api_key=self._stats_key,

            date_from=date_from,

            date_to=date_to,

        )

        from services.sheets.funnel_db_sheet import write_funnel_sheet_from_db  # legacy
        await write_funnel_sheet_from_db(

            spreadsheet_id=sid,

            date_from=date_from,

            date_to=date_to,

        )

        logger.success("?????????????? ????????????: sheet synced from PostgreSQL")

    async def _rebuild_rnp_sku(
        self,
        sid: str,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        vendor_code: str | None = None,
        shared_warehouse_names: list[str] | None = None,
    ) -> None:
        """Compatibility shim for the master/refresh flows.

        Reads B1 (current vendor_code) and delegates to the new chunky
        ``RnpSkuBuilder`` which lives in ``services/sheets/rnp_sku_builder.py``.
        ``shared_warehouse_names`` is accepted for backwards compatibility
        but ignored — the new builder picks top-21 warehouses from DB.
        """
        from services.sheets.rnp_sku_builder import Period, RnpSkuBuilder

        vendor_code = (vendor_code or "").strip()
        if not vendor_code:
            # Pull the SKU off the sheet only when the caller did not already
            # read it together with shared workbook state.
            resp = await self._run_sync(
                self._svc.spreadsheets().values().get(
                    spreadsheetId=sid,
                    range="'РНП по SKU'!B1",
                ).execute
            )
            rows = resp.get("values", [])
            vendor_code = (str(rows[0][0]) if rows and rows[0] else "").strip()
        if not vendor_code:
            logger.info(
                f"_rebuild_rnp_sku[{sid}]: B1 is empty, nothing to rebuild"
            )
            return

        period = None
        if date_from is not None and date_to is not None:
            period = Period(date_from=date_from, date_to=date_to)

        await RnpSkuBuilder().rebuild(sid, vendor_code, period=period)


    async def _create_articles_sheet(self, sid: str, sheet_id: int) -> None:
        """Compatibility shim: real 'Мои товары' builder lives in articles_builder.py."""
        from services.sheets.articles_builder import create_articles_sheet

        await create_articles_sheet(self, sid, sheet_id)


    async def _create_ad_campaigns_sheet(

        self,

        sid: str,

        sheet_id: int,

        date_from: date,

        date_to: date,

    ) -> None:

        """

        PostgreSQL-backed raw ad campaigns sheet.


        Source of truth:

          WB API -> PostgreSQL -> Google Sheet

        """

        n_cols = len(AD_CAMPAIGNS_HEADERS)

        end_col = chr(ord("A") + n_cols - 1)


        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range=f"'Рекламные компании'!A1:{end_col}1",

                valueInputOption="RAW",

                body={"values": [AD_CAMPAIGNS_HEADERS]},

            ).execute

        )

        await self._run_sync(

            self._svc.spreadsheets().values().clear(

                spreadsheetId=sid,

                range=f"'Рекламные компании'!A2:{end_col}",

            ).execute

        )


        ad_rows: list[AdCampaignRow] = []

        try:

            total_days = (date_to - date_from).days + 1

            ad_timeout = max(600, total_days * 8 + 180)

            await asyncio.wait_for(

                sync_ad_campaigns_period_to_db(

                    spreadsheet_id=sid,

                    wb_api_key=self._advert_key,

                    date_from=date_from,

                    date_to=date_to,

                ),

                timeout=ad_timeout,

            )

            ad_rows = await AdCampaignsDbService().get_rows(sid, date_from, date_to)

            logger.info(f"Рекламные компании: {len(ad_rows)} rows loaded from PostgreSQL")

        except asyncio.TimeoutError:

            logger.warning("Рекламные компании: WB -> PostgreSQL sync timeout")

        except Exception as exc:

            logger.warning(f"Рекламные компании: WB -> PostgreSQL sync error: {exc}")


        if ad_rows:

            values = [

                [

                    r.advert_id, r.nm_id, r.imt_id, r.nm_count, r.advert_type,

                    r.date, r.cpm, r.views, r.ctr, r.clicks, r.cr, r.cpc,

                    r.spend, r.atbs, r.basket_price, r.shks, r.order_price,

                    r.avg_price, r.sum_price,

                ]

                for r in ad_rows

            ]

            chunk = 5000

            for start in range(0, len(values), chunk):

                part = values[start : start + chunk]

                sheet_start = start + 2

                sheet_end = sheet_start + len(part) - 1

                await self._run_sync(

                    self._svc.spreadsheets().values().update(

                        spreadsheetId=sid,

                        range=f"'Рекламные компании'!A{sheet_start}:{end_col}{sheet_end}",

                        valueInputOption="RAW",

                        body={"values": part},

                    ).execute

                )


        n_rows = max(2, len(ad_rows) + 1)

        thin = {"style": "SOLID", "width": 1, "color": _BORDER_CLR}

        pct_fmt = {"type": "NUMBER", "pattern": '0.00"%"'}

        money_fmt = {"type": "NUMBER", "pattern": "#,##0.00"}

        count_fmt = {"type": "NUMBER", "pattern": "#,##0"}

        requests = [

            {"updateSheetProperties": {

                "properties": {"sheetId": sheet_id,

                               "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 2}},

                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1},

                "properties": {"pixelSize": 100}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 2},

                "properties": {"pixelSize": 100}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 2, "endIndex": 5},

                "properties": {"pixelSize": 90}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 5, "endIndex": 6},

                "properties": {"pixelSize": 100}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 6, "endIndex": n_cols},

                "properties": {"pixelSize": 95}, "fields": "pixelSize",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _HEADER_BG,

                    "textFormat": {"bold": True, "foregroundColor": _HEADER_FG, "fontSize": 9},

                    "horizontalAlignment": "CENTER",

                    "verticalAlignment": "MIDDLE",

                    "wrapStrategy": "WRAP",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},

                    "textFormat": {"fontSize": 9, "bold": False,

                                   "foregroundColor": {"red": 0, "green": 0, "blue": 0}},

                    "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 6, "endColumnIndex": n_cols},

                "cell": {"userEnteredFormat": {"horizontalAlignment": "RIGHT"}},

                "fields": "userEnteredFormat.horizontalAlignment",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 8, "endColumnIndex": 9},

                "cell": {"userEnteredFormat": {"numberFormat": pct_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 10, "endColumnIndex": 11},

                "cell": {"userEnteredFormat": {"numberFormat": pct_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 7, "endColumnIndex": 8},

                "cell": {"userEnteredFormat": {"numberFormat": count_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 9, "endColumnIndex": 10},

                "cell": {"userEnteredFormat": {"numberFormat": count_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 13, "endColumnIndex": 14},

                "cell": {"userEnteredFormat": {"numberFormat": count_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 15, "endColumnIndex": 16},

                "cell": {"userEnteredFormat": {"numberFormat": count_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 6, "endColumnIndex": 7},

                "cell": {"userEnteredFormat": {"numberFormat": money_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 11, "endColumnIndex": 13},

                "cell": {"userEnteredFormat": {"numberFormat": money_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 14, "endColumnIndex": n_cols},

                "cell": {"userEnteredFormat": {"numberFormat": money_fmt}},

                "fields": "userEnteredFormat.numberFormat",

            }},

            {"updateBorders": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": n_rows,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "top": thin, "bottom": thin, "left": thin, "right": thin,

                "innerHorizontal": thin, "innerVertical": thin,

            }},

        ]

        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid, body={"requests": requests}

            ).execute

        )

        logger.success(f"Рекламные компании: sheet ready ({len(ad_rows)} rows from PostgreSQL)")


    async def _create_warehouses_sheet(

        self,

        sid: str,

        sheet_id: int,

        report_date: date | None = None,

    ) -> None:

        """

        PostgreSQL-backed warehouse remains history sheet.

        """

        if report_date is None:

            report_date = msk_yesterday()


        current_rows = await WarehousesDbService().get_rows(sid)

        if not current_rows:

            current_rows = [{

                "reportDate": fmt_date(report_date),

                "nmId": "",

                "vendorCode": "",

                "barcode": "",

                "subjectName": "",

                "warehouseName": "",

                "quantity": 0,

                "volume": 0,

                "techSize": "",

                "brand": "",

                "size": "",

                "sa": "",

            }]


        table_values = [WAREHOUSE_HEADERS] + [

            [row.get(header, "") for header in WAREHOUSE_HEADERS]

            for row in current_rows

        ]


        await self._run_sync(

            self._svc.spreadsheets().values().clear(

                spreadsheetId=sid,

                range="'Склады'!A:ZZ",

            ).execute

        )

        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range="'Склады'!A1",

                valueInputOption="RAW",

                body={"values": table_values},

            ).execute

        )


        n_cols = len(WAREHOUSE_HEADERS)

        n_rows = len(table_values)

        thin = {"style": "SOLID", "width": 1, "color": _BORDER_CLR}

        width_map = {

            "reportDate": 120,

            "nmId": 110,

            "vendorCode": 180,

            "barcode": 160,

            "subjectName": 180,

            "warehouseName": 220,

            "quantity": 110,

            "volume": 100,

            "techSize": 90,

            "brand": 140,

            "size": 90,

            "sa": 180,

        }

        requests: list[dict[str, Any]] = [

            {

                "updateSheetProperties": {

                    "properties": {

                        "sheetId": sheet_id,

                        "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 0},

                    },

                    "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

                }

            }

        ]

        for ci, header in enumerate(WAREHOUSE_HEADERS):

            requests.append({

                "updateDimensionProperties": {

                    "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                              "startIndex": ci, "endIndex": ci + 1},

                    "properties": {"pixelSize": width_map.get(header, 140)},

                    "fields": "pixelSize",

                }

            })

        requests.extend([

            {

                "repeatCell": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": 0, "endRowIndex": 1,

                              "startColumnIndex": 0, "endColumnIndex": n_cols},

                    "cell": {"userEnteredFormat": {

                        "backgroundColor": _HEADER_BG,

                        "textFormat": {"bold": True, "foregroundColor": _HEADER_FG, "fontSize": 10},

                        "horizontalAlignment": "CENTER",

                        "verticalAlignment": "MIDDLE",

                        "wrapStrategy": "WRAP",

                    }},

                    "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",

                }

            },

            {

                "repeatCell": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": 1, "endRowIndex": n_rows,

                              "startColumnIndex": 0, "endColumnIndex": n_cols},

                    "cell": {"userEnteredFormat": {

                        "verticalAlignment": "MIDDLE",

                        "wrapStrategy": "WRAP",

                    }},

                    "fields": "userEnteredFormat(verticalAlignment,wrapStrategy)",

                }

            },

            {

                "updateBorders": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": 0, "endRowIndex": n_rows,

                              "startColumnIndex": 0, "endColumnIndex": n_cols},

                    "top": thin, "bottom": thin, "left": thin, "right": thin,

                    "innerHorizontal": thin, "innerVertical": thin,

                }

            },

            {

                "repeatCell": {

                    "range": {"sheetId": sheet_id,

                              "startRowIndex": 0, "endRowIndex": n_rows,

                              "startColumnIndex": 0, "endColumnIndex": n_cols},

                    "cell": {"userEnteredFormat": {"textFormat": {"fontFamily": "Montserrat"}}},

                    "fields": "userEnteredFormat.textFormat.fontFamily",

                }

            },

        ])

        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid,

                body={"requests": requests},

            ).execute

        )

        logger.info(f"Склады: wrote {len(current_rows)} rows from PostgreSQL")


    async def _create_feedbacks_sheet(self, sid: str, sheet_id: int) -> None:

        """

        PostgreSQL-backed latest feedbacks sheet.

        """

        articles = await self._get_unique_articles_from_funnel(sid)

        article_by_nmid = {article["nmId"]: article for article in articles}


        rows = await FeedbacksDbService().get_rows(sid)


        headers = [

            "Артикул WB",

            "Артикул продавца",

            "Название предмета",

            "№ отзыва",

            "ID отзыва",

            "Дата отзыва",

            "Оценка",

            "Пользователь",

            "Статус",

            "Есть ответ",

            "Статус заказа",

            "Размер",

            "Цвет",

            "Текст отзыва",

            "Достоинства",

            "Недостатки",

            "Ответ продавца",

            "Теги",

            "Фото, шт",

            "Есть видео",

            "Просмотрен",

            "Дата покупки",

            "ШК последнего заказа",

            "Parent feedback ID",

            "Child feedback ID",

        ]

        values: list[list[Any]] = []

        for row in rows:

            nm_id_raw = row.get("nmId", "")

            try:

                nm_id = int(nm_id_raw)

            except (TypeError, ValueError):

                nm_id = 0

            article = article_by_nmid.get(nm_id, {})

            values.append(

                [

                    nm_id or nm_id_raw,

                    article.get("vendorCode", ""),

                    row.get("subjectName") or article.get("subjectName", ""),

                    row.get("reviewRank", ""),

                    row.get("feedbackId", ""),

                    row.get("createdDate", ""),

                    row.get("productValuation", ""),

                    row.get("userName", ""),

                    row.get("state", ""),

                    row.get("isAnswered", ""),

                    row.get("orderStatus", ""),

                    row.get("matchingSize", ""),

                    row.get("color", ""),

                    row.get("text", ""),

                    row.get("pros", ""),

                    row.get("cons", ""),

                    row.get("answerText", ""),

                    row.get("bables", ""),

                    row.get("photoCount", ""),

                    row.get("hasVideo", ""),

                    row.get("wasViewed", ""),

                    row.get("lastOrderCreatedAt", ""),

                    row.get("lastOrderShkId", ""),

                    row.get("parentFeedbackId", ""),

                    row.get("childFeedbackId", ""),

                ]

            )

        if not values:

            values = [["", "", "", "", "", "", "", "", "", "", "", "", "", "Нет отзывов", "", "", "", "", "", "", "", "", "", "", ""]]


        table = [headers] + values

        await self._run_sync(

            self._svc.spreadsheets().values().clear(

                spreadsheetId=sid,

                range="'Отзывы'!A:Z",

            ).execute

        )

        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range="'Отзывы'!A1",

                valueInputOption="RAW",

                body={"values": table},

            ).execute

        )


        n_cols = len(headers)

        n_rows = len(table)

        thin = {"style": "SOLID", "width": 1, "color": _BORDER_CLR}

        width_map = {

            0: 110, 1: 180, 2: 180, 3: 80, 4: 180, 5: 170, 6: 80, 7: 160,

            8: 110, 9: 100, 10: 120, 11: 110, 12: 120, 13: 320, 14: 220,

            15: 220, 16: 280, 17: 180, 18: 90, 19: 90, 20: 100, 21: 170,

            22: 130, 23: 180, 24: 180,

        }

        requests: list[dict[str, Any]] = [

            {

                "updateSheetProperties": {

                    "properties": {

                        "sheetId": sheet_id,

                        "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 3},

                    },

                    "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

                }

            }

        ]

        for col_idx in range(n_cols):

            requests.append(

                {

                    "updateDimensionProperties": {

                        "range": {

                            "sheetId": sheet_id,

                            "dimension": "COLUMNS",

                            "startIndex": col_idx,

                            "endIndex": col_idx + 1,

                        },

                        "properties": {"pixelSize": width_map.get(col_idx, 140)},

                        "fields": "pixelSize",

                    }

                }

            )

        requests += [

            {

                "repeatCell": {

                    "range": {

                        "sheetId": sheet_id,

                        "startRowIndex": 0,

                        "endRowIndex": 1,

                        "startColumnIndex": 0,

                        "endColumnIndex": n_cols,

                    },

                    "cell": {

                        "userEnteredFormat": {

                            "backgroundColor": _HEADER_BG,

                            "textFormat": {"bold": True, "foregroundColor": _HEADER_FG, "fontSize": 10},

                            "horizontalAlignment": "CENTER",

                            "verticalAlignment": "MIDDLE",

                            "wrapStrategy": "WRAP",

                        }

                    },

                    "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",

                }

            },

            {

                "repeatCell": {

                    "range": {

                        "sheetId": sheet_id,

                        "startRowIndex": 1,

                        "endRowIndex": n_rows,

                        "startColumnIndex": 0,

                        "endColumnIndex": n_cols,

                    },

                    "cell": {"userEnteredFormat": {"verticalAlignment": "TOP", "wrapStrategy": "WRAP"}},

                    "fields": "userEnteredFormat(verticalAlignment,wrapStrategy)",

                }

            },

            {

                "updateBorders": {

                    "range": {

                        "sheetId": sheet_id,

                        "startRowIndex": 0,

                        "endRowIndex": n_rows,

                        "startColumnIndex": 0,

                        "endColumnIndex": n_cols,

                    },

                    "top": thin, "bottom": thin, "left": thin, "right": thin,

                    "innerHorizontal": thin, "innerVertical": thin,

                }

            },

            {

                "repeatCell": {

                    "range": {

                        "sheetId": sheet_id,

                        "startRowIndex": 0,

                        "endRowIndex": n_rows,

                        "startColumnIndex": 0,

                        "endColumnIndex": n_cols,

                    },

                    "cell": {"userEnteredFormat": {"textFormat": {"fontFamily": "Montserrat"}}},

                    "fields": "userEnteredFormat.textFormat.fontFamily",

                }

            },

        ]

        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid,

                body={"requests": requests},

            ).execute

        )

        logger.info(f"Отзывы: wrote {len(values)} rows from PostgreSQL")


    async def _append_ad_campaigns_day(

        self,

        sid: str,

        sheet_id: int,

        target: date,

    ) -> None:

        """

        Daily ad refresh now also goes through PostgreSQL first.

        """

        await sync_ad_campaigns_period_to_db(

            spreadsheet_id=sid,

            wb_api_key=self._advert_key,

            date_from=target,

            date_to=target,

        )

        date_from, _ = await self._read_date_config(sid)

        await self._create_ad_campaigns_sheet(sid, sheet_id, date_from, target)


    # =========================================================================

    # Sheet #13 — Технический

    # =========================================================================


    async def _create_tech_sheet(self, sid: str, sheet_id: int) -> None:

        """

        Technical reference sheet: article registry, update timestamps, coverage.

        """

        # TODO: Implement later. We will do one sheet at a time.

        headers = [

            "Артикул WB", "Артикул продавца", "Бренд", "Категория",

            "Активен", "Последнее обновление", "Данные с", "Данные по",

            "Кол-во записей продаж", "Кол-во записей заказов",

        ]

        await self._write_table_shell(

            sid, sheet_id, "Технический",

            headers=headers,

            col_widths=[120, 150, 120, 150, 80, 160, 120, 120, 170, 180],

        )

        logger.info("Технический: shell written")


    # =========================================================================

    # Sheet "Дата" — user-editable date range config

    # =========================================================================


    async def _create_date_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        date_from: date,

        date_to:   date,

    ) -> None:

        """

        Initialize the 'Дата' config sheet on first build of a spreadsheet.

        B2 = start date (referenced by formulas across all sheets).
        B3 = current month (Russian name) — initial selection in dropdown.
        C3 = current year — initial selection in dropdown.

        On subsequent rebuilds we never call this method (only
        `_format_date_sheet_only`) so the user's month/year choices are
        preserved.
        """

        from_str = date_from.strftime("%d.%m.%Y")

        month_names = [

            "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",

            "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",

        ]

        today = msk_today()


        values = [

            ["Дата начала аналитики", "", ""],

            ["Аналитика работает с этой даты (не изменять)", from_str, ""],

            ["Вести отчёты на листах с этой даты:", month_names[today.month - 1], today.year],

            ["🤖 @PrimeSeller_wb_bot — Главный бот", "", ""],

            ["🛟 @primeselleer — Поддержка", "", ""],

        ]


        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range="'Дата'!A1:C5",

                valueInputOption="USER_ENTERED",

                body={"values": values},

            ).execute

        )


        await self._format_date_sheet_only(sid, sheet_id)

        logger.info("Дата: sheet created")


    async def _format_date_sheet_only(self, sid: str, sheet_id: int) -> None:

        """

        Idempotent formatting for the 'Дата' config sheet. Safe to run on every
        refresh — preserves the user's currently selected month/year in B3:C3
        and the immutable start date in B2.

        Layout (5 rows × 3 cols, no scroll, no gridlines):
          Row 1  — title "Дата начала аналитики"   (merged A1:C1, dark blue bg)
          Row 2  — A: label "Аналитика работает с этой даты (не изменять)"
                   B: start date (cream bg, DATE format, PROTECTED — editable
                      only by the service account)
          Row 3  — A: "Вести отчёты на листах с этой даты:"
                   B: month dropdown (Январь..Декабрь)
                   C: year dropdown (last 2 years..next 2 years from B2)
          Rows 4-5 — bot links (merged A4:C4 and A5:C5)

        B2 must remain the date cell (referenced by all other sheets via
        ='Дата'!B2). Protected range prevents accidental editing by the user.

        """

        date_bg = _rgb(255, 248, 220)

        title_bg = _rgb(28, 56, 96)

        title_fg = _rgb(255, 255, 255)

        gray_text = _rgb(120, 120, 120)


        month_names = [

            "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",

            "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",

        ]

        year_options = [str(y) for y in range(msk_today().year - 2, msk_today().year + 3)]


        # ── Phase 1: structural batchUpdate (idempotent across re-runs) ─────

        structural_requests: list[dict[str, Any]] = [

            # Unfreeze first (separate request before grid resize).
            {"updateSheetProperties": {

                "properties": {

                    "sheetId": sheet_id,

                    "gridProperties": {

                        "frozenRowCount": 0,

                        "frozenColumnCount": 0,

                    },

                },

                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

            }},

            # Exact grid size, no scroll, hide gridlines.
            {"updateSheetProperties": {

                "properties": {

                    "sheetId": sheet_id,

                    "gridProperties": {

                        "hideGridlines": True,

                        "rowCount": 5,

                        "columnCount": 3,

                    },

                },

                "fields": "gridProperties.hideGridlines,gridProperties.rowCount,gridProperties.columnCount",

            }},

            # Drop any pre-existing merges within the area, then re-create.
            {"unmergeCells": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": 5,

                          "startColumnIndex": 0, "endColumnIndex": 3},

            }},

            {"mergeCells": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": 1,

                          "startColumnIndex": 0, "endColumnIndex": 3},

                "mergeType": "MERGE_ALL",

            }},

            {"mergeCells": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 3, "endRowIndex": 4,

                          "startColumnIndex": 0, "endColumnIndex": 3},

                "mergeType": "MERGE_ALL",

            }},

            {"mergeCells": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 4, "endRowIndex": 5,

                          "startColumnIndex": 0, "endColumnIndex": 3},

                "mergeType": "MERGE_ALL",

            }},

            # Column widths.
            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 0, "endIndex": 1},

                "properties": {"pixelSize": 320}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 1, "endIndex": 2},

                "properties": {"pixelSize": 120}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS",

                          "startIndex": 2, "endIndex": 3},

                "properties": {"pixelSize": 80}, "fields": "pixelSize",

            }},

            # Row heights.
            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 0, "endIndex": 1},

                "properties": {"pixelSize": 30}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 1, "endIndex": 2},

                "properties": {"pixelSize": 36}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 2, "endIndex": 3},

                "properties": {"pixelSize": 35}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 3, "endIndex": 4},

                "properties": {"pixelSize": 35}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "ROWS",

                          "startIndex": 4, "endIndex": 5},

                "properties": {"pixelSize": 38}, "fields": "pixelSize",

            }},

            # Row 1 — title (dark blue bg, white bold).
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 0, "endRowIndex": 1,

                          "startColumnIndex": 0, "endColumnIndex": 3},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": title_bg,

                    "textFormat": {"bold": True, "fontSize": 12, "foregroundColor": title_fg},

                    "horizontalAlignment": "CENTER",

                    "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",

            }},

            # Row 2 A — label.
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 0, "endColumnIndex": 1},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _rgb(255, 255, 255),

                    "textFormat": {"fontSize": 10},

                    "verticalAlignment": "MIDDLE",

                    "wrapStrategy": "WRAP",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,wrapStrategy)",

            }},

            # Row 2 B — date cell (cream bg, large bold, DATE format).
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 1, "endColumnIndex": 2},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": date_bg,

                    "textFormat": {"bold": True, "fontSize": 12},

                    "horizontalAlignment": "CENTER",

                    "verticalAlignment": "MIDDLE",

                    "numberFormat": {"type": "DATE", "pattern": "dd.mm.yyyy"},

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,numberFormat)",

            }},

            # Row 2 C — leave white.
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 1, "endRowIndex": 2,

                          "startColumnIndex": 2, "endColumnIndex": 3},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _rgb(255, 255, 255),

                }},

                "fields": "userEnteredFormat.backgroundColor",

            }},

            # Row 3 A — label.
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 2, "endRowIndex": 3,

                          "startColumnIndex": 0, "endColumnIndex": 1},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _rgb(255, 255, 255),

                    "textFormat": {"fontSize": 10},

                    "verticalAlignment": "MIDDLE",

                    "wrapStrategy": "WRAP",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,wrapStrategy)",

            }},

            # Row 3 B-C — month/year dropdowns (cream bg, centered).
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 2, "endRowIndex": 3,

                          "startColumnIndex": 1, "endColumnIndex": 3},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": date_bg,

                    "textFormat": {"bold": True, "fontSize": 11},

                    "horizontalAlignment": "CENTER",

                    "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",

            }},

            # Rows 4-5 — bot links (gray text).
            {"repeatCell": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 3, "endRowIndex": 5,

                          "startColumnIndex": 0, "endColumnIndex": 3},

                "cell": {"userEnteredFormat": {

                    "textFormat": {"fontSize": 10, "foregroundColor": gray_text},

                    "horizontalAlignment": "CENTER",

                    "verticalAlignment": "MIDDLE",

                }},

                "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",

            }},

            # Data validation for B3 (month dropdown).
            {"setDataValidation": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 2, "endRowIndex": 3,

                          "startColumnIndex": 1, "endColumnIndex": 2},

                "rule": {

                    "condition": {

                        "type": "ONE_OF_LIST",

                        "values": [{"userEnteredValue": m} for m in month_names],

                    },

                    "strict": True,

                    "showCustomUi": True,

                },

            }},

            # Data validation for C3 (year dropdown).
            {"setDataValidation": {

                "range": {"sheetId": sheet_id,

                          "startRowIndex": 2, "endRowIndex": 3,

                          "startColumnIndex": 2, "endColumnIndex": 3},

                "rule": {

                    "condition": {

                        "type": "ONE_OF_LIST",

                        "values": [{"userEnteredValue": y} for y in year_options],

                    },

                    "strict": True,

                    "showCustomUi": True,

                },

            }},

        ]


        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid, body={"requests": structural_requests}

            ).execute

        )


        logger.info("Дата: formatting applied")


    async def _read_date_config(self, sid: str) -> tuple[date, date]:

        """

        Read report start date from 'Дата' sheet.

        B2 = base date (when data collection started, immutable).
        B3 = selected month (Январь..Декабрь), C3 = selected year (2025..2028).

        Logic:
        - If selected month/year == B2's month/year → date_from = B2
        - Otherwise → date_from = 1st of selected month/year
        - date_to = yesterday (always)

        Falls back to B2 if B3:C3 are empty or unparseable.
        Falls back to (2026-04-01, yesterday) if sheet is missing.
        """

        date_to      = msk_yesterday()

        default_from = date(2026, 4, 1)

        MONTHS_RU = {
            "январь": 1, "февраль": 2, "март": 3, "апрель": 4,
            "май": 5, "июнь": 6, "июль": 7, "август": 8,
            "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
        }

        try:

            result = await self._run_sync(

                self._svc.spreadsheets().values().batchGet(

                    spreadsheetId=sid,

                    ranges=["'Дата'!B2", "'Дата'!B3:C3"],

                ).execute

            )

            value_ranges = result.get("valueRanges", [])
            b2_rows = value_ranges[0].get("values", []) if len(value_ranges) > 0 else []
            b3c3_rows = value_ranges[1].get("values", []) if len(value_ranges) > 1 else []

        except Exception as exc:

            logger.warning(f"_read_date_config: could not read 'Дата' sheet ({exc}), using defaults")

            return default_from, date_to


        def _parse(val: str) -> date | None:

            val = val.strip()

            # Try common text formats first

            for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):

                try:

                    return datetime.strptime(val, fmt).date()

                except ValueError:

                    continue

            # Fallback: numeric serial (Google Sheets stores dates as serial numbers)

            try:

                serial = int(float(val))

                # Google Sheets epoch: Dec 30, 1899

                return date(1899, 12, 30) + timedelta(days=serial)

            except (ValueError, OverflowError):

                pass

            return None

        # Parse B2 (base date)
        b2_val = b2_rows[0][0] if b2_rows and b2_rows[0] else ""
        base_date = _parse(b2_val) if b2_val else None
        if not base_date:
            logger.warning(f"_read_date_config: unparseable B2 '{b2_val}', using default")
            base_date = default_from

        # Parse B3:C3 (selected month/year)
        b3c3 = b3c3_rows[0] if b3c3_rows and b3c3_rows[0] else []
        month_str = str(b3c3[0]).strip().lower() if len(b3c3) > 0 else ""
        year_str = str(b3c3[1]).strip() if len(b3c3) > 1 else ""

        selected_month = MONTHS_RU.get(month_str)
        try:
            selected_year = int(year_str)
        except (ValueError, TypeError):
            selected_year = None

        if selected_month and selected_year:
            # Check if selected month/year matches base_date's month/year
            if selected_year == base_date.year and selected_month == base_date.month:
                date_from = base_date
            else:
                date_from = date(selected_year, selected_month, 1)
        else:
            # B3:C3 empty or invalid — fall back to base_date
            logger.warning(f"_read_date_config: B3:C3 empty/invalid ('{month_str}', '{year_str}'), using B2")
            date_from = base_date

        if date_from > date_to:

            logger.warning("_read_date_config: start > end, using base date")

            date_from = base_date

        if date_from < base_date:
            logger.warning("_read_date_config: selected date before base date, using base date")
            date_from = base_date

        logger.info(f"Date config read: {fmt_date(date_from)} → {fmt_date(date_to)}")

        return date_from, date_to


    async def _read_date_config_and_rnp_sku_vendor(self, sid: str) -> tuple[date, date, str]:

        """

        Read the regular date config and the selected RNP SKU in one Sheets read.

        This keeps nightly/audit rebuilds from spending an extra request inside
        `_rebuild_rnp_sku` just to fetch 'РНП по SKU'!B1.
        """

        date_to      = msk_yesterday()

        default_from = date(2026, 4, 1)

        MONTHS_RU = {
            "январь": 1, "февраль": 2, "март": 3, "апрель": 4,
            "май": 5, "июнь": 6, "июль": 7, "август": 8,
            "сентябрь": 9, "октябрь": 10, "ноябрь": 11, "декабрь": 12,
        }

        try:

            result = await self._run_sync(

                self._svc.spreadsheets().values().batchGet(

                    spreadsheetId=sid,

                    ranges=["'Дата'!B2", "'Дата'!B3:C3", "'РНП по SKU'!B1"],

                ).execute

            )

            value_ranges = result.get("valueRanges", [])
            b2_rows = value_ranges[0].get("values", []) if len(value_ranges) > 0 else []
            b3c3_rows = value_ranges[1].get("values", []) if len(value_ranges) > 1 else []
            sku_rows = value_ranges[2].get("values", []) if len(value_ranges) > 2 else []

        except Exception as exc:

            logger.warning(f"_read_date_config_and_rnp_sku_vendor: could not read sheet config ({exc}), using defaults")

            return default_from, date_to, ""


        def _parse(val: str) -> date | None:

            val = val.strip()

            for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):

                try:

                    return datetime.strptime(val, fmt).date()

                except ValueError:

                    continue

            try:

                serial = int(float(val))

                return date(1899, 12, 30) + timedelta(days=serial)

            except (ValueError, OverflowError):

                pass

            return None

        b2_val = b2_rows[0][0] if b2_rows and b2_rows[0] else ""
        base_date = _parse(b2_val) if b2_val else None
        if not base_date:
            logger.warning(f"_read_date_config_and_rnp_sku_vendor: unparseable B2 '{b2_val}', using default")
            base_date = default_from

        b3c3 = b3c3_rows[0] if b3c3_rows and b3c3_rows[0] else []
        month_str = str(b3c3[0]).strip().lower() if len(b3c3) > 0 else ""
        year_str = str(b3c3[1]).strip() if len(b3c3) > 1 else ""

        selected_month = MONTHS_RU.get(month_str)
        try:
            selected_year = int(year_str)
        except (ValueError, TypeError):
            selected_year = None

        if selected_month and selected_year:
            if selected_year == base_date.year and selected_month == base_date.month:
                date_from = base_date
            else:
                date_from = date(selected_year, selected_month, 1)
        else:
            logger.warning(f"_read_date_config_and_rnp_sku_vendor: B3:C3 empty/invalid ('{month_str}', '{year_str}'), using B2")
            date_from = base_date

        if date_from > date_to:
            logger.warning("_read_date_config_and_rnp_sku_vendor: start > end, using base date")
            date_from = base_date

        if date_from < base_date:
            logger.warning("_read_date_config_and_rnp_sku_vendor: selected date before base date, using base date")
            date_from = base_date

        vendor_code = (str(sku_rows[0][0]) if sku_rows and sku_rows[0] else "").strip()

        logger.info(f"Date config read: {fmt_date(date_from)} → {fmt_date(date_to)}")

        return date_from, date_to, vendor_code


    async def _fetch_7day_data(

        self,

        date_from: date,

        date_to:   date,

        dates:     list[str],

    ) -> dict[str, DayStats]:

        """

        DB-first replacement for legacy short-period analytics.


        Legacy summary builders can still reuse this helper,

        but the source of truth is now PostgreSQL rather than live WB calls.

        """

        stats: dict[str, DayStats] = {d: DayStats(date=d) for d in dates}


        spreadsheet_id = getattr(self, "_current_spreadsheet_id", "")

        if not spreadsheet_id:

            logger.warning("_fetch_7day_data: current spreadsheet id is not set")

            return stats


        funnel_rows = await FunnelDbService().get_rows(spreadsheet_id, date_from, date_to)

        ad_rows = await AdCampaignsDbService().get_rows(spreadsheet_id, date_from, date_to)


        logger.info(

            f"_fetch_7day_data: loaded {len(funnel_rows)} funnel rows and "

            f"{len(ad_rows)} ad rows from PostgreSQL"

        )


        for row in funnel_rows:

            day = stats.get(row.date[:10])

            if day is None:

                continue

            day.orders_sum += float(row.order_sum or 0.0)

            day.orders_count += int(row.order_count or 0)

            day.sales_sum += float(row.buyout_sum or 0.0)

            day.sales_count += int(row.buyout_count or 0)

            day.card_visits += int(row.open_count or 0)

            day.basket_count += int(row.cart_count or 0)


        for row in ad_rows:

            day = stats.get(row.date[:10])

            if day is None:

                continue


            spend = float(row.spend or 0.0)

            views = int(row.views or 0)

            clicks = int(row.clicks or 0)

            orders = int(row.shks or 0)

            advert_type = str(row.advert_type or "").strip().lower()


            day.ad_spend_total += spend

            day.ad_views_total += views

            day.ad_clicks_total += clicks

            day.ad_orders_total += orders


            if advert_type == "unified":

                day.ad_spend_unified += spend

                day.ad_views_unified += views

                day.ad_clicks_unified += clicks

                day.ad_orders_unified += orders

            elif advert_type == "manual":

                day.ad_spend_manual += spend

                day.ad_views_manual += views

                day.ad_clicks_manual += clicks

                day.ad_orders_manual += orders


        return stats


    # =========================================================================

    # Daily update (append one day, then rebuild RNP store)

    # =========================================================================


    async def daily_update(

        self,

        spreadsheet_id:   str,

        wb_api_key:       str,

        wb_analytics_key: str = "",

        wb_advert_key:    str = "",

        target_date:      "date | None" = None,

        *,
        skip_funnel_sync: bool = False,
        skip_sale_sync: bool = False,
        skip_order_sync: bool = False,
        skip_external_sync: bool = False,

    ) -> None:

        """

        Refresh PostgreSQL caches for funnel / ads / warehouses, then rebuild

        the analytical sheets that depend on them.


        target_date — the completed day to fetch (defaults to yesterday).

        This is the production nightly job.  Pass a custom target_date for

        simulation / back-testing (e.g. simulate_next_day.py).

        """

        self._set_keys(wb_api_key, wb_analytics_key, wb_advert_key)

        self._current_spreadsheet_id = spreadsheet_id
        is_basic_token = detect_wb_token_tier(wb_api_key) == WB_TOKEN_BASIC
        if skip_external_sync:
            skip_funnel_sync = True
            skip_sale_sync = True
            skip_order_sync = True


        if target_date is None:
            target_date = msk_yesterday()


        logger.info(f"daily_update: refreshing data for {fmt_date(target_date)}")


        funnel_refresh_days = 22
        source_backfill_days = 3
        date_from = max(date(2000, 1, 1), target_date - timedelta(days=funnel_refresh_days - 1))
        rnp_sku_vendor_code = ""
        sheet_ids: dict[str, int] = {}
        sheet_metadata_error: Exception | None = None

        try:
            # Google Sheets is the output target, not the source of WB data.
            # If the file was recreated/deleted, keep syncing DB caches and skip only the rebuild.
            info = await self._run_sync(
                self._svc.spreadsheets().get(
                    spreadsheetId=spreadsheet_id, fields="sheets.properties"
                ).execute
            )
            sheet_ids = {
                s["properties"]["title"]: s["properties"]["sheetId"]
                for s in info["sheets"]
            }
            await self._delete_deprecated_client_sheets(spreadsheet_id, sheet_ids)
            await self._delete_non_template_client_sheets(spreadsheet_id, sheet_ids)
            await self._hide_sheet_if_present(spreadsheet_id, sheet_ids, "_Технический")
            if "РНП по SKU" in sheet_ids:
                date_from, _, rnp_sku_vendor_code = await self._read_date_config_and_rnp_sku_vendor(spreadsheet_id)
            else:
                date_from, _ = await self._read_date_config(spreadsheet_id)
        except Exception as exc:
            sheet_metadata_error = exc
            logger.warning(
                "daily_update: Google spreadsheet metadata unavailable; "
                f"continuing WB cache sync and skipping sheet rebuild later: {exc}"
            )

        shared_warehouse_names = [
            _normalize_rnp_store_warehouse_name(name)
            for name in await WarehousesDbService().get_unique_warehouse_names(spreadsheet_id)
            if not _is_rnp_store_excluded_warehouse(name)
        ][:21]

        recent_funnel_from = max(

            date_from,

            target_date - timedelta(days=funnel_refresh_days - 1),

        )
        source_backfill_from = max(
            date_from,
            target_date - timedelta(days=source_backfill_days - 1),
        )


        # ── 1. Refresh PostgreSQL caches (fail-fast, skip if already synced) ──

        # Helper: check if data already exists for target_date
        async def _has_funnel_data() -> bool:
            async with get_session() as _s:
                from database.models import FunnelDaily
                r = await _s.execute(
                    select(func.count()).where(
                        FunnelDaily.spreadsheet_id == spreadsheet_id,
                        FunnelDaily.report_date == target_date,
                    )
                )
                return (r.scalar() or 0) > 0

        async def _has_order_data() -> bool:
            async with get_session() as _s:
                from database.models import SupplierOrderRaw
                r = await _s.execute(
                    select(func.count()).where(
                        SupplierOrderRaw.spreadsheet_id == spreadsheet_id,
                        SupplierOrderRaw.report_date == target_date,
                    )
                )
                return (r.scalar() or 0) > 0

        async def _has_sale_data() -> bool:
            async with get_session() as _s:
                from database.models import SupplierSaleRaw
                r = await _s.execute(
                    select(func.count()).where(
                        SupplierSaleRaw.spreadsheet_id == spreadsheet_id,
                        SupplierSaleRaw.report_date == target_date,
                    )
                )
                return (r.scalar() or 0) > 0

        if skip_funnel_sync:
            logger.info("daily_update: funnel sync skipped by caller")
        else:
            try:
                await sync_funnel_period_to_db(
                    spreadsheet_id=spreadsheet_id,
                    wb_api_key=self._analytics_key or self._stats_key,
                    date_from=recent_funnel_from,
                    date_to=target_date,
                    # Cap any single retry-after at 30 min so that one 429 storm
                    # cannot pin the night-task for hours. With 22 days the
                    # full window takes ~11 paired requests (~3.5 min on a
                    # personal token, ~5.5 h on a Basic token).
                    max_retry_wait_seconds=30 * 60,
                    # Keep partial progress on rate-limit; backfill_coordinator
                    # picks up the remaining days on its 30-minute cadence.
                    allow_partial_on_rate_limit=True,
                    fetch_spp=not is_basic_token,
                )
                logger.info(
                    f"daily_update: refreshed funnel cache window "
                    f"{fmt_date(recent_funnel_from)} -> {fmt_date(target_date)}"
                )
            except (WBRetryLaterError, Exception) as exc:
                logger.warning(f"daily_update: funnel sync skipped (rate-limited or error): {exc}")

        if skip_sale_sync or settings.reduced_service_mode:
            reason = "by caller" if skip_sale_sync else "in reduced mode"
            logger.info(f"daily_update: sale events sync skipped {reason}")
        else:
            try:
                if await _has_sale_data():
                    logger.info(f"daily_update: sale data for {fmt_date(target_date)} already exists, skipping sync")
                else:
                    await sync_sale_events_period_to_db(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=self._stats_key,
                        date_from=target_date,
                        date_to=target_date,
                        max_retry_wait_seconds=120,
                    )
                    logger.info(f"daily_update: refreshed sale events for {fmt_date(target_date)}")
            except (WBRetryLaterError, Exception) as exc:
                logger.warning(f"daily_update: sale events sync skipped: {exc}")

        if skip_order_sync:
            reason = "by caller"
            logger.info(f"daily_update: order events sync skipped {reason}")
        else:
            try:
                if await _has_order_data():
                    logger.info(f"daily_update: order data for {fmt_date(target_date)} already exists, skipping sync")
                else:
                    await sync_order_events_period_to_db(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=self._stats_key,
                        date_from=target_date,
                        date_to=target_date,
                        max_retry_wait_seconds=120,
                    )
                    logger.info(f"daily_update: refreshed order/cancel events for {fmt_date(target_date)}")
            except (WBRetryLaterError, Exception) as exc:
                logger.warning(f"daily_update: order events sync skipped: {exc}")

        if skip_external_sync:
            logger.info("daily_update: ad campaigns sync skipped by caller")
        else:
            try:
                from services.storage.ad_campaigns_db import AdCampaignsDbService as _AdDb
                ad_sync_from = None
                probe_day = source_backfill_from
                while probe_day <= target_date:
                    _ad_existing = await _AdDb().get_rows(spreadsheet_id, probe_day, probe_day)
                    if not _ad_existing:
                        ad_sync_from = probe_day
                        break
                    probe_day += timedelta(days=1)
                if ad_sync_from is None:
                    logger.info(
                        "daily_update: ad data already exists for %s..%s, skipping sync",
                        fmt_date(source_backfill_from),
                        fmt_date(target_date),
                    )
                else:
                    await sync_ad_campaigns_period_to_db(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=self._advert_key,
                        date_from=ad_sync_from,
                        date_to=target_date,
                        max_retry_wait_seconds=120,
                    )
                    logger.info(
                        "daily_update: refreshed ad cache for %s..%s",
                        fmt_date(ad_sync_from),
                        fmt_date(target_date),
                    )
            except (WBRetryLaterError, Exception) as exc:
                logger.warning(f"daily_update: ad campaigns sync skipped: {exc}")

        if skip_external_sync:
            logger.info("daily_update: warehouse sync skipped by caller")
        else:
            try:
                missing_warehouse_days: list[date] = []
                probe_day = source_backfill_from
                while probe_day <= target_date:
                    _wh_existing = await WarehousesDbService().get_rows(
                        spreadsheet_id,
                        date_from=probe_day,
                        date_to=probe_day,
                    )
                    if not _wh_existing:
                        missing_warehouse_days.append(probe_day)
                    probe_day += timedelta(days=1)
                if not missing_warehouse_days:
                    logger.info(
                        "daily_update: warehouse data already exists for %s..%s, skipping sync",
                        fmt_date(source_backfill_from),
                        fmt_date(target_date),
                    )
                else:
                    for missing_day in missing_warehouse_days:
                        await sync_warehouse_snapshot_to_db(
                            spreadsheet_id=spreadsheet_id,
                            wb_api_key=self._stats_key,
                            report_date=missing_day,
                            # Basic WB tokens often return very large retry-after
                            # values here; skip quickly and let the next cycle retry.
                            max_retry_wait_seconds=120,
                        )
                    logger.info(
                        "daily_update: refreshed warehouse cache for missing days %s",
                        ", ".join(fmt_date(day) for day in missing_warehouse_days),
                    )
            except (WBRetryLaterError, Exception) as exc:
                logger.warning(f"daily_update: warehouse sync skipped: {exc}")

        # FBS stocks (seller warehouse daily snapshot)
        if skip_external_sync:
            logger.info("daily_update: FBS stocks sync skipped by caller")
        else:
            try:
                from services.storage.fbs_stock_sync import sync_fbs_stocks_to_db
                from database.models import FbsStockDaily
                async with get_session() as _s:
                    _fbs_count = (await _s.execute(
                        select(func.count()).where(
                            FbsStockDaily.spreadsheet_id == spreadsheet_id,
                            FbsStockDaily.report_date == target_date,
                        )
                    )).scalar() or 0
                if _fbs_count > 0:
                    logger.info(f"daily_update: FBS data for {fmt_date(target_date)} already exists, skipping sync")
                else:
                    await sync_fbs_stocks_to_db(
                        spreadsheet_id=spreadsheet_id,
                        wb_api_key=self._stats_key,
                        report_date=target_date,
                    )
                    logger.info(f"daily_update: refreshed FBS stocks for {fmt_date(target_date)}")
            except Exception as exc:
                logger.warning(f"daily_update: FBS stocks sync failed (non-critical): {exc}")

        # Reduced mode reads storage costs from finance detailed rows; the
        # dedicated paid-storage stream only feeds sheets we removed.
        if skip_external_sync:
            logger.info("daily_update: paid storage sync skipped by caller")
        elif settings.reduced_service_mode:
            logger.info("daily_update: paid storage sync skipped in reduced mode")
        else:
            try:
                from services.storage.paid_storage_sync import sync_paid_storage_period_to_db
                paid_from = max(date_from, target_date - timedelta(days=7))
                await sync_paid_storage_period_to_db(
                    spreadsheet_id=spreadsheet_id,
                    wb_api_key=self._stats_key,
                    date_from=paid_from,
                    date_to=target_date,
                    max_retry_wait_seconds=60,
                )
                logger.info(f"daily_update: refreshed paid storage {fmt_date(paid_from)}..{fmt_date(target_date)}")
            except Exception as exc:
                logger.warning(f"daily_update: paid storage sync failed (non-critical): {exc}")

        # Finance detailed is synced once per nightly run in tasks.update_job
        # before sheet rebuilds start. Builders below must use only DB/cache.

        if skip_external_sync or not settings.enable_feedbacks_sync:
            logger.info("daily_update: feedbacks sync disabled or skipped by caller")
        elif not settings.reduced_service_mode:
            # Feedbacks
            try:
                from services.storage.feedbacks_sync import sync_feedbacks_to_db
                await sync_feedbacks_to_db(
                    spreadsheet_id=spreadsheet_id,
                    wb_api_key=self._stats_key,
                )
                logger.info(f"daily_update: refreshed feedbacks")
            except Exception as exc:
                logger.warning(f"daily_update: feedbacks sync failed (non-critical): {exc}")

        if sheet_metadata_error is not None:
            raise SheetRebuildUnavailableError(
                "WB cache sync finished, but sheet rebuild was skipped "
                f"because spreadsheet metadata is unavailable for {spreadsheet_id}: "
                f"{sheet_metadata_error}"
            )

        articles_sheet_id = sheet_ids.get("Мои товары") or sheet_ids.get("Артикулы")

        if articles_sheet_id is not None:

            await self._create_articles_sheet(spreadsheet_id, articles_sheet_id)


        rnp_sheet_id = sheet_ids.get("РНП по кабинету")

        if rnp_sheet_id is not None:
            try:
                await self._append_rnp_store_day(
                    spreadsheet_id,
                    rnp_sheet_id,
                    date_from,
                    target_date,
                    warehouse_names_override=shared_warehouse_names,
                )
            except Exception as exc:
                logger.warning(
                    "daily_update: RNP store append failed, fallback to full rebuild: "
                    f"{exc}"
                )
                await self._create_rnp_store_sheet(
                    spreadsheet_id,
                    rnp_sheet_id,
                    date_from,
                    target_date,
                    warehouse_names_override=shared_warehouse_names,
                )

        else:

            logger.warning("daily_update: 'РНП по кабинету' sheet not found, skipping")


        rnp_sku_sheet_id = sheet_ids.get("РНП по SKU")

        if rnp_sku_sheet_id is not None:

            await self._rebuild_rnp_sku(
                spreadsheet_id,
                shared_warehouse_names=shared_warehouse_names,
                date_from=date_from,
                date_to=target_date,
                vendor_code=rnp_sku_vendor_code,
            )


        rnp_cluster_sheet_id = sheet_ids.get("РНП по склейке")

        if rnp_cluster_sheet_id is not None:

            await self._create_rnp_cluster_sheet(

                spreadsheet_id,
                rnp_cluster_sheet_id,
                date_from,
                target_date,
                fast_values_only=True,
                skip_formatting=True,

            )

        if "Планирование" in sheet_ids:
            try:
                from scripts.build_planning_sheet import main as build_planning_sheet_main

                await build_planning_sheet_main(
                    spreadsheet_id=spreadsheet_id,
                    structural_refresh=True,
                )
                logger.info("daily_update: refreshed Планирование with structural sync")
            except Exception as exc:
                raise SheetRebuildUnavailableError(
                    f"daily_update: Планирование rebuild failed: {exc}"
                ) from exc

        if PLAN_FACT_SHEET_TITLE in sheet_ids or "План  Факт" in sheet_ids:
            try:
                await build_plan_fact_sheet_main(
                    spreadsheet_id=spreadsheet_id,
                    template_json=PLAN_FACT_TEMPLATE_JSON,
                    structural_refresh=True,
                )
                logger.info("daily_update: refreshed План/Факт with structural sync")
            except Exception as exc:
                raise SheetRebuildUnavailableError(
                    f"daily_update: План/Факт rebuild failed: {exc}"
                ) from exc

        logger.success(

            f"daily_update complete for {fmt_date(target_date)} "

            f"in spreadsheet {spreadsheet_id}"

        )


    async def _append_funnel_day(

        self,

        sid:       str,

        sheet_id:  int,

        target:    date,

    ) -> None:

        """Legacy helper kept for compatibility: refresh one funnel day via PostgreSQL."""

        await sync_funnel_period_to_db(

            spreadsheet_id=sid,

            wb_api_key=self._analytics_key or self._stats_key,

            date_from=target,

            date_to=target,

        )

        date_from, _ = await self._read_date_config(sid)

        from services.sheets.funnel_db_sheet import write_funnel_sheet_from_db  # legacy
        await write_funnel_sheet_from_db(

            spreadsheet_id=sid,

            date_from=date_from,

            date_to=target,

        )

        logger.info(f"_append_funnel_day: refreshed via PostgreSQL for {fmt_date(target)}")

    async def _range_is_effectively_empty(self, sid: str, range_a1: str) -> bool:

        response = await self._run_sync(

            self._svc.spreadsheets().values().get(

                spreadsheetId=sid,

                range=range_a1,

            ).execute

        )

        for row in response.get("values", []):

            for value in row:

                if str(value).strip():

                    return False

        return True


    @staticmethod

    async def _run_sync(func: Any, *, _retries: int = 3) -> Any:

        """Run a blocking Google API call in a thread-pool executor.


        Retries on SSL / connection errors — these happen when the underlying

        httplib2 connection goes stale while we wait for WB API responses.

        """


        last_exc: Exception = RuntimeError("no attempts made")

        for attempt in range(_retries):

            try:

                return await asyncio.to_thread(func)

            except (ssl.SSLError, OSError, ConnectionError) as exc:

                last_exc = exc

                if attempt < _retries - 1:

                    wait = 2 ** attempt   # 1 s, 2 s

                    logger.warning(

                        f"Google API connection error (attempt {attempt + 1}/{_retries}), "

                        f"retrying in {wait}s: {exc}"

                    )

                    await asyncio.sleep(wait)

        raise last_exc
