"""
HTTP client for communicating with the sheetsStatistic backend service.

The backend receives the encrypted WB API key and user_id, creates a
Google Sheet, and returns the sheet URL.

All requests carry an ``X-API-Key`` header for simple authentication.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Optional

import aiohttp
from loguru import logger

from config import settings


@dataclass
class SheetCreationResult:
    success: bool
    sheet_url: Optional[str] = None
    existing_sheet: bool = False
    cabinet_id: int | None = None
    cabinet_name: str | None = None
    link_available_at: str | None = None
    error: Optional[str] = None
    error_code: str | None = None
    retry_at: str | None = None


@dataclass
class SheetStatusResult:
    success: bool
    cabinet_id: int | None = None
    cabinet_name: str | None = None
    link_available_at: str | None = None
    sheet_url: Optional[str] = None
    spreadsheet_id: Optional[str] = None
    sheet_runtime_status: Optional[str] = None
    share_ready: bool = False
    is_active: bool = False
    needs_key_refresh: bool = False
    apps_script_configured: bool = False
    error: Optional[str] = None


@dataclass
class AccountDeletionResult:
    success: bool
    deleted: bool = False
    error: Optional[str] = None


class BackendService:
    """Async HTTP client for the sheetsStatistic service."""

    def __init__(self) -> None:
        self._base_url = settings.backend_url.rstrip("/")
        self._api_key = settings.backend_api_key.get_secret_value()
        self._session: Optional[aiohttp.ClientSession] = None

    # ── Session lifecycle ─────────────────────────────────────────────────────

    async def start(self) -> None:
        """Create the shared aiohttp session. Call once at startup."""
        if self._session and not self._session.closed:
            return
        self._session = aiohttp.ClientSession(
            headers={
                "X-API-Key": self._api_key,
                "Content-Type": "application/json",
            },
            timeout=aiohttp.ClientTimeout(total=30),
        )
        logger.info("BackendService HTTP session started")

    async def stop(self) -> None:
        """Close the shared aiohttp session. Call on shutdown."""
        if self._session and not self._session.closed:
            await self._session.close()
            logger.info("BackendService HTTP session closed")

    # ── Public API ────────────────────────────────────────────────────────────

    async def digest_request(self, path: str, *, method: str = "GET") -> dict:
        await self.start()
        async with self._session.request(
            method, f"{self._base_url}/api/v1/daily-digest/{path}"
        ) as response:
            response.raise_for_status()
            return await response.json()

    async def create_sheet(
        self,
        user_id: int,
        encrypted_wb_key: str,
        *,
        platform_username: str | None = None,
        display_name: str | None = None,
        cabinet_name: str = "",
        cabinet_id: int | None = None,
        key_received_at: str | None = None,
    ) -> SheetCreationResult:
        """
        Send the encrypted WB API key to the backend and get back a sheet URL.

        The backend is responsible for:
        1. Decrypting the key.
        2. Calling the WB Statistics API.
        3. Creating / updating the Google Sheet.
        4. Returning the Google Sheet URL.
        """
        if self._session is None:
            await self.start()

        payload = {
            "user_id": user_id,
            "wb_api_key_encrypted": encrypted_wb_key,
            "platform_username": platform_username,
            "display_name": display_name,
            "cabinet_name": cabinet_name,
            "cabinet_id": cabinet_id,
            "key_received_at": key_received_at,
        }

        logger.info(f"Sending create_sheet request to backend for user_id={user_id}")

        try:
            async with self._session.post(
                f"{self._base_url}/api/v1/sheets/create",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=180),
            ) as resp:
                if resp.status == 200:
                    data: dict = await resp.json()
                    sheet_url: str = data["sheet_url"]
                    logger.info(
                        f"Backend returned sheet_url for user_id={user_id}: {sheet_url}"
                    )
                    return SheetCreationResult(
                        success=True,
                        sheet_url=sheet_url,
                        existing_sheet=bool(data.get("existing_sheet")),
                        cabinet_id=data.get("cabinet_id"),
                        cabinet_name=data.get("cabinet_name"),
                        link_available_at=data.get("link_available_at"),
                    )
                else:
                    text = await resp.text()
                    try:
                        payload = json.loads(text)
                        detail = payload.get("detail") if isinstance(payload, dict) else None
                    except ValueError:
                        detail = None
                    expected_code = {429: "WB_IDENTITY_RATE_LIMITED", 503: "WB_IDENTITY_UNAVAILABLE"}.get(resp.status)
                    if expected_code and isinstance(detail, dict) and detail.get("code") == expected_code:
                        return SheetCreationResult(
                            success=False, error="WB identity verification deferred",
                            error_code=expected_code,
                            retry_at=detail.get("retry_at") if isinstance(detail.get("retry_at"), str) else None,
                        )
                    if resp.status == 409 and isinstance(detail, dict) and detail.get("code") == "CABINET_ALREADY_CONNECTED":
                        return SheetCreationResult(
                            success=False,
                            error="Cabinet already connected",
                            error_code="CABINET_ALREADY_CONNECTED",
                        )
                    logger.error(
                        f"Backend error {resp.status} for user_id={user_id}: {text}"
                    )
                    return SheetCreationResult(
                        success=False,
                        error=f"Backend returned {resp.status}: {text[:200]}",
                    )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.error(f"Network error calling backend for user_id={user_id}: {exc}")
            return SheetCreationResult(success=False, error=str(exc))

    async def get_sheet_status(self, user_id: int, cabinet_id: int | None = None) -> SheetStatusResult:
        if self._session is None:
            await self.start()

        try:
            async with self._session.get(
                f"{self._base_url}/api/v1/sheets/status/{user_id}",
                params={"cabinet_id": cabinet_id} if cabinet_id is not None else {},
            ) as resp:
                if resp.status == 200:
                    data: dict = await resp.json()
                    return SheetStatusResult(
                        success=True,
                        sheet_url=data.get("sheet_url"),
                        spreadsheet_id=data.get("spreadsheet_id"),
                        cabinet_id=data.get("cabinet_id"),
                        cabinet_name=data.get("cabinet_name"),
                        link_available_at=data.get("link_available_at"),
                        sheet_runtime_status=data.get("sheet_runtime_status"),
                        share_ready=bool(data.get("share_ready")),
                        is_active=bool(data.get("is_active")),
                        needs_key_refresh=bool(data.get("needs_key_refresh")),
                        apps_script_configured=bool(data.get("apps_script_configured")),
                    )
                text = await resp.text()
                logger.error(
                    f"Backend status error {resp.status} for user_id={user_id}: {text}"
                )
                return SheetStatusResult(
                    success=False,
                    error=f"Backend returned {resp.status}: {text[:200]}",
                )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.error(f"Network error calling backend status for user_id={user_id}: {exc}")
            return SheetStatusResult(success=False, error=str(exc))

    async def list_cabinets(self, user_id: int) -> list[dict] | None:
        if self._session is None:
            await self.start()
        try:
            async with self._session.get(f"{self._base_url}/api/v1/sheets/cabinets/{user_id}") as resp:
                if resp.status != 200:
                    return None
                return (await resp.json()).get("items", [])
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None

    async def delete_cabinet(self, user_id: int, cabinet_id: int) -> AccountDeletionResult:
        """Delete one cabinet without touching the bot profile or other cabinets."""
        if self._session is None:
            await self.start()
        try:
            async with self._session.post(
                f"{self._base_url}/api/v1/sheets/delete-cabinet",
                json={"user_id": user_id, "cabinet_id": cabinet_id},
                timeout=aiohttp.ClientTimeout(total=180),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    deleted = data.get("deleted") is True and data.get("cabinet_id") == cabinet_id
                    return AccountDeletionResult(success=deleted, deleted=deleted)
                return AccountDeletionResult(success=False, error=f"HTTP {resp.status}")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("Cabinet deletion not confirmed cabinet={} error={}", cabinet_id, type(exc).__name__)
            return AccountDeletionResult(success=False, error=type(exc).__name__)

    async def delete_account(self, user_id: int) -> AccountDeletionResult:
        """Permanently remove a free-service account and its data."""
        if self._session is None:
            await self.start()

        try:
            async with self._session.post(
                f"{self._base_url}/api/v1/sheets/delete-account",
                json={"user_id": user_id, "service_mode": "free_rnp"},
                timeout=aiohttp.ClientTimeout(total=180),
            ) as resp:
                if resp.status == 200:
                    data: dict = await resp.json()
                    return AccountDeletionResult(
                        success=True,
                        deleted=bool(data.get("deleted")),
                    )
                text = await resp.text()
                logger.error(
                    f"Backend account deletion error {resp.status} "
                    f"for user_id={user_id}: {text}"
                )
                return AccountDeletionResult(
                    success=False,
                    error=f"Backend returned {resp.status}: {text[:200]}",
                )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.error(
                f"Network error deleting account for user_id={user_id}: {exc}"
            )
            return AccountDeletionResult(success=False, error=str(exc))
