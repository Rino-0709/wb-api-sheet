"""
Inline keyboard factories.

Every function returns a ready-to-use InlineKeyboardMarkup.
Callback data strings are intentionally simple to keep them under
Telegram's 64-byte limit.
"""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import settings

def main_menu_kb() -> InlineKeyboardMarkup:
    """Main menu shown after /start."""
    builder = InlineKeyboardBuilder()
    if not settings.is_free_mode:
        builder.row(
            InlineKeyboardButton(text="💳 Подписаться", callback_data="subscribe"),
        )
    builder.row(
        InlineKeyboardButton(
            text="📊 Моя таблица" if not settings.is_free_mode else "📊 Мои кабинеты",
            callback_data="my_sheet",
        ),
    )
    builder.row(
        InlineKeyboardButton(text="❓ Как это работает", callback_data="how_it_works"),
    )
    builder.row(
        InlineKeyboardButton(text="🆘 Поддержка", callback_data="support"),
    )
    if settings.is_free_mode:
        builder.row(
            InlineKeyboardButton(
                text="🗑 Отключить WB / удалить аккаунт и данные",
                callback_data="delete_account",
            ),
        )
    return builder.as_markup()


def subscribe_kb() -> InlineKeyboardMarkup:
    """Shown on the subscription info screen."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💳 Оплатить 2 000 ₽", callback_data="pay_now"),
    )
    builder.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"),
    )
    return builder.as_markup()


def payment_kb(confirmation_url: str) -> InlineKeyboardMarkup:
    """Shown after a payment link is created — opens the YooKassa checkout."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💳 Перейти к оплате", url=confirmation_url),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 Проверить оплату", callback_data="check_payment"),
        InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_payment"),
    )
    return builder.as_markup()


def sheet_kb(sheet_url: str, *, allow_change_key: bool = True, cabinet_id: int | None = None) -> InlineKeyboardMarkup:
    """Buttons to open the sheet and stay inside the inline menu flow."""
    builder = InlineKeyboardBuilder()
    if cabinet_id:
        builder.row(InlineKeyboardButton(text="Ежедневная сводка", callback_data=f"digest_settings:{cabinet_id}"))
    builder.row(
        InlineKeyboardButton(text="📊 Открыть мою аналитику", url=sheet_url),
    )
    if settings.is_free_mode:
        builder.row(
            InlineKeyboardButton(
                text="📖 Как включить таблицу",
                callback_data="table_enable_guide",
            ),
        )
    if allow_change_key:
        builder.row(
            InlineKeyboardButton(text="🔑 Сменить API-ключ", callback_data=f"cabinet_key:{cabinet_id}" if cabinet_id else "change_wb_key"),
        )
    if cabinet_id:
        builder.row(InlineKeyboardButton(text="Удалить этот кабинет", callback_data=f"cabinet_delete:{cabinet_id}"))
    builder.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"),
    )
    return builder.as_markup()


def renew_kb() -> InlineKeyboardMarkup:
    """Shown when the subscription has expired."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔄 Продлить подписку", callback_data="pay_now"),
    )
    return builder.as_markup()


def support_kb() -> InlineKeyboardMarkup:
    """Opens the support chat."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="💬 Написать в поддержку",
            url=f"https://t.me/{settings.support_username}",
        )
    )
    builder.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"),
    )
    return builder.as_markup()


def back_to_main_kb() -> InlineKeyboardMarkup:
    """Single back button for lightweight info screens."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="back_to_main"),
    )
    return builder.as_markup()


def delete_cabinet_confirmation_kb(cabinet_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, удалить этот кабинет", callback_data=f"cabinet_delete_confirm:{cabinet_id}")],
        [InlineKeyboardButton(text="Отмена", callback_data=f"cabinet:{cabinet_id}")],
    ])


def delete_account_confirmation_kb() -> InlineKeyboardMarkup:
    """Irreversible account deletion confirmation."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⚠️ Да, удалить всё",
            callback_data="confirm_delete_account",
        ),
    )
    builder.row(
        InlineKeyboardButton(text="◀️ Отмена", callback_data="back_to_main"),
    )
    return builder.as_markup()


def restart_after_delete_kb() -> InlineKeyboardMarkup:
    """Let a deleted user create a fresh account later."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="Начать заново", callback_data="back_to_main"),
    )
    return builder.as_markup()
