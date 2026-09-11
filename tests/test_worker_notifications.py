"""Run with PYTHONPATH=telegramBot; no live messages or database writes."""
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from services.worker_notifications import send_worker_notifications


class OutboxTests(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, error=None, empty=False):
        row = dict(id=1, chat_id=123, message_text='test', parse_mode='HTML', silent=False)
        result = Mock()
        result.mappings.return_value.first.side_effect = [None] if empty else [row, None]
        session = SimpleNamespace(execute=AsyncMock(return_value=result))
        @asynccontextmanager
        async def db():
            yield session
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=error))
        with patch('services.worker_notifications.get_session', db):
            await send_worker_notifications(bot)
        return bot, session

    async def test_success_clears_message_and_marks_sent(self):
        bot, db = await self.run_case()
        bot.send_message.assert_awaited_once()
        self.assertIn('sent_at=now()', str(db.execute.await_args_list[1].args[0]))
        self.assertIn("message_text=''", str(db.execute.await_args_list[1].args[0]))

    async def test_failure_keeps_message_for_retry(self):
        bot, db = await self.run_case(TimeoutError())
        update = db.execute.await_args_list[1]
        self.assertNotIn('sent_at=', str(update.args[0]))
        self.assertEqual(update.args[1]['delay'], 600)

    async def test_empty_does_not_send(self):
        bot, db = await self.run_case(empty=True)
        bot.send_message.assert_not_awaited()

    async def test_telegram_retry_after_is_respected(self):
        from aiogram.exceptions import TelegramRetryAfter
        from aiogram.methods import SendMessage
        _, db = await self.run_case(TelegramRetryAfter(
            method=SendMessage(chat_id=123, text='test'), message='limit', retry_after=900))
        self.assertEqual(db.execute.await_args_list[1].args[1]['delay'], 900)
