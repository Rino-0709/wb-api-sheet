"""Persistent delayed Telegram notifications."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from loguru import logger
from sqlalchemy import select

from database.models import DelayedNotification, User
from database.session import get_session
from keyboards.inline import sheet_kb

SHEET_READY_AFTER_TOKEN_KIND = "sheet_ready_after_token"
POLL_INTERVAL_SECONDS = 60
MAX_SEND_ATTEMPTS = 10


async def schedule_sheet_ready_notification(
    *,
    user_id: int,
    sheet_url: str,
    due_at: datetime,
) -> None:
    """Create or move the 8-hour sheet-ready notification for a user."""
    payload = {"sheet_url": sheet_url}
    async with get_session() as session:
        result = await session.execute(
            select(DelayedNotification)
            .where(
                DelayedNotification.user_id == user_id,
                DelayedNotification.kind == SHEET_READY_AFTER_TOKEN_KIND,
                DelayedNotification.sent_at.is_(None),
            )
            .order_by(DelayedNotification.id.desc())
            .limit(1)
        )
        notification = result.scalar_one_or_none()
        if notification is None:
            session.add(
                DelayedNotification(
                    user_id=user_id,
                    kind=SHEET_READY_AFTER_TOKEN_KIND,
                    due_at=due_at,
                    payload_json=payload,
                )
            )
            return

        notification.due_at = due_at
        notification.payload_json = payload
        notification.delivery_error = None


async def run_delayed_notifications_loop(bot: Bot) -> None:
    """Poll and send due delayed notifications until cancelled."""
    logger.info("Delayed notification loop started")
    while True:
        try:
            await send_due_notifications(bot)
        except asyncio.CancelledError:
            logger.info("Delayed notification loop stopped")
            raise
        except Exception as exc:
            logger.exception(f"Delayed notification loop failed: {exc}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def send_due_notifications(bot: Bot) -> None:
    now = datetime.now(timezone.utc)
    async with get_session() as session:
        result = await session.execute(
            select(DelayedNotification)
            .where(
                DelayedNotification.sent_at.is_(None),
                DelayedNotification.due_at <= now,
            )
            .order_by(DelayedNotification.due_at.asc())
            .limit(25)
        )
        notifications = list(result.scalars().all())
        for notification in notifications:
            if notification.kind != SHEET_READY_AFTER_TOKEN_KIND:
                notification.delivery_error = "unknown notification kind"
                notification.sent_at = now
                continue

            user = await session.get(User, notification.user_id)
            payload = notification.payload_json or {}
            sheet_url = str(payload.get("sheet_url") or (user.sheet_url if user else "") or "").strip()
            if not sheet_url:
                notification.delivery_error = "sheet_url is missing"
                notification.due_at = now + timedelta(minutes=10)
                continue

            try:
                await bot.send_message(
                    chat_id=notification.user_id,
                    text=(
                        "🎉 <b>Ваша аналитическая таблица готова!</b>\n\n"
                        "Можно открывать её по кнопке ниже. Мы продолжим догружать свежие данные "
                        "и обновлять таблицу автоматически в фоне.\n\n"
                        "После первого открытия включите таблицу один раз по инструкции ниже."
                    ),
                    reply_markup=sheet_kb(sheet_url),
                    parse_mode="HTML",
                )
                notification.sent_at = now
                notification.delivery_error = None
                logger.info(f"Delayed sheet-ready notification sent to user_id={notification.user_id}")
            except Exception as exc:
                attempts = int((payload.get("attempts") or 0)) + 1
                payload["attempts"] = attempts
                notification.payload_json = payload
                notification.delivery_error = str(exc)
                if attempts >= MAX_SEND_ATTEMPTS:
                    notification.sent_at = now
                    logger.warning(
                        f"Delayed notification abandoned for user_id={notification.user_id}: {exc}"
                    )
                else:
                    notification.due_at = now + timedelta(minutes=10)
                    logger.warning(
                        f"Delayed notification send failed for user_id={notification.user_id}, "
                        f"attempt={attempts}: {exc}"
                    )
