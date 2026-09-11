"""Queue client notifications for delivery by the bot on the NL server."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import text as sql_text
from database.session import get_session
from loguru import logger

async def send_telegram_message(
    chat_id: int,
    text: str,
    parse_mode: str = "HTML",
    disable_notification: bool = False,
) -> bool:
    """
    Persist a message for the NL bot, without contacting Telegram.

    True means queued, not delivered. The NL bot retries delivery independently.
    """
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
        "disable_notification": disable_notification,
    }
    try:
        async with get_session() as session:
            await session.execute(sql_text(
                "INSERT INTO worker_notification (chat_id, message_text, parse_mode, silent) "
                "VALUES (:chat_id, :text, :parse_mode, :disable_notification)"
            ), payload)
        return True
    except Exception as exc:
        logger.error("Notification enqueue failed: {}", type(exc).__name__)
        return False


def build_update_summary_message(
    first_name: str,
    sheet_url: str,
    total_orders_rub: int,
    total_sales_rub: int,
    top_product_name: str,
    top_product_orders: int,
    date_str: str,
) -> str:
    """
    Build the daily update Telegram notification message.
    No AI — just simple stats from WB data.
    """
    return (
        f"✅ <b>Обновление готово!</b>\n\n"
        f"👤 Здравствуйте, {first_name}!\n"
        f"📅 Данные за <b>{date_str}</b> загружены в вашу таблицу.\n\n"
        f"📊 <b>Краткая сводка:</b>\n"
        f"• Сумма заказов: <b>{total_orders_rub:,} ₽</b>\n"
        f"• Сумма выкупов: <b>{total_sales_rub:,} ₽</b>\n"
        f"• Топ товар: <b>{top_product_name}</b> ({top_product_orders} заказов)\n\n"
        f"<a href=\"{sheet_url}\">📈 Открыть аналитику</a>"
    ).replace(",", " ")
