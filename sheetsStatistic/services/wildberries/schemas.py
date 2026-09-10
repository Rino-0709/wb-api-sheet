"""
Pydantic schemas for Wildberries API responses.

These map to the raw data sheets in the Excel/Google Sheets template:
  - FunnelRow      → 'Воронка продаж'
  - SaleRow        → 'Продажи'
  - AdStatRow      → 'РК Стата'
  - AdZoneRow      → 'РК Зоны показов' + 'ТурбоМинимум'
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field


# ── Воронка продаж (Sales Funnel) ─────────────────────────────────────────────
# Source: seller-analytics-api.wildberries.ru
# Endpoint: POST /api/analytics/v3/sales-funnel/products
# Request:  {"period": {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}, "limit": 1000, "offset": 0}
# One request per day; period.start == period.end.
#
# Response fields:
#   nmId, vendorCode, brandName, subjectName,
#   openCount, cartCount, addToCartPercent, cartToOrderPercent, buyoutPercent,
#   stocks, orderCount, orderSum, buyoutCount, buyoutSum,
#   cancelCount, cancelSum, feedbackRating


class FunnelRow(BaseModel):
    """One row of 'Воронка продаж' — per product per day."""

    nm_id: int = 0                          # nmId         — Артикул WB
    vendor_code: str = ""                   # vendorCode   — Артикул продавца
    brand: str = ""                         # brandName    — Название бренд
    subject: str = ""                       # subjectName  — Название предмета
    date: str = ""                          # period.start — Дата (start == end)
    open_count: int = 0                     # openCount    — Переходов в карточку
    cart_count: int = 0                     # cartCount    — Положили в корзину
    add_to_cart_pct: float = 0.0            # addToCartPercent   — Конверсия в корзину
    cart_to_order_pct: float = 0.0          # cartToOrderPercent — Конверсия в заказ
    buyout_pct: float = 0.0                 # buyoutPercent — Процент выкупа
    stocks: int = 0                         # stocks        — Остатки
    order_count: int = 0                    # orderCount    — Заказы шт
    order_sum: float = 0.0                  # orderSum      — Заказы руб
    buyout_count: int = 0                   # buyoutCount   — Продажи шт
    buyout_sum: float = 0.0                 # buyoutSum     — Продажи руб
    cancel_count: int = 0                   # cancelCount   — Отмены шт
    cancel_sum: float = 0.0                 # cancelSum     — Отмены руб
    feedback_rating: float = 0.0            # feedbackRating — Рейтинг отзывов
    spp_discount: float = 0.0              # spp            — Скидка СПП (%)
    spp_price: float = 0.0                 # finishedPrice  — Цена с СПП (₽)


# ── Продажи (Sales) ───────────────────────────────────────────────────────────
# Source: statistics-api.wildberries.ru
# Endpoint: GET /api/v1/supplier/sales?dateFrom=...
# Columns: date, nmId, sellerCode, brand, spp, qty, salesSum


class SaleRow(BaseModel):
    """One row of 'Продажи'."""

    date: str                   # col A: Дата
    nm_id: int                  # col B: Артикул WB
    seller_code: str = ""       # col C: Артикул продавца
    spp: float = 0.0            # col D: СПП (%)
    price: float = 0.0          # col E: Цена (avg finishedPrice per unit)
    sales_sum: float = 0.0      # col F: Сумма продаж
    quantity: int = 0           # col G: Количество
    brand: str = ""             # col H: Бренд
    subject: str = ""           # col I: Категория (subject from WB)
    returns_count: int = 0      # col J: Возвраты (count of R-prefixed saleIDs)


class SaleEventRow(BaseModel):
    """One raw sale/return event row from /api/v1/supplier/sales."""

    sale_datetime: str
    last_change_datetime: str = ""

    warehouse_name: str = ""
    warehouse_type: str = ""
    country_name: str = ""
    oblast_okrug_name: str = ""
    region_name: str = ""

    seller_code: str = ""
    nm_id: int = 0
    barcode: str = ""
    category: str = ""
    subject: str = ""
    brand: str = ""
    tech_size: str = ""
    income_id: int = 0

    is_supply: bool = False
    is_realization: bool = False

    total_price: float = 0.0
    discount_percent: float = 0.0
    spp: float = 0.0
    payment_sale_amount: float = 0.0
    for_pay: float = 0.0
    finished_price: float = 0.0
    price_with_disc: float = 0.0

    sale_id: str = ""
    sticker: str = ""
    g_number: str = ""
    srid: str = ""


# ── Заказы (Orders) ──────────────────────────────────────────────────────────
# Source: statistics-api.wildberries.ru
# Endpoint: GET /api/v1/supplier/orders?dateFrom=...
# Note: orders ≠ sales. Sales are buyouts (customer kept item).
#       Orders are placed orders (may later be cancelled/returned).


class OrderRow(BaseModel):
    """One aggregated row of orders for a single date × nmId."""

    date: str
    nm_id: int
    seller_code: str = ""
    brand: str = ""
    subject: str = ""
    spp: float = 0.0
    price: float = 0.0       # avg finishedPrice per unit
    quantity: int = 0        # count of non-cancelled orders for that day × SKU
    orders_sum: float = 0.0  # sum of finishedPrice for non-cancelled orders
    cancels_count: int = 0   # number of cancellations for that day × SKU


class OrderEventRow(BaseModel):
    """One raw order event row from /api/v1/supplier/orders."""

    order_datetime: str
    last_change_datetime: str = ""
    cancel_datetime: str = ""

    warehouse_name: str = ""
    warehouse_type: str = ""
    country_name: str = ""
    oblast_okrug_name: str = ""
    region_name: str = ""

    seller_code: str = ""
    nm_id: int = 0
    barcode: str = ""
    category: str = ""
    subject: str = ""
    brand: str = ""
    tech_size: str = ""
    income_id: int = 0

    is_supply: bool = False
    is_realization: bool = False

    total_price: float = 0.0
    discount_percent: float = 0.0
    spp: float = 0.0
    finished_price: float = 0.0
    price_with_disc: float = 0.0

    is_cancel: bool = False
    sticker: str = ""
    g_number: str = ""
    srid: str = ""


# ── РК Стата (Advertising Campaign Statistics) ────────────────────────────────
# Source: advert-api.wildberries.ru
# Endpoint: GET /adv/v1/stat/by-time (per campaign)
# Columns: advertId, type, nmId, date, views, clicks, orders, spend, cpc, ctr


class AdStatRow(BaseModel):
    """One row of 'РК Стата'."""

    advert_id: int              # col A: ID рк
    advert_type: int            # col B: Тип рк (8=Единая, 9=Ручная)
    nm_id: int                  # col C: Артикул WB
    date: str                   # col D: Дата
    views: int = 0              # col E: Просмотры
    clicks: int = 0             # col F: Клики
    orders: int = 0             # col G: Заказы
    spend: float = 0.0          # col H: Сумма трат
    cpc: float = 0.0            # col I: CPC
    ctr: float = 0.0            # col J: CTR


# ── РК Зоны показов / ТурбоМинимум (Ad Placement Zones) ──────────────────────
# Source: advert-api.wildberries.ru
# Endpoint: GET /adv/v2/auto/stat or /adv/v2/promotion/adverts zones


class AdZoneRow(BaseModel):
    """One row of 'РК Зоны показов' and 'ТурбоМинимум'."""

    advert_id: int              # col A: advertId
    nm_id: int                  # col B: nm_id
    imt_id: int = 0             # col C: imt_id
    nm_count: int = 0           # col D: Артикулов в РК
    advert_type: int = 0        # col E: advertType
    placement_type: int = 0     # col F: placementType (1=Поиск, 2=Каталог, 3=РП)
    date: str = ""              # col G: Дата
    cpm: float = 0.0            # col H: Ставка
    views: int = 0              # col I: Показы
    ctr: float = 0.0            # col J: CTR
    clicks: int = 0             # col K: Клики
    cr: float = 0.0             # col L: CR
    cpc: float = 0.0            # col M: CPC
    spend: float = 0.0          # col N: Расходы
    basket_count: int = 0       # col O: Корзины шт
    basket_price: float = 0.0   # col P: Цена корзины
    orders_count: int = 0       # col Q: Заказы шт
    order_price: float = 0.0    # col R: Цена заказа
    avg_price: float = 0.0      # col S: Средняя цена
    orders_rub: float = 0.0     # col T: Заказы руб
    catalog_coef: float = 1.0   # col U: Понижающий Кэф Каталога


# ── Simplified campaign metadata ──────────────────────────────────────────────


class AdvertInfo(BaseModel):
    """Basic campaign info from /adv/v1/promotion/adverts."""

    advert_id: int
    advert_type: int    # 8=Единая, 9=Ручная
    status: int         # 4=ready, 7=running, 11=paused
    nm_ids: list[int] = []


# ── Рекламные компании (Ad Campaigns) ────────────────────────────────────────
# Source: advert-api.wildberries.ru
# Endpoints:
#   GET /adv/v1/promotion/count     — all campaign IDs by type
#   POST /api/advert/v2/adverts     — CPM (Ставка) + nm_count per campaign
#   GET /adv/v3/fullstats           — per-day per-nm stats
# One row per (advertId × date × nmId); campaign-level fields repeat per row.


class AdCampaignRow(BaseModel):
    """One row of 'Рекламные компании'."""

    advert_id:    int   = 0       # col A: advertId
    nm_id:        int   = 0       # col B: nmId
    imt_id:       int   = 0       # col C: imt_id
    nm_count:     int   = 0       # col D: Артикулов в РК
    advert_type:  str   = ""      # col E: bid_type ("unified"/"manual")
    date:         str   = ""      # col F: Дата
    cpm:          float = 0.0     # col G: Ставка (bids_kopecks.search / 100, ₽)
    views:        int   = 0       # col H: Показы
    ctr:          float = 0.0     # col I: CTR (%)
    clicks:       int   = 0       # col J: Клики
    cr:           float = 0.0     # col K: CR (%)
    cpc:          float = 0.0     # col L: CPC (₽)
    spend:        float = 0.0     # col M: Расходы (₽) — sum field
    atbs:         int   = 0       # col N: Корзины, шт
    basket_price: float = 0.0     # col O: Цена корзины (₽) = spend / atbs
    shks:         int   = 0       # col P: Заказы, шт
    order_price:  float = 0.0     # col Q: Цена заказа (₽) = spend / shks
    avg_price:    float = 0.0     # col R: Средняя цена (₽)
    sum_price:    float = 0.0     # col S: Заказы, руб
