"""
Simple in-memory rate limiter middleware.

Limits each user to ``max_calls`` requests per ``window_seconds`` seconds.
Uses a dict of (user_id → deque[timestamp]) — no Redis required for MVP.

For production at scale, replace the in-memory store with Redis.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject
from loguru import logger


class RateLimitMiddleware(BaseMiddleware):
    """
    Soft rate limiter: drops (silently ignores) updates that exceed the limit
    and sends the user a friendly notice on the first violation.
    """

    def __init__(self, max_calls: int = 20, window_seconds: int = 60) -> None:
        self.max_calls = max_calls
        self.window = window_seconds
        # user_id → deque of unix timestamps of recent calls
        self._calls: dict[int, deque[float]] = defaultdict(deque)
        super().__init__()

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        uid: int = user.id
        now = time.monotonic()
        window_start = now - self.window

        timestamps = self._calls[uid]

        # Discard timestamps outside the current window
        while timestamps and timestamps[0] < window_start:
            timestamps.popleft()

        if len(timestamps) >= self.max_calls:
            logger.warning(
                f"Rate limit exceeded for user_id={uid}: "
                f"{len(timestamps)} calls in {self.window}s"
            )
            # Notify the user only if this is a Message (not callback spam)
            if isinstance(event, Message):
                await event.answer(
                    "⚠️ Слишком много запросов. Пожалуйста, подождите немного."
                )
            return None  # swallow the update

        timestamps.append(now)
        return await handler(event, data)
