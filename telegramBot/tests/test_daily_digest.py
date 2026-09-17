"""Run separately from backend tests: the two apps have separate import roots."""
import os
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

os.environ['BOT_TOKEN'] = '123456:test'
os.environ['FERNET_KEY'] = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='
os.environ['DEBUG'] = 'false'

from services.daily_digest import digest_keyboard, report_day, send_one, should_send
from handlers.daily_digest import digest_settings


class DailyTests(unittest.IsolatedAsyncioTestCase):
    def test_schedule_and_checkpoint(self):
        now = datetime(2026, 9, 17, 7, tzinfo=timezone.utc)
        day = report_day(now)
        state = dict(enabled=True, last_report_date=None, retry_at=None)
        self.assertTrue(should_send(state, day, now))
        self.assertFalse(should_send(state, None, now))
        self.assertFalse(should_send(dict(state, enabled=False), day, now))
        self.assertFalse(should_send(dict(state, last_report_date=day), day, now))
        self.assertFalse(should_send(dict(state, retry_at=now + timedelta(minutes=1)), day, now))

    def test_buttons_are_explicit_and_cabinet_scoped(self):
        self.assertEqual(digest_keyboard(7, True).inline_keyboard[0][0].callback_data, 'digest_set:7:0')
        self.assertEqual(digest_keyboard(8, False).inline_keyboard[0][0].callback_data, 'digest_set:8:1')

    async def test_invalid_callback(self):
        call = MagicMock(data='digest_set:7:banana', answer=AsyncMock())
        await digest_settings(call)
        call.answer.assert_awaited_once_with('Некорректная кнопка', show_alert=True)

    async def test_foreign_cabinet_cannot_change_preference(self):
        session = MagicMock(execute=AsyncMock())
        @asynccontextmanager
        async def db():
            yield session
        backend = MagicMock(get_sheet_status=AsyncMock(return_value=MagicMock(success=False)), stop=AsyncMock())
        call = MagicMock(data='digest_set:7:0', answer=AsyncMock())
        call.from_user.id = 11
        call.message.answer = AsyncMock()
        with patch('handlers.daily_digest.get_session', db), patch('handlers.daily_digest.BackendService', return_value=backend):
            await digest_settings(call)
        backend.get_sheet_status.assert_awaited_once_with(11, 7)
        self.assertEqual(session.execute.await_count, 1)  # Lock only; no INSERT or UPDATE.

    async def test_send_and_retry_checkpoint(self):
        for fails in (False, True):
            now = datetime(2026, 9, 17, 7, tzinfo=timezone.utc)
            state = dict(enabled=True, last_report_date=None, retry_at=None)
            session = MagicMock()
            lock = MagicMock()
            lock.scalar.return_value = True
            record = MagicMock()
            record.mappings.return_value.first.return_value = state
            session.execute = AsyncMock(side_effect=[lock, record, MagicMock()])
            @asynccontextmanager
            async def get_session():
                yield session
            bot = MagicMock(send_message=AsyncMock(side_effect=RuntimeError() if fails else None))
            backend = MagicMock(digest_request=AsyncMock(return_value={'report_date':'2026-09-16', 'text':'summary'}))
            with patch('services.daily_digest.get_session', get_session), patch('services.daily_digest.datetime') as clock:
                clock.now.return_value = now
                await send_one(bot, backend, 7, 11)
            bot.send_message.assert_awaited_once()
            params = session.execute.await_args.args[1]
            self.assertEqual(params['id'], 7)
            self.assertEqual('error' in params, fails)
            if not fails:
                self.assertEqual(params['day'], now.date() - timedelta(days=1))

    async def test_duplicate_and_disabled_do_not_send(self):
        now = datetime(2026, 9, 17, 7, tzinfo=timezone.utc)
        for state in (None, dict(enabled=False, last_report_date=None, retry_at=None),
                      dict(enabled=True, last_report_date=report_day(now), retry_at=None)):
            lock, record = MagicMock(), MagicMock()
            lock.scalar.return_value = True
            record.mappings.return_value.first.return_value = state
            session = MagicMock(execute=AsyncMock(side_effect=[lock, record]))
            @asynccontextmanager
            async def get_session():
                yield session
            bot, backend = MagicMock(send_message=AsyncMock()), MagicMock(digest_request=AsyncMock())
            with patch('services.daily_digest.get_session', get_session), patch('services.daily_digest.datetime') as clock:
                clock.now.return_value = now
                await send_one(bot, backend, 7, 11)
            backend.digest_request.assert_not_awaited()
            bot.send_message.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
