"""Durable seller/endpoint quotas, independent of workbook/job lifetimes.

A reservation is committed BEFORE HTTP, including failed/cancelled attempts.
Successful pages of an unfinished stream can be replayed without using WB quota.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
import hashlib
import json
import math
import re

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from database.models import WBRequestBudget, WBRequestPage
from database.session import get_session
from services.wildberries.token_tier import WB_TOKEN_BASIC
from services.wildberries.access import effective_token_tier

# (Basic interval, Personal/Service interval), seconds. No burst is consumed.
INTERVALS = {
    "/api/analytics/v3/sales-funnel/products": (1800, 20),
    "/api/v1/supplier/orders": (10800, 60),
    "/api/v1/supplier/sales": (7200, 60),
    "/adv/v1/promotion/count": (900, .2),
    "/api/advert/v2/adverts": (3600, .2),
    "/adv/v3/fullstats": (3600, 20),
    "/api/v1/warehouse_remains": (900, 60),
    "/api/v1/warehouse_remains/tasks/{task_id}/status": (900, 5),
    "/api/v1/warehouse_remains/tasks/{task_id}/download": (900, 60),
    "/api/finance/v1/sales-reports/detailed": (43200, 60),
    "/api/v1/feedbacks": (720, 1 / 3),
    "/api/v1/seller-info": (86400, 60),
    "/api/v1/paid_storage": (3600, 60),
    "/api/v1/paid_storage/tasks/{task_id}/status": (1800, 5),
    "/api/v1/paid_storage/tasks/{task_id}/download": (1800, 60),
    # Reference data: conservative 60 s floor until fresh full specs are available.
    "/api/v1/tariffs/box": (60, 60),
    "/api/v1/tariffs/pallet": (60, 60),
    "/api/v1/tariffs/commission": (60, 60),
    "/api/v1/tariffs/return": (60, 60),
    "/api/v3/warehouses": (.4, .2),
    "/api/v3/stocks/{warehouse_id}": (.4, .2),
}
_SCOPE: ContextVar[str | None] = ContextVar("wb_page_scope", default=None)


def endpoint(path: str) -> str:
    path = re.sub(r"/tasks/[^/]+/", "/tasks/{task_id}/", path.rstrip("/"))
    return re.sub(r"/api/v3/stocks/[^/]+$", "/api/v3/stocks/{warehouse_id}", path)


def interval(api_key: str, path: str) -> float:
    pair = INTERVALS.get(endpoint(path), (0, 0))
    return pair[0 if effective_token_tier(api_key) == WB_TOKEN_BASIC else 1]


def seller_key(api_key: str) -> str:
    # JWT decoding is only for quota grouping, NEVER for authentication.
    try:
        part = api_key.split(".")[1]
        sid = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("sid")
        if isinstance(sid, str) and sid.strip():
            return "seller:" + sid.strip().lower()
    except (ValueError, IndexError, AttributeError, TypeError):
        pass
    return "token:" + hashlib.sha256(api_key.encode()).hexdigest()


def budget_key(api_key: str, base_url: str, method: str, path: str) -> str:
    value = [seller_key(api_key), base_url.rstrip("/"), method.upper(), endpoint(path)]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


async def reserve(key: str, seconds: float) -> float:
    """Return wait seconds, or commit a slot and return zero. Fail closed on DB errors."""
    async with get_session() as session:
        now = await session.scalar(select(func.clock_timestamp()))
        await session.execute(insert(WBRequestBudget).values(key=key, next_allowed_at=now)
                              .on_conflict_do_nothing(index_elements=["key"]))
        row = await session.scalar(select(WBRequestBudget).where(WBRequestBudget.key == key).with_for_update())
        now = await session.scalar(select(func.clock_timestamp()))
        wait = (row.next_allowed_at - now).total_seconds()
        if wait > 0:
            return wait
        row.next_allowed_at = now + timedelta(seconds=seconds)
    return 0


async def defer(key: str, seconds: float) -> None:
    if not math.isfinite(seconds) or seconds < 0:
        return
    async with get_session() as session:
        deadline = func.clock_timestamp() + timedelta(seconds=seconds)
        statement = insert(WBRequestBudget).values(key=key, next_allowed_at=deadline)
        await session.execute(statement.on_conflict_do_update(
            index_elements=["key"], set_={"next_allowed_at": func.greatest(WBRequestBudget.next_allowed_at, deadline)}))


@contextmanager
def replay_scope(scope: str):
    token = _SCOPE.set(scope)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def in_stream() -> bool:
    return _SCOPE.get() is not None


def page_key(api_key, base_url, method, path, params, body) -> str:
    # Only unfinished background operations use replay; identity verification never does.
    value = [seller_key(api_key), base_url, method, path, params, body]
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def read_page(key: str):
    scope = _SCOPE.get()
    if scope is None:
        return None
    async with get_session() as session:
        row = await session.get(WBRequestPage, (scope, key))
        return row.payload if row else None


async def save_page(key: str, data) -> None:
    scope = _SCOPE.get()
    if scope is None:
        return
    async with get_session() as session:
        await session.execute(insert(WBRequestPage).values(scope=scope, key=key, payload={"data": data})
                              .on_conflict_do_nothing(index_elements=["scope", "key"]))


async def clear_pages(scope: str) -> None:
    async with get_session() as session:
        await session.execute(delete(WBRequestPage).where(WBRequestPage.scope == scope))


async def discard_page(key: str) -> None:
    """Invalidate only one response, never its seller's rate-limit reservation."""
    scope = _SCOPE.get()
    if scope is not None:
        async with get_session() as session:
            await session.execute(delete(WBRequestPage).where(
                WBRequestPage.scope == scope, WBRequestPage.key == key))


async def mark_uncertain_page(key: str, retry_at: float) -> None:
    scope = _SCOPE.get()
    if scope is not None:
        async with get_session() as session:
            stmt = insert(WBRequestPage).values(scope=scope, key=key,
                payload={"data": None, "retry_at": retry_at})
            await session.execute(stmt.on_conflict_do_update(
                index_elements=["scope", "key"], set_={"payload": stmt.excluded.payload}))
