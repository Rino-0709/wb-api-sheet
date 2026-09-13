from __future__ import annotations

from dataclasses import dataclass
import asyncio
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

    async def _post(self, path: str, **kwargs) -> BackendResult:
        if self._session is None:
            raise RuntimeError("BackendService not started")
        try:
            async with self._session.post(self._base_url + path, **kwargs) as resp:
                if not 200 <= resp.status < 300:
                    # Do not echo upstream payloads that may contain credentials.
                    messages = {409: "Конфликт: укажите client_id из /cabinets или проверьте активные задачи.",
                                404: "Кабинет не найден.", 401: "Ошибка авторизации API.",
                                403: "Недостаточно прав API.", 422: "Проверьте параметры запроса."}
                    return BackendResult(False, messages.get(resp.status, f"Ошибка сервера HTTP {resp.status}."))
                data = await resp.json()
                if not isinstance(data, dict):
                    return BackendResult(False, "Некорректный ответ сервера.")
                accepted = data.get("accepted", True) is not False
                return BackendResult(accepted, str(data.get("message") or "Запрос принят. Подготовка выполняется в фоне."),
                                     sheet_url=data.get("sheet_url"))
        except (asyncio.TimeoutError, aiohttp.ClientError):
            return BackendResult(False, "Нет подтверждения от сервера. Проверьте /active и /cabinets перед повтором: запрос мог быть принят.")
        except (ValueError, TypeError):
            return BackendResult(False, "Некорректный ответ сервера. Проверьте статус перед повтором.")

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
        return await self._post("/api/v1/sheets/create", json=payload)

    async def trigger_update(self, *, telegram_id: int, client_id: int | None = None) -> BackendResult:
        if self._session is None:
            raise RuntimeError("BackendService not started")
        return await self._post(f"/api/v1/admin/trigger/{telegram_id}",
                                params={"client_id": client_id} if client_id is not None else {})
