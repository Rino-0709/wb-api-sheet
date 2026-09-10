from __future__ import annotations

from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup
from loguru import logger


def _is_message_not_modified(exc: TelegramBadRequest) -> bool:
    text = str(exc).lower()
    return "message is not modified" in text


async def safe_edit_callback_text(
    call: CallbackQuery,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
    answer_text: str | None = None,
) -> bool:
    """
    Safely edit callback message text.

    Returns True if the message was edited, False if Telegram reported that the
    message content was unchanged.
    """
    if call.message is None:
        await call.answer(answer_text or "")
        return False

    try:
        await call.message.edit_text(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
        await call.answer(answer_text or "")
        return True
    except TelegramBadRequest as exc:
        if _is_message_not_modified(exc):
            logger.debug("safe_edit_callback_text: message not modified for callback")
            await call.answer(answer_text or "")
            return False
        raise
