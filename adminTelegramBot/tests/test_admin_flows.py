import asyncio
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from html import escape
from html.parser import HTMLParser
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
from handlers import manual, jobs, snooze, health, start
from handlers.clients import csv_text
from middleware.admin_access import AdminAccessMiddleware
from services.backend_service import BackendService
from services.health_monitor import HealthMonitor, ServiceStatus, HealthStatus
from database.models import SyncJobStatus
from utils.messages import split_html, answer_html


class Result:
    def __init__(self, value): self.value = value
    def scalar_one_or_none(self): return self.value
    def scalar(self): return self.value
    def scalars(self): return self
    def all(self): return self.value


def connection(*values):
    session = NS(execute=AsyncMock(side_effect=[Result(v) for v in values]), add=Mock())
    @asynccontextmanager
    async def context():
        yield session
    return context, session


class HTMLCheck(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.text = ''
    def handle_starttag(self, tag, attrs): self.stack.append(tag)
    def handle_endtag(self, tag):
        assert self.stack.pop() == tag
    def handle_data(self, text): self.text += text


class AdminFlows(unittest.IsolatedAsyncioTestCase):
    async def test_monitor_three_failures_reset_and_recovery(self):
        monitor = HealthMonitor()
        monitor.check_once = AsyncMock(return_value=[HealthStatus('target', 'url', False)])
        monitor.check_worker_api = AsyncMock(return_value=ServiceStatus('worker', True, 'ok'))
        monitor.check_client_bot = AsyncMock(return_value=ServiceStatus('bot', True, 'ok'))
        monitor.check_database = AsyncMock(return_value=ServiceStatus('db', True, 'ok'))
        context, db = connection()
        with patch('services.health_monitor.get_session', context):
            for ok in [False, False, True, False, False]:
                monitor.check_once.return_value = [HealthStatus('target', 'url', ok)]
                await monitor.check_and_emit()
                db.add.assert_not_called()
            await monitor.check_and_emit()
            self.assertEqual(db.add.call_count, 1)
            self.assertFalse(monitor._states['target'])
            await monitor.check_and_emit()
            self.assertEqual(db.add.call_count, 1)
            monitor.check_once.return_value = [HealthStatus('target', 'url', True)]
            await monitor.check_and_emit()
            self.assertEqual(db.add.call_count, 2)
            self.assertTrue(monitor._states['target'])
            self.assertEqual(monitor._failures['target'], 0)

    async def test_monitor_failed_commit_retries_confirmed_failure(self):
        monitor = HealthMonitor()
        monitor.check_once = AsyncMock(return_value=[])
        monitor.check_worker_api = AsyncMock(return_value=ServiceStatus('worker', False, 'timeout'))
        monitor.check_client_bot = AsyncMock(return_value=ServiceStatus('bot', True, 'ok'))
        monitor.check_database = AsyncMock(return_value=ServiceStatus('db', True, 'ok'))
        context, db = connection()
        with patch('services.health_monitor.get_session', context):
            await monitor.check_and_emit()
            await monitor.check_and_emit()
        @asynccontextmanager
        async def failed_commit():
            yield db
            raise RuntimeError('commit failed')
        with patch('services.health_monitor.get_session', failed_commit):
            with self.assertRaises(RuntimeError):
                await monitor.check_and_emit()
        self.assertNotIn('worker', monitor._states)
        db.add.reset_mock()
        with patch('services.health_monitor.get_session', context):
            await monitor.check_and_emit()
        db.add.assert_called_once()
        self.assertFalse(monitor._states['worker'])

    async def test_monitor_timeout_has_error_type(self):
        monitor = HealthMonitor()
        monitor._session = NS(get=Mock(side_effect=asyncio.TimeoutError()))
        with patch('services.health_monitor.settings', NS(monitor_targets={'worker': 'url'}, backend_url='url')):
            status = (await monitor.check_once())[0]
            self.assertEqual(status.error, 'TimeoutError')
            self.assertEqual((await monitor.check_worker_api()).details, 'TimeoutError')

    async def test_split_html_preserves_nested_markup_entities_and_keyboard(self):
        raw = '<>& " test\n' * 2500
        text = '<b>Header</b><pre>' + escape(raw) + '</pre>'
        chunks = split_html(text)
        restored = ''
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 3500)
            parser = HTMLCheck(); parser.feed(chunk)
            self.assertEqual(parser.stack, [])
            restored += parser.text
        self.assertEqual(restored, 'Header' + raw)
        message = NS(answer=AsyncMock())
        await answer_html(message, text, reply_markup='keyboard')
        self.assertNotIn('reply_markup', message.answer.call_args_list[0].kwargs)
        self.assertEqual(message.answer.call_args.kwargs['reply_markup'], 'keyboard')

    async def test_invalid_manual_arguments_never_touch_db_or_backend(self):
        backend = NS(trigger_update=AsyncMock(), create_sheet=AsyncMock())
        with patch('handlers.manual.get_session', side_effect=AssertionError('DB accessed')):
            for text in ['/grant_free abc', '/grant_free -1', '/grant_free 1 0',
                         '/grant_free 1 999999999999999', '/grant_free 1 2 extra']:
                message = NS(text=text, answer=AsyncMock())
                await manual.cmd_grant_free(message)
                message.answer.assert_awaited_once()
            for text in ['/trigger abc', '/trigger 0', '/trigger 1 nope', '/trigger 1 2 3']:
                await manual.cmd_trigger(NS(text=text, answer=AsyncMock()), backend)
            await manual.cmd_create_sheet(NS(text='/create_sheet abc key', answer=AsyncMock()), backend)
        backend.trigger_update.assert_not_awaited(); backend.create_sheet.assert_not_awaited()

    async def test_trigger_passes_cabinet_client_id_and_escapes_error(self):
        backend = NS(trigger_update=AsyncMock(return_value=NS(success=False, message='<error>')))
        message = NS(text='/trigger 123 4', answer=AsyncMock())
        await manual.cmd_trigger(message, backend)
        backend.trigger_update.assert_awaited_once_with(telegram_id=123, client_id=4)
        self.assertIn('&lt;error&gt;', message.answer.call_args.args[0])

    async def test_access_without_user_is_denied(self):
        handler = AsyncMock()
        await AdminAccessMiddleware()(handler, NS(), {})
        handler.assert_not_awaited()

    async def test_access_authorized_and_unauthorized(self):
        handler = AsyncMock()
        with patch('middleware.admin_access.settings', NS(admin_ids={123}, admin_usernames=set())):
            await AdminAccessMiddleware()(handler, NS(), {'event_from_user': NS(id=123, username=None)})
            handler.assert_awaited_once()
            handler.reset_mock()
            await AdminAccessMiddleware()(handler, NS(answer=AsyncMock()), {'event_from_user': NS(id=456, username=None)})
            handler.assert_not_awaited()

    async def test_summary_only_answers_requesting_chat(self):
        message = NS(bot=NS(send_message=AsyncMock()), answer=AsyncMock())
        with patch('services.daily_summary._build_summary_text', AsyncMock(return_value='Summary')):
            await snooze.cmd_summary(message)
        message.bot.send_message.assert_not_awaited()
        self.assertEqual(message.answer.call_args.args[0], 'Summary')

    async def test_retry_rejects_stale_and_active_jobs(self):
        backend = NS(trigger_update=AsyncMock())
        client = NS(id=4, legacy_telegram_id=123)
        for status, active in [(SyncJobStatus.COMPLETED, 0), (SyncJobStatus.FAILED, 1)]:
            context, _ = connection(NS(status=status, client=client), active)
            cb = NS(data='retry:1', answer=AsyncMock(), message=NS(answer=AsyncMock()))
            with patch('handlers.jobs.get_session', context): await jobs.cb_retry(cb, backend)
        backend.trigger_update.assert_not_awaited()

    async def test_retry_success_targets_correct_client_and_removes_button(self):
        client = NS(id=4, legacy_telegram_id=123, display_name='BrandMart', platform_username=None, platform_user_id='123')
        context, _ = connection(NS(id=7, status=SyncJobStatus.FAILED, client=client), 0)
        backend = NS(trigger_update=AsyncMock(return_value=NS(success=True, message='accepted')))
        cb = NS(data='retry:7', answer=AsyncMock(), from_user=NS(id=123),
                message=NS(answer=AsyncMock(), edit_reply_markup=AsyncMock()))
        with patch('handlers.jobs.get_session', context): await jobs.cb_retry(cb, backend)
        backend.trigger_update.assert_awaited_once_with(telegram_id=123, client_id=4)
        cb.message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)

    async def test_snooze_unknown_type_never_writes(self):
        with patch('handlers.snooze.get_session', side_effect=AssertionError('DB accessed')):
            await snooze.cb_snooze(NS(data='snooze:unknown:60', answer=AsyncMock()))

    async def test_health_db_outage_skips_worker_query_and_closes_session(self):
        monitor = NS(check_core_services=AsyncMock(return_value=[ServiceStatus('DB', False, 'offline')]),
                     check_once=AsyncMock(return_value=[]), worker_summary=AsyncMock(), stop=AsyncMock())
        message = NS(answer=AsyncMock())
        with patch('handlers.health.HealthMonitor', return_value=monitor): await health.cmd_health(message)
        monitor.worker_summary.assert_not_awaited(); monitor.stop.assert_awaited_once()
        self.assertIn('offline', message.answer.call_args.args[0])

    async def test_monitor_recovers_after_db_outage(self):
        monitor = HealthMonitor()
        monitor.check_once = AsyncMock(return_value=[])
        monitor.check_worker_api = AsyncMock(return_value=ServiceStatus('worker', True, 'ok'))
        monitor.check_client_bot = AsyncMock(return_value=ServiceStatus('bot', True, 'ok'))
        monitor.check_database = AsyncMock(return_value=ServiceStatus('db', False, 'offline'))
        with patch('services.health_monitor.get_session', side_effect=AssertionError('DB accessed')):
            await monitor.check_and_emit()
        context, db = connection()
        monitor.check_database.return_value = ServiceStatus('db', True, 'ok')
        with patch('services.health_monitor.get_session', context): await monitor.check_and_emit()
        self.assertTrue(monitor._states['__db__'])
        self.assertEqual(db.add.call_args.args[0].title, 'База данных восстановилась')

    async def test_backend_timeout_and_connection_error_are_uncertain_not_success(self):
        service = BackendService()
        for error in [asyncio.TimeoutError(), aiohttp.ClientConnectionError()]:
            service._session = NS(post=Mock(side_effect=error))
            result = await service.trigger_update(telegram_id=123)
            self.assertFalse(result.success)
            self.assertIn('мог быть принят', result.message)

    async def test_backend_json_status_and_no_secret_echo(self):
        service = BackendService()
        for status, data, success in [(202, {'sheet_url': ''}, True), (200, {'accepted': False}, False),
                                      (500, {'secret': 'KEY'}, False), (200, [], False)]:
            response = NS(status=status, json=AsyncMock(return_value=data))
            cm = AsyncMock(); cm.__aenter__.return_value = response
            service._session = NS(post=Mock(return_value=cm))
            result = await service.trigger_update(telegram_id=123, client_id=4)
            self.assertEqual(result.success, success)
            self.assertNotIn('KEY', result.message)

    async def test_csv_formula_injection(self):
        for value in ['=1+1', ' +1', '-10', '@SUM(A1)', '\tdata']:
            self.assertTrue(csv_text(value).startswith("'"))
        self.assertEqual(csv_text('BrandMart'), 'BrandMart')

    async def test_grant_existing_user_uses_telegram_identity_not_primary_key(self):
        from database.models import Subscription, User
        client = NS(id=4, is_active=False, status=None, became_client_at=None)
        context, db = connection(NS(id=99, telegram_id=123), client)
        message = NS(text='/grant_free 123 30', answer=AsyncMock(), from_user=None)
        with patch('handlers.manual.get_session', context), patch('handlers.manual.create_admin_event', AsyncMock()):
            await manual.cmd_grant_free(message)
        added = [call.args[0] for call in db.add.call_args_list]
        self.assertFalse(any(isinstance(obj, User) for obj in added))
        sub = next(obj for obj in added if isinstance(obj, Subscription))
        self.assertEqual(sub.user_id, 123)
        self.assertEqual((sub.expires_at - sub.started_at).days, 30)

    async def test_create_sheet_pending_does_not_claim_finished(self):
        context, _ = connection(None)
        backend = NS(create_sheet=AsyncMock(return_value=NS(success=True, sheet_url='', message='Подготовка в фоне')))
        message = NS(text='/create_sheet 123 key', answer=AsyncMock(), from_user=None)
        with patch('handlers.manual.get_session', context), patch('handlers.manual.create_admin_event', AsyncMock()):
            await manual.cmd_create_sheet(message, backend)
        self.assertIn('Запрос принят', message.answer.call_args.args[0])
        self.assertNotIn('Таблица создана', message.answer.call_args.args[0])
        self.assertNotEqual(backend.create_sheet.call_args.kwargs['encrypted_wb_key'], 'key')

    async def test_start_and_help_register_contact_and_render_valid_html(self):
        with patch('handlers.start._upsert_admin_contact', AsyncMock()) as register:
            for handler in [start.cmd_start, start.cmd_help]:
                message = NS(answer=AsyncMock())
                await handler(message)
                parser = HTMLCheck(); parser.feed(message.answer.call_args.args[0])
                self.assertFalse(parser.stack)
            self.assertEqual(register.await_count, 2)

    async def test_summary_shows_snoozes_even_without_events_or_jobs(self):
        from services.daily_summary import _build_summary_text
        context, _ = connection([], [NS(event_type='service_down', snoozed_until=datetime.now(timezone.utc))], [])
        with patch('services.daily_summary.get_session', context): text = await _build_summary_text()
        self.assertIn('service_down', text)

    async def test_dispatch_long_event_and_snoozed_event(self):
        from services.event_dispatcher import EventDispatcher
        event = NS(id=1, event_type='service_down', level='error', created_at=datetime.now(timezone.utc),
                   title='Title', message='<bad>' * 2500, source='worker', sent_at=None, delivery_error=None)
        contact = NS(chat_id='123', platform_username='admin')
        for muted in [False, True]:
            bot = NS(send_message=AsyncMock())
            context, _ = connection([contact], [event], [NS(event_type='service_down')] if muted else [])
            with patch('services.event_dispatcher.get_session', context):
                await EventDispatcher(bot)._dispatch_pending()
            if muted:
                bot.send_message.assert_not_awaited()
                self.assertEqual(event.delivery_error, 'snoozed')
            else:
                self.assertGreater(bot.send_message.await_count, 1)
                self.assertIsNotNone(event.sent_at)
                for call in bot.send_message.call_args_list:
                    self.assertLessEqual(len(call.kwargs['text']), 3500)

    async def test_monitor_loop_survives_exception(self):
        monitor = HealthMonitor()
        monitor.check_and_emit = AsyncMock(side_effect=RuntimeError('test outage'))
        async def stop_after_cycle(seconds): monitor._stopped.set()
        with patch('services.health_monitor.asyncio.sleep', stop_after_cycle):
            await monitor._run()
        monitor.check_and_emit.assert_awaited_once()
