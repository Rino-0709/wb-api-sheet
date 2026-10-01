import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from web_bot.config import Settings


TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


@pytest.fixture
def preparation(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "deployment/web-bot/prepare-config.py"
    spec = importlib.util.spec_from_file_location("prepare_web_bot_config", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bot = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(id=123456789, username="test_website_bot")),
        get_webhook_info=AsyncMock(return_value=SimpleNamespace(url="")),
        session=SimpleNamespace(close=AsyncMock()),
    )
    monkeypatch.setattr(module, "Bot", Mock(return_value=bot))
    return module, bot


def use_settings(monkeypatch, module, **values):
    settings = Settings(token=TOKEN, **values)
    monkeypatch.setattr(module.Settings, "from_file", Mock(return_value=settings))
    return settings


@pytest.mark.asyncio
async def test_exports_identity_guard_without_leaking_token(preparation, monkeypatch, tmp_path, capsys):
    module, bot = preparation
    use_settings(monkeypatch, module)
    output = tmp_path / "production.env"
    await module.prepare("source.env", output)
    parsed = Settings(_env_file=output, _env_file_encoding="utf-8")
    assert parsed.token.get_secret_value() == TOKEN
    assert parsed.expected_username == "test_website_bot"
    assert not parsed.backend_enabled and not parsed.backend_url
    assert not parsed.backend_token.get_secret_value()
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err
    assert json.loads(captured.out)["username"] == "test_website_bot"
    bot.get_me.assert_awaited_once()
    bot.get_webhook_info.assert_awaited_once()
    bot.session.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["identity", "webhook", "backend"])
async def test_refuses_unsafe_initial_config(preparation, monkeypatch, tmp_path, failure):
    module, bot = preparation
    values = {}
    if failure == "identity":
        values["expected_username"] = "different_bot"
    elif failure == "webhook":
        bot.get_webhook_info.return_value = SimpleNamespace(url="https://example.test/hook")
    else:
        values["backend_url"] = "https://example.test/api/internal/web/v1"
    use_settings(monkeypatch, module, **values)
    output = tmp_path / "production.env"
    with pytest.raises(SystemExit):
        await module.prepare("source.env", output)
    assert not output.exists()
    if failure == "backend":
        module.Bot.assert_not_called()
    else:
        bot.session.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_does_not_overwrite_config(preparation, monkeypatch, tmp_path):
    module, _ = preparation
    use_settings(monkeypatch, module)
    output = tmp_path / "production.env"
    await module.prepare("source.env", output)
    initial = output.read_bytes()
    with pytest.raises(FileExistsError):
        await module.prepare("source.env", output)
    assert output.read_bytes() == initial


@pytest.mark.asyncio
async def test_network_failure_closes_session_without_writing(preparation, monkeypatch, tmp_path):
    module, bot = preparation
    use_settings(monkeypatch, module)
    bot.get_me.side_effect = TimeoutError()
    output = tmp_path / "production.env"
    with pytest.raises(TimeoutError):
        await module.prepare("source.env", output)
    assert not output.exists()
    bot.session.close.assert_awaited_once()
