"""Daily cabinet reports with a persistent checkpoint and per-owner locking."""
import asyncio
from datetime import date, datetime, timedelta, timezone

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from loguru import logger
from sqlalchemy import text

from database.session import get_session
from services.backend_service import BackendService

MSK = timezone(timedelta(hours=3))


def report_day(now: datetime) -> date | None:
    local = now.astimezone(MSK)
    return local.date() - timedelta(days=1) if local.hour >= 10 else None


def digest_keyboard(cabinet_id: int, enabled: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text='Отключить ежедневную сводку' if enabled else 'Включить ежедневную сводку',
            callback_data=f'digest_set:{cabinet_id}:{0 if enabled else 1}')],
        [InlineKeyboardButton(text='Открыть кабинет', callback_data=f'cabinet:{cabinet_id}')],
    ])


def should_send(state, day, now):
    return (day is not None and state['enabled']
            and (state['last_report_date'] is None or state['last_report_date'] < day)
            and (state['retry_at'] is None or state['retry_at'] <= now))


async def send_one(bot, backend, cabinet_id: int, owner_id: int):
    async with get_session() as session:
        # Match deletion's owner lock, and do not block a busy owner's other jobs.
        locked = (await session.execute(text('SELECT pg_try_advisory_xact_lock(:owner)'),
                                        {'owner': owner_id})).scalar()
        if not locked:
            return
        state = (await session.execute(text(
            'SELECT * FROM cabinet_daily_digest WHERE cabinet_id=:id FOR UPDATE'),
            {'id': cabinet_id})).mappings().first()
        now = datetime.now(timezone.utc)
        day = report_day(now)
        if state is None or not should_send(state, day, now):
            return
        try:
            payload = await backend.digest_request(f'{owner_id}/{cabinet_id}')
            # Do not send yesterday's queued report after midnight or before 10:00.
            if date.fromisoformat(payload['report_date']) != day or report_day(datetime.now(timezone.utc)) != day:
                return
            await bot.send_message(
                chat_id=owner_id, text=payload['text'], parse_mode='HTML',
                reply_markup=digest_keyboard(cabinet_id, True),
                disable_web_page_preview=True, request_timeout=15,
            )
        except Exception as exc:
            delay = max(1, exc.retry_after) if isinstance(exc, TelegramRetryAfter) else 600
            await session.execute(text('''UPDATE cabinet_daily_digest
                SET retry_at=:retry, attempts=attempts+1, last_error=:error,
                    enabled=CASE WHEN :blocked THEN false ELSE enabled END
                WHERE cabinet_id=:id'''),
                {'id': cabinet_id, 'retry': now + timedelta(seconds=delay),
                 'error': type(exc).__name__, 'blocked': isinstance(exc, TelegramForbiddenError)})
            logger.warning('Daily digest cabinet={} failed: {}', cabinet_id, type(exc).__name__)
        else:
            await session.execute(text('''UPDATE cabinet_daily_digest
                SET last_report_date=:day, retry_at=NULL, attempts=0, last_error=NULL
                WHERE cabinet_id=:id'''), {'id': cabinet_id, 'day': day})


async def run_daily_digest_loop(bot):
    backend = BackendService()
    try:
        while True:
            try:
                if report_day(datetime.now(timezone.utc)) is not None:
                    payload = await backend.digest_request('due', method='POST')
                    for item in payload['items']:
                        try:
                            await send_one(bot, backend, item['cabinet_id'], item['user_id'])
                        except Exception as exc:
                            logger.error('Daily digest delivery failed: {}', type(exc).__name__)
                        await asyncio.sleep(.1)
            except Exception as exc:
                logger.error('Daily digest poll failed: {}', type(exc).__name__)
            await asyncio.sleep(30)
    finally:
        await backend.stop()
