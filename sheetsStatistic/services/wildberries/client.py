"""
Base async HTTP client for all Wildberries API calls.

Handles:
- Bearer token auth
- Rate limiting (429 back-off with exponential retry)
- Common error handling
- Separate clients per WB sub-domain
"""

from __future__ import annotations

import asyncio
import math
from urllib.parse import urlsplit
from typing import Any, Optional

import aiohttp
from loguru import logger

from services.wildberries import request_budget
from services import nightly_window
from config import settings
from services.wildberries.access import service_secret_for, WBServiceConfigurationError

_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 5
_BASE_BACKOFF = 2.0   # seconds
_MARKETPLACE_STATUS_WEIGHTS = {409: 10}  # WB docs: 409 counts as 10 requests
_SERVICE_HOSTS = {
    "common-api.wildberries.ru", "statistics-api.wildberries.ru",
    "seller-analytics-api.wildberries.ru", "advert-api.wildberries.ru",
    "finance-api.wildberries.ru", "feedbacks-api.wildberries.ru",
    "marketplace-api.wildberries.ru",
}


class WBRetryLaterError(RuntimeError):
    def __init__(
        self,
        *,
        method: str,
        path: str,
        status: int,
        retry_after_seconds: float,
        url: str,
    ) -> None:
        self.method = method
        self.path = path
        self.status = status
        self.retry_after_seconds = retry_after_seconds
        self.url = url
        super().__init__(
            f"WB API {method} {path} -> {status}, retry after {retry_after_seconds:.1f}s. URL={url}"
        )


def _retry_wait_seconds(resp: aiohttp.ClientResponse, attempt: int) -> float:
    if resp.status == 429:
        retry_header = (resp.headers.get("X-Ratelimit-Retry")
                        or resp.headers.get("Retry-After") or resp.headers.get("X-Ratelimit-Reset"))
        if retry_header:
            try:
                value = float(retry_header)
                if math.isfinite(value):
                    return max(value, 1.0)
            except ValueError:
                pass
        return 22.0
    return _BASE_BACKOFF ** attempt


def _rate_limit_context(resp: aiohttp.ClientResponse) -> str:
    remaining = resp.headers.get("X-Ratelimit-Remaining", "")
    retry_after = (
        resp.headers.get("X-Ratelimit-Retry")
        or resp.headers.get("X-Ratelimit-Reset")
        or ""
    )
    limit = resp.headers.get("X-Ratelimit-Limit", "")
    parts: list[str] = []
    if limit:
        parts.append(f"limit={limit}")
    if remaining:
        parts.append(f"remaining={remaining}")
    if retry_after:
        parts.append(f"retry={retry_after}")
    return ", ".join(parts)


def _wb_alert_auth_failure(status_code: int, url: str) -> None:
    """Подаёт алёрт админу про 401/403 от WB API. Best-effort, не падает."""
    try:
        import asyncio

        from database.models import AdminEventLevel, AdminEventType
        from services.alerts import raise_admin_alert

        title = (
            "WB API: ключ не авторизован (401)"
            if status_code == 401
            else "WB API: 403 Forbidden — ключу не хватает прав"
        )
        coro = raise_admin_alert(
            event_type=AdminEventType.AUTH_TOKEN_FAILED,
            title=title,
            message=(
                f"WB API вернул {status_code} на {url}.\n\n"
                f"Что делать: проверить и при необходимости перевыпустить "
                f"WB API key (Кабинет продавца → Настройки → Доступ к API)."
            ),
            level=AdminEventLevel.CRITICAL,
            source="wildberries.client",
            dedup_key=f"wb_api_{status_code}",
        )
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            asyncio.run(coro)
    except Exception:
        pass


class WBClient:
    """
    Async HTTP client for a single Wildberries API base URL.

    Usage
    -----
        async with WBClient(api_key, settings.wb_statistics_base_url) as client:
            data = await client.get("/api/v1/supplier/sales", params={"dateFrom": "..."})
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        *,
        max_retry_wait_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        self._uses_service_secret = False
        self._max_retry_wait_seconds = max_retry_wait_seconds

    # ── Context manager ───────────────────────────────────────────────────────

    async def __aenter__(self) -> "WBClient":
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": settings.wb_user_agent,
        }
        secret = service_secret_for(self._api_key)
        if secret:
            url = urlsplit(self._base_url)
            if (url.scheme != "https" or url.hostname not in _SERVICE_HOSTS
                    or url.port not in {None, 443} or url.username or url.password
                    or url.path not in {"", "/"} or url.query or url.fragment):
                raise WBServiceConfigurationError("Service credentials require an approved WB HTTPS host")
            headers["X-Client-Secret"] = secret
        self._uses_service_secret = bool(secret)
        self._session = aiohttp.ClientSession(
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=120),
        )
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # ── Public request methods ────────────────────────────────────────────────

    async def get(
        self,
        path: str,
        params: Optional[dict[str, Any]] = None,
    ) -> Any:
        return await self._request("GET", path, params=params)

    async def post(
        self,
        path: str,
        json: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> Any:
        return await self._request("POST", path, json=json, params=params)

    # ── Internal retry loop ───────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json: Optional[dict[str, Any]] = None,
    ) -> Any:
        if self._session is None:
            raise RuntimeError("WBClient must be used as async context manager")
        nightly_window.check()

        url = f"{self._base_url}{path}"
        last_exc: Optional[Exception] = None
        gap = request_budget.interval(self._api_key, path)
        if settings.wb_service_limits_enabled and not gap:
            raise WBServiceConfigurationError("WB endpoint has no reviewed quota; request not sent")
        bucket = request_budget.budget_key(self._api_key, self._base_url, method, path)
        page = request_budget.page_key(self._api_key, self._base_url, method, path, params, json)
        # Finance already persists its single-page cursor; never replay a stalled page.
        replayable = (not path.rstrip("/").endswith("/status")
                      and path.rstrip("/") != "/api/finance/v1/sales-reports/detailed")
        cached = await request_budget.read_page(page) if replayable else None
        fullstats = path.rstrip("/") == "/adv/v3/fullstats"
        if fullstats and cached is not None and cached.get("data") is None:
            import time
            remaining = float(cached.get("retry_at") or 0) - time.time()
            if remaining > 0:
                raise WBRetryLaterError(method=method, path=path, status=200,
                                        retry_after_seconds=remaining, url=url)
            # Keep the marker for fair batch ordering until an actual retry is allowed.
            if not cached.get("retry_at"):
                await request_budget.discard_page(page)
            cached = None
        if cached is not None:
            return cached["data"]

        for attempt in range(1, _MAX_RETRIES + 1):
            nightly_window.check()
            if gap:
                while True:
                    nightly_window.check()
                    wait = await request_budget.reserve(bucket, gap)
                    if not wait:
                        break
                    if request_budget.in_stream() or (
                        self._max_retry_wait_seconds is not None and wait > self._max_retry_wait_seconds
                    ):
                        raise WBRetryLaterError(method=method, path=path, status=0,
                                                retry_after_seconds=wait, url=url)
                    await asyncio.sleep(wait)
            try:
                if fullstats:
                    await request_budget.discard_page(page)
                nightly_window.check()
                async with self._session.request(
                    method, url, params=params, json=json, allow_redirects=False
                ) as resp:
                    rate_ctx = _rate_limit_context(resp)
                    if resp.status in _RETRY_STATUSES:
                        wait = _retry_wait_seconds(resp, attempt)
                        if resp.status == 429 and gap:
                            wait = max(wait, gap)
                            await request_budget.defer(bucket, wait)
                        if rate_ctx:
                            logger.warning(
                                f"WB rate-limit context for {method} {path}: {rate_ctx}"
                            )
                        if (
                            request_budget.in_stream() or (
                                self._max_retry_wait_seconds is not None
                                and wait > self._max_retry_wait_seconds
                            )
                        ):
                            raise WBRetryLaterError(
                                method=method,
                                path=path,
                                status=resp.status,
                                retry_after_seconds=wait,
                                url=url,
                            )
                        logger.warning(
                            f"WB API {method} {path} → {resp.status}, "
                            f"retry {attempt}/{_MAX_RETRIES} in {wait:.1f}s"
                        )
                        await asyncio.sleep(wait)
                        continue

                    if resp.status == 401:
                        if self._uses_service_secret:
                            # WB cannot tell us which member of the pair was revoked.
                            # Do not mark every seller key invalid for one shared-secret failure.
                            raise WBServiceConfigurationError(
                                "WB rejected service/seller credentials (401); operator must check both keys"
                            )
                        _wb_alert_auth_failure(401, url)
                        raise PermissionError(
                            f"WB API 401 Unauthorized — check API key. URL={url}"
                        )
                    if resp.status == 403:
                        _wb_alert_auth_failure(403, url)
                        raise PermissionError(
                            f"WB API 403 Forbidden — key lacks required permissions. URL={url}"
                        )

                    if resp.status == 400:
                        body = await resp.text()
                        raise RuntimeError(
                            f"WB API 400 Bad Request: {body}. URL={url}"
                        )
                    if resp.status == 409:
                        body = await resp.text()
                        weight = _MARKETPLACE_STATUS_WEIGHTS[409]
                        if gap and urlsplit(self._base_url).hostname == "marketplace-api.wildberries.ru":
                            await request_budget.defer(bucket, gap * weight)
                        if rate_ctx:
                            logger.warning(
                                f"WB rate-limit context for {method} {path}: {rate_ctx}"
                            )
                        raise RuntimeError(
                            f"WB API 409 Conflict: {body}. URL={url}. "
                            f"For Marketplace rate accounting this counts as {weight} requests."
                        )

                    if 300 <= resp.status < 400:
                        raise RuntimeError("Unexpected WB redirect; credentials were not forwarded")
                    resp.raise_for_status()

                    # Some WB endpoints return empty body on success
                    if resp.status == 204:
                        if replayable:
                            await request_budget.save_page(page, [])
                        return []
                    content_type = resp.content_type or ""
                    if "json" in content_type:
                        data = await resp.json()
                        if fullstats and data is None:
                            import time
                            await request_budget.mark_uncertain_page(page, time.time() + max(gap, 60))
                            logger.warning(
                                "Advertising fullstats returned JSON null (HTTP {}); "
                                "not cached, retry deferred without changing existing data",
                                resp.status,
                            )
                            raise WBRetryLaterError(
                                method=method, path=path, status=resp.status,
                                retry_after_seconds=max(gap, 60), url=url,
                            )
                        if replayable:
                            await request_budget.save_page(page, data)
                        return data
                    text = await resp.text()
                    if replayable:
                        await request_budget.save_page(page, text or {})
                    return text or {}

            except (aiohttp.ClientConnectionError, aiohttp.ServerTimeoutError) as exc:
                wait = _BASE_BACKOFF ** attempt
                logger.warning(
                    f"WB API network error {method} {path}: {exc} — "
                    f"retry {attempt}/{_MAX_RETRIES} in {wait:.1f}s"
                )
                last_exc = exc
                if request_budget.in_stream():
                    raise WBRetryLaterError(method=method, path=path, status=0,
                                            retry_after_seconds=max(wait, gap), url=url) from exc
                await asyncio.sleep(wait)

        raise RuntimeError(
            f"WB API {method} {path} failed after {_MAX_RETRIES} retries: {last_exc}"
        )
