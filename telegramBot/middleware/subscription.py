"""
Subscription check middleware.

Injects ``subscription`` (the current active Subscription ORM object or None)
and ``has_active_subscription`` (bool) into the handler data dict.

Handlers can read these values without hitting the database themselves.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy import select

from config import settings
from database.models import Subscription, SubscriptionStatus, User
from database.session import get_session
from services.client_runtime import ensure_telegram_client


class SubscriptionMiddleware(BaseMiddleware):
    """
    For every update that has an identified user:
    1. Ensure the user row exists in the database (upsert).
    2. Look up the latest active subscription.
    3. Inject ``subscription`` and ``has_active_subscription`` into ``data``.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")

        if tg_user is None:
            data["subscription"] = None
            data["has_active_subscription"] = False
            return await handler(event, data)

        async with get_session() as session:
            # ── Upsert user ───────────────────────────────────────────────────
            user = await session.get(User, tg_user.id)
            is_new_user = user is None
            if user is None:
                user = User(
                    id=tg_user.id,
                    telegram_id=tg_user.id,
                    username=tg_user.username,
                    first_name=tg_user.first_name,
                    last_name=tg_user.last_name,
                    language_code=tg_user.language_code,
                )
                session.add(user)
            else:
                # Refresh mutable fields in case the user changed their name
                user.username = tg_user.username
                user.first_name = tg_user.first_name
                user.last_name = tg_user.last_name

            display_name = " ".join(
                part for part in [tg_user.first_name, tg_user.last_name] if part
            ).strip() or tg_user.username or str(tg_user.id)
            db_client = await ensure_telegram_client(
                session,
                telegram_id=tg_user.id,
                username=tg_user.username,
                display_name=display_name,
            )

            await session.flush()  # assigns PK if new

            if settings.is_free_mode:
                data["db_user"] = user
                data["db_client"] = db_client
                data["db_session"] = session
                data["is_new_user"] = is_new_user
                data["subscription"] = None
                data["has_active_subscription"] = True
                return await handler(event, data)

            # ── Fetch active subscription ─────────────────────────────────────
            now = datetime.now(tz=timezone.utc)
            stmt = (
                select(Subscription)
                .where(
                    Subscription.user_id == tg_user.id,
                    Subscription.status == SubscriptionStatus.ACTIVE,
                    Subscription.expires_at > now,
                )
                .order_by(Subscription.expires_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            subscription: Subscription | None = result.scalar_one_or_none()

            data["db_user"] = user
            data["is_new_user"] = is_new_user
            data["subscription"] = subscription
            data["has_active_subscription"] = subscription is not None

        return await handler(event, data)
