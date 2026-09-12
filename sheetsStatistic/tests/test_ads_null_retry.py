from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import pytest
from services.wildberries import client as module


def setup(monkeypatch, cached, wait):
    budget = module.request_budget
    monkeypatch.setattr(module.nightly_window, 'check', lambda: None)
    monkeypatch.setattr(budget, 'interval', lambda *args: 3600)
    monkeypatch.setattr(budget, 'read_page', AsyncMock(return_value=cached))
    monkeypatch.setattr(budget, 'discard_page', AsyncMock())
    monkeypatch.setattr(budget, 'save_page', AsyncMock())
    monkeypatch.setattr(budget, 'mark_uncertain_page', AsyncMock())
    monkeypatch.setattr(budget, 'reserve', AsyncMock(return_value=wait))
    monkeypatch.setattr(budget, 'in_stream', lambda: True)
    client = module.WBClient('test', 'https://advert-api.wildberries.ru')
    client._session = SimpleNamespace(request=Mock())
    return client, budget


@pytest.mark.asyncio
async def test_old_null_discarded_but_cooldown_preserved(monkeypatch):
    client, budget = setup(monkeypatch, {'data': None}, 1234)
    with pytest.raises(module.WBRetryLaterError) as error:
        await client.get('/adv/v3/fullstats')
    assert error.value.retry_after_seconds == 1234
    budget.discard_page.assert_awaited_once()
    client._session.request.assert_not_called()


@pytest.mark.asyncio
async def test_empty_list_remains_valid_cached_response(monkeypatch):
    client, budget = setup(monkeypatch, {'data': []}, 1234)
    assert await client.get('/adv/v3/fullstats') == []
    budget.reserve.assert_not_awaited()
    budget.discard_page.assert_not_awaited()


@pytest.mark.asyncio
async def test_fresh_null_not_cached_or_converted_to_zero(monkeypatch):
    client, budget = setup(monkeypatch, None, 0)
    response = SimpleNamespace(status=200, headers={}, content_type='application/json',
                               raise_for_status=Mock(), json=AsyncMock(return_value=None))
    context = AsyncMock()
    context.__aenter__.return_value = response
    client._session.request.return_value = context
    with pytest.raises(module.WBRetryLaterError) as error:
        await client.get('/adv/v3/fullstats')
    assert error.value.retry_after_seconds == 3600
    budget.save_page.assert_not_awaited()
    budget.reserve.assert_awaited_once()
