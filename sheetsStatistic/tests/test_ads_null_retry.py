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
@pytest.mark.parametrize('cached', [{'data': None}, {'data': None, 'retry_at': 9999999999}])
async def test_old_null_is_completed_without_resetting_http_cooldown(monkeypatch, cached):
    client, budget = setup(monkeypatch, cached, 1234)
    assert await client.get('/adv/v3/fullstats') == []
    budget.discard_page.assert_awaited_once()
    budget.save_page.assert_awaited_once()
    assert budget.save_page.await_args.args[1] == []
    budget.reserve.assert_not_awaited()
    client._session.request.assert_not_called()


@pytest.mark.asyncio
async def test_empty_list_remains_valid_cached_response(monkeypatch):
    client, budget = setup(monkeypatch, {'data': []}, 1234)
    assert await client.get('/adv/v3/fullstats') == []
    budget.reserve.assert_not_awaited()
    budget.discard_page.assert_not_awaited()


@pytest.mark.asyncio
async def test_fresh_null_is_cached_as_empty_batch(monkeypatch):
    client, budget = setup(monkeypatch, None, 0)
    response = SimpleNamespace(status=200, headers={}, content_type='application/json',
                               raise_for_status=Mock(), json=AsyncMock(return_value=None))
    context = AsyncMock()
    context.__aenter__.return_value = response
    client._session.request.return_value = context
    assert await client.get('/adv/v3/fullstats') == []
    assert budget.save_page.await_args.args[1] == []
    budget.mark_uncertain_page.assert_not_awaited()
    budget.reserve.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_json_is_not_treated_as_no_advertising(monkeypatch):
    client, budget = setup(monkeypatch, None, 0)
    response = SimpleNamespace(status=200, headers={}, content_type='application/json',
                               raise_for_status=Mock(), json=AsyncMock(side_effect=ValueError('invalid JSON')))
    context = AsyncMock()
    context.__aenter__.return_value = response
    client._session.request.return_value = context
    with pytest.raises(ValueError):
        await client.get('/adv/v3/fullstats')
    budget.save_page.assert_not_awaited()


@pytest.mark.asyncio
async def test_null_normalization_is_not_applied_to_other_endpoints(monkeypatch):
    client, budget = setup(monkeypatch, None, 0)
    response = SimpleNamespace(status=200, headers={}, content_type='application/json',
                               raise_for_status=Mock(), json=AsyncMock(return_value=None))
    context = AsyncMock()
    context.__aenter__.return_value = response
    client._session.request.return_value = context
    assert await client.get('/adv/v1/promotion/count') is None
    assert budget.save_page.await_args.args[1] is None
