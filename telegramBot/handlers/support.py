"""
Support handler — shows a button to open the support chat.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from keyboards.inline import support_kb
from utils import safe_edit_callback_text

router = Router(name="support")

SUPPORT_TEXT = (
    "🆘 <b>Поддержка Prime seller</b>\n\n"
    "Если у вас возникли вопросы или проблемы — нажмите кнопку ниже, "
    "чтобы написать нашему специалисту.\n\n"
    "⏱ Время ответа: до 6 часов в рабочие дни."
)


@router.message(Command("support"))
async def cmd_support(message: Message) -> None:
    await message.answer(SUPPORT_TEXT, reply_markup=support_kb(), parse_mode="HTML")


@router.callback_query(F.data == "support")
async def cb_support(call: CallbackQuery) -> None:
    await safe_edit_callback_text(
        call,
        SUPPORT_TEXT,
        reply_markup=support_kb(),
        parse_mode="HTML",
    )
