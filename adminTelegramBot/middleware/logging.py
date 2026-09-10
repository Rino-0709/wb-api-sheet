from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update
from loguru import logger


class LoggingMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update: Update | None = data.get("event_update")
        user = data.get("event_from_user")
        uid = user.id if user else "unknown"
        uname = f"@{user.username}" if user and user.username else "no_username"
        logger.debug(f"[admin {uid} {uname}] {update.event_type if update else 'unknown'}")
        return await handler(event, data)
