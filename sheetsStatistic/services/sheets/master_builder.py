"""

MasterSheetBuilder — creates & refreshes the 13-sheet WB Statistics Spreadsheet.


Multi-tenant design

-------------------

Every public method accepts explicit API keys so the Telegram bot can pass

per-user credentials stored (encrypted) in PostgreSQL:


    builder = MasterSheetBuilder()


    # Create a new spreadsheet for a new user

    sid = await builder.build(

        wb_api_key        = user.wb_key,          # statistics + orders API

        wb_analytics_key  = user.wb_analytics_key, # seller-analytics API

        wb_advert_key     = user.wb_advert_key,    # advertising API

    )


    # Later: scheduled refresh of one sheet

    await builder.refresh_sheet(

        spreadsheet_id = user.spreadsheet_id,

        sheet_name     = "РНП по кабинету",

        wb_api_key     = user.wb_key,

    )


Sheet order (exact):

  0  Дата                        — user date configuration

  1  РНП по кабинету             — IMPLEMENTED (date metrics + formatting)

  2  РНП по артикулу             — basic layout (TODO: per-article data)

  3  РНП по склейке              — basic layout (TODO: cluster grouping)

  4   помощь по кабинету       — basic layout (TODO: AI generation)

  5  Остатки                     — basic layout (TODO: stock API)

  6  СПП по артикулу             — basic layout (TODO: price data)

  7  ДРР по артикулу             — basic layout (TODO: ad data)

  8  ОПиУ                        — basic P&L layout (TODO: calculations)

  9  Юнит-экономика              — basic layout (TODO: unit economics)

  10 Тепловая карта              — heatmap from raw order events

  11 АБС-анализ                  — basic layout (TODO: ABC calculation)

  12 Технический                 — basic layout (TODO: article registry)

"""


from __future__ import annotations


import asyncio

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET

import ssl

from dataclasses import dataclass

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from typing import Any

import aiohttp

from loguru import logger


from config import settings

from sqlalchemy import func, select

from database.models import ManualInputValue, UserSheet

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
from services.storage.finance_db import FinanceDbService
from services.storage.finance_detailed_db import FinanceDetailedDbService

from services.storage.funnel_db import FunnelDbService
from services.storage.manual_inputs_db import ManualInputsDbService

from services.storage.rnp_cluster_metrics import ClusterDayMetrics, RnpClusterMetricsService

from services.storage.rnp_store_metrics import RnpStoreDayMetrics, RnpStoreMetricsService

from services.storage.rnp_sku_metrics import RnpSkuMetricsService, _load_operations_tax_rate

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
}

OPERATIONS_CURRENCY_CODES: tuple[str, ...] = ("RUB", "USD", "EUR", "CNY")
DDS_MANUAL_ENTITY = "dds_sheet"
DDS_MANUAL_ENTITY_KEY = "__rows__"
_WB_FINANCE_DETAILED_TTL_SECONDS = 6 * 60 * 60.0
_WB_FINANCE_PERSONAL_MIN_INTERVAL_SECONDS = 60.0
_WB_FINANCE_BASIC_MIN_INTERVAL_SECONDS = 12 * 60 * 60.0
_WB_FINANCE_DETAILED_CACHE_PATH = Path(__file__).resolve().parents[2] / ".cache" / "finance_detailed_period.json"
_WB_FINANCE_DETAILED_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_WB_FINANCE_DETAILED_LOCKS: dict[str, asyncio.Lock] = {}

OPERATIONS_CURRENCY_RATES: list[list[Any]] = [
    ["RUB", 1.0],
    ["USD", 75.49995],
    ["EUR", 88.287],
    ["CNY", 11.05354],
]

OPERATIONS_MANUAL_ENTITY = "operations_sheet"
OPERATIONS_MANUAL_ENTITY_KEY = "__rows__"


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

    def _finance_token_tier(self) -> str:
        test_api_key = (settings.wb_test_api_key or "").strip()
        test_spreadsheet_id = (settings.wb_test_spreadsheet_id or "").strip()
        current_spreadsheet_id = (self._current_spreadsheet_id or "").strip()
        if (test_api_key and self._stats_key == test_api_key) or (
            test_spreadsheet_id and current_spreadsheet_id == test_spreadsheet_id
        ):
            return "personal"
        return "basic"

    def _finance_client_key(self) -> str:
        raw = (self._stats_key or "").strip() or (self._current_spreadsheet_id or "").strip() or "unknown-client"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _finance_detailed_cache_ttl_seconds(self) -> float:
        if self._finance_token_tier() == "basic":
            return max(_WB_FINANCE_DETAILED_TTL_SECONDS, _WB_FINANCE_BASIC_MIN_INTERVAL_SECONDS)
        return _WB_FINANCE_DETAILED_TTL_SECONDS

    def _finance_detailed_min_interval_seconds(self) -> float:
        if self._finance_token_tier() == "basic":
            return _WB_FINANCE_BASIC_MIN_INTERVAL_SECONDS
        return _WB_FINANCE_PERSONAL_MIN_INTERVAL_SECONDS

    def _finance_weekly_list_min_interval_seconds(self) -> float:
        return _WB_FINANCE_PERSONAL_MIN_INTERVAL_SECONDS

    def _finance_weekly_list_enabled(self) -> bool:
        return self._finance_token_tier() != "basic"

    def _finance_detailed_scope_key(self) -> str:
        return f"finance-detailed:{self._finance_client_key()}:{self._finance_token_tier()}"

    def _finance_weekly_list_scope_key(self) -> str:
        return f"finance-weekly-list:{self._finance_client_key()}:{self._finance_token_tier()}"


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

            await self._delete_deprecated_client_sheets(sid, sheet_ids)
            await self._delete_non_template_client_sheets(sid, sheet_ids)
            await self._hide_sheet_if_present(sid, sheet_ids, "_Технический")


            # Read user-configured date range from "Дата" sheet (unless overridden)

            if date_from_override or date_to_override:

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

        # await self._create_abc_sheet             (sid, sheet_ids["АБС-анализ"],               rnp_dates, day_stats)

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

            case "План поставок":

                from scripts.build_supply_plan_sheet import main as build_supply_plan_sheet_main

                await build_supply_plan_sheet_main(spreadsheet_id=sid)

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

        # ── Warehouses A58:A78 ─────────────────────────────────────────────
        # Rules:
        #   * Once a warehouse appears in this 21-slot block, its label is
        #     never removed — even if it stops being used. Doing so would
        #     break historical data displayed in that row.
        #   * New warehouses are added to free slots (empty cells).
        #   * If the active set has > 21 names, only the first 21 are kept.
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
        if not fast_values_only:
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
                    range="'Мои товары'!A4:AZ",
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


    def _pnl_cache_key(self, date_from: date, date_to: date) -> str:
        raw = (
            f"finance-detailed|{self._finance_client_key()}|{self._finance_token_tier()}|"
            f"{date_from.isoformat()}|{date_to.isoformat()}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _pnl_weekly_list_cache_key(self, date_from: date, date_to: date) -> str:
        raw = (
            f"weekly-list|{self._finance_client_key()}|{self._finance_token_tier()}|"
            f"{date_from.isoformat()}|{date_to.isoformat()}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _pnl_read_finance_cache(self, cache_key: str) -> tuple[float, list[dict[str, Any]]] | None:
        cached = _WB_FINANCE_DETAILED_CACHE.get(cache_key)
        if cached is not None:
            return cached
        if not _WB_FINANCE_DETAILED_CACHE_PATH.exists():
            return None
        try:
            payload = json.loads(_WB_FINANCE_DETAILED_CACHE_PATH.read_text(encoding="utf-8"))
            item = payload.get(cache_key)
            if not isinstance(item, dict):
                return None
            ts = float(item.get("ts", 0) or 0)
            rows = item.get("rows")
            if not isinstance(rows, list):
                return None
            cached = (ts, rows)
            _WB_FINANCE_DETAILED_CACHE[cache_key] = cached
            return cached
        except Exception as exc:
            logger.warning(f"ОПиУ: could not read finance cache ({exc})")
            return None

    def _pnl_write_finance_cache(self, cache_key: str, rows: list[dict[str, Any]]) -> None:
        try:
            _WB_FINANCE_DETAILED_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {}
            if _WB_FINANCE_DETAILED_CACHE_PATH.exists():
                try:
                    existing = json.loads(_WB_FINANCE_DETAILED_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        payload = existing
                except Exception:
                    payload = {}
            payload[cache_key] = {"ts": time.time(), "rows": rows}
            _WB_FINANCE_DETAILED_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"ОПиУ: could not write finance cache ({exc})")

    def _pnl_write_finance_attempt(self, cache_key: str, *, retry_after: float | None = None) -> None:
        try:
            _WB_FINANCE_DETAILED_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {}
            if _WB_FINANCE_DETAILED_CACHE_PATH.exists():
                try:
                    existing = json.loads(_WB_FINANCE_DETAILED_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        payload = existing
                except Exception:
                    payload = {}
            item = payload.get(cache_key)
            if not isinstance(item, dict):
                item = {}
            item["attempt_ts"] = time.time()
            if retry_after is not None:
                item["next_allowed_at"] = time.time() + retry_after
            payload[cache_key] = item
            _WB_FINANCE_DETAILED_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"ОПиУ: could not persist finance attempt ({exc})")

    def _pnl_recent_finance_attempt(self, attempt_key: str, *, min_interval_seconds: float) -> bool:
        if not _WB_FINANCE_DETAILED_CACHE_PATH.exists():
            return False
        try:
            payload = json.loads(_WB_FINANCE_DETAILED_CACHE_PATH.read_text(encoding="utf-8"))
            item = payload.get(attempt_key)
            if not isinstance(item, dict):
                return False
            attempt_ts = float(item.get("attempt_ts", 0) or 0)
            next_allowed_at = float(item.get("next_allowed_at", 0) or 0)
            return (
                (time.time() - attempt_ts) < min_interval_seconds
                or time.time() < next_allowed_at
            )
        except Exception:
            return False

    def _pnl_read_weekly_list_cache(self, cache_key: str) -> tuple[float, list[dict[str, Any]]] | None:
        cached = _WB_FINANCE_WEEKLY_LIST_CACHE.get(cache_key)
        if cached is not None:
            return cached
        if not _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.exists():
            return None
        try:
            payload = json.loads(_WB_FINANCE_WEEKLY_LIST_CACHE_PATH.read_text(encoding="utf-8"))
            item = payload.get(cache_key)
            if not isinstance(item, dict):
                return None
            ts = float(item.get("ts", 0) or 0)
            rows = item.get("rows")
            if not isinstance(rows, list):
                return None
            cached = (ts, rows)
            _WB_FINANCE_WEEKLY_LIST_CACHE[cache_key] = cached
            return cached
        except Exception as exc:
            logger.warning(f"Finance weekly list: could not read cache ({exc})")
            return None

    def _pnl_write_weekly_list_cache(self, cache_key: str, rows: list[dict[str, Any]]) -> None:
        try:
            _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {}
            if _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.exists():
                try:
                    existing = json.loads(_WB_FINANCE_WEEKLY_LIST_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        payload = existing
                except Exception:
                    payload = {}
            payload[cache_key] = {"ts": time.time(), "rows": rows}
            _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"Finance weekly list: could not write cache ({exc})")

    def _pnl_write_weekly_list_attempt(self, cache_key: str, *, retry_after: float | None = None) -> None:
        try:
            _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {}
            if _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.exists():
                try:
                    existing = json.loads(_WB_FINANCE_WEEKLY_LIST_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        payload = existing
                except Exception:
                    payload = {}
            item = payload.get(cache_key)
            if not isinstance(item, dict):
                item = {}
            item["attempt_ts"] = time.time()
            if retry_after is not None:
                item["next_allowed_at"] = time.time() + retry_after
            payload[cache_key] = item
            _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"Finance weekly list: could not persist attempt ({exc})")

    def _pnl_recent_weekly_list_attempt(self, attempt_key: str, *, min_interval_seconds: float) -> bool:
        if not _WB_FINANCE_WEEKLY_LIST_CACHE_PATH.exists():
            return False
        try:
            payload = json.loads(_WB_FINANCE_WEEKLY_LIST_CACHE_PATH.read_text(encoding="utf-8"))
            item = payload.get(attempt_key)
            if not isinstance(item, dict):
                return False
            attempt_ts = float(item.get("attempt_ts", 0) or 0)
            next_allowed_at = float(item.get("next_allowed_at", 0) or 0)
            return (
                (time.time() - attempt_ts) < min_interval_seconds
                or time.time() < next_allowed_at
            )
        except Exception:
            return False

    async def _fetch_finance_weekly_reports(self, date_from: date, date_to: date) -> list[dict[str, Any]]:
        finance_rows = await self._fetch_pnl_finance_rows(date_from, date_to)
        grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
        for row in finance_rows:
            report_id = int(self._pnl_to_float(row.get("reportId")))
            key = (
                report_id,
                str(row.get("dateFrom") or ""),
                str(row.get("dateTo") or ""),
                str(row.get("createDate") or ""),
                int(self._pnl_to_float(row.get("reportType"))),
            )
            item = grouped.setdefault(
                key,
                {
                    "reportId": report_id,
                    "dateFrom": row.get("dateFrom") or "",
                    "dateTo": row.get("dateTo") or "",
                    "createDate": row.get("createDate") or "",
                    "reportType": row.get("reportType") or 0,
                    "bankPaymentSum": 0.0,
                },
            )
            item["bankPaymentSum"] = self._pnl_to_float(item.get("bankPaymentSum")) + self._pnl_to_float(
                row.get("bankPaymentSum") or row.get("forPay")
            )
        return list(grouped.values())

    async def _fetch_pnl_finance_rows(self, date_from: date, date_to: date) -> list[dict[str, Any]]:
        if self._current_spreadsheet_id:
            db_rows = await FinanceDetailedDbService().get_rows(
                self._current_spreadsheet_id,
                date_from,
                date_to,
            )
            if db_rows:
                return db_rows

        cache_key = self._pnl_cache_key(date_from, date_to)
        cache_ttl_seconds = self._finance_detailed_cache_ttl_seconds()
        cached = self._pnl_read_finance_cache(cache_key)
        if cached is not None and (time.time() - cached[0]) < cache_ttl_seconds:
            return cached[1]
        logger.info(
            "ОПиУ: finance detailed DB/cache miss for "
            f"{date_from.isoformat()}..{date_to.isoformat()}, WB fetch skipped by design"
        )
        return cached[1] if cached is not None else []

    @staticmethod
    def _pnl_to_float(value: Any) -> float:
        if value in ("", None):
            return 0.0
        try:
            return float(value)
        except (TypeError, ValueError):
            text = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
            try:
                return float(text)
            except (TypeError, ValueError):
                return 0.0

    @staticmethod
    def _pnl_to_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        text = str(value or "").strip().lower()
        return text in {"true", "1", "yes", "y", "да"}

    @staticmethod
    def _pnl_parse_date(value: Any) -> date | None:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if value in ("", None):
            return None
        text = str(value).strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y", "%Y-%m-%dT%H:%M:%S.%f"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def _pnl_month_amount_cols() -> dict[int, str]:
        return {1: "C", 2: "E", 3: "G", 4: "K", 5: "M", 6: "O", 7: "S", 8: "U", 9: "W", 10: "AA", 11: "AC", 12: "AE"}

    @staticmethod
    def _pnl_month_percent_cols() -> dict[int, str]:
        return {1: "D", 2: "F", 3: "H", 4: "L", 5: "N", 6: "P", 7: "T", 8: "V", 9: "X", 10: "AB", 11: "AD", 12: "AF"}

    @staticmethod
    def _pnl_quarter_amount_cols() -> dict[int, str]:
        return {1: "I", 2: "Q", 3: "Y", 4: "AG"}

    @staticmethod
    def _pnl_quarter_percent_cols() -> dict[int, str]:
        return {1: "J", 2: "R", 3: "Z", 4: "AH"}

    async def _collect_pnl_source_rows(
        self,
        sid: str,
        dates: list[str],
    ) -> tuple[dict[int, dict[int, float]], dict[int, float], int]:
        source: dict[int, dict[int, float]] = {}

        def add_value(row_number: int, month_number: int, value: float) -> None:
            if not (1 <= month_number <= 12) or abs(value) < 1e-9:
                return
            source.setdefault(row_number, {})
            source[row_number][month_number] = source[row_number].get(month_number, 0.0) + value

        selected_last = self._pnl_parse_date(dates[-1]) if dates else None
        if selected_last is None:
            selected_last = msk_yesterday()
        selected_year = selected_last.year
        finance_from = date(selected_year, 1, 1)
        finance_to = selected_last

        finance_rows = await self._fetch_pnl_finance_rows(finance_from, finance_to)
        values = await self._run_sync(
            self._svc.spreadsheets().values().batchGet(
                spreadsheetId=sid,
                ranges=[
                    "'Операции'!B2:I5000",
                    "'Операции'!L2:M5000",
                    "'Операции'!T2:T2",
                    "'Операции'!V2:W5",
                    "'Внешняя реклама и самовыкупы'!A5:M1000",
                    "'Мои товары'!B4:P1000",
                    "'ДДС'!C83:R83",
                ],
                valueRenderOption="UNFORMATTED_VALUE",
                dateTimeRenderOption="FORMATTED_STRING",
            ).execute
        )
        value_ranges = values.get("valueRanges", [])
        operations_rows = value_ranges[0].get("values", []) if len(value_ranges) > 0 else []
        center_rows = value_ranges[1].get("values", []) if len(value_ranges) > 1 else []
        report_currency_rows = value_ranges[2].get("values", []) if len(value_ranges) > 2 else []
        rate_rows = value_ranges[3].get("values", []) if len(value_ranges) > 3 else []
        external_rows = value_ranges[4].get("values", []) if len(value_ranges) > 4 else []
        product_rows = value_ranges[5].get("values", []) if len(value_ranges) > 5 else []
        dds_row = value_ranges[6].get("values", []) if len(value_ranges) > 6 else []

        center_currency_by_name: dict[str, str] = {}
        for row in center_rows:
            name = str(row[0] if len(row) > 0 else "").strip()
            currency = str(row[1] if len(row) > 1 else "").strip().upper()
            if name and currency:
                center_currency_by_name[name] = currency

        currency_rate_by_code: dict[str, float] = {}
        for row in rate_rows:
            code = str(row[0] if len(row) > 0 else "").strip().upper()
            rate = self._pnl_to_float(row[1] if len(row) > 1 else 0)
            if code:
                currency_rate_by_code[code] = rate or 1.0

        report_currency = "RUB"
        if report_currency_rows and report_currency_rows[0]:
            report_currency = str(report_currency_rows[0][0]).strip().upper() or "RUB"
        report_rate = currency_rate_by_code.get(report_currency, 1.0) or 1.0

        cost_by_vendor: dict[str, float] = {}
        cost_by_nm_id: dict[int, float] = {}
        for row in product_rows:
            vendor_code = str(row[11] if len(row) > 11 else "").strip()
            nm_id_raw = row[6] if len(row) > 6 else ""
            current_cost = self._pnl_to_float(row[13] if len(row) > 13 else 0)
            is_active = self._pnl_to_bool(row[14] if len(row) > 14 else False)
            if not is_active or current_cost <= 0:
                continue
            if vendor_code:
                cost_by_vendor[vendor_code] = current_cost
            nm_id = int(self._pnl_to_float(nm_id_raw))
            if nm_id > 0:
                cost_by_nm_id[nm_id] = current_cost

        salary_rows = {
            "ЗП адм. отделения",
            "ЗП отделения персонала и коммуникаций",
            "ЗП фин. отделения",
            "ЗП отделения маркетинга",
            "ЗП отдела продаж",
        }
        admin_rows = {
            "Товарные знаки",
            "Документы качества товара",
            "Аренда офиса",
            "Аренда склада",
            "Коммунальные платежи",
            "Комиссии платежных систем",
            "Расчетно кассовое обслуживание",
            "Бухгалтерские услуги",
            "Связь",
            "Приобретение оргтехники",
            "Поиск персонала",
            "Командировки",
            "Обучение",
            "Офисные расходы",
            "Корпоративные расходы",
            "Ремонт и обслуживание ОС",
            "Оплата сервисов для адм. нужд",
            "Услуги IT",
            "Прочие расходы на адм. нужды",
        }
        direct_cost_rows = {
            "Оплата поставщикам за товар",
            "Транспортные расходы",
            "Таможенные расходы",
            "Прочие расходы себест. товаров",
            "ЗП производства",
            "ЗП отделения квалификации",
            "Оплата сервисов для производства",
            "Упаковка товара",
            "Прочие производственные расходы",
        }
        logistics_rows = {
            "Логистика до склада в РФ",
            "Логистика до маркетплейсов",
            "Услуги фулфилмента",
        }
        commercial_rows = {
            "Оплата сервисов для маркетинга",
            "Услуги по созданию контента",
            "Оплата хостинга и домена",
            "Прочие на маркетинг и рекламу",
            "Сервисы для самовыкупов",
            "Оплата самовыкупов товара",
            "Логистика по самовыкупам",
        }
        tax_rows = {"Налог на прибыль", "Налоги с ФОТ", "Прочие налоги"}
        interest_rows = {"Выплата процентов по кредитам"}
        lease_rows = {"Лизинг"}
        owner_contrib_rows = {"Вклад средств собственников"}
        dividend_rows = {"Выплата дивидендов"}
        other_income_rows = {"Прочие поступления", "Продажа ОС"}

        owner_contributions_by_month: dict[int, float] = {}
        mapped_operation_labels = (
            salary_rows
            | admin_rows
            | direct_cost_rows
            | logistics_rows
            | commercial_rows
            | tax_rows
            | interest_rows
            | lease_rows
            | owner_contrib_rows
            | dividend_rows
            | other_income_rows
            | {"Реклама в интернете", "Пополнение рекламных кабинетов"}
        )

        avg_before_sum_by_vendor_month: dict[tuple[str, int], float] = {}
        avg_after_sum_by_vendor_month: dict[tuple[str, int], float] = {}
        qty_by_vendor_month: dict[tuple[str, int], float] = {}
        avg_before_sum_by_vendor: dict[str, float] = {}
        avg_after_sum_by_vendor: dict[str, float] = {}
        qty_by_vendor: dict[str, float] = {}

        for row in operations_rows:
            payment_date = self._pnl_parse_date(row[0] if len(row) > 0 else "")
            if payment_date is None or payment_date.year != selected_year:
                continue
            if self._pnl_to_bool(row[7] if len(row) > 7 else False):
                continue
            center_name = str(row[1] if len(row) > 1 else "").strip()
            amount = self._pnl_to_float(row[2] if len(row) > 2 else 0)
            article = str(row[3] if len(row) > 3 else "").strip()
            article_plain = re.sub(r"^[()\-+ ]+", "", article).strip()
            center_currency = center_currency_by_name.get(center_name, "RUB")
            center_rate = currency_rate_by_code.get(center_currency, 1.0) or 1.0
            amount_report = amount * center_rate / report_rate
            month_number = payment_date.month

            if article_plain in direct_cost_rows:
                add_value(10, month_number, amount_report)
            elif article_plain in logistics_rows:
                add_value(12, month_number, amount_report)
            elif article_plain in salary_rows:
                add_value(24, month_number, amount_report)
            elif article_plain in admin_rows:
                add_value(25, month_number, amount_report)
            elif article_plain in commercial_rows:
                add_value(26, month_number, amount_report)
            elif article_plain == "Пополнение рекламных кабинетов":
                add_value(13, month_number, amount_report)
            elif article_plain in interest_rows:
                add_value(29, month_number, amount_report)
            elif article_plain in lease_rows:
                add_value(30, month_number, amount_report)
            elif article_plain in other_income_rows:
                add_value(31, month_number, amount_report)
            elif article_plain in tax_rows:
                add_value(34, month_number, amount_report)
            elif article_plain in dividend_rows:
                add_value(36, month_number, amount_report)
            elif article_plain in owner_contrib_rows:
                owner_contributions_by_month[month_number] = owner_contributions_by_month.get(month_number, 0.0) + amount_report
            elif article_plain.startswith("Получение кредита") or article_plain.startswith("Выплата тела кредита"):
                continue
            elif article_plain and article_plain not in mapped_operation_labels:
                add_value(27, month_number, amount_report)

        for row in external_rows:
            start_date = self._pnl_parse_date(row[1] if len(row) > 1 else "")
            ad_price = self._pnl_to_float(row[6] if len(row) > 6 else 0)
            if start_date is None or start_date.year != selected_year:
                continue
            add_value(14, start_date.month, ad_price)

        for item in finance_rows:
            rr_date = self._pnl_parse_date(item.get("rrDate"))
            if rr_date is None or rr_date.year != selected_year:
                continue
            month_number = rr_date.month
            doc_type = str(item.get("docTypeName") or "").strip()
            seller_oper = str(item.get("sellerOperName") or "").strip()
            retail_amount = self._pnl_to_float(item.get("retailAmount"))
            retail_price_with_disc = self._pnl_to_float(item.get("retailPriceWithDisc"))
            quantity = self._pnl_to_float(item.get("quantity"))
            vw = self._pnl_to_float(item.get("vw"))
            vw_nds = self._pnl_to_float(item.get("vwNds"))
            sign = -1.0 if doc_type == "Возврат" or seller_oper == "Возврат" else 1.0

            if doc_type in {"Продажа", "Возврат"} or seller_oper in {"Продажа", "Возврат"}:
                add_value(3, month_number, sign * retail_price_with_disc)
                add_value(6, month_number, sign * retail_amount)
                add_value(11, month_number, sign * (-(vw + vw_nds)))
                vendor_code = str(item.get("vendorCode") or "").strip()
                nm_id = int(self._pnl_to_float(item.get("nmId")))
                if vendor_code and sign > 0 and quantity > 0:
                    month_key = (vendor_code, month_number)
                    avg_before_sum_by_vendor_month[month_key] = avg_before_sum_by_vendor_month.get(month_key, 0.0) + retail_price_with_disc
                    avg_after_sum_by_vendor_month[month_key] = avg_after_sum_by_vendor_month.get(month_key, 0.0) + retail_amount
                    qty_by_vendor_month[month_key] = qty_by_vendor_month.get(month_key, 0.0) + quantity
                    avg_before_sum_by_vendor[vendor_code] = avg_before_sum_by_vendor.get(vendor_code, 0.0) + retail_price_with_disc
                    avg_after_sum_by_vendor[vendor_code] = avg_after_sum_by_vendor.get(vendor_code, 0.0) + retail_amount
                    qty_by_vendor[vendor_code] = qty_by_vendor.get(vendor_code, 0.0) + quantity
                unit_cost = cost_by_vendor.get(vendor_code)
                if unit_cost is None and nm_id > 0:
                    unit_cost = cost_by_nm_id.get(nm_id)
                if unit_cost and unit_cost > 0:
                    add_value(10, month_number, sign * quantity * unit_cost)
                else:
                    add_value(15, month_number, sign * retail_amount)

            add_value(12, month_number, self._pnl_to_float(item.get("deliveryService")))
            add_value(12, month_number, self._pnl_to_float(item.get("rebillLogisticCost")))
            add_value(12, month_number, self._pnl_to_float(item.get("ppvzReward")))
            add_value(18, month_number, max(self._pnl_to_float(item.get("additionalPayment")), 0.0))
            add_value(18, month_number, self._pnl_to_float(item.get("cashbackDiscount")))
            add_value(19, month_number, self._pnl_to_float(item.get("deduction")))
            add_value(19, month_number, self._pnl_to_float(item.get("penalty")))
            add_value(19, month_number, max(-self._pnl_to_float(item.get("additionalPayment")), 0.0))
            add_value(19, month_number, self._pnl_to_float(item.get("cashbackAmount")))
            add_value(19, month_number, self._pnl_to_float(item.get("cashbackCommissionChange")))
            add_value(20, month_number, self._pnl_to_float(item.get("paidAcceptance")))
            add_value(21, month_number, self._pnl_to_float(item.get("paidStorage")))

        for row in external_rows:
            order_date = self._pnl_parse_date(row[10] if len(row) > 10 else "")
            vendor_code = str(row[11] if len(row) > 11 else "").strip()
            qty = self._pnl_to_float(row[12] if len(row) > 12 else 0)
            if order_date is None or order_date.year != selected_year or not vendor_code or qty <= 0:
                continue
            month_key = (vendor_code, order_date.month)
            month_qty = qty_by_vendor_month.get(month_key, 0.0)
            total_qty = qty_by_vendor.get(vendor_code, 0.0)
            avg_before = (
                avg_before_sum_by_vendor_month.get(month_key, 0.0) / month_qty
                if month_qty > 0 else
                (avg_before_sum_by_vendor.get(vendor_code, 0.0) / total_qty if total_qty > 0 else 0.0)
            )
            avg_after = (
                avg_after_sum_by_vendor_month.get(month_key, 0.0) / month_qty
                if month_qty > 0 else
                (avg_after_sum_by_vendor.get(vendor_code, 0.0) / total_qty if total_qty > 0 else 0.0)
            )
            add_value(5, order_date.month, qty * avg_before)
            add_value(8, order_date.month, qty * avg_after)

        cash_by_month: dict[int, float] = {}
        if dds_row and dds_row[0]:
            month_cols = [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14]
            row = dds_row[0]
            for month_number, idx in enumerate(month_cols, start=1):
                if idx < len(row):
                    cash_by_month[month_number] = self._pnl_to_float(row[idx])

        if cash_by_month:
            source[41] = cash_by_month

        return source, owner_contributions_by_month, selected_year

    # =========================================================================

    # Sheet #9 — ОПиУ (P&L)

    # =========================================================================


    async def _create_pnl_sheet(

        self,

        sid:       str,

        sheet_id:  int,

        dates:     list[str],

        day_stats: dict[str, DayStats],

    ) -> None:

        """

        Build the prototype-style P&L shell copied from the client's workbook.

        """

        max_rows = 45
        max_cols = 34  # A:AH
        source_rows_by_month, owner_contributions_by_month, selected_year = await self._collect_pnl_source_rows(sid, dates)
        selected_last = self._pnl_parse_date(dates[-1]) if dates else None
        if selected_last is None:
            selected_last = msk_yesterday()
        today = msk_today()
        if selected_year < today.year:
            last_available_month = 12
        elif selected_year > today.year:
            last_available_month = 0
        else:
            last_available_month = today.month
        last_available_quarter = ((last_available_month - 1) // 3 + 1) if last_available_month > 0 else 0
        month_amount_cols = self._pnl_month_amount_cols()
        month_percent_cols = self._pnl_month_percent_cols()
        quarter_amount_cols = self._pnl_quarter_amount_cols()
        quarter_percent_cols = self._pnl_quarter_percent_cols()
        quarter_months = {1: (1, 2, 3), 2: (4, 5, 6), 3: (7, 8, 9), 4: (10, 11, 12)}

        def gr(r1: int, r2: int, c1: int, c2: int) -> dict[str, int]:
            return {
                "sheetId": sheet_id,
                "startRowIndex": r1,
                "endRowIndex": r2,
                "startColumnIndex": c1,
                "endColumnIndex": c2,
            }

        def width_to_px(width: float) -> int:
            return int(round(width * 7 + 5))

        values = [["" for _ in range(max_cols)] for _ in range(max_rows)]
        values[0][0] = "ОПиУ - P&L"
        values[0][1] = selected_year

        month_headers = [
            "январь", "февраль", "март", "1 квартал",
            "апрель", "май", "июнь", "2 квартал",
            "июль", "август", "сентябрь", "3 квартал",
            "октябрь", "ноябрь", "декабрь", "4 квартал",
        ]
        for idx, label in enumerate(month_headers):
            values[0][2 + idx * 2] = label

        row_labels = {
            3: "Продажи до СПП",
            4: "Органические продажи",
            5: "Искуственные заказы",
            6: "Продажи после СПП",
            7: "Органические продажи",
            8: "Искуственные заказы",
            9: "Прямые расходы",
            10: "Себестоимость товара",
            11: "Комиссия WB",
            12: "Логистика",
            13: "Реклама внутренняя",
            14: "Реклама внешняя",
            15: "Товары без с/с",
            16: "Маржинальная прибыль",
            17: "Компенсации и удержания",
            18: "Компенсации",
            19: "Удержания",
            20: "Платная приемка",
            21: "Хранение",
            22: "С маркетплейса прибыль",
            23: "Операционные расходы",
            24: "ФОТ",
            25: "Административные расходы",
            26: "Коммерческие расходы",
            27: "Прочие операционные расходы",
            28: "Операционная прибыль (EBITDA)",
            29: "Расходы на обслуживание долга",
            30: "Лизинг",
            31: "Прочие доходы",
            32: "Прочие расходы",
            33: "Прибыль до налогов",
            34: "Налог",
            35: "Чистая прибыль",
            36: "Выплата девидендов",
            37: "Нераспределенная прибыль",
            38: "Накопленная прибыль",
            40: "Капитал",
            41: "Денежные средства",
            42: "Себестоимость товарного остатка",
            44: "Рентабельность капитала, %",
            45: "Рентабельность капитала, % годовых",
        }
        for row_num, label in row_labels.items():
            values[row_num - 1][0] = label

        flow_rows = {3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37}
        closing_rows = {38, 40, 41, 42}
        percent_rows = set(row_labels.keys()) - {44, 45}

        def a1_col_to_index(a1_col: str) -> int:
            idx = 0
            for char in a1_col:
                idx = idx * 26 + (ord(char.upper()) - 64)
            return idx

        def set_cell(a1_col: str, row_number: int, value: Any) -> None:
            col_idx = a1_col_to_index(a1_col) - 1
            values[row_number - 1][col_idx] = value

        def sum_formula(cells: list[str]) -> str:
            if not cells:
                return "=0"
            return "=SUM(" + ";".join(cells) + ")"

        def formula_number(value: float) -> str:
            text = f"{float(value):.2f}".rstrip("0").rstrip(".")
            return text.replace(".", ",")

        def delta_formula(current_ref: str, previous_ref: str | None) -> str:
            if not previous_ref:
                return "=0"
            return (
                f"=IFERROR(IF({previous_ref}=0;"
                f"IF({current_ref}=0;0;1);"
                f"IF({current_ref}>={previous_ref};"
                f"{current_ref}/{previous_ref}-1;"
                f"-({previous_ref}/{current_ref}-1)"
                f"));0)"
            )

        for row_number, month_values in source_rows_by_month.items():
            for month_number, amount in month_values.items():
                set_cell(month_amount_cols[month_number], row_number, amount)

        for month_number, amount_col in month_amount_cols.items():
            percent_col = month_percent_cols[month_number]
            prev_month_col = month_amount_cols.get(month_number - 1)
            cumulative_owner = sum(owner_contributions_by_month.get(m, 0.0) for m in range(1, month_number + 1))

            if month_number > last_available_month:
                for row_number in row_labels:
                    set_cell(amount_col, row_number, "")
                continue

            # Sales split
            if 5 not in source_rows_by_month or month_number not in source_rows_by_month[5]:
                set_cell(amount_col, 5, 0)
            if 8 not in source_rows_by_month or month_number not in source_rows_by_month[8]:
                set_cell(amount_col, 8, 0)
            set_cell(amount_col, 4, f"=MAX({amount_col}3-{amount_col}5;0)")
            set_cell(amount_col, 7, f"=MAX({amount_col}6-{amount_col}8;0)")

            # Direct costs and marketplace result
            set_cell(amount_col, 9, f"=SUM({amount_col}10:{amount_col}15)")
            set_cell(amount_col, 16, f"={amount_col}6-{amount_col}9")
            set_cell(amount_col, 17, f"=SUM({amount_col}18:{amount_col}21)")
            set_cell(amount_col, 22, f"={amount_col}16+{amount_col}17")
            set_cell(amount_col, 23, f"=SUM({amount_col}24:{amount_col}27)")
            set_cell(amount_col, 28, f"={amount_col}22-{amount_col}23")
            set_cell(amount_col, 32, 0)
            set_cell(amount_col, 33, f"={amount_col}28-{amount_col}29-{amount_col}30+{amount_col}31-{amount_col}32")
            set_cell(amount_col, 35, f"={amount_col}33-{amount_col}34")
            set_cell(amount_col, 37, f"={amount_col}35-{amount_col}36")
            if prev_month_col:
                set_cell(amount_col, 38, f"={prev_month_col}38+{amount_col}37")
            else:
                set_cell(amount_col, 38, f"={amount_col}37")
            set_cell(amount_col, 41, source_rows_by_month.get(41, {}).get(month_number, 0.0))
            set_cell(amount_col, 42, 0)
            set_cell(amount_col, 40, f"={amount_col}38+{formula_number(cumulative_owner)}")
            set_cell(amount_col, 44, f"=IFERROR({amount_col}35/{amount_col}40;0)")
            set_cell(amount_col, 45, f"=IFERROR({amount_col}44*12;0)")

            for row_number in sorted(percent_rows):
                previous_ref = f"{prev_month_col}{row_number}" if prev_month_col else None
                set_cell(percent_col, row_number, delta_formula(f"{amount_col}{row_number}", previous_ref))
            set_cell(percent_col, 44, delta_formula(f"{amount_col}44", f"{prev_month_col}44" if prev_month_col else None))
            set_cell(percent_col, 45, delta_formula(f"{amount_col}45", f"{prev_month_col}45" if prev_month_col else None))

        for quarter_number, months in quarter_months.items():
            amount_col = quarter_amount_cols[quarter_number]
            percent_col = quarter_percent_cols[quarter_number]
            month_amount_refs = [month_amount_cols[month] for month in months]
            prev_quarter_amount_col = quarter_amount_cols.get(quarter_number - 1)
            if quarter_number > last_available_quarter:
                for row_number in row_labels:
                    set_cell(amount_col, row_number, "")
                    set_cell(percent_col, row_number, "")
                continue
            for row_number in flow_rows:
                set_cell(amount_col, row_number, sum_formula([f"{col}{row_number}" for col in month_amount_refs]))
            for row_number in closing_rows:
                set_cell(amount_col, row_number, f"={month_amount_cols[months[-1]]}{row_number}")
            set_cell(amount_col, 44, f"=IFERROR({amount_col}35/{amount_col}40;0)")
            set_cell(amount_col, 45, f"=IFERROR({amount_col}44*4;0)")

            for row_number in sorted(percent_rows):
                previous_ref = f"{prev_quarter_amount_col}{row_number}" if prev_quarter_amount_col else None
                set_cell(percent_col, row_number, delta_formula(f"{amount_col}{row_number}", previous_ref))
            set_cell(percent_col, 44, delta_formula(f"{amount_col}44", f"{prev_quarter_amount_col}44" if prev_quarter_amount_col else None))
            set_cell(percent_col, 45, delta_formula(f"{amount_col}45", f"{prev_quarter_amount_col}45" if prev_quarter_amount_col else None))

        year_end_col = month_amount_cols[selected_last.month]
        for row_number in flow_rows:
            set_cell("B", row_number, sum_formula([f"{quarter_amount_cols[q]}{row_number}" for q in range(1, 5)]))
        for row_number in closing_rows:
            set_cell("B", row_number, f"={year_end_col}{row_number}")
        set_cell("B", 44, "=IFERROR(B35/B40;0)")
        set_cell("B", 45, "=IFERROR(B44;0)")

        await self._run_sync(
            self._svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range="'ОПиУ - P&L'!A1:AH45",
                valueInputOption="USER_ENTERED",
                body={"values": values},
            ).execute
        )

        dark_purple = _rgb(53, 28, 117)
        purple = _rgb(103, 78, 167)
        light_purple = _rgb(180, 167, 214)
        quarter_purple = _rgb(217, 210, 233)
        light_green = _rgb(217, 234, 211)
        dark_green = _rgb(147, 196, 125)
        white = _rgb(255, 255, 255)
        black = _rgb(0, 0, 0)
        light_gray = _rgb(217, 217, 217)
        no_border = {"style": "NONE"}

        requests: list[dict[str, Any]] = [
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {
                            "rowCount": max_rows,
                            "columnCount": max_cols,
                            "frozenRowCount": 2,
                            "frozenColumnCount": 2,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount,gridProperties.frozenRowCount,gridProperties.frozenColumnCount",
                }
            },
            {"unmergeCells": {"range": gr(0, max_rows, 0, max_cols)}},
            {
                "updateBorders": {
                    "range": gr(0, max_rows, 0, max_cols),
                    "top": no_border,
                    "bottom": no_border,
                    "left": no_border,
                    "right": no_border,
                    "innerHorizontal": no_border,
                    "innerVertical": no_border,
                }
            },
            {
                "repeatCell": {
                    "range": gr(0, max_rows, 0, max_cols),
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": white,
                            "textFormat": {"fontFamily": "Montserrat", "fontSize": 10, "foregroundColor": black},
                            "verticalAlignment": "MIDDLE",
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
                }
            },
        ]

        merge_ranges = [
            gr(0, 2, 0, 1),
            gr(0, 2, 1, 2),
        ] + [gr(0, 2, col, col + 2) for col in range(2, max_cols, 2)]
        for merge_range in merge_ranges:
            requests.append({"mergeCells": {"range": merge_range, "mergeType": "MERGE_ALL"}})

        column_widths = [32.5, 20.25] + [value for pair in ((12.63, 5.0) for _ in range(16)) for value in pair]
        for col_idx, width in enumerate(column_widths):
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": col_idx,
                            "endIndex": col_idx + 1,
                        },
                        "properties": {"pixelSize": width_to_px(width)},
                        "fields": "pixelSize",
                    }
                }
            )

        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 2},
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )

        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 21, "endIndex": 22},
                    "properties": {"pixelSize": 24},
                    "fields": "pixelSize",
                }
            }
        )

        header_title_fmt = {
            "backgroundColor": dark_purple,
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 12, "bold": True, "foregroundColor": white},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        header_year_fmt = {
            "backgroundColor": dark_purple,
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": white},
            "numberFormat": {"type": "NUMBER", "pattern": "0"},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
        }
        month_header_fmt = {
            "backgroundColor": purple,
            "textFormat": {"fontFamily": "Montserrat", "bold": True, "foregroundColor": white},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        section_label_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 11, "bold": True, "foregroundColor": black},
            "horizontalAlignment": "LEFT",
            "verticalAlignment": "MIDDLE",
        }
        regular_label_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "horizontalAlignment": "LEFT",
            "verticalAlignment": "MIDDLE",
        }
        wrap_label_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 11, "bold": True, "foregroundColor": black},
            "horizontalAlignment": "LEFT",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        amount_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "numberFormat": {"type": "NUMBER", "pattern": "#,#"},
            "horizontalAlignment": "RIGHT",
            "verticalAlignment": "MIDDLE",
        }
        detail_percent_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 9, "foregroundColor": light_gray},
            "numberFormat": {"type": "PERCENT", "pattern": "0%"},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        summary_percent_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 9, "foregroundColor": white},
            "numberFormat": {"type": "PERCENT", "pattern": "0%"},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        summary_rate_amount_fmt = {
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "numberFormat": {"type": "PERCENT", "pattern": "0.00%"},
            "horizontalAlignment": "RIGHT",
            "verticalAlignment": "MIDDLE",
        }

        requests.extend(
            [
                {
                    "repeatCell": {
                        "range": gr(0, 2, 0, 1),
                        "cell": {"userEnteredFormat": header_title_fmt},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(0, 2, 1, 2),
                        "cell": {"userEnteredFormat": header_year_fmt},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,numberFormat,horizontalAlignment,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(0, 2, 2, max_cols),
                        "cell": {"userEnteredFormat": month_header_fmt},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(2, max_rows, 0, 1),
                        "cell": {"userEnteredFormat": regular_label_fmt},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                },
            ]
        )

        amount_col_ranges = [(col, col + 1) for col in range(2, max_cols, 2)]
        percent_col_ranges = [(col, col + 1) for col in range(3, max_cols, 2)]
        for start_col, end_col in amount_col_ranges:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(2, 43, start_col, end_col),
                        "cell": {"userEnteredFormat": amount_fmt},
                        "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(43, 45, start_col, end_col),
                        "cell": {"userEnteredFormat": summary_rate_amount_fmt},
                        "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )
        for start_col, end_col in percent_col_ranges:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(2, 45, start_col, end_col),
                        "cell": {"userEnteredFormat": detail_percent_fmt},
                        "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                }
            )

        quarter_rows = [
            (3, 5), (7, 8), (10, 15), (18, 21),
            (24, 27), (29, 32), (34, 34), (36, 38), (41, 42),
        ]
        for start_row, end_row in quarter_rows:
            for quarter_start in (8, 16, 24, 32):
                requests.append(
                    {
                        "repeatCell": {
                            "range": gr(start_row - 1, end_row, quarter_start, quarter_start + 2),
                            "cell": {"userEnteredFormat": {"backgroundColor": quarter_purple}},
                            "fields": "userEnteredFormat.backgroundColor",
                        }
                    }
                )

        purple_rows = (3, 6, 9, 17, 23, 44)
        green_rows = (16, 22, 28, 33, 35)
        dark_green_rows = (40,)
        for row_num in purple_rows:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(row_num - 1, row_num, 0, max_cols),
                        "cell": {"userEnteredFormat": {"backgroundColor": light_purple}},
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            )
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(row_num - 1, row_num, 0, 1),
                        "cell": {"userEnteredFormat": section_label_fmt},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )
            for start_col, end_col in percent_col_ranges:
                requests.append(
                    {
                        "repeatCell": {
                            "range": gr(row_num - 1, row_num, start_col, end_col),
                            "cell": {"userEnteredFormat": summary_percent_fmt},
                            "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                        }
                    }
                )

        requests.append(
            {
                "repeatCell": {
                    "range": gr(44, 45, 0, max_cols),
                    "cell": {"userEnteredFormat": {"backgroundColor": light_purple}},
                    "fields": "userEnteredFormat.backgroundColor",
                }
            }
        )
        requests.append(
            {
                "repeatCell": {
                    "range": gr(44, 45, 0, 1),
                    "cell": {"userEnteredFormat": wrap_label_fmt},
                    "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                }
            }
        )
        for start_col, end_col in percent_col_ranges:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(44, 45, start_col, end_col),
                        "cell": {"userEnteredFormat": summary_percent_fmt},
                        "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                }
            )

        for row_num in green_rows:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(row_num - 1, row_num, 0, max_cols),
                        "cell": {"userEnteredFormat": {"backgroundColor": light_green}},
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            )
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(row_num - 1, row_num, 0, 1),
                        "cell": {"userEnteredFormat": section_label_fmt},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )
            for start_col, end_col in percent_col_ranges:
                requests.append(
                    {
                        "repeatCell": {
                            "range": gr(row_num - 1, row_num, start_col, end_col),
                            "cell": {"userEnteredFormat": summary_percent_fmt},
                            "fields": "userEnteredFormat(textFormat,numberFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                        }
                    }
                )

        for row_num in dark_green_rows:
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(row_num - 1, row_num, 0, max_cols),
                        "cell": {"userEnteredFormat": {"backgroundColor": dark_green}},
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            )

        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": requests},
            ).execute
        )

        row_group_ranges = [
            (3, 5),
            (6, 8),
            (9, 15),
            (17, 21),
            (23, 27),
            (28, 32),
            (40, 42),
        ]

        try:
            meta = await self._run_sync(
                self._svc.spreadsheets().get(
                    spreadsheetId=sid,
                    fields="sheets(properties.sheetId,rowGroups,columnGroups)",
                ).execute
            )
            delete_group_requests: list[dict[str, Any]] = []
            for sheet in meta.get("sheets", []):
                if sheet.get("properties", {}).get("sheetId") != sheet_id:
                    continue
                for group_key, dimension in (("rowGroups", "ROWS"), ("columnGroups", "COLUMNS")):
                    for grp in sheet.get(group_key, []):
                        rng = grp.get("range", {})
                        delete_group_requests.append(
                            {
                                "deleteDimensionGroup": {
                                    "range": {
                                        "sheetId": sheet_id,
                                        "dimension": dimension,
                                        "startIndex": rng["startIndex"],
                                        "endIndex": rng["endIndex"],
                                    }
                                }
                            }
                        )
            if delete_group_requests:
                await self._run_sync(
                    self._svc.spreadsheets().batchUpdate(
                        spreadsheetId=sid,
                        body={"requests": delete_group_requests},
                    ).execute
                )
        except Exception as exc:
            logger.warning(f"ОПиУ: grouping cleanup skipped: {exc}")

        group_requests: list[dict[str, Any]] = [
            {
                "addDimensionGroup": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "startIndex": 1,
                        "endIndex": 2,
                    }
                }
            }
        ]
        for start_row, end_row in row_group_ranges:
            group_requests.append(
                {
                    "addDimensionGroup": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_row,
                            "endIndex": end_row,
                        }
                    }
                }
            )

        try:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": group_requests},
                ).execute
            )
        except Exception as exc:
            logger.warning(f"ОПиУ: grouping refresh skipped: {exc}")

        logger.info("ОПиУ: prototype layout written")


    # =========================================================================

    # Sheet #10 — Юнит-экономика

    # =========================================================================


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

    async def _get_operations_currency_rates(self) -> list[list[Any]]:
        fallback_rates = [row[:] for row in OPERATIONS_CURRENCY_RATES]
        currency_rates: dict[str, float] = {
            str(code): float(rate)
            for code, rate in fallback_rates
        }

        try:
            timeout = aiohttp.ClientTimeout(total=20)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get("https://www.cbr.ru/scripts/XML_daily.asp") as resp:
                    resp.raise_for_status()
                    xml_text = await resp.text()

            root = ET.fromstring(xml_text)
            for valute in root.findall("Valute"):
                char_code = str(valute.findtext("CharCode") or "").strip().upper()
                if char_code not in currency_rates or char_code == "RUB":
                    continue

                nominal_raw = str(valute.findtext("Nominal") or "1").strip().replace(",", ".")
                value_raw = str(valute.findtext("Value") or "").strip().replace(",", ".")
                nominal = float(nominal_raw or "1")
                value = float(value_raw)
                if nominal > 0 and value > 0:
                    currency_rates[char_code] = round(value / nominal, 6)
        except Exception as exc:
            logger.warning(f"Операции: failed to fetch live currency rates, using fallback values: {exc}")

        return [[code, currency_rates[code]] for code in OPERATIONS_CURRENCY_CODES]

    async def _refresh_operations_currency_rates(self, sid: str) -> None:
        title = "Операции"
        currency_rates = await self._get_operations_currency_rates()
        await self._run_sync(
            self._svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=f"'{title}'!V2:W{1 + len(currency_rates)}",
                valueInputOption="USER_ENTERED",
                body={"values": currency_rates},
            ).execute
        )
        logger.info("Операции: currency rates refreshed")

    @staticmethod
    def _build_dds_template_rows(
        selected_year: int,
        account_labels: list[str],
        wb_receipts_by_month: dict[int, float] | None = None,
    ) -> list[list[Any]]:
        today = msk_today()
        if selected_year < today.year:
            last_available_month = 12
        elif selected_year > today.year:
            last_available_month = 0
        else:
            last_available_month = today.month
        last_available_quarter = ((last_available_month - 1) // 3 + 1) if last_available_month > 0 else 0
        month_headers = [
            "январь",
            "февраль",
            "март",
            "1 квартал",
            "апрель",
            "май",
            "июнь",
            "2 квартал",
            "июль",
            "август",
            "сентябрь",
            "3 квартал",
            "октябрь",
            "ноябрь",
            "декабрь",
            "4 квартал",
        ]

        operation_payment_labels = [
            "Оплата поставщикам за товар",
            "Транспортные расходы",
            "Таможенные расходы",
            "Прочие расходы себест. товаров",
            "ЗП производства",
            "ЗП отделения квалификации",
            "Логистика до склада в РФ",
            "Логистика до маркетплейсов",
            "Оплата сервисов для производства",
            "Упаковка товара",
            "Услуги фулфилмента",
            "Прочие производственные расходы",
            "ЗП адм. отделения",
            "ЗП отделения персонала и коммуникаций",
            "ЗП фин. отделения",
            "Товарные знаки",
            "Документы качества товара",
            "Аренда офиса",
            "Аренда склада",
            "Коммунальные платежи",
            "Комиссии платежных систем",
            "Расчетно кассовое обслуживание",
            "Бухгалтерские услуги",
            "Связь",
            "Приобретение оргтехники",
            "Поиск персонала",
            "Командировки",
            "Обучение",
            "Офисные расходы",
            "Корпоративные расходы",
            "Ремонт и обслуживание ОС",
            "Оплата сервисов для адм. нужд",
            "Услуги IT",
            "Прочие расходы на адм. нужды",
            "ЗП отделения маркетинга",
            "ЗП отдела продаж",
            "Оплата сервисов для маркетинга",
            "Реклама в интернете",
            "Услуги по созданию контента",
            "Оплата хостинга и домена",
            "Прочие на маркетинг и рекламу",
            "Сервисы для самовыкупов",
            "Оплата самовыкупов товара",
            "Логистика по самовыкупам",
            "Налог на прибыль",
            "Налоги с ФОТ",
            "Прочие налоги",
            "Выплата процентов по кредитам",
            "Пополнение рекламных кабинетов",
            "Лизинг",
        ]
        account_labels = [label for label in account_labels if str(label or "").strip()]
        if not account_labels:
            account_labels = [""]
        operation_type_by_label = {
            "Выручка от продаж WB": "(+) Поступление от Wildberries",
            "Прочие доходы": "(+) Прочие поступления",
            "Оплата поставщикам за товар": "(-) Оплата поставщикам за товар",
            "Транспортные расходы": "(-) Транспортные расходы",
            "Таможенные расходы": "(-) Таможенные расходы",
            "Прочие расходы себест. товаров": "(-) Прочие расходы себест. товаров",
            "ЗП производства": "(-) ЗП производства",
            "ЗП отделения квалификации": "(-) ЗП отделения квалификации",
            "Логистика до склада в РФ": "(-) Логистика до склада в РФ",
            "Логистика до маркетплейсов": "(-) Логистика до маркетплейсов",
            "Оплата сервисов для производства": "(-) Оплата сервисов для производства",
            "Упаковка товара": "(-) Упаковка товара",
            "Услуги фулфилмента": "(-) Услуги фулфилмента",
            "Прочие производственные расходы": "(-) Прочие производственные расходы",
            "ЗП адм. отделения": "(-) ЗП адм. отделения",
            "ЗП отделения персонала и коммуникаций": "(-) ЗП отделения персонала и коммуникаций",
            "ЗП фин. отделения": "(-) ЗП фин. отделения",
            "Товарные знаки": "(-) Товарные знаки",
            "Документы качества товара": "(-) Документы качества товара",
            "Аренда офиса": "(-) Аренда офиса",
            "Аренда склада": "(-) Аренда склада",
            "Коммунальные платежи": "(-) Коммунальные платежи",
            "Комиссии платежных систем": "(-) Комиссии платежных систем",
            "Расчетно кассовое обслуживание": "(-) Расчетно кассовое обслуживание",
            "Бухгалтерские услуги": "(-) Бухгалтерские услуги",
            "Связь": "(-) Связь",
            "Приобретение оргтехники": "(-) Приобретение оргтехники",
            "Поиск персонала": "(-) Поиск персонала",
            "Командировки": "(-) Командировки",
            "Обучение": "(-) Обучение",
            "Офисные расходы": "(-) Офисные расходы",
            "Корпоративные расходы": "(-) Корпоративные расходы",
            "Ремонт и обслуживание ОС": "(-) Ремонт и обслуживание ОС",
            "Оплата сервисов для адм. нужд": "(-) Оплата сервисов для адм. нужд",
            "Услуги IT": "(-) Услуги IT",
            "Прочие расходы на адм. нужды": "(-) Прочие расходы на адм. нужды",
            "ЗП отделения маркетинга": "(-) ЗП отделения маркетинга",
            "ЗП отдела продаж": "(-) ЗП отдела продаж",
            "Оплата сервисов для маркетинга": "(-) Оплата сервисов для маркетинга",
            "Реклама в интернете": "(-) Реклама в интернете",
            "Услуги по созданию контента": "(-) Услуги по созданию контента",
            "Оплата хостинга и домена": "(-) Оплата хостинга и домена",
            "Прочие на маркетинг и рекламу": "(-) Прочие на маркетинг и рекламу",
            "Сервисы для самовыкупов": "(-) Сервисы для самовыкупов",
            "Оплата самовыкупов товара": "(-) Оплата самовыкупов товара",
            "Логистика по самовыкупам": "(-) Логистика по самовыкупам",
            "Налог на прибыль": "(-) Налог на прибыль",
            "Налоги с ФОТ": "(-) Налоги с ФОТ",
            "Прочие налоги": "(-) Прочие налоги",
            "Выплата процентов по кредитам": "(-) Выплата процентов по кредитам",
            "Пополнение рекламных кабинетов": "(-) Пополнение рекламных кабинетов",
            "Лизинг": "(-) Лизинг",
            "Продажа ОС": "(+) Продажа ОС",
            "Займ денег - нам вернули": "(+) Займ денег - нам вернули",
            "Покупка ОС": "(-) Покупка ОС",
            "Займ денег - мы дали": "(-) Займ денег - мы дали",
            "Вклад средств собственников": "(+) Вклад средств собственников",
            "Получение кредита": "(+) Получение кредита",
            "Выплата дивидендов": "(-) Выплата дивидендов",
            "Выплата тела кредита": "(-) Выплата тела кредита",
        }
        month_col_letters = {
            1: "C",
            2: "D",
            3: "E",
            4: "G",
            5: "H",
            6: "I",
            7: "K",
            8: "L",
            9: "M",
            10: "O",
            11: "P",
            12: "Q",
        }

        def dds_operation_month_formula(operation_type: str, month_number: int) -> str:
            first_day = f"DATE($B$1;{month_number};1)"
            next_month = f"EOMONTH({first_day};0)+1"
            center_currency_rate = (
                "IFERROR(VLOOKUP("
                "IFERROR(VLOOKUP('Операции'!$C$2:$C;'Операции'!$L$2:$M$5000;2;FALSE);\"RUB\");"
                "'Операции'!$V$2:$W$5;2;FALSE);1)"
            )
            report_currency_rate = (
                "IFERROR(VLOOKUP('Операции'!$T$2;'Операции'!$V$2:$W$5;2;FALSE);1)"
            )
            return (
                "=IFERROR(SUMPRODUCT("
                f"N('Операции'!$B$2:$B>={first_day});"
                f"N('Операции'!$B$2:$B<{next_month});"
                "N('Операции'!$I$2:$I<>TRUE);"
                f"N('Операции'!$E$2:$E=\"{operation_type}\");"
                "'Операции'!$D$2:$D;"
                f"{center_currency_rate}"
                "/"
                f"{report_currency_rate}"
                ");0)"
            )

        def dds_center_month_balance_formula(row_number: int, month_number: int) -> str:
            month_end_anchor = f"EOMONTH(DATE($B$1;{month_number};1);0)+1"
            center_ref = f"$A{row_number}"
            anchor_date_ref = f'IFERROR(VLOOKUP({center_ref};\'Операции\'!$L$2:$P$5000;3;FALSE);"")'
            anchor_balance_ref = f'IFERROR(VLOOKUP({center_ref};\'Операции\'!$L$2:$P$5000;5;FALSE);"")'
            center_currency_rate = (
                "IFERROR(VLOOKUP("
                "IFERROR(VLOOKUP('Операции'!$C$2:$C;'Операции'!$L$2:$M$5000;2;FALSE);\"RUB\");"
                "'Операции'!$V$2:$W$5;2;FALSE);1)"
            )
            report_currency_rate = (
                "IFERROR(VLOOKUP('Операции'!$T$2;'Операции'!$V$2:$W$5;2;FALSE);1)"
            )
            return (
                f'=IF(OR({center_ref}="";{anchor_date_ref}="";{anchor_balance_ref}="");"";'
                f'IF({month_end_anchor}>={anchor_date_ref};'
                f'{anchor_balance_ref}+IFERROR(SUMPRODUCT('
                f"N('Операции'!$B$2:$B>={anchor_date_ref});"
                f"N('Операции'!$B$2:$B<{month_end_anchor});"
                "N('Операции'!$I$2:$I<>TRUE);"
                f"N('Операции'!$C$2:$C={center_ref});"
                "'Операции'!$D$2:$D;"
                f"{center_currency_rate}"
                "/"
                f"{report_currency_rate};"
                "IF(LEFT('Операции'!$E$2:$E;3)=\"(+)\";1;-1)"
                ");0);"
                f'{anchor_balance_ref}-IFERROR(SUMPRODUCT('
                f"N('Операции'!$B$2:$B>={month_end_anchor});"
                f"N('Операции'!$B$2:$B<{anchor_date_ref});"
                "N('Операции'!$I$2:$I<>TRUE);"
                f"N('Операции'!$C$2:$C={center_ref});"
                "'Операции'!$D$2:$D;"
                f"{center_currency_rate}"
                "/"
                f"{report_currency_rate};"
                "IF(LEFT('Операции'!$E$2:$E;3)=\"(+)\";1;-1)"
                ");0)))"
            )

        def detail_operation_row(label: str, row_number: int) -> list[Any]:
            row = ["" for _ in range(18)]
            row[0] = label
            row[1] = f"=SUM(C{row_number}:E{row_number};G{row_number}:I{row_number};K{row_number}:M{row_number};O{row_number}:Q{row_number})"
            if label == "Выручка от продаж WB" and wb_receipts_by_month:
                for month_number, letter in month_col_letters.items():
                    row[ord(letter) - ord("A")] = wb_receipts_by_month.get(month_number, 0.0) if month_number <= last_available_month else ""
            else:
                for month_number, letter in month_col_letters.items():
                    row[ord(letter) - ord("A")] = (
                        dds_operation_month_formula(operation_type_by_label[label], month_number)
                        if month_number <= last_available_month else
                        ""
                    )
            quarter_map = {
                "F": f"=SUM(C{row_number}:E{row_number})",
                "J": f"=SUM(G{row_number}:I{row_number})",
                "N": f"=SUM(K{row_number}:M{row_number})",
                "R": f"=SUM(O{row_number}:Q{row_number})",
            }
            col_index = {"F": 5, "J": 9, "N": 13, "R": 17}
            for letter in ("F", "J", "N", "R"):
                quarter_number = {"F": 1, "J": 2, "N": 3, "R": 4}[letter]
                row[col_index[letter]] = quarter_map[letter] if quarter_number <= last_available_quarter else ""
            return row

        def subtotal_row(label: str, row_number: int, detail_start_row: int, detail_end_row: int) -> list[Any]:
            row = ["" for _ in range(18)]
            row[0] = label
            row[1] = f"=SUM(C{row_number}:E{row_number};G{row_number}:I{row_number};K{row_number}:M{row_number};O{row_number}:Q{row_number})"
            for month_number, letter in month_col_letters.items():
                col_idx = ord(letter) - ord("A")
                row[col_idx] = f"=SUM({letter}{detail_start_row}:{letter}{detail_end_row})" if month_number <= last_available_month else ""
            row[5] = f"=SUM(C{row_number}:E{row_number})" if last_available_quarter >= 1 else ""
            row[9] = f"=SUM(G{row_number}:I{row_number})" if last_available_quarter >= 2 else ""
            row[13] = f"=SUM(K{row_number}:M{row_number})" if last_available_quarter >= 3 else ""
            row[17] = f"=SUM(O{row_number}:Q{row_number})" if last_available_quarter >= 4 else ""
            return row

        def formula_row(label: str, row_number: int, formulas_by_col: dict[str, str], annual: str = "") -> list[Any]:
            row = ["" for _ in range(18)]
            row[0] = label
            row[1] = annual
            col_index = {chr(ord("A") + idx): idx for idx in range(18)}
            for letter, formula in formulas_by_col.items():
                month_number_by_letter = {
                    "C": 1, "D": 2, "E": 3,
                    "G": 4, "H": 5, "I": 6,
                    "K": 7, "L": 8, "M": 9,
                    "O": 10, "P": 11, "Q": 12,
                }
                quarter_number_by_letter = {"F": 1, "J": 2, "N": 3, "R": 4}
                if letter in month_number_by_letter and month_number_by_letter[letter] > last_available_month:
                    continue
                if letter in quarter_number_by_letter and quarter_number_by_letter[letter] > last_available_quarter:
                    continue
                row[col_index[letter]] = formula
            return row

        rows: list[list[Any]] = []
        rows.append(["ДДС", float(selected_year)] + month_headers)
        rows.append(["" for _ in range(18)])
        rows.append(["Операционная деятельность"] + ["" for _ in range(17)])
        rows.append(subtotal_row("Поступления", 4, 5, 6))
        rows.append(detail_operation_row("Выручка от продаж WB", 5))
        rows.append(detail_operation_row("Прочие доходы", 6))
        rows.append(subtotal_row("Платежи", 7, 8, 57))
        rows.extend([detail_operation_row(label, row_number) for row_number, label in enumerate(operation_payment_labels, start=8)])
        rows.append(
            formula_row(
                "Денежный поток от ОД",
                58,
                {
                    "C": "=C4-C7",
                    "D": "=D4-D7",
                    "E": "=E4-E7",
                    "F": "=F4-F7",
                    "G": "=G4-G7",
                    "H": "=H4-H7",
                    "I": "=I4-I7",
                    "J": "=J4-J7",
                    "K": "=K4-K7",
                    "L": "=L4-L7",
                    "M": "=M4-M7",
                    "N": "=N4-N7",
                    "O": "=O4-O7",
                    "P": "=P4-P7",
                    "Q": "=Q4-Q7",
                    "R": "=R4-R7",
                },
                annual="=SUM(C58:E58;G58:I58;K58:M58;O58:Q58)",
            )
        )
        rows.append(["" for _ in range(18)])
        rows.append(["Инвестиционная деятельность"] + ["" for _ in range(17)])
        rows.append(subtotal_row("Поступления", 61, 62, 63))
        rows.append(detail_operation_row("Продажа ОС", 62))
        rows.append(detail_operation_row("Займ денег - нам вернули", 63))
        rows.append(subtotal_row("Платежи", 64, 65, 66))
        rows.append(detail_operation_row("Покупка ОС", 65))
        rows.append(detail_operation_row("Займ денег - мы дали", 66))
        rows.append(
            formula_row(
                "Денежный поток от ИД",
                67,
                {
                    "C": "=C61-C64",
                    "D": "=D61-D64",
                    "E": "=E61-E64",
                    "F": "=F61-F64",
                    "G": "=G61-G64",
                    "H": "=H61-H64",
                    "I": "=I61-I64",
                    "J": "=J61-J64",
                    "K": "=K61-K64",
                    "L": "=L61-L64",
                    "M": "=M61-M64",
                    "N": "=N61-N64",
                    "O": "=O61-O64",
                    "P": "=P61-P64",
                    "Q": "=Q61-Q64",
                    "R": "=R61-R64",
                },
                annual="=SUM(C67:E67;G67:I67;K67:M67;O67:Q67)",
            )
        )
        rows.append(["" for _ in range(18)])
        rows.append(["Финансовая деятельность"] + ["" for _ in range(17)])
        rows.append(subtotal_row("Поступления", 70, 71, 72))
        rows.append(detail_operation_row("Вклад средств собственников", 71))
        rows.append(detail_operation_row("Получение кредита", 72))
        rows.append(subtotal_row("Платежи", 73, 74, 76))
        rows.append(detail_operation_row("Выплата дивидендов", 74))
        rows.append(detail_operation_row("Выплата тела кредита", 75))
        rows.append(detail_operation_row("Выплата процентов по кредитам", 76))
        rows.append(
            formula_row(
                "Денежный поток от ФД",
                77,
                {
                    "C": "=C70-C73",
                    "D": "=D70-D73",
                    "E": "=E70-E73",
                    "F": "=F70-F73",
                    "G": "=G70-G73",
                    "H": "=H70-H73",
                    "I": "=I70-I73",
                    "J": "=J70-J73",
                    "K": "=K70-K73",
                    "L": "=L70-L73",
                    "M": "=M70-M73",
                    "N": "=N70-N73",
                    "O": "=O70-O73",
                    "P": "=P70-P73",
                    "Q": "=Q70-Q73",
                    "R": "=R70-R73",
                },
                annual="=СУММ(C77:E77;G77:I77;K77:M77;O77:Q77)",
            )
        )
        rows.append(["" for _ in range(18)])
        rows.append(
            formula_row(
                "Чистый денежный поток",
                79,
                {
                    "C": "=C58+C67+C77",
                    "D": "=D58+D67+D77",
                    "E": "=E58+E67+E77",
                    "F": "=F58+F67+F77",
                    "G": "=G58+G67+G77",
                    "H": "=H58+H67+H77",
                    "I": "=I58+I67+I77",
                    "J": "=J58+J67+J77",
                    "K": "=K58+K67+K77",
                    "L": "=L58+L67+L77",
                    "M": "=M58+M67+M77",
                    "N": "=N58+N67+N77",
                    "O": "=O58+O67+O77",
                    "P": "=P58+P67+P77",
                    "Q": "=Q58+Q67+Q77",
                    "R": "=R58+R67+R77",
                },
                annual="=СУММ(C79:E79;G79:I79;K79:M79;O79:Q79)",
            )
        )
        rows.append(["" for _ in range(18)])
        rows.append(
            formula_row(
                "Накопленная прибыль",
                81,
                {
                    "C": "=C79",
                    "D": "=D79+C81",
                    "E": "=E79+D81",
                    "F": "=E81",
                    "G": "=G79+F81",
                    "H": "=H79+G81",
                    "I": "=I79+H81",
                    "J": "=I81",
                    "K": "=K79+J81",
                    "L": "=L79+K81",
                    "M": "=M79+L81",
                    "N": "=M81",
                    "O": "=O79+N81",
                    "P": "=P79+O81",
                    "Q": "=Q79+P81",
                    "R": "=Q81",
                },
                annual="=СУММ(C81:E81;G81:I81;K81:M81;O81:Q81)",
            )
        )
        rows.append(["" for _ in range(18)])
        account_start_row = 84
        account_end_row = account_start_row + len(account_labels) - 1

        rows.append(
            formula_row(
                "Счета",
                83,
                {
                    "C": f"=СУММ(C{account_start_row}:C{account_end_row})",
                    "D": f"=СУММ(D{account_start_row}:D{account_end_row})",
                    "E": f"=СУММ(E{account_start_row}:E{account_end_row})",
                    "F": "=E83",
                    "G": f"=СУММ(G{account_start_row}:G{account_end_row})",
                    "H": f"=СУММ(H{account_start_row}:H{account_end_row})",
                    "I": f"=СУММ(I{account_start_row}:I{account_end_row})",
                    "J": "=I83",
                    "K": f"=СУММ(K{account_start_row}:K{account_end_row})",
                    "L": f"=СУММ(L{account_start_row}:L{account_end_row})",
                    "M": f"=СУММ(M{account_start_row}:M{account_end_row})",
                    "N": "=M83",
                    "O": f"=СУММ(O{account_start_row}:O{account_end_row})",
                    "P": f"=СУММ(P{account_start_row}:P{account_end_row})",
                    "Q": f"=СУММ(Q{account_start_row}:Q{account_end_row})",
                    "R": "=Q83",
                },
                annual=f"={'Q' if last_available_month == 12 else month_col_letters.get(last_available_month, 'C')}83" if last_available_month > 0 else "",
            )
        )
        for row_number, label in enumerate(account_labels, start=account_start_row):
            row = ["" for _ in range(18)]
            row[0] = label
            row[1] = f"={'Q' if last_available_month == 12 else month_col_letters.get(last_available_month, 'C')}{row_number}" if last_available_month > 0 else ""
            for month_number, letter in month_col_letters.items():
                row[ord(letter) - ord("A")] = dds_center_month_balance_formula(row_number, month_number) if month_number <= last_available_month else ""
            row[5] = f"=E{row_number}" if last_available_quarter >= 1 else ""
            row[9] = f"=I{row_number}" if last_available_quarter >= 2 else ""
            row[13] = f"=M{row_number}" if last_available_quarter >= 3 else ""
            row[17] = f"=Q{row_number}" if last_available_quarter >= 4 else ""
            rows.append(row)
        return rows

    async def _get_operations_centers(self, sid: str) -> list[str]:
        values = await self._run_sync(
            self._svc.spreadsheets().values().batchGet(
                spreadsheetId=sid,
                ranges=["'Операции'!L2:L5000", "'Операции'!C2:C5000"],
                valueRenderOption="FORMATTED_VALUE",
            ).execute
        )
        seen: set[str] = set()
        centers: list[str] = []
        for value_range in values.get("valueRanges", []):
            for row in value_range.get("values", []):
                label = str(row[0] if row else "").strip()
                if not label or label in seen:
                    continue
                seen.add(label)
                centers.append(label)
        return centers

    async def _collect_dds_wb_receipts_by_month(self, selected_year: int) -> dict[int, float]:
        date_from = date(selected_year, 1, 1)
        date_to = min(msk_today(), date(selected_year, 12, 31))
        reports = await self._fetch_finance_weekly_reports(date_from, date_to)
        result: dict[int, float] = {}
        for item in reports:
            if int(self._pnl_to_float(item.get("reportType"))) not in (0, 1):
                continue
            cash_date = self._pnl_parse_date(item.get("createDate")) or self._pnl_parse_date(item.get("dateTo"))
            if cash_date is None or cash_date.year != selected_year:
                continue
            result[cash_date.month] = result.get(cash_date.month, 0.0) + self._pnl_to_float(item.get("bankPaymentSum"))
        if result:
            return result

        finance_rows = await self._fetch_pnl_finance_rows(date_from, date_to)
        for item in finance_rows:
            if int(self._pnl_to_float(item.get("reportType"))) not in (0, 1):
                continue
            cash_date = self._pnl_parse_date(item.get("rrDate"))
            if cash_date is None or cash_date.year != selected_year:
                continue
            result[cash_date.month] = result.get(cash_date.month, 0.0) + self._pnl_to_float(
                item.get("bankPaymentSum") or item.get("forPay")
            )
        return result

    async def _create_dds_sheet(self, sid: str, sheet_id: int) -> None:
        title = "ДДС"
        account_labels = await self._get_operations_centers(sid)
        max_rows = max(84, 83 + max(len(account_labels), 1))
        max_cols = 18
        selected_year = msk_today().year
        wb_receipts_by_month = await self._collect_dds_wb_receipts_by_month(selected_year)
        template_rows = self._build_dds_template_rows(selected_year, account_labels, wb_receipts_by_month)

        await self._run_sync(
            self._svc.spreadsheets().values().update(
                spreadsheetId=sid,
                range=f"'{title}'!A1:R{max_rows}",
                valueInputOption="USER_ENTERED",
                body={"values": template_rows},
            ).execute
        )

        def gr(r1: int, r2: int, c1: int, c2: int) -> dict[str, int]:
            return {
                "sheetId": sheet_id,
                "startRowIndex": r1,
                "endRowIndex": r2,
                "startColumnIndex": c1,
                "endColumnIndex": c2,
            }

        def width_to_px(width: float) -> int:
            return int(round(width * 7 + 5))

        dark_purple = _rgb(53, 28, 117)
        purple = _rgb(103, 78, 167)
        light_purple = _rgb(180, 167, 214)
        quarter_purple = _rgb(217, 210, 233)
        white = _rgb(255, 255, 255)
        black = _rgb(0, 0, 0)

        no_border = {"style": "NONE"}
        requests: list[dict[str, Any]] = [
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sheet_id,
                        "gridProperties": {
                            "rowCount": max_rows,
                            "columnCount": max_cols,
                            "frozenRowCount": 2,
                            "frozenColumnCount": 2,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount,gridProperties.frozenRowCount,gridProperties.frozenColumnCount",
                }
            },
            {"unmergeCells": {"range": gr(0, max_rows, 0, max_cols)}},
            {
                "updateBorders": {
                    "range": gr(0, max_rows, 0, max_cols),
                    "top": no_border,
                    "bottom": no_border,
                    "left": no_border,
                    "right": no_border,
                    "innerHorizontal": no_border,
                    "innerVertical": no_border,
                }
            },
        ]

        for col in range(max_cols):
            requests.append(
                {
                    "mergeCells": {
                        "range": gr(0, 2, col, col + 1),
                        "mergeType": "MERGE_ALL",
                    }
                }
            )

        column_widths = [33.25, 16.0] + [12.63] * 16
        for col_idx, width in enumerate(column_widths):
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "COLUMNS",
                            "startIndex": col_idx,
                            "endIndex": col_idx + 1,
                        },
                        "properties": {"pixelSize": width_to_px(width)},
                        "fields": "pixelSize",
                    }
                }
            )

        header_left = {
            "backgroundColor": dark_purple,
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 12, "foregroundColor": white},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        header_right = {
            "backgroundColor": purple,
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": white, "bold": True},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
            "wrapStrategy": "WRAP",
        }
        section_format = {
            "backgroundColor": light_purple,
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 11, "bold": True, "foregroundColor": black},
            "horizontalAlignment": "CENTER",
            "verticalAlignment": "MIDDLE",
        }
        quarter_format = {
            "backgroundColor": quarter_purple,
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "horizontalAlignment": "RIGHT",
            "verticalAlignment": "BOTTOM",
        }
        data_label_format = {
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "horizontalAlignment": "LEFT",
            "verticalAlignment": "MIDDLE",
        }
        detail_label_format = {
            "textFormat": {"fontFamily": "Montserrat", "fontSize": 9, "foregroundColor": black},
            "horizontalAlignment": "LEFT",
            "verticalAlignment": "MIDDLE",
        }
        number_format = {
            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
            "horizontalAlignment": "RIGHT",
            "verticalAlignment": "BOTTOM",
        }

        requests.extend(
            [
                {
                    "repeatCell": {
                        "range": gr(0, 2, 0, 2),
                        "cell": {"userEnteredFormat": header_left},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(0, 2, 2, 18),
                        "cell": {"userEnteredFormat": header_right},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment,wrapStrategy)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(2, max_rows, 1, 18),
                        "cell": {"userEnteredFormat": number_format},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(2, max_rows, 0, 1),
                        "cell": {"userEnteredFormat": data_label_format},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                },
            ]
        )

        for section_row in (2, 59, 68):
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(section_row, section_row + 1, 0, 18),
                        "cell": {"userEnteredFormat": section_format},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )

        for quarter_col in (5, 9, 13, 17):
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(3, max_rows, quarter_col, quarter_col + 1),
                        "cell": {"userEnteredFormat": quarter_format},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )

        for summary_row in (57, 66, 76, 78, 80, 82):
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(summary_row, summary_row + 1, 0, 18),
                        "cell": {"userEnteredFormat": {
                            "backgroundColor": quarter_purple,
                            "textFormat": {"fontFamily": "Montserrat", "foregroundColor": black},
                            "horizontalAlignment": "RIGHT",
                            "verticalAlignment": "BOTTOM",
                        }},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(summary_row, summary_row + 1, 0, 1),
                        "cell": {"userEnteredFormat": {
                            "backgroundColor": quarter_purple,
                            "textFormat": {"fontFamily": "Montserrat", "bold": True, "foregroundColor": black},
                            "horizontalAlignment": "LEFT",
                            "verticalAlignment": "MIDDLE",
                        }},
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )

        account_group_end = max_rows
        for detail_start, detail_end in (
            (4, 6),
            (7, 57),
            (61, 63),
            (64, 66),
            (70, 72),
            (73, 76),
            (83, account_group_end),
        ):
            requests.append(
                {
                    "repeatCell": {
                        "range": gr(detail_start, detail_end, 0, 1),
                        "cell": {"userEnteredFormat": detail_label_format},
                        "fields": "userEnteredFormat(textFormat,horizontalAlignment,verticalAlignment)",
                    }
                }
            )

        requests.extend(
            [
                {
                    "repeatCell": {
                        "range": gr(0, 1, 1, 2),
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0"}}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                },
                {
                    "repeatCell": {
                        "range": gr(2, max_rows, 1, 18),
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "#,#"}}},
                        "fields": "userEnteredFormat.numberFormat",
                    }
                },
            ]
        )

        hidden_row_ranges = (
            (4, 6),
            (7, 57),
            (61, 63),
            (64, 66),
            (70, 72),
            (73, 76),
            (83, account_group_end),
        )
        for start_index, end_index in hidden_row_ranges:
            requests.append(
                {
                    "updateDimensionProperties": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_index,
                            "endIndex": end_index,
                        },
                        "properties": {"hiddenByUser": True},
                        "fields": "hiddenByUser",
                    }
                }
            )

        await self._run_sync(
            self._svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": requests},
            ).execute
        )

        try:
            meta = await self._run_sync(
                self._svc.spreadsheets().get(
                    spreadsheetId=sid,
                    fields="sheets(properties.sheetId,rowGroups)",
                ).execute
            )
            delete_group_requests: list[dict[str, Any]] = []
            for sheet in meta.get("sheets", []):
                if sheet.get("properties", {}).get("sheetId") != sheet_id:
                    continue
                for grp in sheet.get("rowGroups", []):
                    rng = grp.get("range", {})
                    delete_group_requests.append(
                        {
                            "deleteDimensionGroup": {
                                "range": {
                                    "sheetId": sheet_id,
                                    "dimension": "ROWS",
                                    "startIndex": rng["startIndex"],
                                    "endIndex": rng["endIndex"],
                                }
                            }
                        }
                    )
            if delete_group_requests:
                await self._run_sync(
                    self._svc.spreadsheets().batchUpdate(
                        spreadsheetId=sid,
                        body={"requests": delete_group_requests},
                    ).execute
                )
        except Exception as exc:
            logger.warning(f"ДДС: row grouping cleanup skipped: {exc}")

        group_requests: list[dict[str, Any]] = []
        for start_index, end_index in hidden_row_ranges:
            group_requests.append(
                {
                    "addDimensionGroup": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": start_index,
                            "endIndex": end_index,
                        }
                    }
                }
            )

        try:
            await self._run_sync(
                self._svc.spreadsheets().batchUpdate(
                    spreadsheetId=sid,
                    body={"requests": group_requests},
                ).execute
            )
        except Exception as exc:
            logger.warning(f"ДДС: row grouping refresh skipped: {exc}")

        logger.success("ДДС: constructor ready")

    async def _load_dds_rows_from_db(self, sid: str) -> list[list[Any]]:
        items = await ManualInputsDbService().get_values(
            spreadsheet_id=sid,
            entity_type=DDS_MANUAL_ENTITY,
            entity_key=DDS_MANUAL_ENTITY_KEY,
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
            if not isinstance(value, list):
                continue

            row_values = ["" for _ in range(18)]
            for idx, cell_value in enumerate(value[:18]):
                row_values[idx] = "" if cell_value is None else cell_value
            rows_by_number[row_number] = row_values

        if not rows_by_number:
            return []

        last_row = max(rows_by_number)
        restored: list[list[Any]] = []
        for row_number in range(1, last_row + 1):
            restored.append(rows_by_number.get(row_number, ["" for _ in range(18)]))
        return restored

    # NOTE: _load_operations_rows_from_db and _operations_manual_cell_value
    # were removed together with _create_operations_sheet — restoring rows
    # from the DB into the sheet on every rebuild conflicts with the new
    # rule that the sheet itself is the source of truth (the DB is just a
    # mirror updated by Apps Script onEdit). If a recovery is ever needed,
    # the data is still in ManualInputValue (entity_type='operations_sheet')
    # and can be exported with a one-off script.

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


    # =========================================================================

    # Sheet #11 — Тепловая карта заказов

    # =========================================================================


    async def _create_heatmap_sheet(self, sid: str, sheet_id: int) -> None:

        """

        Order heatmap: day-of-week × hour-of-day.

        TODO: fill from orders data grouped by weekday/hour.

        """

        # TODO: Implement later. We will do one sheet at a time.

        hours   = [str(h) for h in range(24)]

        weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


        header_row  = ["День / Час"] + hours

        data_rows   = [[day] + [0] * 24 for day in weekdays]


        await self._run_sync(

            self._svc.spreadsheets().values().update(

                spreadsheetId=sid,

                range="'Тепловая карта заказов'!A1",

                valueInputOption="USER_ENTERED",

                body={"values": [header_row] + data_rows},

            ).execute

        )


        n_cols = 25  # 1 label + 24 hours

        n_rows = 8   # 1 header + 7 days

        requests = [

            # Freeze header row + col A

            {"updateSheetProperties": {

                "properties": {"sheetId": sheet_id,

                               "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": 1}},

                "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount",

            }},

            # Col widths: label=60px, hours=40px

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1},

                "properties": {"pixelSize": 60}, "fields": "pixelSize",

            }},

            {"updateDimensionProperties": {

                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": 1, "endIndex": n_cols},

                "properties": {"pixelSize": 40}, "fields": "pixelSize",

            }},

            # Header row

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _HEADER_BG,

                    "textFormat": {"bold": True, "foregroundColor": _HEADER_FG, "fontSize": 9},

                    "horizontalAlignment": "CENTER",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",

            }},

            # Col A (day labels)

            {"repeatCell": {

                "range": {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                          "startColumnIndex": 0, "endColumnIndex": 1},

                "cell": {"userEnteredFormat": {

                    "backgroundColor": _COL_A_BG,

                    "textFormat": {"bold": True, "fontSize": 9},

                    "horizontalAlignment": "CENTER",

                }},

                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",

            }},

            # Borders

            {"updateBorders": {

                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": n_rows,

                          "startColumnIndex": 0, "endColumnIndex": n_cols},

                "top":   {"style": "SOLID", "width": 1, "color": _BORDER_CLR},

                "bottom":{"style": "SOLID", "width": 1, "color": _BORDER_CLR},

                "left":  {"style": "SOLID", "width": 1, "color": _BORDER_CLR},

                "right": {"style": "SOLID", "width": 1, "color": _BORDER_CLR},

                "innerHorizontal": {"style": "SOLID", "width": 1, "color": _BORDER_CLR},

                "innerVertical":   {"style": "SOLID", "width": 1, "color": _BORDER_CLR},

            }},

            # Conditional formatting: green gradient for heatmap

            {"addConditionalFormatRule": {

                "rule": {

                    "ranges": [{"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": n_rows,

                                "startColumnIndex": 1, "endColumnIndex": n_cols}],

                    "gradientRule": {

                        "minpoint": {"color": _rgb(255, 255, 255), "type": "MIN"},

                        "maxpoint": {"color": _rgb(21, 128, 61),   "type": "MAX"},

                    },

                },

                "index": 0,

            }},

        ]


        await self._run_sync(

            self._svc.spreadsheets().batchUpdate(

                spreadsheetId=sid, body={"requests": requests}

            ).execute

        )

        logger.info("Тепловая карта заказов: shell written (TODO: order data)")


    # =========================================================================

    # Sheet #12 — АБС-анализ (ABC Analysis)

    # =========================================================================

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


        Dashboard / ОПиУ / АБС and similar sheets can still reuse this helper,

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

        if skip_external_sync:
            logger.info("daily_update: feedbacks sync skipped by caller")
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
                logger.warning(f"daily_update: Планирование rebuild failed (non-critical): {exc}")

        if PLAN_FACT_SHEET_TITLE in sheet_ids or "План  Факт" in sheet_ids:
            try:
                await build_plan_fact_sheet_main(
                    spreadsheet_id=spreadsheet_id,
                    template_json=PLAN_FACT_TEMPLATE_JSON,
                    structural_refresh=True,
                )
                logger.info("daily_update: refreshed План/Факт with structural sync")
            except Exception as exc:
                logger.warning(f"daily_update: План/Факт rebuild failed (non-critical): {exc}")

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

        loop = asyncio.get_event_loop()

        last_exc: Exception = RuntimeError("no attempts made")

        for attempt in range(_retries):

            try:

                return await loop.run_in_executor(None, func)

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
