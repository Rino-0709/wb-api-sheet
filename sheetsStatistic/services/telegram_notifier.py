"""
Sends Telegram messages to users via Bot API HTTP calls.

Uses aiohttp directly (no aiogram dependency) — we just call
the sendMessage endpoint. The bot token is read from config.

Called after every successful update job to send the daily summary.
"""

from __future__ import annotations

from typing import Optional

import aiohttp
from loguru import logger

from config import settings

_SEND_MESSAGE_URL = (
    f"{settings.telegram_api_url}/bot"
    f"{settings.bot_token.get_secret_value()}"
    f"/sendMessage"
)


async def send_telegram_message(
    chat_id: int,
    text: str,
    parse_mode: str = "HTML",
    disable_notification: bool = False,
) -> bool:
    """
    Send a message to a Telegram user.

    Returns True on success, False on failure (non-blocking).
    """
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
        "disable_notification": disable_notification,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(_SEND_MESSAGE_URL, json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    return True
                body = await resp.text()
                logger.error(
                    f"Telegram sendMessage failed {resp.status} for chat_id={chat_id}: {body}"
                )
                return False
    except Exception as exc:
        logger.error(f"Telegram sendMessage error for chat_id={chat_id}: {exc}")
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
