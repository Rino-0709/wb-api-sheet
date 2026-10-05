"""Service credentials and pacing tests. No live WB/Google/DB calls."""
import asyncio
import base64
import json
import time
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import SecretStr

from config import settings
from services import backfill_coordinator as coordinator
from services import scheduler
from services.wildberries import request_budget as budget
from services.wildberries.access import service_secret_for, WBServiceConfigurationError
from services.wildberries.client import WBClient, WBRetryLaterError
from services.wildberries.finance import FinanceDetailedService


def token(**claims):
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "header." + encoded + ".test-signature"


@pytest.fixture
def service(monkeypatch):
    secret = token(asid="our-service", exp=time.time() + 3600)
    monkeypatch.setattr(settings, "wb_service_limits_enabled", True)
    monkeypatch.setattr(settings, "wb_service_token", SecretStr(secret))
    monkeypatch.setattr(settings, "wb_user_agent", "PrimeSeller/test")
    return secret


@pytest.mark.parametrize("path,pair", list(budget.INTERVALS.items()))
def test_effective_intervals_for_every_endpoint(service, path, pair, monkeypatch):
    key = token(acc=1, sid="seller")
    assert budget.interval(key, path) == pair[1]
    monkeypatch.setattr(settings, "wb_service_limits_enabled", False)
    assert budget.interval(key, path) == pair[0]


def test_personal_never_sends_service_secret(service):
    assert service_secret_for(token(acc=3)) == ""
    assert budget.interval(token(acc=3), "/api/v1/supplier/orders") == 60


def test_service_seller_must_belong_to_our_service(service):
    assert service_secret_for(token(acc=4, **{"for": "asid:our-service"})) == service
    with pytest.raises(WBServiceConfigurationError):
        service_secret_for(token(acc=4, **{"for": "asid:someone-else"}))


@pytest.mark.parametrize("expiry", [0, "bad", None, float("inf"), float("nan")])
def test_invalid_secret_expiry_fails_closed(service, monkeypatch, expiry):
    monkeypatch.setattr(settings, "wb_service_token", SecretStr(token(asid="our-service", exp=expiry)))
    with pytest.raises(WBServiceConfigurationError):
        budget.interval(token(acc=1), "/api/v1/supplier/orders")


@pytest.mark.parametrize("secret", ["", "not-a-jwt", token(exp=9999999999)])
def test_missing_secret_fails_closed(service, monkeypatch, secret):
    monkeypatch.setattr(settings, "wb_service_token", SecretStr(secret))
    with pytest.raises(WBServiceConfigurationError):
        service_secret_for(token(acc=1))


@pytest.mark.parametrize("key", ["invalid", token(acc=2), token(acc=1, t=True)])
def test_unsupported_seller_fails_closed(service, key):
    with pytest.raises(WBServiceConfigurationError):
        service_secret_for(key)


def test_headers_and_no_secret_in_settings_repr(service, monkeypatch):
    session = SimpleNamespace(closed=False, close=AsyncMock())
    factory = Mock(return_value=session)
    monkeypatch.setattr("services.wildberries.client.aiohttp.ClientSession", factory)

    async def run():
        async with WBClient(token(acc=1), "https://statistics-api.wildberries.ru"):
            pass

    asyncio.run(run())
    headers = factory.call_args.kwargs["headers"]
    assert headers["X-Client-Secret"] == service
    assert headers["User-Agent"] == "PrimeSeller/test"
    assert service not in repr(settings)


@pytest.mark.parametrize("url", ["http://statistics-api.wildberries.ru", "https://example.com",
    "https://statistics-api.wildberries.ru.evil.test", "https://user@statistics-api.wildberries.ru",
    "https://statistics-api.wildberries.ru:8443", "https://statistics-api.wildberries.ru/path"])
def test_secret_not_sent_to_unapproved_host(service, monkeypatch, url):
    factory = Mock()
    monkeypatch.setattr("services.wildberries.client.aiohttp.ClientSession", factory)
    with pytest.raises(WBServiceConfigurationError):
        asyncio.run(WBClient(token(acc=1), url).__aenter__())
    factory.assert_not_called()


class Response:
    content_type = "application/json"

    def __init__(self, status=200, data=None, headers=None):
        self.status, self.data, self.headers = status, data, headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def json(self):
        return self.data

    async def text(self):
        return "diagnostic"

    def raise_for_status(self):
        pass


@pytest.fixture
def client(service, monkeypatch):
    for name in ("reserve", "defer", "save_page", "discard_page", "mark_uncertain_page"):
        monkeypatch.setattr(budget, name, AsyncMock(return_value=0))
    monkeypatch.setattr(budget, "read_page", AsyncMock(return_value=None))
    result = WBClient(token(acc=1), "https://advert-api.wildberries.ru", max_retry_wait_seconds=0)
    result._session = SimpleNamespace(request=Mock(return_value=Response(data=[])))
    return result


def test_existing_deadline_not_bypassed(client, monkeypatch):
    monkeypatch.setattr(budget, "reserve", AsyncMock(return_value=3500))
    with pytest.raises(WBRetryLaterError) as error:
        asyncio.run(client.get("/adv/v3/fullstats"))
    assert error.value.retry_after_seconds == 3500
    client._session.request.assert_not_called()


@pytest.mark.parametrize("seconds,expected", [(1, 20), (80, 80)])
def test_429_extends_deadline_without_immediate_retry(client, seconds, expected):
    client._session.request.return_value = Response(status=429, headers={"X-Ratelimit-Retry": str(seconds)})
    with pytest.raises(WBRetryLaterError) as error:
        asyncio.run(client.get("/adv/v3/fullstats"))
    assert error.value.retry_after_seconds == expected
    assert budget.defer.await_args.args[1] == expected
    assert client._session.request.call_count == 1


def test_redirect_is_not_followed(client):
    client._session.request.return_value = Response(status=302)
    with pytest.raises(RuntimeError, match="redirect"):
        asyncio.run(client.get("/adv/v3/fullstats"))
    assert client._session.request.call_args.kwargs["allow_redirects"] is False


def test_service_401_is_not_mislabelled_as_invalid_seller(client):
    client._uses_service_secret = True
    client._session.request.return_value = Response(status=401)
    with pytest.raises(WBServiceConfigurationError, match="401"):
        asyncio.run(client.get("/adv/v3/fullstats"))


def test_unknown_endpoint_blocked_before_http(client):
    with pytest.raises(WBServiceConfigurationError):
        asyncio.run(client.get("/adv/v2/fullstats"))
    client._session.request.assert_not_called()


def test_null_ad_stats_stay_pending_not_saved_as_empty(client):
    client._session.request.return_value = Response(data=None)
    with pytest.raises(WBRetryLaterError):
        asyncio.run(client.get("/adv/v3/fullstats"))
    budget.save_page.assert_not_called()
    budget.mark_uncertain_page.assert_awaited_once()


def test_warehouse_ids_share_stock_bucket(service):
    key = token(acc=1, sid="seller")
    host = "https://marketplace-api.wildberries.ru"
    assert budget.budget_key(key, host, "POST", "/api/v3/stocks/111") == budget.budget_key(
        key, host, "POST", "/api/v3/stocks/222")
    assert budget.budget_key(key, host, "POST", "/api/v3/stocks/111") != budget.budget_key(
        token(acc=1, sid="other"), host, "POST", "/api/v3/stocks/111")


def test_marketplace_conflict_consumes_ten_slots(client):
    client._base_url = "https://marketplace-api.wildberries.ru"
    client._session.request.return_value = Response(status=409)
    with pytest.raises(RuntimeError, match="409"):
        asyncio.run(client.post("/api/v3/stocks/111", json={"skus": ["test"]}))
    assert budget.defer.await_args.args[1] == 2


def test_streams_use_effective_profile_and_do_not_reset_old_deadline(service, monkeypatch):
    monkeypatch.setattr(settings, "reduced_service_mode", False)
    key = token(acc=1)
    expected = {coordinator.STREAM_ORDERS_RAW: 60, coordinator.STREAM_SALES_RAW: 60,
        coordinator.STREAM_FUNNEL: 20, coordinator.STREAM_ADS: 20,
        coordinator.STREAM_WAREHOUSE: 60, coordinator.STREAM_FINANCE_DETAILED: 60,
        coordinator.STREAM_PAID_STORAGE: 60}
    for stream, seconds in expected.items():
        assert coordinator._stream_spec_for(stream, key).interval_seconds == seconds
    assert not coordinator._is_due({"next_allowed_at": time.time() + 3600})
    monkeypatch.setattr(settings, "wb_service_limits_enabled", False)
    assert coordinator._stream_spec_for(coordinator.STREAM_FUNNEL, key).interval_seconds == 1800


def test_finance_service_can_continue_basic_with_secret(service, monkeypatch):
    assert FinanceDetailedService(token(acc=1))._single_page_mode is False
    # The stream intentionally processes one page per tick, preserving its cursor.
    assert FinanceDetailedService(token(acc=1), single_page_mode=True)._single_page_mode is True
    monkeypatch.setattr(settings, "wb_service_limits_enabled", False)
    assert FinanceDetailedService(token(acc=1))._single_page_mode is True


def test_service_finance_stream_keeps_cursor_and_does_not_accept_partial_as_done(service, monkeypatch):
    progress = SimpleNamespace(cursor_date=date(2026, 9, 20), cursor_int=0,
        cursor_text="100", checkpoint_json={"finance_date_from": "2026-09-20", "finance_date_to": "2026-09-26"})
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    sync = AsyncMock(return_value=SimpleNamespace(rows_written=1, completed=False,
        last_rrd_id=200, stopped_reason="basic-pagination"))
    monkeypatch.setattr(coordinator, "sync_finance_detailed_period_to_db", sync)
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_mark_success", save)
    asyncio.run(coordinator._process_finance_detailed(1, coordinator.STREAM_FINANCE_DETAILED,
        "test-sheet", token(acc=1), date(2026, 9, 1), date(2026, 9, 30)))
    assert sync.await_args.kwargs["start_rrd_id"] == 100
    assert sync.await_args.kwargs["date_from"] == date(2026, 9, 20)
    assert sync.await_args.kwargs["date_to"] == date(2026, 9, 26)
    assert sync.await_args.kwargs["replace_existing"] is False
    assert save.await_args.kwargs["cursor_text"] == "200"
    assert save.await_args.kwargs["interval_seconds"] == 60
    assert save.await_args.kwargs["done"] is False


@pytest.mark.parametrize("status,expected_gap", [("processing", 5), ("done", 1)])
def test_warehouse_stages_do_not_inherit_create_pause(service, monkeypatch, status, expected_gap):
    progress = SimpleNamespace(checkpoint_json={"phase": "status", "task_id": "task"})
    monkeypatch.setattr(coordinator, "_get_progress", AsyncMock(return_value=progress))
    warehouse = SimpleNamespace(get_task_status=AsyncMock(return_value=status))
    monkeypatch.setattr(coordinator, "WarehouseRemainsService", lambda *a, **kw: warehouse)
    save = AsyncMock()
    monkeypatch.setattr(coordinator, "_set_progress", save)
    monkeypatch.setattr(coordinator.time, "time", lambda: 2000000000)
    # The frozen time must still leave the synthetic service secret valid.
    monkeypatch.setattr(settings, "wb_service_token", SecretStr(token(asid="our-service", exp=2000003600)))
    asyncio.run(coordinator._process_warehouse(1, coordinator.STREAM_WAREHOUSE,
        "test-sheet", token(acc=1), date(2026, 9, 1), date(2026, 9, 30)))
    state = save.await_args.kwargs["checkpoint_json"]
    assert state["next_allowed_at"] == 2000000000 + expected_gap
    assert state["phase"] == ("download" if status == "done" else "status")


def test_faster_tick_keeps_single_runner_and_legacy_fallback(service, monkeypatch):
    add = Mock()
    monkeypatch.setattr(scheduler.scheduler, "add_job", add)
    scheduler.add_backfill_tick_job()
    assert add.call_args.kwargs["trigger"].interval.total_seconds() == 10
    assert add.call_args.kwargs["max_instances"] == 1
    monkeypatch.setattr(settings, "wb_service_limits_enabled", False)
    scheduler.add_backfill_tick_job()
    assert add.call_args.kwargs["trigger"].interval.total_seconds() == 60
