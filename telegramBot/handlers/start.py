"""
/start command handler and main menu callbacks.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import settings
from database.models import AdminEventType
from database.session import get_session
from keyboards.inline import main_menu_kb
from services.admin_events import create_admin_event
from utils import safe_edit_callback_text

router = Router(name="start")

# ── /start ────────────────────────────────────────────────────────────────────

PAID_WELCOME_TEXT = (
    "👋 <b>Привет! Я WB Statistic Bot.</b>\n\n"
    "Я помогаю продавцам Wildberries автоматически отслеживать "
    "статистику и получать AI-рекомендации для роста продаж.\n\n"
    "📊 <b>Что вы получаете:</b>\n"
    "• Автоматическая выгрузка продаж, заказов и остатков\n"
    "• Красивая Google Таблица с готовой аналитикой\n"
    "• AI-советы по ценообразованию, рекламе и складу\n"
    "• Обновление данных каждый день\n\n"
    "💳 <b>Один тариф: 2 000 ₽ / месяц</b>\n\n"
    "Выберите действие:"
)

FREE_WELCOME_TEXT = (
    "👋 <b>Привет! Я WB RNP Bot от Prime seller.</b>\n\n"
    "Я создаю бесплатную Google Таблицу для продавцов Wildberries "
    "с фокусом на RNP и планирование.\n\n"
    "📊 <b>Что будет в таблице:</b>\n"
    "• РНП по кабинету\n"
    "• РНП по SKU\n"
    "• РНП по склейке\n"
    "• Мои товары\n"
    "• Планирование и План/Факт\n\n"
    "🆓 <b>Тариф: бесплатно</b>\n\n"
    "Нажмите «Добавить кабинет», укажите его название и отправьте API-ключ Wildberries. "
    "У каждого кабинета будет отдельная таблица."
)

PAID_HOW_IT_WORKS_TEXT = (
    "⚙️ <b>Как это работает:</b>\n\n"
    "1️⃣ Оплачиваете подписку (2 000 ₽/мес)\n"
    "2️⃣ Отправляете ваш Statistics API-ключ Wildberries\n"
    "3️⃣ Я создаю вашу персональную Google Таблицу\n"
    "4️⃣ Каждый день данные обновляются автоматически\n"
    "5️⃣ Получаете AI-рекомендации прямо в таблице\n\n"
    "🔒 <b>Безопасность:</b>\n"
    "Мы используем <b>только</b> ключ Статистики (read-only). "
    "Управлять вашим магазином мы не можем."
)

FREE_HOW_IT_WORKS_TEXT = (
    "⚙️ <b>Как это работает:</b>\n\n"
    "1️⃣ Нажимаете «Добавить кабинет» и вводите название\n"
    "2️⃣ Отправляете API-ключ этого кабинета\n"
    "3️⃣ Бот создаёт отдельную таблицу и отправляет ссылку через 8 часов после ключа. "
    "Если WB задерживает данные, их загрузка продолжается после выдачи ссылки.\n"
    "4️⃣ После получения таблицы один раз нажмите:\n"
    "• «Ручные данные» → «Установить автообновление»\n"
    "5️⃣ Затем заполните:\n"
    "• на листе «Мои товары» — себестоимость в столбце O без даты и склейки\n"
    "Ноль — заполненная себестоимость, пустая ячейка — цена не указана.\n"
    "• на листе «Внешняя реклама и самовыкупы» — ваши ручные данные\n"
    "• на листе «Планирование» — плановые значения\n"
    "6️⃣ Данные по RNP и планированию обновляются автоматически\n\n"
    "🔒 <b>Безопасность:</b>\n"
    "Используйте ключ с правами только на чтение для необходимых категорий API. "
    "Заменить ключ можно в «Мои кабинеты»; принимается только ключ того же продавца.\n"
    "Таблица доступна для редактирования всем, у кого есть ссылка. Не публикуйте её."
)


def _welcome_text(name: str) -> str:
    template = FREE_WELCOME_TEXT if settings.is_free_mode else PAID_WELCOME_TEXT
    return template.replace("Привет!", f"Привет, {name}!")


def _how_it_works_text() -> str:
    return FREE_HOW_IT_WORKS_TEXT if settings.is_free_mode else PAID_HOW_IT_WORKS_TEXT


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    is_new_user: bool = False,
) -> None:
    """Handle /start — clear any active FSM state and show the main menu."""
    await state.clear()
    user = message.from_user
    name = user.first_name if user else "продавец"
    if user and is_new_user:
        profile_url = f"https://t.me/{user.username}" if user.username else f"tg://user?id={user.id}"
        username_text = f"@{user.username}" if user.username else "без username"
        async with get_session() as session:
            await create_admin_event(
                session,
                event_type=AdminEventType.USER_STARTED,
                title="Новый пользователь в клиентском боте",
                message=(
                    f"Новый пользователь отправил /start\n"
                    f"id: {user.id}\n"
                    f"username: {username_text}\n"
                    f"name: {name}\n"
                    f"profile: {profile_url}"
                ),
                platform_user_id=str(user.id),
                payload_json={
                    "telegram_id": user.id,
                    "username": user.username,
                    "profile_url": profile_url,
                },
            )
    await message.answer(
        _welcome_text(name),
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )


# ── Callbacks ─────────────────────────────────────────────────────────────────


@router.callback_query(F.data == "back_to_main")
async def cb_back_to_main(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_edit_callback_text(
        call,
        FREE_WELCOME_TEXT if settings.is_free_mode else PAID_WELCOME_TEXT,
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "how_it_works")
@router.callback_query(F.data == "table_enable_guide")
async def cb_how_it_works(call: CallbackQuery) -> None:
    await safe_edit_callback_text(
        call,
        _how_it_works_text(),
        reply_markup=main_menu_kb(),
        parse_mode="HTML",
    )
