from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger
from sqlalchemy import select

from config import settings
from database.models import AdminAlertSnooze, AdminContact, AdminContactPlatform, AdminEvent
from database.session import get_session
from utils.messages import split_html


def _format_event(event: AdminEvent) -> str:
    level_icon = {
        "info": "ℹ️",
        "warning": "⚠️",
        "error": "❌",
        "critical": "🚨",
    }.get(getattr(event.level, "value", str(event.level)), "ℹ️")
    created = event.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"{level_icon} <b>{escape(event.title)}</b>\n\n"
        f"{escape(event.message)}\n\n"
        f"<code>{escape(event.source)}</code> • <code>{escape(created)}</code>"
    )


def _snooze_keyboard(event_type: str) -> InlineKeyboardMarkup:
    """Inline-кнопки «🔕 Snooze N» под алёртом.

    callback_data = "snooze:{event_type}:{minutes}"
    """
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text="🔕 1ч", callback_data=f"snooze:{event_type}:60"
            ),
            InlineKeyboardButton(
                text="🔕 4ч", callback_data=f"snooze:{event_type}:240"
            ),
            InlineKeyboardButton(
                text="🔕 24ч", callback_data=f"snooze:{event_type}:1440"
            ),
        ]]
    )


class EventDispatcher:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()

    async def start(self) -> None:
        self._stopped.clear()
        self._task = asyncio.create_task(self._run(), name="admin-event-dispatcher")

    async def stop(self) -> None:
        self._stopped.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                await self._dispatch_pending()
            except Exception as exc:
                logger.exception(f"Admin event dispatcher failed: {exc}")
            await asyncio.sleep(settings.event_poll_interval_seconds)

    async def _dispatch_pending(self) -> None:
        async with get_session() as session:
            contacts = (
                await session.execute(
                    select(AdminContact).where(
                        AdminContact.platform == AdminContactPlatform.TELEGRAM,
                        AdminContact.is_active == True,
                        AdminContact.chat_id.is_not(None),
                    )
                )
            ).scalars().all()
            if not contacts:
                return

            events = (
                await session.execute(
                    select(AdminEvent)
                    .where(AdminEvent.sent_at.is_(None))
                    .order_by(AdminEvent.created_at.asc())
                    .limit(20)
                )
            ).scalars().all()

            # Подгружаем активные snooze-ключи (event_type'ы, которые
            # сейчас замьючены).
            now = datetime.now(tz=timezone.utc)
            snoozed = {
                row.event_type
                for row in (
                    await session.execute(
                        select(AdminAlertSnooze).where(
                            AdminAlertSnooze.snoozed_until > now
                        )
                    )
                ).scalars().all()
            }

            for event in events:
                event_type_str = getattr(event.event_type, "value", str(event.event_type))
                # SNOOZE: помечаем как «отправлено» с пометкой, не шлём.
                if event_type_str in snoozed:
                    event.sent_at = now
                    event.delivery_error = "snoozed"
                    logger.info(
                        f"event {event.id} ({event_type_str}) skipped: snoozed"
                    )
                    continue

                errors: list[str] = []
                delivered = False
                keyboard = _snooze_keyboard(event_type_str)
                for contact in contacts:
                    try:
                        for chunk in split_html(_format_event(event)):
                            await self._bot.send_message(
                                chat_id=int(contact.chat_id),
                                text=chunk,
                                parse_mode="HTML",
                                disable_web_page_preview=True,
                                reply_markup=keyboard,
                            )
                        delivered = True
                    except Exception as exc:
                        errors.append(f"{contact.platform_username or contact.chat_id}: {exc}")
                if delivered:
                    event.sent_at = datetime.now(tz=timezone.utc)
                    event.delivery_error = "\n".join(errors) if errors else None
                elif errors:
                    event.delivery_error = "\n".join(errors)
