from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from services import telegram_notifier as notifier


@pytest.mark.asyncio
async def test_enqueue_commits_without_http(monkeypatch):
    session = SimpleNamespace(execute=AsyncMock())
    committed = []
    @asynccontextmanager
    async def db():
        yield session
        committed.append(True)
    monkeypatch.setattr(notifier, 'get_session', db)
    assert await notifier.send_telegram_message(123, 'test')
    assert committed == [True]
    assert 'INSERT INTO worker_notification' in str(session.execute.await_args.args[0])
    assert session.execute.await_args.args[1]['chat_id'] == 123


@pytest.mark.asyncio
async def test_commit_failure_is_not_reported_as_queued(monkeypatch):
    @asynccontextmanager
    async def db():
        yield SimpleNamespace(execute=AsyncMock())
        raise RuntimeError('commit failed')
    monkeypatch.setattr(notifier, 'get_session', db)
    assert not await notifier.send_telegram_message(123, 'test')
