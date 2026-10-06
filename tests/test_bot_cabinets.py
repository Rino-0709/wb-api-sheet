"""Run with PYTHONPATH=telegramBot, separately from backend tests."""
import asyncio
import os
import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from database.models import CabinetNotification
from handlers import sheet, key_input
from keyboards.inline import main_menu_kb
from services.delayed_notifications import send_cabinet_notifications


class CabinetMenuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.storage = MemoryStorage()
        self.state = FSMContext(self.storage, StorageKey(bot_id=1, chat_id=101, user_id=101))
        self.target = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), from_user=SimpleNamespace(id=101))
        self.call = SimpleNamespace(answer=AsyncMock(), message=self.target, from_user=SimpleNamespace(id=101))

    async def asyncTearDown(self):
        await self.storage.close()

    async def test_add_name_then_key(self):
        await sheet.cb_add_cabinet(self.call, self.state)
        self.assertEqual(await self.state.get_state(), key_input.KeyInputStates.waiting_for_name.state)
        message = SimpleNamespace(text="  Shop   A ", answer=AsyncMock())
        await key_input.handle_cabinet_name(message, self.state)
        self.assertEqual(await self.state.get_data(), {"cabinet_name": "Shop A", "cabinet_id": None})
        self.assertEqual(await self.state.get_state(), key_input.KeyInputStates.waiting_for_key.state)
        callbacks = [b.callback_data for row in main_menu_kb().inline_keyboard for b in row]
        self.assertNotIn("add_cabinet", callbacks)
        self.assertNotIn("subscribe", callbacks)

    async def test_cabinet_list_edits_current_message(self):
        cabinets = [{"cabinet_id": 22, "cabinet_name": "Shop A"}]
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=cabinets)) as get:
            await sheet.cb_my_sheet(self.call, self.state)
        get.assert_awaited_once_with(101)
        self.target.answer.assert_not_awaited()
        self.target.edit_text.assert_awaited_once()
        buttons = [b for row in self.target.edit_text.await_args.kwargs["reply_markup"].inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["cabinet:22", "add_cabinet", "back_to_main"])
        self.assertEqual(buttons[-1].text, "Главное меню")

    async def test_empty_cabinet_list_keeps_add_button(self):
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=[])):
            await sheet.cb_my_sheet(self.call, self.state)
        self.target.answer.assert_not_awaited()
        buttons = self.target.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].callback_data for row in buttons], ["add_cabinet", "back_to_main"])

    async def test_pagination_edits_current_message(self):
        self.call.data = "cabinet_page:1"
        cabinets = [{"cabinet_id": i, "cabinet_name": str(i)} for i in range(21)]
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=cabinets)):
            await sheet.cb_cabinet_page(self.call, self.state)
        self.target.answer.assert_not_awaited()
        buttons = self.target.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(buttons[0][0].callback_data, "cabinet:20")
        self.assertEqual(buttons[1][0].callback_data, "cabinet_page:0")

    async def test_list_error_edits_instead_of_sending(self):
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=None)):
            await sheet.cb_my_sheet(self.call, self.state)
        self.target.answer.assert_not_awaited()
        self.assertIn("недоступен", self.target.edit_text.await_args.args[0])

    async def test_command_replies_instead_of_editing_user_message(self):
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=[])):
            await sheet.cmd_my_sheet(self.target, self.state)
        self.target.answer.assert_awaited_once()
        self.target.edit_text.assert_not_awaited()

    async def test_repeated_callback_does_not_send_duplicate(self):
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import EditMessageText
        self.target.edit_text.side_effect = TelegramBadRequest(
            method=EditMessageText(text="same"), message="Bad Request: message is not modified",
        )
        with patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=[])):
            await sheet.cb_my_sheet(self.call, self.state)
        self.target.answer.assert_not_awaited()
        self.call.answer.assert_awaited_once()

    async def test_callback_uses_owner_not_bot_message_sender(self):
        self.call.data = "cabinet_key:22"
        result = SimpleNamespace(success=True, cabinet_name="Shop <A>")
        with patch.object(sheet._backend, "get_sheet_status", AsyncMock(return_value=result)) as get:
            await sheet.cb_cabinet_key(self.call, self.state)
        get.assert_awaited_once_with(101, 22)
        self.assertEqual((await self.state.get_data())["cabinet_id"], 22)
        self.assertIn("Shop &lt;A&gt;", self.target.answer.await_args.args[0])

    async def test_key_submission_keeps_selected_cabinet_and_message_time(self):
        from services.backend_service import SheetCreationResult
        await self.state.update_data(cabinet_id=22, cabinet_name="Shop A")
        sent_at = datetime(2026, 9, 11, 4, 45, tzinfo=timezone.utc)
        message = SimpleNamespace(
            text="dummy-api-key", date=sent_at, answer=AsyncMock(), delete=AsyncMock(),
            from_user=SimpleNamespace(id=101, first_name="Seller", last_name=None, username="seller"),
        )
        result = SheetCreationResult(success=True, existing_sheet=True, cabinet_id=22, cabinet_name="Shop A")
        with patch.object(key_input._backend, "create_sheet", AsyncMock(return_value=result)) as create:
            with patch.object(key_input, "is_valid_wb_api_key", return_value=True):
                await key_input.handle_wb_key(message, self.state, has_active_subscription=False)
        kwargs = create.await_args.kwargs
        self.assertEqual(kwargs["cabinet_id"], 22)
        self.assertEqual(kwargs["user_id"], 101)
        self.assertEqual(kwargs["key_received_at"], sent_at.isoformat())
        self.assertNotEqual(kwargs["encrypted_wb_key"], message.text)
        message.delete.assert_awaited_once()
        self.assertIsNone(await self.state.get_state())

    async def test_backend_error_does_not_show_cached_sheet(self):
        self.call.data = "cabinet:22"
        with patch.object(sheet._backend, "get_sheet_status", AsyncMock(return_value=SimpleNamespace(success=False))):
            await sheet.cb_cabinet(self.call, self.state)
        self.assertNotIn("https://", str(self.target.answer.await_args))

    async def test_delete_button_available_for_ready_and_pending_cabinet(self):
        from services.backend_service import SheetStatusResult
        for ready in (False, True):
            self.call.data = "cabinet:22"
            status = SheetStatusResult(success=True, cabinet_id=22, cabinet_name="Shop",
                                      share_ready=ready, sheet_url="https://docs.google.com/test")
            with patch.object(sheet._backend, "get_sheet_status", AsyncMock(return_value=status)):
                await sheet.cb_cabinet(self.call, self.state)
            markup = self.target.answer.await_args.kwargs["reply_markup"]
            self.assertIn("cabinet_delete:22", [button.callback_data for row in markup.inline_keyboard for button in row])

    async def test_single_deletion_confirmation_escapes_name_and_does_not_delete(self):
        self.call.data = "cabinet_delete:22"
        status = SimpleNamespace(success=True, cabinet_name="Shop <A>")
        with patch.object(sheet._backend, "get_sheet_status", AsyncMock(return_value=status)) as get, \
             patch.object(sheet._backend, "delete_cabinet", AsyncMock()) as delete:
            await sheet.cb_delete_cabinet(self.call, self.state)
        get.assert_awaited_once_with(101, 22)
        delete.assert_not_awaited()
        self.assertEqual(await self.state.get_state(), sheet.CabinetDeletionStates.confirming.state)
        self.assertEqual((await self.state.get_data())["delete_cabinet_id"], 22)
        message = self.target.edit_text.await_args.args[0]
        self.assertIn("Shop &lt;A&gt;", message)
        self.assertIn("безвозвратно", message)
        self.assertIn("Другие кабинеты", message)
        self.assertEqual(
            message,
            "<b>Удалить кабинет «Shop &lt;A&gt;»?</b>\n\n"
            "Будут безвозвратно удалены его Google Таблица, ключ подключения, загруженные отчёты "
            "и ручные данные. Обновления этого кабинета остановятся.\n\n"
            "Другие кабинеты, профиль и подписка останутся без изменений. "
            "Сначала скачайте таблицу, если нужна копия.",
        )

    async def test_delete_rejects_unconfirmed_or_different_cabinet(self):
        self.call.data = "cabinet_delete_confirm:22"
        with patch.object(sheet._backend, "delete_cabinet", AsyncMock()) as delete:
            await sheet.cb_confirm_delete_cabinet(self.call, self.state)
            await self.state.set_state(sheet.CabinetDeletionStates.confirming)
            await self.state.update_data(delete_cabinet_id=23)
            await sheet.cb_confirm_delete_cabinet(self.call, self.state)
            delete.assert_not_awaited()

    async def test_delete_unavailable_cabinet_does_not_open_confirmation(self):
        self.call.data = "cabinet_delete:22"
        with patch.object(sheet._backend, "get_sheet_status", AsyncMock(return_value=SimpleNamespace(success=False))):
            await sheet.cb_delete_cabinet(self.call, self.state)
        self.assertIsNone(await self.state.get_state())
        self.assertEqual(await self.state.get_data(), {})

    async def test_delete_success_calls_scoped_endpoint_and_cannot_repeat(self):
        self.call.data = "cabinet_delete_confirm:22"
        await self.state.set_state(sheet.CabinetDeletionStates.confirming)
        await self.state.update_data(delete_cabinet_id=22)
        with patch.object(sheet._backend, "delete_cabinet", AsyncMock(return_value=SimpleNamespace(success=True, deleted=True))) as delete, \
             patch.object(sheet._backend, "delete_account", AsyncMock()) as delete_all, \
             patch.object(sheet._backend, "list_cabinets", AsyncMock(return_value=[])):
            await sheet.cb_confirm_delete_cabinet(self.call, self.state)
            await sheet.cb_confirm_delete_cabinet(self.call, self.state)
        delete.assert_awaited_once_with(101, 22)
        delete_all.assert_not_awaited()
        self.assertIsNone(await self.state.get_state())
        self.target.answer.assert_awaited_once()
        self.assertEqual(self.target.answer.await_args.args[0], "Выбранный кабинет и его таблица удалены.")
        buttons = self.target.answer.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(len(buttons), 1)
        self.assertEqual(len(buttons[0]), 1)
        self.assertEqual(buttons[0][0].text, "Главное меню")
        self.assertEqual(buttons[0][0].callback_data, "back_to_main")

        from handlers import start
        self.call.data = buttons[0][0].callback_data
        self.target.edit_text.reset_mock()
        await start.cb_back_to_main(self.call, self.state)
        self.assertEqual(
            self.target.edit_text.await_args.args[0],
            start.FREE_WELCOME_TEXT if start.settings.is_free_mode else start.PAID_WELCOME_TEXT,
        )
        self.assertEqual(self.target.edit_text.await_args.kwargs["reply_markup"], main_menu_kb())
        delete.assert_awaited_once_with(101, 22)

    async def test_failed_single_delete_stays_retryable_without_showing_success(self):
        self.call.data = "cabinet_delete_confirm:22"
        await self.state.set_state(sheet.CabinetDeletionStates.confirming)
        await self.state.update_data(delete_cabinet_id=22)
        with patch.object(sheet._backend, "delete_cabinet", AsyncMock(return_value=SimpleNamespace(success=False, error="private"))):
            await sheet.cb_confirm_delete_cabinet(self.call, self.state)
        self.assertEqual(await self.state.get_state(), sheet.CabinetDeletionStates.confirming.state)
        message = self.target.edit_text.await_args.args[0]
        self.assertIn("не подтверждено", message)
        self.assertNotIn("private", message)
        self.target.answer.assert_not_awaited()

    async def test_single_delete_backend_client_requires_matching_confirmation(self):
        from services.backend_service import BackendService
        from unittest.mock import MagicMock
        for status, payload, success in [(200, {"deleted": True, "cabinet_id": 22}, True),
                                         (200, {"deleted": True, "cabinet_id": 23}, False),
                                         (200, {}, False), (404, {}, False), (502, {}, False)]:
            with self.subTest(status=status, payload=payload):
                response = SimpleNamespace(status=status, json=AsyncMock(return_value=payload))
                request = MagicMock()
                request.__aenter__ = AsyncMock(return_value=response)
                request.__aexit__ = AsyncMock(return_value=False)
                backend = BackendService()
                backend._session = SimpleNamespace(post=MagicMock(return_value=request))
                result = await backend.delete_cabinet(101, 22)
                self.assertEqual(result.success, success)
                args = backend._session.post.call_args
                self.assertTrue(args.args[0].endswith('/api/v1/sheets/delete-cabinet'))
                self.assertEqual(args.kwargs['json'], {'user_id': 101, 'cabinet_id': 22})


    async def test_duplicate_seller_shows_safe_message_and_clears_state(self):
        from services.backend_service import SheetCreationResult
        await self.state.set_state(key_input.KeyInputStates.waiting_for_key)
        await self.state.update_data(cabinet_name="Shop")
        message = SimpleNamespace(
            text="test-token", date=datetime.now(timezone.utc), answer=AsyncMock(), delete=AsyncMock(),
            from_user=SimpleNamespace(id=202, first_name="Test", last_name=None, username=None),
        )
        result = SheetCreationResult(success=False, error="foreign private details", error_code="CABINET_ALREADY_CONNECTED")
        with patch.object(key_input._backend, "create_sheet", AsyncMock(return_value=result)):
            with patch.object(key_input, "is_valid_wb_api_key", return_value=True):
                await key_input.handle_wb_key(message, self.state, has_active_subscription=True)
        reply = message.answer.await_args.args[0]
        self.assertEqual(reply, "Этот кабинет уже подключён к сервису. Для восстановления доступа или переноса обратитесь в поддержку.")
        self.assertNotIn("foreign", reply)
        self.assertIsNone(await self.state.get_state())
        self.assertEqual(await self.state.get_data(), {})
        message.delete.assert_awaited_once()

    async def test_backend_client_parses_only_typed_duplicate_conflict(self):
        import json
        from services.backend_service import BackendService
        from unittest.mock import MagicMock
        for status, detail, expected in [
            (409, {"code": "CABINET_ALREADY_CONNECTED", "message": "private"}, "CABINET_ALREADY_CONNECTED"),
            (409, "Key belongs to a different cabinet", None),
            (500, {"code": "CABINET_ALREADY_CONNECTED"}, None),
            (429, {"code": "WB_IDENTITY_RATE_LIMITED", "retry_at": "2026-09-21T11:22:16+00:00"}, "WB_IDENTITY_RATE_LIMITED"),
            (503, {"code": "WB_IDENTITY_UNAVAILABLE"}, "WB_IDENTITY_UNAVAILABLE"),
            (400, {"code": "WB_IDENTITY_RATE_LIMITED"}, None),
            (429, "private malformed response", None),
        ]:
            with self.subTest(status=status, detail=detail):
                response = SimpleNamespace(status=status, text=AsyncMock(return_value=json.dumps({"detail": detail})))
                request = MagicMock()
                request.__aenter__ = AsyncMock(return_value=response)
                request.__aexit__ = AsyncMock(return_value=False)
                backend = BackendService()
                backend._session = SimpleNamespace(post=MagicMock(return_value=request))
                result = await backend.create_sheet(202, "encrypted-test-token", cabinet_name="Shop")
                self.assertFalse(result.success)
                self.assertEqual(result.error_code, expected)
                if expected:
                    self.assertNotIn("private", result.error)
                if expected == "WB_IDENTITY_RATE_LIMITED":
                    self.assertEqual(result.retry_at, detail["retry_at"])

    async def test_identity_wait_message_is_safe_and_clears_state(self):
        from services.backend_service import SheetCreationResult
        for cabinet_id in (None, 22):
            for deadline in ("2026-09-21T11:22:16+00:00", None, "bad <private>", "2026-09-21T11:22:16"):
                with self.subTest(cabinet_id=cabinet_id, deadline=deadline):
                    await self.state.set_state(key_input.KeyInputStates.waiting_for_key)
                    await self.state.update_data(cabinet_name="Shop", cabinet_id=cabinet_id)
                    message = SimpleNamespace(
                        text="test-token", date=datetime.now(timezone.utc), answer=AsyncMock(), delete=AsyncMock(),
                        from_user=SimpleNamespace(id=101, first_name="Test", last_name=None, username=None),
                    )
                    result = SheetCreationResult(success=False, error="private raw JSON", error_code="WB_IDENTITY_RATE_LIMITED", retry_at=deadline)
                    with patch.object(key_input._backend, "create_sheet", AsyncMock(return_value=result)), \
                         patch.object(key_input, "is_valid_wb_api_key", return_value=True):
                        await key_input.handle_wb_key(message, self.state, has_active_subscription=True)
                    reply = message.answer.await_args.args[0]
                    self.assertIn("ограничения частоты запросов WB", reply)
                    self.assertIn("Старый ключ и таблица не изменены." if cabinet_id else "Кабинет пока не добавлен.", reply)
                    if deadline == "2026-09-21T11:22:16+00:00":
                        self.assertIn("21.09.2026 в 14:23 (МСК)", reply)
                    else:
                        self.assertIn("Попробуйте позже.", reply)
                    self.assertNotIn("private", reply)
                    self.assertNotIn("JSON", reply)
                    self.assertIsNone(await self.state.get_state())
                    self.assertEqual(await self.state.get_data(), {})
                    message.delete.assert_awaited_once()

    async def test_temporary_and_unexpected_errors_do_not_expose_backend_details(self):
        from services.backend_service import SheetCreationResult
        for code in ("WB_IDENTITY_UNAVAILABLE", None):
            with self.subTest(code=code):
                await self.state.set_state(key_input.KeyInputStates.waiting_for_key)
                await self.state.update_data(cabinet_name="Shop")
                message = SimpleNamespace(
                    text="test-token", date=datetime.now(timezone.utc), answer=AsyncMock(), delete=AsyncMock(),
                    from_user=SimpleNamespace(id=101, first_name="Test", last_name=None, username=None),
                )
                result = SheetCreationResult(success=False, error='Backend returned 500: {"private": "secret"}', error_code=code)
                with patch.object(key_input._backend, "create_sheet", AsyncMock(return_value=result)), \
                     patch.object(key_input, "is_valid_wb_api_key", return_value=True):
                    await key_input.handle_wb_key(message, self.state, has_active_subscription=True)
                reply = message.answer.await_args.args[0]
                self.assertNotIn("private", reply)
                self.assertNotIn("Backend", reply)
                if code:
                    self.assertIn("Сервис WB временно недоступен", reply)
                    self.assertNotIn("ограничения частоты", reply)
                self.assertIsNone(await self.state.get_state())


@unittest.skipUnless(os.getenv("CABINET_TEST_DB_URL"), "Set disposable local CABINET_TEST_DB_URL")
class CabinetDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = os.environ["CABINET_TEST_DB_URL"]
        if "127.0.0.1" not in url and "localhost" not in url:
            raise RuntimeError("Only local disposable DB is allowed")
        self.schema = "bot_cabinet_test_" + uuid.uuid4().hex
        self.root = create_async_engine(url)
        async with self.root.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = create_async_engine(url, connect_args={"server_settings": {"search_path": self.schema}})
        async with self.engine.begin() as conn:
            await conn.run_sync(CabinetNotification.__table__.create)
        factory = async_sessionmaker(self.engine, expire_on_commit=False)
        @asynccontextmanager
        async def session():
            async with factory() as db:
                async with db.begin():
                    yield db
        self.session = session
        self.patch = patch("services.delayed_notifications.get_session", session)
        self.patch.start()
        self.backend = SimpleNamespace(
            get_sheet_status=AsyncMock(side_effect=lambda owner, cabinet: SimpleNamespace(
                success=True, share_ready=True,
                sheet_url=f"https://docs.google.com/spreadsheets/d/{cabinet}/edit")),
            stop=AsyncMock(),
        )
        self.backend_patch = patch("services.delayed_notifications.BackendService", return_value=self.backend)
        self.backend_patch.start()
        self.bot = SimpleNamespace(send_message=AsyncMock())
        self.now = datetime.now(timezone.utc)

    async def asyncTearDown(self):
        self.patch.stop()
        self.backend_patch.stop()
        await self.engine.dispose()
        async with self.root.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.root.dispose()

    async def add(self, cabinet_id, hours=0):
        async with self.session() as db:
            db.add(CabinetNotification(
                cabinet_id=cabinet_id, user_id=101, cabinet_name=f"Shop {cabinet_id}",
                sheet_url=f"https://docs.google.com/spreadsheets/d/{cabinet_id}/edit",
                due_at=self.now + timedelta(hours=hours),
            ))

    async def test_two_timers_and_duplicate_pollers(self):
        await self.add(11)
        await self.add(22, hours=1)
        await asyncio.gather(send_cabinet_notifications(self.bot), send_cabinet_notifications(self.bot))
        self.assertEqual(self.bot.send_message.await_count, 1)
        sent = self.bot.send_message.await_args.kwargs
        self.assertEqual(sent["chat_id"], 101)
        self.assertIn("Shop 11", sent["text"])
        callbacks = [b.callback_data for row in sent["reply_markup"].inline_keyboard for b in row]
        self.assertIn("cabinet_key:11", callbacks)
        async with self.session() as db:
            await db.execute(text("UPDATE cabinet_notification SET due_at=:now WHERE cabinet_id=22"), {"now": self.now})
        await send_cabinet_notifications(self.bot)
        self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_failed_delivery_is_kept_for_retry(self):
        await self.add(11)
        self.bot.send_message.side_effect = RuntimeError("temporary Telegram outage")
        await send_cabinet_notifications(self.bot)
        async with self.session() as db:
            row = await db.get(CabinetNotification, 1)
            self.assertIsNone(row.sent_at)
            self.assertEqual(row.attempts, 1)
            self.assertGreater(row.due_at, self.now)

    async def test_old_timer_does_not_send_before_backend_readiness(self):
        await self.add(11)
        self.backend.get_sheet_status.side_effect = None
        self.backend.get_sheet_status.return_value = SimpleNamespace(success=True, share_ready=False)
        await send_cabinet_notifications(self.bot)
        self.bot.send_message.assert_not_awaited()
        async with self.session() as db:
            row = await db.get(CabinetNotification, 1)
            self.assertIsNone(row.sent_at)
            self.assertGreater(row.due_at, self.now)

    async def test_backend_unavailable_never_sends_saved_url(self):
        await self.add(11)
        self.backend.get_sheet_status.side_effect = RuntimeError("backend unavailable")
        await send_cabinet_notifications(self.bot)
        self.bot.send_message.assert_not_awaited()
        self.backend.stop.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
