"""
Fetches 'Рекламные компании' (Ad Campaigns) data.

WB Advertising API: advert-api.wildberries.ru

Flow
----
1. GET /adv/v1/promotion/count
   Response: {"adverts": [{type, status, count, advert_list: [{advertId, changeTime}]}, ...]}
   Keep only type 8 (Единая РК) and type 9 (Ручная РК) — other types are legacy.
   Rate: fast (5 req/sec)

2. GET /api/advert/v2/adverts?ids=...&statuses=...
   ids — comma-separated, max 50 per request
   Response: {"adverts": [{id, bid_type, nm_settings: [{nm_id, bids_kopecks, subject, ...}]}]}
   Extracts:
     bid_type          → advert_type column ("unified"/"manual")
     len(nm_settings)  → nm_count column (Артикулов в РК)
     nm_settings[].bids_kopecks.search / 100  → cpm per (advert_id, nm_id) in ₽
   Rate: fast (5 req/sec)

3. GET /adv/v3/fullstats?ids=...&beginDate=...&endDate=...
   ids — comma-separated, max 50 per request
   Returns per-campaign → per-day → per-app → per-nm stats.
   We aggregate across all appTypes (ignore the breakdown).
   Rate: 3 req/min — use 40s interval to avoid collisions with client retries.

Result
------
One AdCampaignRow per (advertId × date × nmId).
"""

from __future__ import annotations

import asyncio
import time
from datetime import date
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.schemas import AdCampaignRow
from utils.date_utils import fmt_date

_FULLSTATS_BATCH = 50   # max campaigns per /adv/v3/fullstats request
_ADVERTS_BATCH   = 50   # max campaigns per /api/advert/v2/adverts request

# All possible campaign statuses (pass all so we get CPM for any state)
_ALL_STATUSES = "-1,4,7,8,9,11"


# ── Rate limiter ──────────────────────────────────────────────────────────────

class _RateLimiter:
    """
    Smooth rate limiter — issues 1 request every `gap` seconds.
    Callers queue via a Lock; each is spaced `gap` seconds apart.
    """

    def __init__(self, burst: int, interval: float) -> None:
        self._gap      = interval / burst
        self._lock     = asyncio.Lock()
        self._ready_at = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._ready_at:
                await asyncio.sleep(self._ready_at - now)
            self._ready_at = max(time.monotonic(), self._ready_at) + self._gap


# ── Service ───────────────────────────────────────────────────────────────────

class AdCampaignsService:
    """
    Fetches advertising campaign stats and returns a flat list of AdCampaignRow
    (one per advertId × date × nmId) ready for the 'Рекламные компании' sheet.
    """

    _COUNT_PATH     = "/adv/v1/promotion/count"
    _ADVERTS_PATH   = "/api/advert/v2/adverts"
    _FULLSTATS_PATH = "/adv/v3/fullstats"

    def __init__(self, api_key: str, *, max_retry_wait_seconds: float | None = None) -> None:
        self._api_key = api_key
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch(
        self,
        date_from: date,
        date_to:   date,
    ) -> list[AdCampaignRow]:
        """
        Main entry point.  Returns flat list of AdCampaignRow.
        """
        logger.info(
            f"AdCampaignsService: fetching {fmt_date(date_from)} → {fmt_date(date_to)}"
        )

        # /adverts can go fast; /fullstats needs 40s gap to avoid 429 on retries
        fast_limiter = _RateLimiter(burst=5, interval=1.0)   # 200 ms between requests
        slow_limiter = _RateLimiter(burst=1, interval=40.0)  # 40s between requests

        async with WBClient(
            self._api_key,
            settings.wb_advert_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:

            # Step 1: collect type-8/9 IDs from /count
            advert_ids = await self._fetch_all_ids(client, fast_limiter)
            if not advert_ids:
                logger.warning("AdCampaignsService: no type-8/9 campaigns found in /count")
                return []
            logger.info(f"AdCampaignsService: {len(advert_ids)} type-8/9 campaigns")

            # Step 2: get bid_type, nm_count, per-nm CPM from /adverts
            bid_type_map, nm_count_map, cpm_nm_map = await self._fetch_advert_details(
                client, advert_ids, fast_limiter
            )

            # Step 3: per-day per-nm stats from /fullstats
            rows = await self._fetch_fullstats(
                client, advert_ids, bid_type_map, nm_count_map, cpm_nm_map,
                date_from, date_to, slow_limiter,
            )

        logger.info(f"AdCampaignsService: done — {len(rows)} rows")
        return rows

    # ── Step 1: /count ────────────────────────────────────────────────────────

    async def _fetch_all_ids(
        self,
        client:  WBClient,
        limiter: _RateLimiter,
    ) -> list[int]:
        """
        GET /adv/v1/promotion/count

        Response structure:
          {
            "adverts": [
              {"type": 9, "status": 7, "count": 419,
               "advert_list": [{"advertId": 21259977, "changeTime": "..."}, ...]},
              ...
            ],
            "all": 930
          }

        Returns deduplicated list of type-8/9 advertIds.
        """
        await limiter.acquire()
        try:
            resp: Any = await client.get(self._COUNT_PATH)
        except (WBRetryLaterError, PermissionError):
            raise
        except Exception as exc:
            logger.error(f"AdCampaignsService: /count request failed: {exc}")
            raise RuntimeError("Advertising /count request failed") from exc

        if not isinstance(resp, dict):
            raise RuntimeError(
                f"Advertising /count returned unexpected type {type(resp)}"
            )

        adverts_groups = resp.get("adverts", []) or []
        if not isinstance(adverts_groups, list):
            raise RuntimeError("Advertising /count returned malformed adverts list")

        seen: dict[int, bool] = {}
        total_all   = 0
        skipped_arc = 0   # archived (status=7) type-8/9 campaigns

        for group in adverts_groups:
            if not isinstance(group, dict):
                continue
            adv_type   = int(group.get("type",   0) or 0)
            adv_status = int(group.get("status", 0) or 0)
            advert_list = group.get("advert_list", []) or []
            total_all  += len(advert_list)

            if adv_type not in (8, 9):
                logger.debug(
                    f"AdCampaignsService: /count skip type={adv_type} "
                    f"status={adv_status} count={group.get('count')}"
                )
                continue

            # Skip archived campaigns (status=7) — fullstats returns null for them,
            # wasting one rate-limited slot (40s) per batch that contains only archived IDs.
            if adv_status == 7:
                skipped_arc += len(advert_list)
                logger.debug(
                    f"AdCampaignsService: /count skip archived type={adv_type} "
                    f"status=7 count={len(advert_list)}"
                )
                continue

            for item in advert_list:
                if isinstance(item, dict):
                    aid = int(item.get("advertId", 0) or 0)
                    if aid:
                        seen[aid] = True

        advert_ids = list(seen.keys())
        logger.info(
            f"AdCampaignsService: /count — {total_all} total, "
            f"{len(advert_ids)} type-8/9 non-archived kept"
            + (f", {skipped_arc} archived skipped" if skipped_arc else "")
        )
        return advert_ids

    # ── Step 2: /adverts ──────────────────────────────────────────────────────

    async def _fetch_advert_details(
        self,
        client:     WBClient,
        advert_ids: list[int],
        limiter:    _RateLimiter,
    ) -> tuple[
        dict[int, str],                   # bid_type_map:  {advertId: "unified"|"manual"}
        dict[int, int],                   # nm_count_map:  {advertId: nm_count}
        dict[tuple[int, int], float],     # cpm_nm_map:    {(advertId, nm_id): cpm_₽}
    ]:
        """
        GET /api/advert/v2/adverts?ids=...&statuses=...

        Response: {"adverts": [{id, bid_type, nm_settings: [{nm_id, bids_kopecks, ...}]}]}

        Extracts per-campaign:
          bid_type_map — {advertId: "unified"|"manual"}
          nm_count_map — {advertId: len(nm_settings)}
          cpm_nm_map   — {(advertId, nm_id): bids_kopecks.search / 100}  (₽)
        """
        bid_type_map: dict[int, str]               = {}
        nm_count_map: dict[int, int]               = {}
        cpm_nm_map:   dict[tuple[int, int], float] = {}

        for i in range(0, len(advert_ids), _ADVERTS_BATCH):
            batch   = advert_ids[i : i + _ADVERTS_BATCH]
            ids_str = ",".join(str(a) for a in batch)

            await limiter.acquire()
            try:
                resp: Any = await client.get(
                    self._ADVERTS_PATH,
                    params={"ids": ids_str, "statuses": _ALL_STATUSES},
                )
            except (WBRetryLaterError, PermissionError):
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"Advertising /adverts batch {i//_ADVERTS_BATCH+1} failed"
                ) from exc

            # Response is {"adverts": [...]}
            if isinstance(resp, dict):
                adverts_list = resp.get("adverts", []) or []
            elif isinstance(resp, list):
                adverts_list = resp
            else:
                raise RuntimeError(
                    "Advertising /adverts returned unexpected response type "
                    f"{type(resp)}"
                )

            for advert in adverts_list:
                if not isinstance(advert, dict):
                    continue
                aid = int(advert.get("id", 0) or 0)
                if not aid:
                    continue

                bid_type    = str(advert.get("bid_type", "") or "")
                nm_settings = advert.get("nm_settings", []) or []

                bid_type_map[aid] = bid_type
                nm_count_map[aid] = len(nm_settings) if isinstance(nm_settings, list) else 0

                for nm_s in (nm_settings if isinstance(nm_settings, list) else []):
                    if not isinstance(nm_s, dict):
                        continue
                    nm_id = int(nm_s.get("nm_id", 0) or 0)
                    if not nm_id:
                        continue
                    bids = nm_s.get("bids_kopecks", {}) or {}
                    if isinstance(bids, dict):
                        kopecks = int(bids.get("search", 0) or 0)
                    else:
                        kopecks = 0
                    cpm_nm_map[(aid, nm_id)] = round(kopecks / 100, 2)

        logger.info(
            f"AdCampaignsService: /adverts — bid_type for {len(bid_type_map)} campaigns, "
            f"cpm data for {len(cpm_nm_map)} (campaign, nm) pairs"
        )
        return bid_type_map, nm_count_map, cpm_nm_map

    # ── Step 3: /fullstats ────────────────────────────────────────────────────

    async def _fetch_fullstats(
        self,
        client:       WBClient,
        advert_ids:   list[int],
        bid_type_map: dict[int, str],
        nm_count_map: dict[int, int],
        cpm_nm_map:   dict[tuple[int, int], float],
        date_from:    date,
        date_to:      date,
        limiter:      _RateLimiter,
    ) -> list[AdCampaignRow]:
        """
        GET /adv/v3/fullstats?ids=...&beginDate=...&endDate=...

        Max 50 IDs per request; 40s between requests (3 req/min with retry buffer).

        Per campaign → per day → per app → per nm.
        We sum stats across all apps (appTypes) for each nm_id per day.
        """
        rows: list[AdCampaignRow] = []
        begin_str     = fmt_date(date_from)
        end_str       = fmt_date(date_to)
        total_batches = (len(advert_ids) + _FULLSTATS_BATCH - 1) // _FULLSTATS_BATCH

        for batch_idx, i in enumerate(range(0, len(advert_ids), _FULLSTATS_BATCH)):
            batch   = advert_ids[i : i + _FULLSTATS_BATCH]
            ids_str = ",".join(str(a) for a in batch)

            await limiter.acquire()
            logger.debug(
                f"AdCampaignsService: fullstats batch {batch_idx+1}/{total_batches} "
                f"({len(batch)} campaigns)"
            )
            try:
                resp: Any = await client.get(
                    self._FULLSTATS_PATH,
                    params={
                        "ids":       ids_str,
                        "beginDate": begin_str,
                        "endDate":   end_str,
                    },
                )
            except (WBRetryLaterError, PermissionError):
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"Advertising fullstats batch {batch_idx+1} failed"
                ) from exc

            if not isinstance(resp, list):
                raise RuntimeError(
                    f"Advertising fullstats batch {batch_idx+1} returned "
                    f"unexpected type {type(resp)}"
                )

            for camp in resp:
                if not isinstance(camp, dict):
                    continue

                aid      = int(camp.get("advertId", 0) or 0)
                bid_type = bid_type_map.get(aid, "")
                nm_count = nm_count_map.get(aid, 0)

                for day in camp.get("days", []):
                    if not isinstance(day, dict):
                        continue
                    date_str = (day.get("date", "") or "")[:10]
                    if not date_str:
                        continue

                    # Aggregate stats across all appTypes per nm_id
                    nm_totals: dict[int, dict] = {}

                    for app in day.get("apps", []):
                        if not isinstance(app, dict):
                            continue
                        nm_list = app.get("nm", app.get("nms", []))
                        for nm in nm_list:
                            if not isinstance(nm, dict):
                                continue
                            nm_id = int(nm.get("nmId", 0) or 0)
                            if not nm_id:
                                continue

                            # One-time debug: log actual keys from first nm object
                            if not hasattr(self, "_nm_keys_logged"):
                                logger.info(
                                    f"AdCampaignsService: fullstats nm keys sample: "
                                    f"{list(nm.keys())} | values: {nm}"
                                )
                                self._nm_keys_logged = True

                            if nm_id not in nm_totals:
                                nm_totals[nm_id] = {
                                    "imt_id":    int(nm.get("imt_id", 0) or 0),
                                    "views":     0,
                                    "clicks":    0,
                                    "sum":       0.0,
                                    "atbs":      0,
                                    "shks":      0,
                                    "sum_price": 0.0,
                                }
                            t = nm_totals[nm_id]
                            t["views"]     += int(nm.get("views",     0) or 0)
                            t["clicks"]    += int(nm.get("clicks",    0) or 0)
                            t["sum"]       += float(nm.get("sum",     0) or 0)
                            t["atbs"]      += int(nm.get("atbs",      0) or 0)
                            t["shks"]      += int(nm.get("shks",      0) or 0)
                            t["sum_price"] += float(nm.get("sum_price", 0) or 0)

                    for nm_id, t in nm_totals.items():
                        views     = t["views"]
                        clicks    = t["clicks"]
                        spend     = t["sum"]
                        atbs      = t["atbs"]
                        shks      = t["shks"]
                        sum_price = t["sum_price"]

                        ctr          = round(clicks / views     * 100, 2) if views  else 0.0
                        cpc          = round(spend  / clicks,         2) if clicks else 0.0
                        cr           = round(shks   / clicks    * 100, 2) if clicks else 0.0
                        basket_price = round(spend  / atbs,           2) if atbs   else 0.0
                        order_price  = round(spend / shks,            2) if shks   else 0.0
                        avg_price    = round(sum_price / shks,        2) if shks   else 0.0

                        # Per-nm CPM from /adverts; fall back to 0 if not found
                        cpm = cpm_nm_map.get((aid, nm_id), 0.0)

                        rows.append(AdCampaignRow(
                            advert_id    = aid,
                            nm_id        = nm_id,
                            imt_id       = t["imt_id"],
                            nm_count     = nm_count,
                            advert_type  = bid_type,
                            date         = date_str,
                            cpm          = cpm,
                            views        = views,
                            ctr          = ctr,
                            clicks       = clicks,
                            cr           = cr,
                            cpc          = cpc,
                            spend        = spend,
                            atbs         = atbs,
                            basket_price = basket_price,
                            shks         = shks,
                            order_price  = order_price,
                            avg_price    = avg_price,
                            sum_price    = sum_price,
                        ))

        return rows
