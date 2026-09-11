"""Deliver worker's durable outbox from NL; never log message contents."""
import asyncio
from sqlalchemy import text
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from database.session import get_session


async def send_worker_notifications(bot):
    for _ in range(25):
        async with get_session() as session:
            row = (await session.execute(text(
                "SELECT * FROM worker_notification WHERE sent_at IS NULL "
                "AND due_at <= now() ORDER BY due_at, id FOR UPDATE SKIP LOCKED LIMIT 1"
            ))).mappings().first()
            if row is None:
                return
            try:
                await bot.send_message(
                    chat_id=row['chat_id'], text=row['message_text'],
                    parse_mode=row['parse_mode'], disable_notification=row['silent'],
                    disable_web_page_preview=True, request_timeout=15,
                )
            except Exception as exc:
                delay = max(1, exc.retry_after) if isinstance(exc, TelegramRetryAfter) else 600
                # Invalid recipients/messages stay inspectable, but do not retry continuously.
                if isinstance(exc, (TelegramForbiddenError, TelegramBadRequest)):
                    delay = 86400
                await session.execute(text(
                    "UPDATE worker_notification SET attempts=attempts+1, last_error=:error, "
                    "due_at=now()+(:delay * interval '1 second') WHERE id=:id"
                ), {'id': row['id'], 'error': type(exc).__name__, 'delay': delay})
            else:
                await session.execute(text(
                    "UPDATE worker_notification SET sent_at=now(), attempts=attempts+1, "
                    "last_error=NULL, message_text='' WHERE id=:id"
                ), {'id': row['id']})
        await asyncio.sleep(0.05)
