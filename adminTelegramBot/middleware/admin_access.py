from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from config import settings


class AdminAccessMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        username = (user.username or "").lower()
        allowed = username in settings.admin_usernames or user.id in settings.admin_ids
        if not allowed:
            if hasattr(event, "answer"):
                await event.answer("Нет доступа к админ-боту.")
            return None
        return await handler(event, data)
