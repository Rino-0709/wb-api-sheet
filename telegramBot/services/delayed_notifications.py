"""Durable cabinet link delivery. Enqueued atomically by the backend."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Bot
from loguru import logger
from sqlalchemy import select, text

from database.models import CabinetNotification
from database.session import get_session
from keyboards.inline import sheet_kb
from services.worker_notifications import send_worker_notifications

POLL_INTERVAL_SECONDS = 60

async def run_delayed_notifications_loop(bot: Bot) -> None:
    """Poll and send due delayed notifications until cancelled."""
    logger.info("Delayed notification loop started")
    while True:
        try:
            await send_cabinet_notifications(bot)
        except asyncio.CancelledError:
            logger.info("Delayed notification loop stopped")
            raise
        except Exception as exc:
            logger.exception(f"Delayed notification loop failed: {exc}")
        try:
            await send_worker_notifications(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Worker notification loop failed: {}", type(exc).__name__)
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def send_cabinet_notifications(bot: Bot) -> None:
    now = datetime.now(timezone.utc)
    async with get_session() as session:
        items = list((await session.execute(
            select(CabinetNotification.id, CabinetNotification.user_id)
            .where(CabinetNotification.sent_at.is_(None), CabinetNotification.due_at <= now)
            .order_by(CabinetNotification.due_at).limit(25)
        )).all())
    for notification_id, owner_id in items:
        async with get_session() as session:
            # Same owner lock as provisioning/deletion; re-read after acquiring it.
            await session.execute(text("SELECT pg_advisory_xact_lock(:owner)"), {"owner": owner_id})
            item = await session.get(CabinetNotification, notification_id)
            if item is None or item.sent_at is not None or item.due_at > now:
                continue
            try:
                await bot.send_message(
                    chat_id=owner_id,
                    text=(
                        f"<b>{escape(item.cabinet_name)}</b>\nСсылка на вашу таблицу доступна.\n"
                        "Данные могут ещё догружаться; обновления продолжатся автоматически.\n\n"
                        "При первом открытии: «Ручные данные» → «Установить автообновление»."
                    ),
                    reply_markup=sheet_kb(item.sheet_url, cabinet_id=item.cabinet_id),
                    parse_mode="HTML",
                )
                item.sent_at = now
                item.delivery_error = None
            except Exception as exc:
                item.attempts += 1
                item.delivery_error = type(exc).__name__
                item.due_at = now + timedelta(minutes=10)
                logger.warning("Cabinet notification failed cabinet={} attempt={}", item.cabinet_id, item.attempts)
