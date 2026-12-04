"""The presentation entry point must not import production bot integrations."""
import asyncio
import importlib
from pathlib import Path
import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramConflictError
from aiogram.methods import GetUpdates
from aiogram.types import Chat, InaccessibleMessage


def module():
    # Import inside tests so the initial RED identifies the absent implementation.
    return importlib.import_module("telegramBot.presentation")


def callbacks(keyboard):
    return [button.callback_data for row in keyboard.inline_keyboard for button in row
            if button.callback_data]


def test_start_and_prepared_cabinet_screens():
    app = module()
    text, keyboard = app.screen("back_to_main")
    assert "Prime Seller" in text
    assert set(callbacks(keyboard)) == {"my_sheet", "how_it_works", "support", "delete_account"}
    assert [row[0].text for row in keyboard.inline_keyboard] == [
        "📊 Мои кабинеты", "❓ Как это работает", "🆘 Поддержка",
        "🗑 Отключить WB / удалить аккаунт и данные",
    ]
    text, keyboard = app.screen("my_sheet")
    assert [row[0].text for row in keyboard.inline_keyboard[:3]] == [
        "Brandmart", "Киндермаг", "УютСтор",
    ]
    for store_id, _ in app.STORES:
        text, keyboard = app.screen(f"cabinet:{store_id}")
        assert "01.09.2026" in text and "30.11.2026" in text
        urls = [button.url for row in keyboard.inline_keyboard for button in row if button.url]
        assert urls == [f"http://127.0.0.1:5173/demo/overview?store={store_id}"]
        assert f"cabinet_delete:{store_id}" in callbacks(keyboard)
        assert any(button.text == "🗑 Отключить WB / удалить данные кабинета"
                   for row in keyboard.inline_keyboard for button in row)
        assert not any(word in text for word in ["создана", "Оплачено"])


@pytest.mark.parametrize("action", [
    "pay_now", "check_payment", "confirm_delete_account", "cabinet_delete_confirm:22",
    "change_wb_key", "add_cabinet", "cabinet:unknown", "secret-token-value",
])
def test_legacy_or_unknown_actions_are_safe(action):
    text, keyboard = module().screen(action)
    assert "недоступно" in text
    assert action not in text
    assert callbacks(keyboard) == ["back_to_main"]


def test_support_links_to_existing_account():
    _, keyboard = module().screen("support")
    assert keyboard.inline_keyboard[0][0].url == "https://t.me/rino0709"


def test_noncommand_messages_are_not_echoed_and_groups_are_ignored():
    async def check():
        app = module()
        private = SimpleNamespace(chat=SimpleNamespace(type="private"),
                                  text="WB-super-secret", answer=AsyncMock())
        await app.handle_message(private)
        private.answer.assert_awaited_once()
        assert "WB-super-secret" not in str(private.answer.await_args)
        assert "API-ключи" in private.answer.await_args.args[0]
        group = SimpleNamespace(chat=SimpleNamespace(type="group"),
                                text="/start", answer=AsyncMock())
        await app.handle_message(group)
        group.answer.assert_not_awaited()
        private.answer.reset_mock()
        private.text = "/start"
        await app.handle_message(private)
        assert "Prime Seller" in private.answer.await_args.args[0]
    asyncio.run(check())


def test_callback_answers_and_uses_same_message():
    async def check():
        call = SimpleNamespace(data="my_sheet", answer=AsyncMock(), message=SimpleNamespace(
            chat=SimpleNamespace(type="private"), edit_text=AsyncMock(),
        ))
        await module().handle_callback(call)
        call.answer.assert_awaited_once()
        call.message.edit_text.assert_awaited_once()
        assert "Мои кабинеты" in call.message.edit_text.await_args.args[0]
    asyncio.run(check())


def test_whitespace_message_returns_menu_without_crashing():
    async def check():
        message = SimpleNamespace(chat=SimpleNamespace(type="private"),
                                  text="   \n", answer=AsyncMock())
        await module().handle_message(message)
        message.answer.assert_awaited_once()
    asyncio.run(check())


def test_inaccessible_callback_is_acknowledged_without_editing():
    async def check():
        call = SimpleNamespace(data="my_sheet", answer=AsyncMock(), message=InaccessibleMessage(
            chat=Chat(id=123, type="private"), message_id=1, date=0,
        ))
        await module().handle_callback(call)
        call.answer.assert_awaited_once()
    asyncio.run(check())


def test_menu_removal_is_confirmed_scoped_cancelable_and_restorable(tmp_path):
    app = module()
    selection = app.CabinetSelection(tmp_path)
    initial = selection.active(101)
    text, markup = app.user_screen("cabinet_delete:showcase", 101, selection)
    assert "Brandmart" in text
    assert "Данные аналитики на сайте сохранятся" in text
    confirm, cancel = callbacks(markup)
    assert len(confirm.encode()) <= 64
    assert cancel == "cabinet:showcase"
    app.user_screen(cancel, 101, selection)
    assert "устарело" in app.user_screen(confirm, 101, selection)[0]
    assert selection.active(101) == initial
    _, markup = app.user_screen("cabinet_delete:showcase", 101, selection)
    confirm = callbacks(markup)[0]
    assert "устарело" in app.user_screen(confirm, 202, selection)[0]
    text, markup = app.user_screen(confirm, 101, selection)
    assert "Brandmart» удалён из списка бота" in text
    assert "back_to_main" in callbacks(markup)
    assert selection.active(101) == ("showcase_linen", "showcase_travel")
    assert selection.active(202) == initial
    _, markup = app.user_screen("my_sheet", 101, selection)
    assert "cabinet:showcase" not in callbacks(markup)
    text, markup = app.user_screen("cabinet:showcase", 101, selection)
    assert not any(button.url for row in markup.inline_keyboard for button in row)
    _, markup = app.user_screen("delete_account", 101, selection)
    app.user_screen(callbacks(markup)[0], 101, selection)
    assert selection.active(101) == ()
    app.user_screen("back_to_main", 101, selection)
    assert selection.active(101) == ()
    _, markup = app.user_screen("restore_cabinets", 101, selection)
    assert selection.active(101) == initial
    assert [row[0].text for row in markup.inline_keyboard[:3]] == [
        "Brandmart", "Киндермаг", "УютСтор",
    ]


def test_legacy_destructive_callbacks_cannot_remove_anything(tmp_path):
    app = module()
    selection = app.CabinetSelection(tmp_path)
    for action in ("confirm_delete_account", "cabinet_delete_confirm:22", "cabinet_delete:22"):
        app.user_screen(action, 101, selection)
        assert selection.active(101) == app.STORE_IDS


def test_injected_selection_is_used_by_callbacks_and_start(tmp_path):
    async def check():
        app = module()
        selection = app.CabinetSelection(tmp_path)
        call = SimpleNamespace(
            data="cabinet_delete:showcase", answer=AsyncMock(), from_user=SimpleNamespace(id=101),
            message=SimpleNamespace(chat=SimpleNamespace(type="private"), edit_text=AsyncMock()),
        )
        await app.handle_callback(call, selection)
        markup = call.message.edit_text.await_args.kwargs["reply_markup"]
        call.data = callbacks(markup)[0]
        await app.handle_callback(call, selection)
        assert selection.active(101) == ("showcase_linen", "showcase_travel")
        message = SimpleNamespace(text="/my_sheet", chat=SimpleNamespace(type="private"),
                                  from_user=SimpleNamespace(id=101), answer=AsyncMock())
        await app.handle_message(message, selection)
        assert "cabinet:showcase" not in callbacks(message.answer.await_args.kwargs["reply_markup"])
        message.text = "/start"
        await app.handle_message(message, selection)
        assert "📊 Мои кабинеты" in str(message.answer.await_args)
        assert selection.active(101) == ("showcase_linen", "showcase_travel")
    asyncio.run(check())


def test_selection_errors_are_not_success_messages(tmp_path, monkeypatch):
    app = module()
    selection = app.CabinetSelection(tmp_path)
    monkeypatch.setattr(selection, "active", lambda user: (_ for _ in ()).throw(OSError("disk")))
    text, _ = app.safe_user_screen("my_sheet", 101, selection)
    assert "Не удалось" in text
    assert "удалён" not in text


def test_returning_to_menu_after_unrecognized_text_cancels_removal(tmp_path):
    async def check():
        app = module()
        selection = app.CabinetSelection(tmp_path)
        token = selection.prepare(101, "all")
        message = SimpleNamespace(text="hello", chat=SimpleNamespace(type="private"),
                                  from_user=SimpleNamespace(id=101), answer=AsyncMock())
        await app.handle_message(message, selection)
        assert selection.confirm(101, token) is None
        assert selection.active(101) == app.STORE_IDS
    asyncio.run(check())


def test_startup_is_recorded_before_network_verification(tmp_path, monkeypatch):
    app = module()

    async def blocked_verification():
        status = json.loads((tmp_path / "status.json").read_text())
        assert status["status"] == "checking"
        assert status["pid"] > 0
        raise app.PresentationStartupError("simulated refusal")

    bot = SimpleNamespace(get_me=blocked_verification, session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(app, "Bot", lambda *args, **kwargs: bot)
    with pytest.raises(app.PresentationStartupError, match="simulated refusal"):
        asyncio.run(app.run("unused", tmp_path, False))
    bot.session.close.assert_awaited_once()
    assert json.loads((tmp_path / "status.json").read_text())["status"] == "stopped"


def test_verifies_identity_without_touching_webhook():
    async def check():
        bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="PrimeSeller_wb_bot")),
                              get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")))
        assert await module().verify_identity(bot) == "PrimeSeller_wb_bot"
        bot.get_me.return_value.username = "wrong_bot"
        with pytest.raises(RuntimeError, match="identity"):
            await module().verify_identity(bot)
        bot.get_me.return_value.username = "PrimeSeller_wb_bot"
        bot.get_webhook_info.return_value.url = "https://example.test/active"
        with pytest.raises(RuntimeError, match="webhook"):
            await module().verify_identity(bot)
    asyncio.run(check())


def test_polling_conflict_stops_instead_of_competing():
    async def check():
        conflict = TelegramConflictError(method=GetUpdates(), message="another poller")
        bot = SimpleNamespace(get_updates=AsyncMock(side_effect=conflict))
        with pytest.raises(RuntimeError, match="poller"):
            await module().poll(bot, SimpleNamespace(feed_update=AsyncMock()), lambda: None)
        assert bot.get_updates.await_count == 1
    asyncio.run(check())


def test_polling_advances_offset_and_updates_health():
    async def check():
        app = module()
        bot = SimpleNamespace(get_updates=AsyncMock(side_effect=[
            [SimpleNamespace(update_id=100)], asyncio.CancelledError(),
        ]))
        dispatcher = SimpleNamespace(feed_update=AsyncMock())
        ticks = []
        with pytest.raises(asyncio.CancelledError):
            await app.poll(bot, dispatcher, lambda: ticks.append(True))
        dispatcher.feed_update.assert_awaited_once()
        assert bot.get_updates.await_args.kwargs["offset"] == 101
        assert "drop_pending_updates" not in bot.get_updates.await_args.kwargs
        assert ticks == [True]
    asyncio.run(check())


def test_process_lock_rejects_duplicate_and_releases(tmp_path: Path):
    app = module()
    with app.instance_lock(tmp_path):
        with pytest.raises(RuntimeError, match="already running"):
            with app.instance_lock(tmp_path):
                pytest.fail("duplicate process admitted")
    with app.instance_lock(tmp_path):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
def test_stop_uses_launcher_record_before_any_heartbeat(tmp_path: Path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "launch.json").write_text(json.dumps({"pid": 7007}))
    command = r'''
    $global:stopped = @()
    function Get-CimInstance {
        param($ClassName, $Filter)
        $id = if ($Filter -like 'ParentProcessId*') { 7008 } else { 7007 }
        [pscustomobject]@{
            ProcessId=$id
            ExecutablePath=(Join-Path $env:BOT_TEST_ROOT '.venv-test\Scripts\python.exe')
            CommandLine=('-m telegramBot.presentation --runtime-dir "' + $env:BOT_TEST_RUNTIME + '"')
        }
    }
    function Stop-Process { param($Id, $ErrorAction) $global:stopped += $Id }
    & (Join-Path $env:BOT_TEST_ROOT 'tools/start-presentation-bot.ps1') -RuntimeDir $env:BOT_TEST_RUNTIME -Stop
    'STOPPED=' + ($global:stopped -join ',')
    '''
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        env={**os.environ, "BOT_TEST_ROOT": str(root), "BOT_TEST_RUNTIME": str(tmp_path)},
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "STOPPED=7008,7007" in result.stdout
