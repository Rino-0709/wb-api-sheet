"""
Fetches latest Wildberries feedbacks per SKU.

Endpoint:
  GET /api/v1/feedbacks

Basic tokens: 5 requests/hour, 12-minute interval, burst 1.
Personal/Service: 3 requests/second, 333 ms interval, burst 6.
WBClient enforces durable seller quotas. The local 0.34 s gap is only an
additional conservative spacing for the multi-SKU convenience method.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from config import settings
from services.wildberries.client import WBClient


class _FeedbacksRateLimiter:
    """Sequential limiter for feedbacks-api.wildberries.ru."""

    def __init__(self, gap_seconds: float = 0.34) -> None:
        self._gap = gap_seconds
        self._lock = asyncio.Lock()
        self._ready_at = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._ready_at:
                await asyncio.sleep(self._ready_at - now)
            self._ready_at = max(time.monotonic(), self._ready_at) + self._gap


class FeedbacksService:
    """Load the latest feedbacks for one or more WB nmIds."""

    _PATH = "/api/v1/feedbacks"

    def __init__(
        self,
        api_key: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._limiter = _FeedbacksRateLimiter()
        self._max_retry_wait_seconds = max_retry_wait_seconds

    async def fetch_latest_for_nmids(
        self,
        nm_ids: list[int],
        *,
        latest_per_nm: int = 10,
        date_from: int = 0,
        date_to: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Fetch the latest feedbacks for each nmId.

        We query both answered and unanswered states, merge them,
        sort by createdDate desc, and keep only the last N reviews.
        """
        if date_to is None:
            date_to = int(datetime.now(tz=timezone.utc).timestamp())

        rows: list[dict[str, Any]] = []
        async with WBClient(
            self._api_key,
            settings.wb_feedbacks_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            for index, nm_id in enumerate(nm_ids, start=1):
                logger.info(
                    f"Feedbacks: start {index}/{len(nm_ids)} nmId={nm_id}"
                )
                latest = await self._fetch_latest_for_nmid(
                    client,
                    nm_id=nm_id,
                    latest_per_nm=latest_per_nm,
                    date_from=date_from,
                    date_to=date_to,
                )
                rows.extend(latest)
                logger.debug(
                    f"Feedbacks: {index}/{len(nm_ids)} nmId={nm_id} -> {len(latest)} review rows"
                )

        logger.info(
            f"Feedbacks: fetched {len(rows)} rows for {len(nm_ids)} article(s)"
        )
        return rows

    async def fetch_latest_for_nmid_status(
        self,
        *,
        nm_id: int,
        is_answered: bool,
        latest_per_nm: int = 10,
        date_from: int = 0,
        date_to: int | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch one feedback status in one request.

        This is the scheduler-friendly primitive for Basic tokens, whose
        feedbacks category has burst=1 and a 12-minute request interval.
        """
        if date_to is None:
            date_to = int(datetime.now(tz=timezone.utc).timestamp())
        async with WBClient(
            self._api_key,
            settings.wb_feedbacks_base_url,
            max_retry_wait_seconds=self._max_retry_wait_seconds,
        ) as client:
            return self._map_rows(
                await self._fetch_status_items(
                    client,
                    nm_id=nm_id,
                    is_answered=is_answered,
                    latest_per_nm=latest_per_nm,
                    date_from=date_from,
                    date_to=date_to,
                ),
                nm_id=nm_id,
            )

    async def _fetch_latest_for_nmid(
        self,
        client: WBClient,
        *,
        nm_id: int,
        latest_per_nm: int,
        date_from: int,
        date_to: int,
    ) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        for is_answered in (False, True):
            await self._limiter.acquire()
            merged.extend(
                await self._fetch_status_items(
                    client,
                    nm_id=nm_id,
                    is_answered=is_answered,
                    latest_per_nm=latest_per_nm,
                    date_from=date_from,
                    date_to=date_to,
                )
            )

        merged.sort(key=lambda item: _sort_key(item.get("createdDate")), reverse=True)
        deduped: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in merged:
            feedback_id = str(item.get("id", "")).strip()
            if feedback_id and feedback_id in seen_ids:
                continue
            if feedback_id:
                seen_ids.add(feedback_id)
            deduped.append(item)
            if len(deduped) >= latest_per_nm:
                break

        return self._map_rows(deduped, nm_id=nm_id)

    async def _fetch_status_items(
        self,
        client: WBClient,
        *,
        nm_id: int,
        is_answered: bool,
        latest_per_nm: int,
        date_from: int,
        date_to: int,
    ) -> list[dict[str, Any]]:
        response = await client.get(
            self._PATH,
            params={
                "isAnswered": str(is_answered).lower(),
                "nmId": nm_id,
                "take": latest_per_nm,
                "skip": 0,
                "order": "dateDesc",
                "dateFrom": date_from,
                "dateTo": date_to,
            },
        )
        feedbacks = ((response or {}).get("data") or {}).get("feedbacks") or []
        return [item for item in feedbacks if isinstance(item, dict)]

    @staticmethod
    def _map_rows(items: list[dict[str, Any]], *, nm_id: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for rank, item in enumerate(items, start=1):
            product = item.get("productDetails") or {}
            rows.append(
                {
                    "nmId": product.get("nmId", nm_id),
                    "reviewRank": rank,
                    "feedbackId": item.get("id", ""),
                    "createdDate": item.get("createdDate", ""),
                    "productValuation": item.get("productValuation", ""),
                    "userName": item.get("userName", ""),
                    "state": item.get("state", ""),
                    "isAnswered": "да" if item.get("answer") else "нет",
                    "orderStatus": item.get("orderStatus", ""),
                    "matchingSize": item.get("matchingSize", ""),
                    "subjectName": item.get("subjectName", product.get("subjectName", "")),
                    "color": item.get("color", ""),
                    "text": item.get("text", ""),
                    "pros": item.get("pros", ""),
                    "cons": item.get("cons", ""),
                    "answerText": (item.get("answer") or {}).get("text", ""),
                    "bables": ", ".join(item.get("bables") or []),
                    "photoCount": len(item.get("photoLinks") or []),
                    "hasVideo": "да" if item.get("video") else "нет",
                    "wasViewed": "да" if item.get("wasViewed") else "нет",
                    "lastOrderCreatedAt": item.get("lastOrderCreatedAt", ""),
                    "lastOrderShkId": item.get("lastOrderShkId", ""),
                    "parentFeedbackId": item.get("parentFeedbackId", ""),
                    "childFeedbackId": item.get("childFeedbackId", ""),
                }
            )
        return rows


def _sort_key(value: Any) -> datetime:
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
