"""
Reply keyboard factories (used sparingly — prefer inline keyboards).
"""

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder


def cancel_kb() -> ReplyKeyboardMarkup:
    """Single «Cancel» button for FSM states that need a way out."""
    builder = ReplyKeyboardBuilder()
    builder.row(KeyboardButton(text="❌ Отмена"))
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)
