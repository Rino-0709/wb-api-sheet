from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from services.wildberries import ad_campaigns as ads
from services import backfill_coordinator as coordinator


@pytest.mark.asyncio
async def test_uncertain_batch_does_not_block_next_batch(monkeypatch):
    monkeypatch.setattr(ads.request_budget, 'read_page', AsyncMock(side_effect=[{'data': None, 'retry_at': 99}, None]))
    calls = []
    async def get(path, params):
        calls.append(params['ids'])
        if params['ids'] == '51':
            return [{'advertId': 51, 'days': [{'date': '2026-09-10', 'apps': [{'nm': [{'nmId': 1, 'sum': 25}]}]}]}]
        raise ads.WBRetryLaterError(method='GET', path=path, status=200, retry_after_seconds=3600, url='test')
    service = ads.AdCampaignsService('test')
    with pytest.raises(ads.PartialAdsError) as error:
        await service._fetch_fullstats(SimpleNamespace(get=get), list(range(1,52)), {}, {}, {}, date(2026,9,1),date(2026,9,10))
    assert calls[0] == '51'
    assert error.value.rows[0].advert_id == 51
    assert error.value.rows[0].spend == 25


@pytest.mark.asyncio
async def test_initial_funnel_catchup_does_not_queue_ads_or_finance(monkeypatch):
    monkeypatch.setattr(coordinator, '_get_progress', AsyncMock(return_value=SimpleNamespace(
        checkpoint_json={'target_date_to':'2026-09-10'})))
    queue = AsyncMock()
    monkeypatch.setattr(coordinator, 'prepare_client_background_streams', queue)
    await coordinator._queue_initial_funnel_catchup(1,date(2026,8,13),date(2026,9,11))
    assert queue.await_args.kwargs['stream_keys'] == {coordinator.STREAM_FUNNEL}
    assert queue.await_args.kwargs['date_to'] == date(2026,9,11)


@pytest.mark.asyncio
async def test_initial_unfinished_funnel_preserves_cursor_and_pause(monkeypatch):
    progress = SimpleNamespace(cursor_date=date(2026,8,20),cursor_int=None,cursor_text=None,
        checkpoint_json={'target_date_from':'2026-08-12','target_date_to':'2026-09-10',
                         'request_scope':'initial','status':'queued','next_allowed_at':9999999999})
    monkeypatch.setattr(coordinator,'_get_progress',AsyncMock(return_value=progress))
    save=AsyncMock()
    monkeypatch.setattr(coordinator,'_set_progress',save)
    await coordinator.prepare_client_background_streams(client_id=1,date_from=date(2026,8,13),date_to=date(2026,9,11),stream_keys={coordinator.STREAM_FUNNEL})
    p=save.await_args.kwargs
    assert p['cursor_date']==date(2026,8,20)
    assert p['checkpoint_json']['next_allowed_at']==9999999999
    assert p['checkpoint_json']['request_scope']=='initial'
    assert p['checkpoint_json']['pending_target_date_to']=='2026-09-11'


@pytest.mark.asyncio
async def test_partial_ads_saved_without_replacing_complete_period(monkeypatch):
    from services.storage import ad_campaigns_sync as sync
    db=SimpleNamespace(ensure_tables=AsyncMock(),upsert_partial=AsyncMock(),replace_period=AsyncMock())
    monkeypatch.setattr(sync,'AdCampaignsDbService',lambda:db)
    monkeypatch.setattr(sync.AdCampaignsService,'fetch',AsyncMock(side_effect=ads.PartialAdsError(['row'],3600)))
    with pytest.raises(ads.PartialAdsError):
        await sync.sync_ad_campaigns_period_to_db(spreadsheet_id='sheet',wb_api_key='test',date_from=date(2026,9,1),date_to=date(2026,9,10))
    db.upsert_partial.assert_awaited_once_with('sheet',['row'])
    db.replace_period.assert_not_awaited()
