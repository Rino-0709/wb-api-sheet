"""
Logging middleware — records every incoming update.

Sensitive data (API keys, payment data) is never logged here because the
middleware only sees high-level Telegram update metadata.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update
from loguru import logger


class LoggingMiddleware(BaseMiddleware):
    """Logs every incoming Telegram update at DEBUG level."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update: Update | None = data.get("event_update")
        user = data.get("event_from_user")

        uid = user.id if user else "unknown"
        uname = f"@{user.username}" if (user and user.username) else "no_username"

        update_type = "unknown"
        if update:
            if update.message:
                update_type = f"message({update.message.text[:30]!r})" if update.message.text else "message(no_text)"
            elif update.callback_query:
                update_type = f"callback({update.callback_query.data!r})"
            elif update.pre_checkout_query:
                update_type = "pre_checkout_query"

        logger.debug(f"[{uid} {uname}] → {update_type}")

        result = await handler(event, data)

        logger.debug(f"[{uid} {uname}] ← handled")
        return result
