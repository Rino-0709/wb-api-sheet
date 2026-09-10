"""
Common / catch-all handlers.

• Handles unknown messages when no FSM state is active.
• Catches unhandled errors via the errors router.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import ExceptionTypeFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import ErrorEvent, Message
from loguru import logger

from keyboards.inline import main_menu_kb

router = Router(name="common")


def _is_benign_telegram_bad_request(exc: Exception) -> bool:
    if not isinstance(exc, TelegramBadRequest):
        return False
    text = str(exc).lower()
    return (
        "message is not modified" in text
        or "query is too old" in text
        or "query id is invalid" in text
    )


# ── Fallback for unrecognised text messages ───────────────────────────────────


@router.message()
async def fallback_message(message: Message, state: FSMContext) -> None:
    """Reply to any message that wasn't handled by a more specific handler."""
    current_state = await state.get_state()
    if current_state is not None:
        # We are inside an FSM flow — the specific state handler should have
        # caught this. If we land here, the input was unexpected.
        await message.answer(
            "Не понимаю. Пожалуйста, следуйте инструкциям или нажмите /start."
        )
        return

    await message.answer(
        "Воспользуйтесь меню ниже или командой /start.",
        reply_markup=main_menu_kb(),
    )


# ── Global error handler ──────────────────────────────────────────────────────


@router.errors(ExceptionTypeFilter(Exception))
async def handle_error(event: ErrorEvent) -> None:
    """
    Catch all unhandled exceptions, log them and send a user-friendly message.

    We intentionally do not expose error details to the user.
    """
    exc = event.exception
    if _is_benign_telegram_bad_request(exc):
        logger.info(f"Benign Telegram callback error ignored: {exc}")
        try:
            if event.update.callback_query:
                await event.update.callback_query.answer()
        except Exception:
            pass
        return
    logger.exception(f"Unhandled exception in update: {exc}")

    try:
        update = event.update
        if update.message:
            await update.message.answer(
                "⚠️ Произошла внутренняя ошибка. Мы уже знаем об этом!\n"
                "Попробуйте позже или напишите в поддержку /support."
            )
        elif update.callback_query:
            await update.callback_query.answer(
                "Внутренняя ошибка. Попробуйте позже.", show_alert=True
            )
    except Exception as send_exc:
        logger.error(f"Failed to send error message to user: {send_exc}")
