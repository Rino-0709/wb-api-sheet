from html import escape

from database.models import UserSheet
from database.session import get_session
from services.telegram_notifier import send_telegram_message


async def send_cabinet_message(*, cabinet_id: int, text: str) -> None:
    async with get_session() as session:
        cabinet = await session.get(UserSheet, cabinet_id)
        if cabinet is None:
            return
        owner_id = cabinet.telegram_id
        name = escape(cabinet.cabinet_name or str(cabinet_id))
    await send_telegram_message(chat_id=owner_id, text=f"<b>{name}</b>\n\n{text}")
