"""
FastAPI dependencies — API key authentication.

The telegramBot calls sheetsStatistic with X-API-Key header.
Production bot credentials are separate from the spreadsheet signing key.
Legacy API_KEY authentication applies only when neither bot key is configured.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import select

from config import settings
from database.models import UserSheet
from database.session import get_session

_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=True)
_SHEET_TOKEN_PREFIX = "sheet.v1"
_request_times: dict[tuple[str, str], deque[float]] = defaultdict(deque)

_EXPENSIVE_SHEET_PATHS = {
    "/api/v1/sheets/refresh-planning",
    "/api/v1/sheets/refresh-plan-fact",
    "/api/v1/sheets/refresh-date-dependent",
    "/api/v1/sheets/refresh-rnp-store",
    "/api/v1/sheets/refresh-rnp-sku",
    "/api/v1/sheets/refresh-rnp-cluster",
}


async def verify_api_key(api_key: str = Security(_api_key_header)) -> str:
    keys = [settings.client_bot_api_key.get_secret_value(), settings.admin_bot_api_key.get_secret_value()]
    if not any(keys):
        keys = [settings.api_key.get_secret_value()]
    if not any(key and hmac.compare_digest(api_key.encode(), key.encode()) for key in keys):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid API key",
        )
    return api_key


async def verify_admin_api_key(api_key: str = Security(_api_key_header)) -> str:
    key = settings.admin_bot_api_key.get_secret_value()
    if not key and not settings.client_bot_api_key.get_secret_value():
        key = settings.api_key.get_secret_value()
    if not key or not hmac.compare_digest(api_key.encode(), key.encode()):
        raise HTTPException(status_code=403, detail="Invalid admin API key")
    return api_key


async def verify_client_api_key(api_key: str = Security(_api_key_header)) -> str:
    key = settings.client_bot_api_key.get_secret_value()
    if not key and not settings.admin_bot_api_key.get_secret_value():
        key = settings.api_key.get_secret_value()
    if not key or not hmac.compare_digest(api_key.encode(), key.encode()):
        raise HTTPException(status_code=403, detail="Invalid client API key")
    return api_key


def build_sheet_api_key(spreadsheet_id: str) -> str:
    """Build a stateless API token restricted to one spreadsheet."""
    normalized_id = str(spreadsheet_id or "").strip()
    if not normalized_id:
        raise ValueError("spreadsheet_id is required")
    encoded_id = base64.urlsafe_b64encode(normalized_id.encode()).decode().rstrip("=")
    message = f"{_SHEET_TOKEN_PREFIX}:{normalized_id}".encode()
    signature = hmac.new(
        settings.api_key.get_secret_value().encode(),
        message,
        hashlib.sha256,
    ).digest()
    encoded_signature = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    return f"{_SHEET_TOKEN_PREFIX}.{encoded_id}.{encoded_signature}"


async def verify_sheet_api_key(
    request: Request,
    api_key: str = Security(_api_key_header),
) -> str:
    """
    Authenticate Apps Script with a token scoped to its spreadsheet.

    The spreadsheet ID is read from the JSON body and must match the signed
    token. A leaked client token therefore cannot access another client or any
    bot/admin endpoint.
    """
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A JSON request body is required",
        )

    spreadsheet_id = str(body.get("spreadsheet_id") or "").strip()
    if not spreadsheet_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="spreadsheet_id is required",
        )

    expected = build_sheet_api_key(spreadsheet_id)
    legacy_key = settings.legacy_sheet_api_key.get_secret_value()
    legacy_is_active = bool(
        legacy_key
        and settings.legacy_sheet_api_key_expires_at > int(time.time())
        and hmac.compare_digest(api_key, legacy_key)
    )
    if not hmac.compare_digest(api_key, expected) and not legacy_is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API key is not valid for this spreadsheet",
        )

    async with get_session() as session:
        active_sheet = (
            await session.execute(
                select(UserSheet.id).where(
                    UserSheet.spreadsheet_id == spreadsheet_id,
                    UserSheet.is_active == True,
                )
            )
        ).scalar_one_or_none()
    if active_sheet is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Spreadsheet access has been disabled",
        )

    path = request.url.path
    _enforce_sheet_rate_limit(spreadsheet_id, path)
    return spreadsheet_id


def _enforce_sheet_rate_limit(spreadsheet_id: str, path: str) -> None:
    now = time.monotonic()
    if path in _EXPENSIVE_SHEET_PATHS:
        # Different sheet rebuilds are legitimate during one selector change.
        # Limit repeated abuse of one endpoint separately from the total budget.
        _consume_rate_limit(
            spreadsheet_id,
            bucket_name=f"refresh:{path}",
            limit=8,
            now=now,
        )
        _consume_rate_limit(
            spreadsheet_id,
            bucket_name="refresh:all",
            limit=30,
            now=now,
        )
        return

    _consume_rate_limit(
        spreadsheet_id,
        bucket_name="data",
        limit=120,
        now=now,
    )


def _consume_rate_limit(
    spreadsheet_id: str,
    *,
    bucket_name: str,
    limit: int,
    now: float,
) -> None:
    window_seconds = 60.0
    bucket = _request_times[(spreadsheet_id, bucket_name)]
    while bucket and bucket[0] <= now - window_seconds:
        bucket.popleft()
    if len(bucket) >= limit:
        retry_after = max(1, int(window_seconds - (now - bucket[0])) + 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Spreadsheet request limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    bucket.append(now)
