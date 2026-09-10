"""
Fetches 'РК Стата' and 'РК Зоны показов' / 'ТурбоМинимум' data.

WB Advertising API: advert-api.wildberries.ru

Flow:
 1. GET /adv/v1/promotion/count          → total campaign counts by type/status
 2. GET /adv/v1/promotion/adverts        → list of all campaigns (paged)
 3. GET /adv/v1/stat/by-time             → stats for one campaign per day
    OR  POST /adv/v2/fullstats           → batch stats (up to 100 campaigns)

Ad type codes (from sheet analysis):
  8 = Единая РК  (auto / unified campaign)
  9 = Ручная РК  (manual / search campaign)

'РК Стата' columns: A=advertId, B=type, C=nmId, D=date, E=views,
                    F=clicks, G=orders, H=spend, I=CPC, J=CTR

'РК Зоны показов' columns (20): advertId, nm_id, imt_id, nm_count,
   advertType, placementType, date, cpm, views, ctr, clicks, cr, cpc,
   spend, basket_count, basket_price, orders_count, order_price,
   avg_price, orders_rub, catalog_coef
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient
from services.wildberries.schemas import AdStatRow, AdZoneRow, AdvertInfo
from utils.date_utils import fmt_date

_BATCH_SIZE = 100   # WB fullstats allows max 100 campaigns per request


class AdvertisingService:
    """Fetch advertising campaign statistics from WB Advert API."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def fetch_ad_stats(
        self,
        date_from: date,
        date_to: date,
    ) -> list[AdStatRow]:
        """
        Fetch all ad campaign stats for the period.
        Returns flat list of AdStatRow (one per campaign×nm_id×day).
        """
        logger.info(f"Fetching ad stats {fmt_date(date_from)} → {fmt_date(date_to)}")

        async with WBClient(self._api_key, settings.wb_advert_base_url) as client:
            campaigns = await self._get_all_campaigns(client)
            logger.info(f"Found {len(campaigns)} campaigns")

            if not campaigns:
                return []

            rows = await self._fetch_stats_batch(client, campaigns, date_from, date_to)

        logger.info(f"Ad stats fetched: {len(rows)} rows")
        return rows

    async def fetch_ad_zones(
        self,
        date_from: date,
        date_to: date,
    ) -> list[AdZoneRow]:
        """
        Fetch ad placement zone statistics (РК Зоны показов / ТурбоМинимум).
        Returns list of AdZoneRow.
        """
        logger.info(f"Fetching ad zones {fmt_date(date_from)} → {fmt_date(date_to)}")

        async with WBClient(self._api_key, settings.wb_advert_base_url) as client:
            rows = await self._fetch_zones(client, date_from, date_to)

        logger.info(f"Ad zones fetched: {len(rows)} rows")
        return rows

    # ── Internal helpers ──────────────────────────────────────────────────────

    async def _get_all_campaigns(self, client: WBClient) -> list[AdvertInfo]:
        """List all active/paused campaigns (types 8=Единая, 9=Ручная)."""
        campaigns: list[AdvertInfo] = []

        for advert_type in [8, 9]:
            for status in [4, 7, 9, 11]:   # ready, running, paused, archive
                try:
                    resp = await client.get(
                        "/adv/v1/promotion/adverts",
                        params={"type": advert_type, "status": status, "limit": 100, "offset": 0},
                    )
                except Exception as exc:
                    logger.warning(f"Could not fetch campaigns type={advert_type} status={status}: {exc}")
                    continue

                if not isinstance(resp, list):
                    continue

                for item in resp:
                    if not isinstance(item, dict):
                        continue
                    advert_id = item.get("advertId", item.get("campaignId", 0))
                    if not advert_id:
                        continue
                    # Extract nm_ids from campaign
                    nm_ids: list[int] = []
                    params_field = item.get("params", []) or []
                    for p in params_field:
                        if isinstance(p, dict):
                            nm = p.get("nms", [])
                            if isinstance(nm, list):
                                nm_ids.extend(nm)

                    campaigns.append(
                        AdvertInfo(
                            advert_id=int(advert_id),
                            advert_type=advert_type,
                            status=status,
                            nm_ids=nm_ids,
                        )
                    )

        # Deduplicate
        seen: set[int] = set()
        unique: list[AdvertInfo] = []
        for c in campaigns:
            if c.advert_id not in seen:
                seen.add(c.advert_id)
                unique.append(c)
        return unique

    async def _fetch_stats_batch(
        self,
        client: WBClient,
        campaigns: list[AdvertInfo],
        date_from: date,
        date_to: date,
    ) -> list[AdStatRow]:
        """
        POST /adv/v2/fullstats — up to 100 campaigns per call.
        Flatten result to AdStatRow list.
        """
        all_rows: list[AdStatRow] = []

        # Build campaign-type lookup
        type_map: dict[int, int] = {c.advert_id: c.advert_type for c in campaigns}
        nm_map: dict[int, list[int]] = {c.advert_id: c.nm_ids for c in campaigns}

        advert_ids = [c.advert_id for c in campaigns]
        for i in range(0, len(advert_ids), _BATCH_SIZE):
            batch = advert_ids[i : i + _BATCH_SIZE]
            payload = [
                {
                    "id": aid,
                    "dates": [fmt_date(date_from), fmt_date(date_to)],
                }
                for aid in batch
            ]

            try:
                resp = await client.post("/adv/v2/fullstats", json=payload)
            except Exception as exc:
                logger.error(f"fullstats batch error: {exc}")
                await asyncio.sleep(2)
                continue

            if not isinstance(resp, list):
                continue

            for camp_stat in resp:
                if not isinstance(camp_stat, dict):
                    continue

                advert_id = camp_stat.get("advertId", 0)
                advert_type = type_map.get(advert_id, 0)
                camp_nm_ids = nm_map.get(advert_id, [])

                for day in camp_stat.get("days", []):
                    date_str = (day.get("date", "") or "")[:10]

                    for app in day.get("apps", []):
                        for nm_stat in app.get("nms", []):
                            nm_id = nm_stat.get("nmId", 0)
                            views = int(nm_stat.get("views", 0) or 0)
                            clicks = int(nm_stat.get("clicks", 0) or 0)
                            orders = int(nm_stat.get("orders", 0) or 0)
                            spend = float(nm_stat.get("sum", 0) or 0)

                            cpc = round(spend / clicks, 2) if clicks else 0.0
                            ctr = round(clicks / views * 100, 2) if views else 0.0

                            all_rows.append(
                                AdStatRow(
                                    advert_id=advert_id,
                                    advert_type=advert_type,
                                    nm_id=nm_id,
                                    date=date_str,
                                    views=views,
                                    clicks=clicks,
                                    orders=orders,
                                    spend=spend,
                                    cpc=cpc,
                                    ctr=ctr,
                                )
                            )

            await asyncio.sleep(0.2)   # polite pause between batches

        return all_rows

    async def _fetch_zones(
        self,
        client: WBClient,
        date_from: date,
        date_to: date,
    ) -> list[AdZoneRow]:
        """
        Fetch placement zone stats from /adv/v2/auto/stat or similar.
        Returns AdZoneRow list for 'РК Зоны показов' and 'ТурбоМинимум'.

        Note: The TurboMinimum zone data endpoint varies by account.
        We attempt the standard zones endpoint and fall back gracefully.
        """
        rows: list[AdZoneRow] = []
        try:
            resp = await client.get(
                "/adv/v2/auto/stat",
                params={
                    "dateFrom": fmt_date(date_from),
                    "dateTo": fmt_date(date_to),
                },
            )
        except Exception as exc:
            logger.warning(f"Ad zones endpoint not available: {exc}")
            return rows

        if not isinstance(resp, list):
            return rows

        for item in resp:
            if not isinstance(item, dict):
                continue
            rows.append(
                AdZoneRow(
                    advert_id=item.get("advertId", 0),
                    nm_id=item.get("nmId", item.get("nm_id", 0)),
                    imt_id=item.get("imtId", 0),
                    nm_count=item.get("nmCount", 0),
                    advert_type=item.get("advertType", 0),
                    placement_type=item.get("placementType", 0),
                    date=fmt_date(date_from),
                    cpm=float(item.get("cpm", 0) or 0),
                    views=int(item.get("views", 0) or 0),
                    ctr=float(item.get("ctr", 0) or 0),
                    clicks=int(item.get("clicks", 0) or 0),
                    cr=float(item.get("cr", 0) or 0),
                    cpc=float(item.get("cpc", 0) or 0),
                    spend=float(item.get("sum", 0) or 0),
                    basket_count=int(item.get("atbs", 0) or 0),
                    basket_price=float(item.get("shksPrice", 0) or 0),
                    orders_count=int(item.get("orders", 0) or 0),
                    order_price=float(item.get("orderPrice", 0) or 0),
                    avg_price=float(item.get("avgPrice", 0) or 0),
                    orders_rub=float(item.get("ordersSum", 0) or 0),
                    catalog_coef=float(item.get("catalogCoef", 1) or 1),
                )
            )

        return rows
