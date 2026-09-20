"""
Fetch seller profile information from WB Common API.

Endpoint:
  GET /api/v1/seller-info

The method works with any WB token category and returns seller display name,
profile id and other identity fields.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path

from loguru import logger

from config import settings
from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.request_budget import interval


_SELLER_INFO_TTL_SECONDS = 24 * 60 * 60.0
_SELLER_INFO_MIN_INTERVAL_SECONDS = 86400.0
_SELLER_INFO_CACHE: dict[str, tuple[float, dict]] = {}
_SELLER_INFO_LOCKS: dict[str, asyncio.Lock] = {}
_SELLER_INFO_CACHE_PATH = Path(__file__).resolve().parents[2] / ".cache" / "seller_info.json"


class SellerInfoService:
    """Fetch seller identity info used in spreadsheet headers."""

    _PATH = "/api/v1/seller-info"

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def verify_sid(self) -> str:
        """Verify identity through WB; never fall back to stale profile data."""
        lock = _SELLER_INFO_LOCKS.setdefault(self._api_key, asyncio.Lock())
        async with lock:
            cached = self._get_cached()
            if cached is None:
                wait = self._remaining_wait()
                if wait > 0:
                    raise WBRetryLaterError(
                        method="GET", path=self._PATH, status=0,
                        retry_after_seconds=wait, url=settings.wb_common_base_url + self._PATH,
                    )
                cached = await self._fetch_remote()
                if not str(cached.get("sid") or "").strip():
                    raise ValueError("WB did not return seller identity")
                _SELLER_INFO_CACHE[self._api_key] = (time.time(), cached)
                self._write_disk_cache(cached)
            sid = str(cached.get("sid") or "").strip()
            if not sid:
                raise ValueError("WB did not return seller identity")
            return sid

    async def fetch(self) -> dict:
        cached = self._get_cached()
        if cached is not None:
            return cached

        lock = _SELLER_INFO_LOCKS.setdefault(self._api_key, asyncio.Lock())
        async with lock:
            cached = self._get_cached()
            if cached is not None:
                return cached

            if self._recent_attempt():
                stale = self._get_cached(allow_stale=True)
                if stale is not None:
                    return stale
                logger.warning("SellerInfoService: seller-info skipped because the seller-info limit window is still active")
                return {}

            try:
                self._write_last_attempt()
                resp = await self._fetch_remote()
            except Exception:
                stale = self._get_cached(allow_stale=True)
                if stale is not None:
                    logger.warning("SellerInfoService: using stale cached seller-info after request failure")
                    return stale
                raise

        if not isinstance(resp, dict):
            logger.warning(f"SellerInfoService: unexpected response type {type(resp)}")
            return {}

        _SELLER_INFO_CACHE[self._api_key] = (time.time(), resp)
        self._write_disk_cache(resp)
        return resp

    def _get_cached(self, allow_stale: bool = False) -> dict | None:
        cached = _SELLER_INFO_CACHE.get(self._api_key)
        if cached is None:
            cached = self._read_disk_cache()
            if cached is not None:
                _SELLER_INFO_CACHE[self._api_key] = cached
        if cached is None:
            return None
        ts, payload = cached
        if (time.time() - ts) >= _SELLER_INFO_TTL_SECONDS and not allow_stale:
            return None
        return payload

    def _cache_key(self) -> str:
        return hashlib.sha256(self._api_key.encode("utf-8")).hexdigest()

    def _read_disk_cache(self) -> tuple[float, dict] | None:
        if not _SELLER_INFO_CACHE_PATH.exists():
            return None
        try:
            payload = json.loads(_SELLER_INFO_CACHE_PATH.read_text(encoding="utf-8"))
            item = payload.get(self._cache_key())
            if not isinstance(item, dict):
                return None
            ts = float(item.get("ts", 0))
            data = item.get("data")
            if not isinstance(data, dict):
                return None
            return ts, data
        except Exception as exc:
            logger.warning(f"SellerInfoService: could not read disk cache ({exc})")
            return None

    def _write_disk_cache(self, payload: dict) -> None:
        try:
            _SELLER_INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            cache_data: dict[str, dict] = {}
            if _SELLER_INFO_CACHE_PATH.exists():
                try:
                    existing = json.loads(_SELLER_INFO_CACHE_PATH.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        cache_data = existing
                except Exception:
                    cache_data = {}
            cache_data[self._cache_key()] = {"ts": time.time(), "data": payload}
            _SELLER_INFO_CACHE_PATH.write_text(
                json.dumps(cache_data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"SellerInfoService: could not write disk cache ({exc})")

    def _recent_attempt(self) -> bool:
        return self._remaining_wait() > 0

    def _remaining_wait(self) -> float:
        payload = self._read_disk_payload()
        if payload is None:
            return 0.0
        item = payload.get(self._cache_key())
        if not isinstance(item, dict):
            return 0.0
        attempt_ts = float(item.get("attempt_ts", 0) or 0)
        next_allowed_at = float(item.get("next_allowed_at", 0) or 0)
        deadline = max(attempt_ts + interval(self._api_key, self._PATH), next_allowed_at)
        return max(0.0, deadline - time.time())

    def _write_last_attempt(self) -> None:
        try:
            _SELLER_INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload = self._read_disk_payload() or {}
            key = self._cache_key()
            item = payload.get(key)
            if not isinstance(item, dict):
                item = {}
            item["attempt_ts"] = time.time()
            payload[key] = item
            _SELLER_INFO_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"SellerInfoService: could not persist last attempt ({exc})")

    def _write_rate_limit_deadline(self, retry_after: float | None) -> None:
        if retry_after is None:
            return
        try:
            _SELLER_INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload = self._read_disk_payload() or {}
            key = self._cache_key()
            item = payload.get(key)
            if not isinstance(item, dict):
                item = {}
            item["next_allowed_at"] = time.time() + retry_after
            payload[key] = item
            _SELLER_INFO_CACHE_PATH.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning(f"SellerInfoService: could not persist rate-limit deadline ({exc})")

    def _read_disk_payload(self) -> dict[str, dict] | None:
        if not _SELLER_INFO_CACHE_PATH.exists():
            return None
        try:
            payload = json.loads(_SELLER_INFO_CACHE_PATH.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
        except Exception as exc:
            logger.warning(f"SellerInfoService: could not read disk cache ({exc})")
            return None

    async def _fetch_remote(self) -> dict:
        async with WBClient(self._api_key, settings.wb_common_base_url,
                            max_retry_wait_seconds=0) as client:
            data = await client.get(self._PATH)
            if not isinstance(data, dict):
                raise ValueError("WB returned malformed seller identity")
            return data
