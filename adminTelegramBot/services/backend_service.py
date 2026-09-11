from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import aiohttp

from config import settings


@dataclass
class BackendResult:
    success: bool
    message: str
    sheet_url: Optional[str] = None


class BackendService:
    def __init__(self) -> None:
        self._base_url = settings.backend_url.rstrip("/")
        self._api_key = settings.backend_api_key.get_secret_value()
        self._session: Optional[aiohttp.ClientSession] = None

    async def start(self) -> None:
        self._session = aiohttp.ClientSession(
            headers={"X-API-Key": self._api_key, "Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=60),
        )

    async def stop(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def create_sheet(
        self,
        *,
        telegram_id: int,
        encrypted_wb_key: str,
        platform_username: str | None = None,
        display_name: str | None = None,
    ) -> BackendResult:
        if self._session is None:
            raise RuntimeError("BackendService not started")
        payload = {
            "user_id": telegram_id,
            "wb_api_key_encrypted": encrypted_wb_key,
            "platform_username": platform_username,
            "display_name": display_name,
            "cabinet_name": display_name or f"Кабинет {telegram_id}",
        }
        async with self._session.post(f"{self._base_url}/api/v1/sheets/create", json=payload) as resp:
            text = await resp.text()
            if resp.status != 200:
                return BackendResult(False, f"{resp.status}: {text[:300]}")
            data = await resp.json()
            return BackendResult(True, "ok", sheet_url=data.get("sheet_url"))

    async def trigger_update(self, *, telegram_id: int, client_id: int | None = None) -> BackendResult:
        if self._session is None:
            raise RuntimeError("BackendService not started")
        async with self._session.post(f"{self._base_url}/api/v1/admin/trigger/{telegram_id}", params={"client_id": client_id} if client_id is not None else {}) as resp:
            text = await resp.text()
            if resp.status != 200:
                return BackendResult(False, f"{resp.status}: {text[:300]}")
            return BackendResult(True, text[:300] or "accepted")
