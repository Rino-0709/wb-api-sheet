"""Run separately with PYTHONPATH=adminTelegramBot."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from handlers import start
from middleware.admin_access import AdminAccessMiddleware


def test_monitoring_button(monkeypatch):
    monkeypatch.setattr(start.settings, "grafana_url", "https://77.91.115.226/d/wbstatistic-overview/")
    button = start.monitoring_keyboard().inline_keyboard[0][0]
    assert button.url == start.settings.grafana_url
    assert button.text == "Открыть Grafana"


@pytest.mark.parametrize("value", ["", "http://example.com"])
def test_no_insecure_link(monkeypatch, value):
    monkeypatch.setattr(start.settings, "grafana_url", value)
    assert start.monitoring_keyboard() is None


@pytest.mark.asyncio
async def test_command_shows_button(monkeypatch):
    monkeypatch.setattr(start.settings, "grafana_url", "https://77.91.115.226/")
    message = SimpleNamespace(answer=AsyncMock())
    await start.cmd_grafana(message)
    assert message.answer.await_args.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_non_admin_cannot_reach_handler(monkeypatch):
    monkeypatch.setattr(start.settings, "admin_telegram_usernames", "")
    monkeypatch.setattr(start.settings, "admin_telegram_ids", "")
    handler = AsyncMock()
    message = SimpleNamespace(answer=AsyncMock())
    await AdminAccessMiddleware()(handler, message, {"event_from_user": SimpleNamespace(id=123, username="outsider")})
    handler.assert_not_awaited()
